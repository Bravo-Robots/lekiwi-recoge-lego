"""Pruebas locales. El único cliente real habla con un host ZMQ simulado."""

import io
import json
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager, redirect_stderr, suppress
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import av
import cv2
import datasets
import numpy as np
import zmq
from lerobot.datasets.lerobot_dataset import LeRobotDataset

import grabacion_dataset
import grabacion_motor as motor
from grabacion_dataset import CAMARAS, FICHAS, REPOSITORIO
from malla import Postura

# --- Constantes ---

DIRECCION = "127.0.0.31"
ORDENES = f"tcp://{DIRECCION}:5555"
OBSERVACIONES = f"tcp://{DIRECCION}:5556"
ARTICULACIONES = (
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
    "gripper",
)
FICHA = motor.FichaEpisodio("2x4", "verde", "malla")
TAREA = "Pick up the green 2x4 LEGO brick"
FORMA = (480, 640, 3)
MAXIMO_CANAL = 255
COLORES_RGB = {"front": (225, 65, 20), "wrist": (30, 190, 235)}
TOLERANCIA_COLOR = 12
MARCA_CORTE = "save_episode completado antes de finalize"
PLAZO = 10
INTERVALO = 0.01
DURACION = 15
BASE = ("x.vel", "y.vel", "theta.vel")
FRECUENCIA_HOST = 40
DURACION_CORTA = 1.1

# --- Tipos ---


class Maestro:
    posicion = 0.0
    falla = False

    def get_action(self):
        if self.falla:
            raise OSError("Leader sin respuesta")
        return {
            f"{nombre}.pos": self.posicion if nombre == "elbow_flex" else 0.0
            for nombre in ARTICULACIONES
        }


class Host:
    def __init__(self):
        self.ordenes = []
        self.activo = True
        self.parar = threading.Event()
        self.preparado = threading.Event()
        self.maestro = Maestro()
        self.contexto = zmq.Context()
        self.hilo = threading.Thread(target=self._ejecutar)
        self.rutas = {ORDENES: ORDENES, OBSERVACIONES: OBSERVACIONES}
        self.velocidades = motor.BASE_QUIETA

    def _ejecutar(self):
        with (
            self.contexto.socket(zmq.PULL) as entrada,
            self.contexto.socket(zmq.PUSH) as salida,
        ):
            entrada.linger = salida.linger = 0
            entrada.bind(self.rutas[ORDENES])
            salida.bind(self.rutas[OBSERVACIONES])
            self.preparado.set()
            self._servir(entrada, salida)

    def _servir(self, entrada, salida):
        siguiente = time.monotonic()
        numero = 0
        while not self.parar.is_set():
            if entrada.poll(1):
                self.ordenes.append(entrada.recv_json())
            if time.monotonic() >= siguiente:
                siguiente += 1 / FRECUENCIA_HOST
                numero += 1
                self._enviar(salida, numero)

    def _enviar(self, salida, numero):
        if not self.activo or not salida.poll(0, zmq.POLLOUT):
            return
        cabecera = {f"arm_{nombre}.pos": 0.0 for nombre in ARTICULACIONES}
        cabecera.update(
            {"_cams": CAMARAS, "arm_shoulder_pan.pos": 1.0, **self.velocidades}
        )
        # LeKiwi Host entrega matrices RGB directamente a imencode.
        imagen = np.full(FORMA, COLORES_RGB["front"], np.uint8)
        cv2.putText(
            imagen, str(numero), (50, 200), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255)
        )
        imagenes = [
            cv2.imencode(".jpg", matriz)[1]
            for matriz in (imagen, MAXIMO_CANAL - imagen)
        ]
        with suppress(zmq.Again):
            salida.send_multipart(
                [json.dumps(cabecera).encode(), *imagenes], flags=zmq.NOBLOCK
            )

    def iniciar(self, pila):
        pila.callback(self.contexto.destroy, linger=0)
        if not _permite_tcp():
            print("TCP restringido. Host y cliente ZMQ inproc.", flush=True)
            self.rutas = {
                ORDENES: "inproc://ordenes",
                OBSERVACIONES: "inproc://observaciones",
            }
            conectar = zmq.Socket.connect
            pila.enter_context(
                patch.object(
                    zmq.Socket,
                    "connect",
                    lambda canal, ruta: conectar(canal, self.rutas[ruta]),
                )
            )
            pila.enter_context(patch.object(zmq.Context, "term", lambda contexto: None))
            pila.enter_context(patch.object(zmq, "Context", return_value=self.contexto))
        self.hilo.start()
        pila.callback(self.hilo.join)
        pila.callback(self.parar.set)
        _esperar(self.preparado.is_set)


# --- Internas ---


def _permite_tcp():
    try:
        with socket.socket() as canal:
            canal.bind((DIRECCION, 0))
        return True
    except PermissionError:
        return False


def _esperar(condicion):
    limite = time.monotonic() + PLAZO
    while not condicion():
        if time.monotonic() >= limite:
            raise TimeoutError(f"No se cumplió {condicion}")
        time.sleep(INTERVALO)


def _fase(motor_actual, fase):
    _esperar(lambda: motor_actual.estado()["fase"] in (fase, "error"))
    if motor_actual.estado()["fase"] != fase:
        raise AssertionError(motor_actual.estado())


@contextmanager
def _sesion(carpeta):
    with ExitStack() as pila:
        host = Host()
        host.iniciar(pila)
        pila.enter_context(
            patch.object(motor, "conectar_maestro", return_value=host.maestro)
        )
        grabador = motor.MotorGrabacion(motor.ConfigGrabacion(DIRECCION, carpeta))
        pila.callback(grabador.cerrar)
        grabador.iniciar()
        _esperar(lambda: grabador.fotograma("front") or grabador.estado()["mensaje"])
        _fase(grabador, "pausado")
        yield grabador, host


@contextmanager
def _retener_lectura(maestro):
    esperando = threading.Event()
    continuar = threading.Event()
    leer = maestro.get_action

    def _leer_al_liberar():
        esperando.set()
        if not continuar.wait(PLAZO):
            raise TimeoutError("El test no liberó al leader")
        return leer()

    with patch.object(maestro, "get_action", _leer_al_liberar):
        _esperar(esperando.is_set)
        try:
            yield
        finally:
            continuar.set()


def _grabar(grabador, duracion):
    grabador.empezar_episodio(FICHA)
    time.sleep(duracion)
    _fase(grabador, "grabando")
    grabador.terminar_episodio()
    return grabador.estado()


def _matar(carpeta):
    with _sesion(carpeta) as (grabador, _host):
        grabador.activar_seguimiento()
        for _ in range(2):
            estado = _grabar(grabador, DURACION_CORTA)
            grabador.guardar_episodio()
            _fase(grabador, "listo")
            print(estado["fotogramas_episodio"], flush=True)
        os.kill(os.getpid(), signal.SIGKILL)


def _matar_durante_escritura(carpeta):
    guardar = LeRobotDataset.save_episode

    def _cortar_antes_de_finalizar(dataset):
        guardar(dataset)
        print(MARCA_CORTE, flush=True)
        os.kill(os.getpid(), signal.SIGKILL)

    with _sesion(carpeta) as (grabador, _):
        grabador.activar_seguimiento()
        _grabar(grabador, DURACION_CORTA)
        with patch.object(LeRobotDataset, "save_episode", _cortar_antes_de_finalizar):
            grabador.guardar_episodio()
            _fase(grabador, "listo")


def _leer(carpeta):
    return LeRobotDataset(REPOSITORIO, root=carpeta)


# --- Pruebas ---


class PruebasMotor(unittest.TestCase):
    def setUp(self):
        temporal = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.carpeta = temporal / "dataset"
        cache = temporal / "cache"
        self.enterContext(patch.object(datasets.config, "HF_DATASETS_CACHE", cache))
        self.enterContext(
            patch.dict(os.environ, HF_DATASETS_CACHE=str(cache), HF_HUB_OFFLINE="1")
        )

    def test_catalogos_coinciden(self):
        from grabacion_servidor import PIEZAS_REALES

        self.assertEqual(PIEZAS_REALES, grabacion_dataset.PIEZAS_REALES)

    def test_pieza_inexistente_solo_se_admite_en_historicos(self):
        antigua = motor.FichaEpisodio("2x4", "naranja", "malla")
        with _sesion(self.carpeta) as (grabador, _):
            grabador.activar_seguimiento()
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "Ficha"):
                grabador.empezar_episodio(antigua)
            self.assertIsNone(grabador.estado()["ficha_activa"])
            with patch.dict(motor.PIEZAS_REALES, {"2x4": ("naranja",)}):
                grabador.empezar_episodio(antigua)
            time.sleep(DURACION_CORTA)
            grabador.terminar_episodio()
            grabador.guardar_episodio()
            _fase(grabador, "listo")
        with _sesion(self.carpeta) as (grabador, _):
            estado = grabador.estado()
            self.assertEqual(estado["conteo"]["2x4"]["naranja"], 1)
            self.assertEqual(estado["ultimo_episodio"]["color"], "naranja")
            self.assertIsNone(estado["ficha_activa"])

    def test_control(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        self.assertTrue(grabador.fotograma("wrist").startswith(b"\xff\xd8"))
        host.maestro.posicion = -35
        _esperar(lambda: grabador.estado()["diferencia_maxima_grados"] == 35)
        self.assertRaisesRegex(
            motor.OrdenNoPermitida, "elbow_flex.*35", grabador.activar_seguimiento
        )
        self.assertFalse(host.ordenes)
        host.maestro.posicion = 30
        _esperar(lambda: grabador.estado()["diferencia_maxima_grados"] == 30)
        grabador.activar_seguimiento()
        grabador.mover_base(1, 0, -1)
        _esperar(lambda: host.ordenes and host.ordenes[-1]["x.vel"] == 0.1)
        self.assertEqual(host.ordenes[-1]["theta.vel"], -30)
        self.assertEqual(host.ordenes[-1]["arm_elbow_flex.pos"], 30)
        time.sleep(0.3)
        self.assertEqual([host.ordenes[-1][clave] for clave in BASE], [0, 0, 0])
        grabador.pausar_seguimiento()
        self.assertRaises(motor.OrdenNoPermitida, grabador.mover_base, 1, 0, 0)
        time.sleep(0.05)
        cantidad = len(host.ordenes)
        time.sleep(0.15)
        self.assertEqual(cantidad, len(host.ordenes))
        grabador.cerrar()
        grabador.cerrar()
        self.assertRaises(motor.OrdenNoPermitida, grabador.activar_seguimiento)

    def test_la_odometria_cuenta_lo_que_dicen_las_ruedas(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        ruedas, calculada = grabador.odometria, object()
        host.velocidades = {"x.vel": 0.1, "y.vel": 0.0, "theta.vel": 0.0}
        inicio = Postura(50.0, 50.0, 90.0)
        _esperar(lambda: ruedas.situar(inicio, time.monotonic(), calculada))
        time.sleep(0.5)
        estimada = ruedas.estimar(time.monotonic(), calculada)
        self.assertAlmostEqual(estimada.x, 50, delta=0.1)
        self.assertAlmostEqual(estimada.y, 55, delta=2)
        self.assertAlmostEqual(estimada.angulo, 90)

    def test_pausa_en_marcha(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        with _retener_lectura(host.maestro):
            grabador.activar_seguimiento()
            self.assertRaises(motor.OrdenNoPermitida, grabador.mover_base, 1.6, 0, 0)
            grabador.mover_base(1.5, 1.5, -1)
        _esperar(lambda: host.ordenes and host.ordenes[-1]["theta.vel"] == -30)
        base = next(orden for orden in host.ordenes if orden["theta.vel"] == -30)
        self.assertAlmostEqual(math.hypot(base["x.vel"], base["y.vel"]), 0.15)
        with _retener_lectura(host.maestro):
            grabador.pausar_seguimiento()
            self.assertEqual(grabador.estado()["fase"], "listo")
            self.assertRaises(motor.OrdenNoPermitida, grabador.mover_base, 1, 0, 0)
            self.assertRaises(motor.OrdenNoPermitida, grabador.empezar_episodio, FICHA)
            host.maestro.posicion = 17
        _fase(grabador, "pausado")
        _esperar(lambda: host.ordenes[-1]["arm_elbow_flex.pos"] == 17)
        host.maestro.posicion = 8
        _esperar(lambda: grabador.estado()["diferencia_maxima_grados"] == 8)
        time.sleep(0.1)
        paradas = [orden for orden in host.ordenes if orden["theta.vel"] == 0]
        self.assertEqual(paradas, [host.ordenes[-1]])
        self.assertEqual([paradas[0][clave] for clave in BASE], [0, 0, 0])

    def test_cierre_con_pausa_pendiente(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        with _retener_lectura(host.maestro):
            grabador.activar_seguimiento()
            grabador.pausar_seguimiento()
            cierre = threading.Thread(target=grabador.cerrar)
            cierre.start()
            self.assertTrue(grabador._parar.wait(PLAZO))
        cierre.join(PLAZO)
        self.assertFalse(cierre.is_alive())
        self.assertFalse(host.ordenes)

    def test_error_con_pausa_pendiente(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        with _retener_lectura(host.maestro):
            host.maestro.posicion = float("nan")
            grabador.activar_seguimiento()
            grabador.pausar_seguimiento()
        _fase(grabador, "error")
        self.assertIn("inválida", grabador.estado()["mensaje"])
        self.assertFalse(host.ordenes)

    def test_distancia_primer_envio(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        with _retener_lectura(host.maestro):
            grabador.activar_seguimiento()
            grabador.mover_base(1, 0, 0)
            host.maestro.posicion = 36
        _fase(grabador, "pausado")
        self.assertRegex(grabador.estado()["mensaje"], "elbow_flex.*36")
        host.maestro.posicion = 4
        _esperar(lambda: grabador.estado()["diferencia_maxima_grados"] == 4)
        self.assertFalse(host.ordenes)
        grabador.activar_seguimiento()
        _esperar(lambda: host.ordenes)
        self.assertEqual(grabador.estado()["mensaje"], "")
        self.assertEqual(host.ordenes[0]["arm_elbow_flex.pos"], 4)
        self.assertEqual(host.ordenes[0]["x.vel"], 0)

    def test_color_jpeg(self):
        grabador, _ = self.enterContext(_sesion(self.carpeta))
        for nombre, esperado in COLORES_RGB.items():
            datos = np.frombuffer(grabador.fotograma(nombre), dtype=np.uint8)
            imagen = cv2.imdecode(datos, cv2.IMREAD_COLOR)
            color = cv2.cvtColor(imagen, cv2.COLOR_BGR2RGB)[0, 0]
            np.testing.assert_allclose(color, esperado, atol=TOLERANCIA_COLOR)

    def test_descartar_y_caducar(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        self.assertRaises(motor.OrdenNoPermitida, grabador.terminar_episodio)
        self.assertRaises(motor.OrdenNoPermitida, grabador.guardar_episodio)
        self.assertRaises(motor.OrdenNoPermitida, grabador.mover_base, 1, 0, 0)
        grabador.descartar_episodio()
        self.assertEqual(_grabar(grabador, DURACION_CORTA)["fase"], "revision")
        grabador.descartar_episodio()
        grabador.empezar_episodio(FICHA)
        time.sleep(0.15)
        host.activo = False
        _esperar(lambda: grabador.estado()["fotogramas_repetidos_pct"] > 0)
        _fase(grabador, "pausado")
        self.assertIn("imagen del robot", grabador.estado()["mensaje"])
        self.assertIn("descartado", grabador.estado()["mensaje"])
        self.assertEqual(grabador.estado()["fotogramas_episodio"], 0)
        cantidad = len(host.ordenes)
        host.activo = True
        _esperar(lambda: "recuperados" in grabador.estado()["mensaje"])
        self.assertIn("descartado", grabador.estado()["mensaje"])
        grabador.cerrar()
        self.assertEqual(len(host.ordenes), cantidad)
        self.assertFalse(self.carpeta.exists())

    def _recuperar_imagen(self, grabador, host):
        cantidad = len(host.ordenes)
        host.activo = True
        _esperar(lambda: "recuperados" in grabador.estado()["mensaje"])
        time.sleep(0.1)
        self.assertEqual(len(host.ordenes), cantidad)

    def _reactivar(self, grabador, host):
        _fase(grabador, "pausado")
        self.assertIn("pulsa p para seguir", grabador.estado()["mensaje"].lower())
        cantidad = len(host.ordenes)
        grabador.activar_seguimiento()
        _esperar(lambda: len(host.ordenes) > cantidad)
        self.assertEqual(grabador.estado()["mensaje"], "")
        self.assertEqual([host.ordenes[-1][clave] for clave in BASE], [0, 0, 0])

    def test_corte_pausado(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        registro = io.StringIO()
        with redirect_stderr(registro):
            host.activo = False
            _esperar(lambda: "imagen del robot" in grabador.estado()["mensaje"])
            self.assertRaises(motor.OrdenNoPermitida, grabador.activar_seguimiento)
            self._recuperar_imagen(grabador, host)
        lineas = registro.getvalue().splitlines()
        self.assertEqual(len(lineas), 2)
        for evento, linea in zip(("Inicio", "Fin"), lineas):
            self.assertRegex(
                linea, rf"^\d\d:\d\d:\d\d {evento}.*imagen del robot.*pausado.*duración"
            )
        self.assertFalse(host.ordenes)
        self._reactivar(grabador, host)

    def test_corte_listo(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        host.activo = False
        _esperar(lambda: grabador.estado()["antiguedad_imagen_ms"] > 400)
        grabador.mover_base(1, 0, 1)
        _fase(grabador, "pausado")
        self.assertRaises(motor.OrdenNoPermitida, grabador.activar_seguimiento)
        self._recuperar_imagen(grabador, host)
        self._reactivar(grabador, host)

    def _fallar_envio(self, grabador, fase):
        registro = io.StringIO()
        with (
            redirect_stderr(registro),
            patch.object(
                grabador._cliente, "send_action", side_effect=zmq.Again
            ) as enviar,
        ):
            _esperar(lambda: "envío" in grabador.estado()["mensaje"])
            _esperar(lambda: "recuperados" in grabador.estado()["mensaje"])
            time.sleep(0.1)
            enviar.assert_called_once()
        lineas = [
            linea for linea in registro.getvalue().splitlines() if "envío" in linea
        ]
        self.assertEqual(len(lineas), 2)
        self.assertIn(f"Inicio de corte de envío al robot, fase {fase}", lineas[0])
        self.assertIn("Fin de corte de envío", lineas[1])

    def test_envio_listo(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.mover_base(1, 0, 0)
        _esperar(lambda: host.ordenes and host.ordenes[-1]["x.vel"] > 0)
        self._fallar_envio(grabador, "listo")
        self._reactivar(grabador, host)

    def test_envio_grabando(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        _esperar(lambda: grabador.estado()["fotogramas_episodio"] > 0)
        escritura = grabador._escritura
        self._fallar_envio(grabador, "grabando")
        self.assertTrue(escritura.cancelada.is_set())
        self.assertIn("descartado", grabador.estado()["mensaje"])
        self.assertEqual(grabador.estado()["fotogramas_episodio"], 0)
        self._reactivar(grabador, host)

    def test_envio_revision(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        estado = _grabar(grabador, DURACION_CORTA)
        self._fallar_envio(grabador, "revision")
        self.assertIn("conservada", grabador.estado()["mensaje"])
        cantidad = len(host.ordenes)
        grabador.guardar_episodio()
        _fase(grabador, "pausado")
        self._comprobar_dataset([estado["fotogramas_episodio"]])
        self.assertEqual(len(host.ordenes), cantidad)
        self._reactivar(grabador, host)

    def _saltar_ciclos(self, maestro, cantidad):
        leer = maestro.get_action
        pendientes = [False, True] * cantidad
        recuperado = threading.Event()

        def _alternar():
            if not pendientes:
                recuperado.set()
            elif pendientes.pop():
                raise OSError("Fallo intermitente")
            return leer()

        with patch.object(maestro, "get_action", _alternar):
            self.assertTrue(recuperado.wait(PLAZO))

    def test_cinco_saltos_admitidos(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        self._saltar_ciclos(host.maestro, 5)
        _fase(grabador, "grabando")
        _esperar(lambda: grabador.estado()["segundos_episodio"] >= DURACION_CORTA)
        grabador.terminar_episodio()
        cantidad = grabador.estado()["fotogramas_episodio"]
        grabador.guardar_episodio()
        _fase(grabador, "listo")
        self._comprobar_dataset([cantidad])
        grabador.empezar_episodio(FICHA)
        self._saltar_ciclos(host.maestro, 1)
        _fase(grabador, "grabando")

    def test_seis_saltos_intermitentes_descartan(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        self._saltar_ciclos(host.maestro, 6)
        _fase(grabador, "pausado")
        self.assertRegex(grabador.estado()["mensaje"], "descartado.*6 ciclos.*leader")
        self.assertEqual(grabador.estado()["fotogramas_episodio"], 0)
        self.assertEqual(grabador.estado()["episodios_guardados"], 0)
        self._reactivar(grabador, host)

    def test_fallo_suelto_leader(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        _esperar(lambda: grabador.estado()["fotogramas_episodio"] > 0)
        leer = host.maestro.get_action
        registros = []
        enviar = self.enterContext(
            patch.object(
                grabador._cliente, "send_action", wraps=grabador._cliente.send_action
            )
        )

        def _fallar_una_vez():
            registros.append(
                (grabador.estado()["fotogramas_episodio"], enviar.call_count)
            )
            if len(registros) == 1:
                raise OSError("Fallo puntual")
            return leer()

        with patch.object(host.maestro, "get_action", _fallar_una_vez):
            _esperar(lambda: len(registros) >= 3)
        self.assertEqual(registros[0], registros[1])
        self.assertEqual(registros[2], tuple(valor + 1 for valor in registros[1]))
        _fase(grabador, "grabando")
        self.assertEqual(grabador.estado()["mensaje"], "")

    def test_cortes_solapados(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        _esperar(lambda: grabador.estado()["fotogramas_episodio"] > 0)
        host.maestro.falla = True
        _fase(grabador, "pausado")
        cantidad = len(host.ordenes)
        self.assertIn("descartado", grabador.estado()["mensaje"])
        host.activo = False
        _esperar(lambda: "imagen del robot" in grabador.estado()["mensaje"])
        host.maestro.falla = False
        _esperar(
            lambda: grabador.estado()["mensaje"].startswith(
                "Corte de imagen del robot."
            )
        )
        self.assertRaises(motor.OrdenNoPermitida, grabador.activar_seguimiento)
        self._recuperar_imagen(grabador, host)
        self.assertEqual(len(host.ordenes), cantidad)
        self.assertEqual(grabador.estado()["fotogramas_episodio"], 0)
        self._reactivar(grabador, host)

    def test_corte_leader_con_pausa_pendiente(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        with _retener_lectura(host.maestro):
            grabador.activar_seguimiento()
            host.maestro.falla = True
            grabador.pausar_seguimiento()
        _fase(grabador, "pausado")
        self.assertIn("leader", grabador.estado()["mensaje"])
        self.assertRaises(motor.OrdenNoPermitida, grabador.activar_seguimiento)
        imagen = grabador.fotograma("front")
        _esperar(lambda: grabador.fotograma("front") is not imagen)
        host.maestro.falla = False
        _esperar(lambda: "recuperados" in grabador.estado()["mensaje"])
        self.assertFalse(host.ordenes)
        self._reactivar(grabador, host)

    def test_corte_revision(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        estado = _grabar(grabador, DURACION_CORTA)
        host.activo = False
        _esperar(lambda: "conservada" in grabador.estado()["mensaje"])
        _fase(grabador, "revision")
        cantidad = len(host.ordenes)
        self._recuperar_imagen(grabador, host)
        grabador.guardar_episodio()
        _fase(grabador, "pausado")
        self._comprobar_dataset([estado["fotogramas_episodio"]])
        self.assertEqual(len(host.ordenes), cantidad)
        self._reactivar(grabador, host)

    def test_descartar_revision_durante_corte(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        _grabar(grabador, DURACION_CORTA)
        host.activo = False
        _esperar(lambda: "conservada" in grabador.estado()["mensaje"])
        grabador.descartar_episodio()
        _fase(grabador, "pausado")
        self.assertEqual(grabador.estado()["episodios_guardados"], 0)
        self._recuperar_imagen(grabador, host)
        self._reactivar(grabador, host)

    def _grabar_y_comprobar_ficha(self, grabador):
        grabador.empezar_episodio(FICHA)
        ficha = grabador.estado()["ficha_activa"]
        self.assertEqual(ficha, asdict(FICHA))
        ficha.clear()
        time.sleep(DURACION_CORTA)
        grabador.terminar_episodio()
        estado = grabador.estado()
        self.assertEqual(estado["ficha_activa"], asdict(FICHA))
        return estado

    def test_corte_guardando(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        estado = self._grabar_y_comprobar_ficha(grabador)
        publicar = grabacion_dataset._publicar
        puerta = threading.Event()
        with patch(
            "grabacion_dataset._publicar",
            side_effect=lambda *rutas: puerta.wait(PLAZO) and publicar(*rutas),
        ):
            grabador.guardar_episodio()
            host.activo = False
            _esperar(lambda: "conservada" in grabador.estado()["mensaje"])
            _fase(grabador, "guardando")
            self.assertEqual(grabador.estado()["ficha_activa"], asdict(FICHA))
            cantidad = len(host.ordenes)
            puerta.set()
            _fase(grabador, "pausado")
        self.assertIsNone(grabador.estado()["ficha_activa"])
        self.assertRaises(motor.OrdenNoPermitida, grabador.activar_seguimiento)
        self.assertEqual(len(host.ordenes), cantidad)
        self._recuperar_imagen(grabador, host)
        self._comprobar_dataset([estado["fotogramas_episodio"]])
        self._reactivar(grabador, host)

    def test_cerrar_en_grabacion(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        grabador.activar_seguimiento()
        grabador.empezar_episodio(FICHA)
        _esperar(lambda: len(host.ordenes) >= 3)
        grabador.cerrar()
        time.sleep(0.05)
        cantidad = len(host.ordenes)
        time.sleep(0.15)
        self.assertEqual(len(host.ordenes), cantidad)
        self.assertFalse(self.carpeta.exists())

    def test_carpeta_incompleta(self):
        self.carpeta.mkdir()
        archivo = self.carpeta / FICHAS
        archivo.write_text("incompleto")
        with self.assertRaisesRegex(ValueError, "incompleto"):
            self.enterContext(_sesion(self.carpeta))
        self.assertEqual(archivo.read_text(), "incompleto")

    def test_espacio(self):
        espacio = self.enterContext(patch("grabacion_dataset.shutil.disk_usage"))
        espacio.return_value.free = 1
        with self.assertRaisesRegex(ValueError, "5 GB"):
            self.enterContext(_sesion(self.carpeta))

    def test_kill_reanudar_y_guardado_fallido(self):
        proceso = subprocess.run(
            [sys.executable, __file__, "--hijo", str(self.carpeta)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proceso.returncode, -signal.SIGKILL, proceso.stderr)
        cantidades = [
            int(linea) for linea in proceso.stdout.splitlines() if linea.isdigit()
        ]
        self.assertEqual(len(cantidades), 2)
        self._comprobar_dataset(cantidades)
        print(f"SIGKILL {proceso.returncode}, recuperados {cantidades}", flush=True)
        self._interrumpir_escritura(cantidades)
        with _sesion(self.carpeta) as sesion:
            self._reanudar(sesion, cantidades)
        self._probar_incompatibilidad()

    def _interrumpir_escritura(self, cantidades):
        proceso = subprocess.run(
            [sys.executable, __file__, "--interrumpir", str(self.carpeta)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proceso.returncode, -signal.SIGKILL, proceso.stderr)
        self.assertIn(MARCA_CORTE, proceso.stdout)
        self._comprobar_dataset(cantidades)
        print(
            f"SIGKILL {proceso.returncode} durante escribir(), {MARCA_CORTE}, "
            f"recuperados {cantidades}",
            flush=True,
        )

    def _reanudar(self, sesion, cantidades):
        grabador, host = sesion
        estado = grabador.estado()
        self.assertEqual(estado["conteo"]["2x4"]["verde"], 2)
        estado["conteo"]["2x4"]["verde"] = 0
        self.assertEqual(grabador.estado()["conteo"]["2x4"]["verde"], 2)
        json.dumps(estado, allow_nan=False)
        grabador.activar_seguimiento()
        host.maestro.posicion = 7
        grabador.mover_base(1, 1, 1)
        estado = _grabar(grabador, DURACION)
        self._medir(estado)
        self._guardar_con_pausa(grabador, host)
        cantidades.append(estado["fotogramas_episodio"])
        self._comprobar_dataset(cantidades)
        print(
            f"LeRobotDataset leído, {len(cantidades)} episodios, {sum(cantidades)} fotogramas, "
            f"{len(cantidades) * len(CAMARAS)} vídeos decodificados",
            flush=True,
        )
        _grabar(grabador, DURACION_CORTA)
        with patch("grabacion_dataset._publicar", side_effect=OSError("disco lleno")):
            grabador.guardar_episodio()
            _fase(grabador, "error")
        self.assertIsNone(grabador.estado()["ficha_activa"])
        self.assertIn("disco lleno", grabador.estado()["mensaje"])
        self._comprobar_dataset(cantidades)

    def _probar_incompatibilidad(self):
        ruta = self.carpeta / "meta" / "info.json"
        datos = json.loads(ruta.read_text())
        datos["fps"] = 20
        ruta.write_text(json.dumps(datos))
        with self.assertRaisesRegex(ValueError, "incompatible"):
            self.enterContext(_sesion(self.carpeta))
        self.assertEqual(json.loads(ruta.read_text())["fps"], 20)

    def _medir(self, estado):
        print(
            f"{estado['fotogramas_episodio']} fotogramas, {estado['segundos_episodio']:.3f} s, "
            f"{estado['fps_real']:.2f} Hz, {estado['fotogramas_repetidos_pct']:.2f}% repetidos",
            flush=True,
        )
        self.assertAlmostEqual(estado["fps_real"], motor.FPS, delta=1)

    def _guardar_con_pausa(self, grabador, host):
        publicar = grabacion_dataset._publicar
        puerta = threading.Event()
        with patch(
            "grabacion_dataset._publicar",
            side_effect=lambda *rutas: puerta.wait(PLAZO) and publicar(*rutas),
        ):
            grabador.guardar_episodio()
            self.assertEqual(grabador.estado()["fase"], "guardando")
            self.assertRaises(motor.OrdenNoPermitida, grabador.mover_base, 1, 0, 0)
            host.maestro.posicion = 12
            _esperar(lambda: host.ordenes[-1]["arm_elbow_flex.pos"] == 12)
            self.assertEqual([host.ordenes[-1][clave] for clave in BASE], [0, 0, 0])
            puerta.set()
            _fase(grabador, "listo")

    def _comprobar_dataset(self, cantidades):
        dataset = _leer(self.carpeta)
        self.assertEqual(dataset.num_episodes, len(cantidades))
        self.assertEqual(dataset.num_frames, sum(cantidades))
        self.assertEqual(dataset.fps, motor.FPS)
        self.assertEqual(dataset.meta.robot_type, "lekiwi_client")
        self.assertEqual(dataset.features["observation.state"]["shape"], (9,))
        self.assertEqual(dataset.features["action"]["shape"], (9,))
        fichas = (self.carpeta / FICHAS).read_text().splitlines()
        self.assertEqual(len(fichas), len(cantidades))
        self._comprobar_muestras(dataset, cantidades, fichas)
        self._decodificar(len(cantidades))

    def _comprobar_muestras(self, dataset, cantidades, fichas):
        for indice, cantidad in enumerate(cantidades):
            muestra = dataset[sum(cantidades[:indice])]
            self.assertEqual(muestra["task"], TAREA)
            self.assertEqual(muestra["observation.state"][0], 1)
            self.assertEqual(muestra["action"][0], 0)
            self.assertEqual(json.loads(fichas[indice])["indice"], indice)
            self.assertEqual(dataset.meta.episodes[indice]["length"], cantidad)
            for nombre in CAMARAS:
                imagen = muestra[f"observation.images.{nombre}"]
                self.assertEqual(tuple(imagen.shape), (3, 480, 640))
                color = imagen[:, 0, 0].numpy() * MAXIMO_CANAL
                np.testing.assert_allclose(
                    color, COLORES_RGB[nombre], atol=TOLERANCIA_COLOR
                )
        acciones = np.array(dataset.hf_dataset[:]["action"])
        self.assertTrue((acciones[:, -3:] == 0).all())
        if len(cantidades) == 3:
            self.assertTrue((acciones[-cantidades[-1] :, 2] == 7).all())

    def _decodificar(self, cantidad):
        videos = list(self.carpeta.rglob("*.mp4"))
        self.assertEqual(len(videos), len(CAMARAS) * cantidad)
        for video in videos:
            with av.open(str(video)) as archivo:
                self.assertEqual(
                    sum(1 for _ in archivo.decode(video=0)),
                    archivo.streams.video[0].frames,
                )


# --- Entrada ---

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--hijo":
        _matar(Path(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "--interrumpir":
        _matar_durante_escritura(Path(sys.argv[2]))
    else:
        unittest.main()
