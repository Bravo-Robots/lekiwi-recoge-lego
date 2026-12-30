"""Pruebas locales. El único cliente real habla con un host ZMQ simulado."""

import io
import json
import math
import os
import random
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, redirect_stderr, suppress
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock, patch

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

# Una por proceso: así dos tandas de pruebas a la vez no chocan en los puertos.
DIRECCION = f"127.{os.getpid() // 250 % 250 + 1}.{os.getpid() % 250}.31"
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
CODO = "arm_elbow_flex.pos"
HOMBRO = "arm_shoulder_lift.pos"
PIEZA = 8.5
PIEZA_ESTRECHA = 5.2
PASO = 0.8
COMPENSACION_CODO = 2
# Medido en las 119 demos: cada ciclo recorre un cuarto de lo que le falta, y el robot recorta la orden a 10.
RESPUESTA = 0.25 * motor.FPS / FRECUENCIA_HOST
SALTO_ROBOT = 10

# --- Tipos ---


class Maestro:
    is_connected = True
    posicion = 0.0
    falla = False

    def disconnect(self):
        self.is_connected = False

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
        if os.getenv("LEKIWI_TEST_INPROC") or not _permite_tcp():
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


class MaestroLibre(Maestro):
    def __init__(self):
        self.postura = dict.fromkeys(ARTICULACIONES, 0.0)

    def get_action(self):
        if self.falla:
            raise OSError("Leader sin respuesta")
        return {f"{nombre}.pos": valor for nombre, valor in self.postura.items()}


class HostConBrazo(Host):
    """Su brazo sigue las órdenes con el retraso del real y se para en `topes`."""

    def __init__(self):
        super().__init__()
        self.maestro = MaestroLibre()
        self.postura = {f"arm_{nombre}.pos": 0.0 for nombre in ARTICULACIONES}
        self.topes = {}

    def _enviar(self, salida, numero):
        if self.ordenes:
            self._mover(self.ordenes[-1])
        self.velocidades = motor.BASE_QUIETA | self.postura
        super()._enviar(salida, numero)

    def _mover(self, orden):
        for clave, valor in self.postura.items():
            falta = np.clip(orden[clave] - valor, -SALTO_ROBOT, SALTO_ROBOT)
            minimo, maximo = self.topes.get(clave, (-math.inf, math.inf))
            destino = np.clip(valor + RESPUESTA * falta, minimo, maximo)
            self.postura[clave] = float(destino)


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
def _sesion(carpeta, crear_host=Host, *, admin=True):
    with ExitStack() as pila:
        host = crear_host()
        host.iniciar(pila)
        pila.enter_context(
            patch.object(motor, "ruta_estable", side_effect=lambda ruta: ruta)
        )
        conectar = pila.enter_context(
            patch.object(motor, "conectar_maestro", return_value=host.maestro)
        )
        grabador = motor.MotorGrabacion(motor.ConfigGrabacion(DIRECCION, carpeta))
        if admin:
            grabador.usar_leader(True)
        pila.callback(grabador.cerrar)
        grabador.iniciar()
        _esperar(lambda: grabador.fotograma("front") or grabador.estado()["mensaje"])
        _fase(grabador, "pausado")
        if admin:
            _esperar(lambda: not grabador._impedimento_para_seguir())
        else:
            _esperar(lambda: grabador._estables >= motor.IMAGENES_QUIETAS)
        yield grabador, host
        if not admin:
            conectar.assert_not_called()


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


def _espiar_envios(grabador):
    """Todas las órdenes, también las que el host se salta por ir más lento."""
    enviadas = []
    enviar = grabador._cliente.send_action

    def _anotar(orden):
        enviadas.append(orden)
        return enviar(orden)

    grabador._cliente.send_action = _anotar
    return enviadas


def _tramo(orden, clave, destino):
    """Posturas desde `orden` hasta llevar una articulación a `destino`."""
    distancia = destino - orden[clave]
    ciclos = math.ceil(abs(distancia) / PASO)
    return [
        orden | {clave: orden[clave] + distancia * ciclo / ciclos}
        for ciclo in range(1, ciclos + 1)
    ]


def _brazo(orden):
    return {clave: valor for clave, valor in orden.items() if clave.startswith("arm_")}


def _activar(grabador):
    grabador.activar_seguimiento()
    _esperar(lambda: not grabador._alcanzando)


def _grabar(grabador, duracion):
    grabador.empezar_episodio(FICHA)
    time.sleep(duracion)
    _fase(grabador, "grabando")
    grabador.terminar_episodio()
    return grabador.estado()


def _matar(carpeta):
    with _sesion(carpeta) as (grabador, _host):
        _activar(grabador)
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
        _activar(grabador)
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
            _activar(grabador)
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

    def test_al_cerrar_termina_antes_el_cambio_de_demos(self):
        empezado = threading.Event()

        def _cambiar():
            empezado.set()
            time.sleep(DURACION_CORTA)

        with (
            ThreadPoolExecutor(max_workers=1) as otro,
            _sesion(self.carpeta) as (grabador, _),
        ):
            cambio = otro.submit(grabador.cambiar_demos, _cambiar)
            self.assertTrue(empezado.wait(DURACION_CORTA))
            grabador.cerrar()
            cambio.result(PLAZO)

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
        self.assertLess(host.ordenes[-1]["arm_elbow_flex.pos"], 30)
        _esperar(lambda: host.ordenes[-1]["arm_elbow_flex.pos"] == 30)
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
        _esperar(lambda: host.ordenes[-1]["theta.vel"] == 0)
        self.assertEqual(host.ordenes[-1][CODO], base[CODO])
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
        with patch.object(
            grabador._cliente, "get_observation", lambda: grabador._observacion
        ):
            _esperar(lambda: grabador.estado()["antiguedad_imagen_ms"] > 50)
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
        self.assertEqual(host.ordenes[0]["arm_elbow_flex.pos"], motor.VELOCIDAD_BRAZO)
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
        _activar(grabador)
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
        self.assertNotIn("pulsa p para seguir", grabador.estado()["mensaje"].lower())
        cantidad = len(host.ordenes)
        _esperar(lambda: not grabador._impedimento_para_seguir())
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
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
        grabador.empezar_episodio(FICHA)
        self._saltar_ciclos(host.maestro, 6)
        _fase(grabador, "pausado")
        self.assertRegex(grabador.estado()["mensaje"], "descartado.*6 ciclos.*leader")
        self.assertEqual(grabador.estado()["fotogramas_episodio"], 0)
        self.assertEqual(grabador.estado()["episodios_guardados"], 0)
        self._reactivar(grabador, host)

    def test_fallo_suelto_leader(self):
        grabador, host = self.enterContext(_sesion(self.carpeta))
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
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
        _activar(grabador)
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


class PruebasLecturasAleatorias(unittest.TestCase):
    def setUp(self):
        self.codo_leader = 0.0

    def _preparar_motor(self, estado):
        grabador = motor.MotorGrabacion(motor.ConfigGrabacion(DIRECCION))
        grabador.usar_leader(True)
        grabador._cliente = Mock()
        grabador._hilo = Mock()
        grabador._articulaciones = tuple(motor.RANGO_BRAZO)
        grabador._orden = dict.fromkeys(grabador._articulaciones, 0.0)
        grabador._fase = "pausado" if estado == "pausado" else "listo"
        grabador._alcanzando = estado == "alcanzando"
        grabador._primer_envio = grabador._alcanzando
        grabador._agarre = 0.0
        if estado in (motor.AUTONOMO, motor.SOSTENIDO, "abriendo"):
            grabador._mando = (
                motor.SOSTENIDO if estado == motor.SOSTENIDO else motor.AUTONOMO
            )
            grabador._limite_piloto = math.inf
            if estado == "abriendo":
                grabador._orden[motor.PINZA] = 25.0
            grabador._piloto = iter(_tramo(grabador._orden, CODO, 40))
        return grabador

    def _ciclo(self, grabador, postura):
        ahora = time.monotonic()
        anterior = grabador._orden
        leader = dict.fromkeys(grabador._articulaciones, 0.0)
        leader[CODO] = self.codo_leader
        grabador._observacion = postura
        grabador._postura_nueva = False
        grabador._ultima_lectura = dict.fromkeys(grabador._ultima_lectura, ahora)
        grabador._anotar_postura(ahora)
        if grabador._fase == "pausado":
            with suppress(motor.OrdenNoPermitida):
                grabador.activar_seguimiento()
        grabador._dirigir(leader, ahora)
        enviar = grabador._cliente.send_action
        margen = (
            motor.MARGEN_RETENCION
            if grabador._fase == "pausado"
            else motor.CAMBIO_MAXIMO
        )
        for llamada in enviar.call_args_list:
            orden = _brazo(llamada.args[0])
            for clave, (minimo, maximo) in motor.RANGO_BRAZO.items():
                if clave != motor.PINZA:
                    cambio = abs(orden[clave] - anterior[clave])
                    self.assertLessEqual(cambio, margen + 1e-9)
                self.assertTrue(minimo <= orden[clave] <= maximo)
            self.assertLessEqual(orden[motor.PINZA], anterior[motor.PINZA])
            anterior = orden
        self.assertEqual(grabador._orden, anterior)
        enviar.reset_mock()

    def _rafaga(self, estado, duracion):
        grabador = self._preparar_motor(estado)
        self.codo_leader = 20.0 if estado == "alcanzando" else 0.0
        clave = self.azar.choice(grabador._articulaciones)
        minimo, maximo = motor.RANGO_BRAZO[clave]
        valor = self.azar.uniform(minimo, maximo)
        if self.azar.choice((True, False)):
            valor = self.azar.choice((minimo - 1, maximo + 1, math.nan, math.inf))
        for _ in range(duracion):
            self._ciclo(grabador, grabador._orden | {clave: valor})
        self._ciclo(grabador, grabador._orden)
        self._ciclo(grabador, grabador._orden)

    def test_cambio_de_medida_entre_p_y_el_primer_envio(self):
        grabador = self._preparar_motor("pausado")
        self._ciclo(grabador, grabador._orden)
        grabador.activar_seguimiento()
        self._ciclo(grabador, grabador._orden | {HOMBRO: 30.0})
        self.assertEqual(grabador._orden[HOMBRO], 0.0)

    def _reconectar_en(self, codo):
        grabador = self._preparar_motor("pausado")
        with patch.object(motor, "conectar_cliente", return_value=Mock()):
            grabador._reabrir_cliente()
        self.lejos = dict.fromkeys(grabador._articulaciones, 0.0) | {CODO: codo}
        self._ver(grabador, self.lejos)
        return grabador

    def _ver(self, grabador, postura):
        ahora = time.monotonic()
        grabador._observacion = postura
        grabador._ultima_lectura = dict.fromkeys(grabador._ultima_lectura, ahora)
        grabador._anotar_postura(ahora)
        grabador._dirigir(self.lejos, ahora)

    def _esperar_quieto(self, grabador, postura):
        limite = time.monotonic() + motor.ESTABILIDAD_S + 0.1
        while time.monotonic() < limite:
            time.sleep(0.03)
            self._ver(grabador, postura)

    def test_tras_reconectar_p_sale_de_donde_quedo_el_brazo(self):
        grabador = self._reconectar_en(codo=40.0)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "quieto"):
            grabador.activar_seguimiento()
        limite = time.monotonic() + motor.ESTABILIDAD_S + 0.1
        while time.monotonic() < limite:
            time.sleep(0.03)
            self._ver(grabador, self.lejos)
        grabador.activar_seguimiento()
        self._ver(grabador, self.lejos)
        self.assertEqual(grabador._orden[CODO], 40.0)

    def test_tras_reconectar_no_bastan_dos_lecturas_separadas(self):
        grabador = self._reconectar_en(codo=80.0)
        time.sleep(motor.ESTABILIDAD_S + 0.05)
        self._ver(grabador, self.lejos)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "quieto"):
            grabador.activar_seguimiento()

    def test_tras_reconectar_va_al_leader_poco_a_poco(self):
        grabador = self._reconectar_en(codo=0.0)
        medida = self.lejos
        self.lejos = medida | {CODO: 29.0, motor.PINZA: 29.0}
        limite = time.monotonic() + motor.ESTABILIDAD_S + 0.1
        while time.monotonic() < limite:
            time.sleep(0.03)
            self._ver(grabador, medida)
        grabador.activar_seguimiento()
        self._ver(grabador, medida)
        self.assertLessEqual(max(grabador._orden.values()), motor.VELOCIDAD_BRAZO)

    def test_si_falla_la_retencion_p_y_pausa_no_reabren_la_pinza(self):
        grabador = self._preparar_motor("abriendo")
        self.lejos = dict.fromkeys(grabador._articulaciones, 0.0)
        frenada = self.lejos | {motor.PINZA: PIEZA_ESTRECHA}
        grabador._cliente.send_action.side_effect = zmq.Again
        grabador._pausa_pendiente = True
        self._ver(grabador, frenada)
        self.assertEqual(grabador._fase, "pausado")
        grabador._cliente.send_action.side_effect = None
        grabador._cliente.send_action.reset_mock()
        grabador._cortes.clear()
        self._ver(grabador, frenada)
        grabador.activar_seguimiento()
        grabador.pausar_seguimiento()
        self._ver(grabador, frenada)
        for llamada in grabador._cliente.send_action.call_args_list:
            self.assertEqual(llamada.args[0][motor.PINZA], 0.0)

    def test_si_falla_un_envio_al_abrir_p_y_pausa_no_reabren_la_pinza(self):
        grabador = self._preparar_motor("abriendo")
        self.lejos = dict.fromkeys(grabador._articulaciones, 0.0)
        frenada = self.lejos | {motor.PINZA: PIEZA_ESTRECHA}
        grabador._orden[motor.PINZA] = 10.0
        grabador._piloto = iter([grabador._orden | {motor.PINZA: 10.8}])
        grabador._cliente.send_action.side_effect = zmq.Again
        self._ver(grabador, frenada)
        self.assertIsNotNone(grabador._espera_wifi)
        grabador._detectar_cortes(
            time.monotonic() + motor.CORTE_BREVE_S + motor.PERIODO
        )
        self.assertEqual(grabador._fase, "pausado")
        grabador._cliente.send_action.side_effect = None
        grabador._cliente.send_action.reset_mock()
        grabador._cortes.clear()
        self._ver(grabador, frenada)
        grabador.activar_seguimiento()
        grabador.pausar_seguimiento()
        self._ver(grabador, frenada)
        for llamada in grabador._cliente.send_action.call_args_list:
            self.assertEqual(llamada.args[0][motor.PINZA], 0.0)

    def test_si_se_rechaza_la_primera_p_no_se_recuerda_una_orden_sin_enviar(self):
        grabador = self._reconectar_en(codo=0.0)
        self._esperar_quieto(grabador, self.lejos)
        grabador.activar_seguimiento()
        medida, self.lejos = self.lejos, self.lejos | {CODO: 40.0}
        self._ver(grabador, medida)
        self.assertEqual(grabador._fase, "pausado")
        grabador._cliente.send_action.assert_not_called()
        self._esperar_quieto(grabador, self.lejos)
        grabador.activar_seguimiento()
        self._ver(grabador, self.lejos)
        self.assertEqual(grabador._orden[CODO], 40.0)

    def test_tras_reconectar_una_lectura_suelta_no_vale(self):
        grabador = self._reconectar_en(codo=40.0)
        for _ in range(12):
            time.sleep(0.03)
            self._ver(grabador, self.lejos | {CODO: 0.0})
        self._ver(grabador, self.lejos)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "quieto"):
            grabador.activar_seguimiento()

    def test_p_se_acepta_con_el_brazo_frenado_por_la_mesa(self):
        grabador = self._preparar_motor("pausado")
        grabador._orden[CODO] = 15.0
        self.lejos = dict(grabador._orden)
        self._ver(grabador, self.lejos | {CODO: 0.0})
        grabador.activar_seguimiento()
        self._ver(grabador, self.lejos | {CODO: 0.0})
        self.assertEqual(grabador._orden[CODO], 15.0)

    def test_p_compara_el_leader_con_la_orden_incluso_con_medida_cercana(self):
        grabador = self._preparar_motor("pausado")
        self._ciclo(grabador, grabador._orden | {CODO: 8.0})
        grabador._dirigir(grabador._orden | {CODO: 35.0}, time.monotonic())
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "elbow_flex.*35"):
            grabador.activar_seguimiento()

    def test_lecturas_malas_aisladas_y_en_rafagas(self):
        self.azar = random.Random(8715)
        for estado in (
            "pausado",
            motor.LEADER,
            "alcanzando",
            motor.AUTONOMO,
            "abriendo",
            motor.SOSTENIDO,
        ):
            for _ in range(50):
                self._rafaga(estado, 1)
                self._rafaga(estado, self.azar.randint(2, 20))


class PruebasBrazoSolo(unittest.TestCase):
    """El brazo sin el leader: autónomo y sostenido."""

    def setUp(self):
        temporal = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.grabador, self.host = self.enterContext(
            _sesion(temporal / "dataset", HostConBrazo)
        )
        self.enviadas = _espiar_envios(self.grabador)
        self.enterContext(redirect_stderr(io.StringIO()))
        self.grabador.activar_seguimiento()
        _esperar(lambda: self.enviadas)

    def _conducir(self, destino=20, clave=CODO):
        self.grabador.conducir(lambda orden, _=None: _tramo(orden, clave, destino))

    def _movimiento(self, fase):
        _esperar(lambda: self.grabador.lectura_brazo().fase != "moviendo")
        lectura = self.grabador.lectura_brazo()
        self.assertEqual(lectura.fase, fase, lectura.motivo)
        return lectura

    def _volver_al_leader(self):
        cantidad = len(self.enviadas)
        self.grabador.activar_seguimiento()
        _esperar(lambda: len(self.enviadas) > cantidad)
        _esperar(lambda: abs(self.host.postura[CODO]) < 0.01)

    def _comprobar_quieto(self, pinza=0.0):
        """En pausa, sin más órdenes, donde estaba el brazo y sin abrir la pinza."""
        _fase(self.grabador, "pausado")
        self.assertEqual(self.grabador.estado()["brazo"], "leader")
        cantidad = len(self.enviadas)
        time.sleep(0.15)
        self.assertEqual(len(self.enviadas), cantidad)
        ultima = self.enviadas[-1]
        self.assertEqual(ultima[motor.PINZA], pinza)
        self.assertEqual([ultima[clave] for clave in BASE], [0, 0, 0])
        return ultima

    def _comprobar_fallo(self, motivo):
        lectura = self._movimiento("fallo")
        self.assertRegex(lectura.motivo, motivo)
        ultima = self._comprobar_quieto()
        self.assertIn("pulsa p", self.grabador.estado()["mensaje"].lower())
        return ultima

    def test_sigue_al_piloto_y_se_queda_sostenido(self):
        self.host.maestro.postura["elbow_flex"] = 3.0
        _esperar(lambda: self.enviadas[-1][CODO] == 3)
        _esperar(lambda: abs(self.host.postura[CODO] - 3) < 0.1)
        self.assertEqual(self.grabador.estado()["brazo"], "leader")
        cantidad = len(self.enviadas)
        self._conducir()
        self.assertEqual(self.grabador.lectura_brazo().fase, "moviendo")
        self.assertEqual(self.grabador.estado()["fase"], "listo")
        self.assertEqual(self.grabador.estado()["brazo"], "autonomo")
        self.host.maestro.postura["elbow_flex"] = -25.0
        self._movimiento("hecho")
        self.assertEqual(self.grabador.estado()["fase"], "listo")
        self.assertEqual(self.grabador.estado()["brazo"], "sostenido")
        orden = self.enviadas[cantidad - 1]
        esperadas = [p[CODO] for p in _tramo(_brazo(orden), CODO, 20)]
        codos = [orden[CODO] for orden in self.enviadas[cantidad:]]
        inicio = codos.index(esperadas[0])
        self.assertEqual(codos[inicio : inicio + len(esperadas)], esperadas)
        self.assertEqual(set(codos[inicio + len(esperadas) :]), {20})
        _esperar(lambda: abs(self.host.postura[CODO] - 20) < 0.1)

    def test_la_base_espera_al_gesto_y_se_mueve_sostenida(self):
        self.grabador.mover_base(1, 0, 0)
        self._conducir()
        cantidad = len(self.enviadas)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "base espera"):
            self.grabador.mover_base(1, 0, 0)
        _esperar(lambda: len(self.enviadas) > cantidad + 3)
        self.grabador.mover_base(0, 0, 0)
        self._movimiento("hecho")
        for orden in self.enviadas[cantidad:]:
            self.assertEqual([orden[clave] for clave in BASE], [0, 0, 0])
        self.grabador.mover_base(1, 0, 0)
        _esperar(lambda: self.enviadas[-1]["x.vel"] == 0.1)
        self.assertEqual(self.enviadas[-1][CODO], 20)
        self.assertEqual(self.grabador.estado()["brazo"], "sostenido")

    def test_la_parada_de_la_base_siempre_se_admite(self):
        with _retener_lectura(self.host.maestro):
            self.grabador.pausar_seguimiento()
            self.grabador.mover_base(0, 0, 0)
            self.assertRaises(motor.OrdenNoPermitida, self.grabador.mover_base, 1, 0, 0)
        _fase(self.grabador, "pausado")
        self.grabador.mover_base(0.0, 0.0, 0.0)
        self.assertRaises(motor.OrdenNoPermitida, self.grabador.mover_base, 0, 0, 1)
        self.grabador.cerrar()
        self.assertRaises(motor.OrdenNoPermitida, self.grabador.mover_base, 0, 0, 0)

    def test_sostenido_solo_vuelve_al_leader_con_p_y_postura_parecida(self):
        self._conducir(destino=25)
        self._movimiento("hecho")
        self.host.maestro.postura["elbow_flex"] = -20.0
        _esperar(lambda: self.grabador.estado()["diferencia_maxima_grados"] > 44)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "elbow_flex"):
            self.grabador.activar_seguimiento()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Pulsa P"):
            self.grabador.empezar_episodio(FICHA)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Pulsa P"):
            self.grabador.escuchar_brazo(print)
        self.assertEqual(self.grabador.estado()["brazo"], "sostenido")
        self.assertEqual(self.enviadas[-1][CODO], 25)
        self.host.maestro.postura["elbow_flex"] = 22.0
        _esperar(lambda: self.grabador.estado()["diferencia_maxima_grados"] < 4)
        self.grabador.activar_seguimiento()
        _esperar(lambda: self.enviadas[-1][CODO] == 22)
        self.assertEqual(self.grabador.estado()["brazo"], "leader")
        self.assertEqual(self.grabador.lectura_brazo().fase, "quieto")

    def test_p_desde_sostenido_limita_codo_y_pinza(self):
        self._conducir(destino=4)
        self._movimiento("hecho")
        self.host.maestro.postura.update(elbow_flex=-4, gripper=25)
        _esperar(lambda: self.grabador.estado()["diferencia_maxima_grados"] == 25)
        inicio = len(self.enviadas) - 1
        self.grabador.activar_seguimiento()
        _esperar(lambda: self.enviadas[-1][motor.PINZA] == 25)
        self.assertEqual(self.enviadas[-1][CODO], -4)
        for clave in (CODO, motor.PINZA):
            pasos = np.diff([orden[clave] for orden in self.enviadas[inicio:]])
            self.assertLessEqual(max(abs(pasos)), PASO + 1e-9)

    def test_pausa_y_p_tambien_recuperan_el_leader_desde_sostenido(self):
        self._conducir()
        self._movimiento("hecho")
        self.grabador.pausar_seguimiento()
        self._comprobar_quieto()
        self.host.maestro.postura["elbow_flex"] = 18.0
        _esperar(lambda: self.grabador.estado()["diferencia_maxima_grados"] < 3)
        self.grabador.activar_seguimiento()
        _esperar(lambda: self.enviadas[-1][CODO] == 18)
        self.grabador.empezar_episodio(FICHA)

    def test_desde_sostenido_se_encadena_otro_movimiento(self):
        for destino in (6, 0):
            self._conducir(destino)
            self._movimiento("hecho")
            self.assertEqual(self.enviadas[-1][CODO], destino)

    def test_un_piloto_inseguro_no_llega_al_brazo(self):
        def _falla(orden, _):
            yield orden | {CODO: 0.5}
            raise RuntimeError("sin red")

        def _reutiliza(orden, _):
            for codo in (0.5, 1.0, 40.0):
                orden[CODO] = codo
                yield orden

        pilotos = {
            "salto brusco.*codo": lambda orden, _: [orden | {CODO: 1.2}],
            "salto brusco.*pinza": lambda orden, _: [orden | {motor.PINZA: 30.0}],
            "salto brusco.*codo ": _reutiliza,
            "recorrido.*muñeca": lambda orden, _: [
                orden | {"arm_wrist_flex.pos": 101.0}
            ],
            "recorrido.*hombro": lambda orden, _: [orden | {HOMBRO: math.nan}],
            "recorrido.*pinza": lambda orden, _: [orden | {motor.PINZA: math.inf}],
            "incompleto": lambda orden, _: [{CODO: 0.0}],
            "incompleto ": lambda orden, _: [orden | {"x.vel": 0.1}],
            "ha fallado": lambda orden, _: [orden | {CODO: "0"}],
            "ha fallado.*sin red": _falla,
        }
        self._probar_pilotos(pilotos)

    def _probar_pilotos(self, pilotos):
        for motivo, piloto in pilotos.items():
            with self.subTest(motivo):
                cantidad = len(self.enviadas)
                self.grabador.conducir(piloto)
                ultima = self._comprobar_fallo(motivo.strip())
                previas = self.enviadas[cantidad:-1]
                self.assertTrue(all(abs(orden[CODO]) <= 1 for orden in previas))
                self.assertTrue(all(orden[motor.PINZA] == 0 for orden in previas))
                self.assertAlmostEqual(ultima[CODO], -COMPENSACION_CODO, delta=1)
                self._volver_al_leader()

    def test_dura_como_mucho_el_limite(self):
        with patch.object(motor, "DURACION_AUTONOMA_MAXIMA", 0.3):
            self.grabador.conducir(lambda orden, _: iter(lambda: orden, None))
            self._comprobar_fallo("dura demasiado")

    def test_si_choca_deja_de_empujar(self):
        self.host.topes[CODO] = (-math.inf, 6.0)
        self._conducir(destino=60)
        ultima = self._comprobar_fallo("no llega.*elbow_flex.*chocado")
        self.assertEqual(ultima[CODO], 6)
        maxima = max(orden[CODO] for orden in self.enviadas)
        self.assertLess(maxima, 6 + motor.RETRASO_MAXIMO + 3)

    def test_tras_chocar_se_mueve_sin_el_leader(self):
        self.host.topes[CODO] = (-math.inf, 6.0)
        self._conducir(destino=60)
        self._comprobar_fallo("chocado")
        self.host.topes.pop(CODO)
        self.assertTrue(self.grabador.desviar(lambda orden, _: _tramo(orden, CODO, 0)))
        self._movimiento("hecho")
        self.assertEqual(self.grabador.estado()["brazo"], motor.SOSTENIDO)
        _esperar(lambda: abs(self.host.postura[CODO]) < 1)

    def test_tras_un_corte_se_mueve_sin_el_leader_y_se_puede_parar(self):
        self._conducir(destino=60)
        _esperar(lambda: self.enviadas[-1][CODO] > 8)
        self.host.activo = False
        self._movimiento("fallo")
        self.assertFalse(self.grabador.desviar(lambda *_: ()))
        self.host.activo = True
        _esperar(lambda: "recuperados" in self.grabador.estado()["mensaje"])
        self.assertTrue(self.grabador.desviar(lambda orden, _: _tramo(orden, CODO, 0)))
        _esperar(lambda: self.enviadas[-1][CODO] < 6)
        self.grabador.parar_movimiento()
        _fase(self.grabador, "pausado")
        self.grabador.desviar(lambda orden, _: _tramo(orden, CODO, 0))
        self._movimiento("hecho")
        self._volver_al_leader()

    def test_en_pausa_no_mueve_lo_que_dejo_el_leader(self):
        self.host.maestro.postura["elbow_flex"] = 25.0
        _esperar(lambda: abs(self.host.postura[CODO] - 25) < 0.5)
        self.grabador.pausar_seguimiento()
        _fase(self.grabador, "pausado")
        self.assertFalse(self.grabador.desviar(lambda *_: ()))
        self.assertEqual(self.grabador.estado()["fase"], "pausado")

    def _abrir_con_pieza_frenada(self, destino):
        self.host.topes[motor.PINZA] = (PIEZA_ESTRECHA, PIEZA_ESTRECHA)
        _esperar(lambda: self.grabador.lectura_brazo().pinza == PIEZA_ESTRECHA)
        self._conducir(destino, motor.PINZA)

    def test_cancelar_abriendo_conserva_la_presion(self):
        self._abrir_con_pieza_frenada(30)
        _esperar(lambda: self.enviadas[-1][motor.PINZA] > PIEZA_ESTRECHA)
        self.grabador.parar_movimiento()
        self._comprobar_quieto()

    def test_atasco_abriendo_conserva_la_presion(self):
        self._abrir_con_pieza_frenada(30)
        self._movimiento("fallo")
        self._comprobar_quieto()

    def test_pinza_frenada_no_termina_en_hecho(self):
        self._abrir_con_pieza_frenada(15)
        self._comprobar_fallo("no ha llegado")

    def test_codo_frenado_no_termina_en_hecho(self):
        self.host.topes[CODO] = (-math.inf, 11)
        self._conducir(destino=20)
        self._comprobar_fallo("no ha llegado")

    def test_codo_corrupto_no_se_ordena(self):
        self._conducir(destino=60)
        _esperar(lambda: self.enviadas[-1][CODO] > 4)
        self.host.topes[CODO] = (-500, -500)
        self._movimiento("fallo")
        self._comprobar_quieto()
        self.assertNotIn(-500, [orden[CODO] for orden in self.enviadas])

    def test_si_la_pinza_no_abre_se_para(self):
        self.host.topes[motor.PINZA] = (0.0, 2.0)
        self._conducir(destino=40, clave=motor.PINZA)
        self._movimiento("fallo")
        ordenada = max(orden[motor.PINZA] for orden in self.enviadas)
        self._comprobar_quieto()
        self.assertLess(ordenada, 2 + motor.RETRASO_MAXIMO + 3)

    def _pinza_que_no_arranca(self):
        self.host.topes[motor.PINZA] = (0.0, 2.0)
        self._conducir(destino=40, clave=motor.PINZA)
        _esperar(lambda: self.enviadas[-1][motor.PINZA] > 2 + motor.RETRASO_MAXIMO)

    # 29-dic: cerrada a tope tardaba 0,4 s en arrancar y se cortaba el agarre.
    def test_si_la_pinza_tarda_en_arrancar_la_espera_empujando(self):
        self._pinza_que_no_arranca()
        time.sleep(motor.ESPERA_PINZA_S / 2)
        self.assertEqual(self.grabador.lectura_brazo().fase, "moviendo")
        self.host.topes.pop(motor.PINZA)
        self._movimiento("hecho")
        self.assertEqual(self.enviadas[-1][motor.PINZA], 40)

    def test_esperando_a_la_pinza_vigila_el_resto_del_brazo(self):
        self._pinza_que_no_arranca()
        inicio = time.monotonic()
        self.host.topes[CODO] = (15.0, 15.0)
        self._comprobar_fallo("no llega.*elbow_flex")
        self.assertLess(time.monotonic() - inicio, motor.ESPERA_PINZA_S / 2)

    def test_una_pieza_en_la_pinza_no_es_un_choque(self):
        self.host.topes[motor.PINZA] = (28.0, 100.0)
        _esperar(lambda: self.grabador.lectura_brazo().pinza == 28)
        self._conducir()
        self._movimiento("hecho")
        self.assertEqual({orden[motor.PINZA] for orden in self.enviadas}, {0})

    def test_parar_a_mitad_es_repetible_y_no_suelta_la_pieza(self):
        self.host.topes[motor.PINZA] = (PIEZA, 100.0)
        for parar in (self.grabador.parar_movimiento, self.grabador.pausar_seguimiento):
            with self.subTest(parar.__name__):
                self._conducir(destino=60)
                _esperar(lambda: self.host.postura[CODO] > 4)
                parar()
                self.assertEqual(self.grabador.lectura_brazo().fase, "quieto")
                self.grabador.parar_movimiento()
                ultima = self._comprobar_quieto()
                self.grabador.parar_movimiento()
                self.assertAlmostEqual(ultima[CODO], self.host.postura[CODO], delta=2)
                self.assertLess(ultima[CODO], 25)
                self._volver_al_leader()

    def test_parar_gana_al_ciclo_que_ya_estaba_en_marcha(self):
        pedidas = []

        def _planificar(orden, _):
            for postura in _tramo(orden, CODO, 60):
                pedidas.append(postura)
                yield postura

        self.grabador.conducir(_planificar)
        _esperar(lambda: len(pedidas) > 5)
        with _retener_lectura(self.host.maestro):
            cantidad, ordenes = len(pedidas), len(self.enviadas)
            self.grabador.parar_movimiento()
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "Pausa en curso"):
                self._conducir()
        ultima = self._comprobar_quieto()
        self.assertEqual(len(pedidas), cantidad)
        self.assertEqual(len(self.enviadas), ordenes + 1)
        self.assertLessEqual(ultima[CODO], pedidas[-1][CODO])

    def test_parar_tras_acabar_no_quita_el_sosten(self):
        self._conducir(destino=4)
        self._movimiento("hecho")
        self.grabador.parar_movimiento()
        time.sleep(0.1)
        self.assertEqual(self.grabador.estado()["brazo"], "sostenido")
        self.assertEqual(self.grabador.lectura_brazo().fase, "hecho")

    def test_un_corte_de_imagen_lo_cancela(self):
        self._conducir(destino=60)
        _esperar(lambda: self.enviadas[-1][CODO] > 4)
        self.host.activo = False
        lectura = self._movimiento("fallo")
        self.assertIn("cortado", lectura.motivo)
        self.assertIn("imagen del robot", self.grabador.estado()["mensaje"])
        self._comprobar_quieto()
        self.host.activo = True
        _esperar(lambda: "recuperados" in self.grabador.estado()["mensaje"])
        self._comprobar_quieto()

    def test_corte_abriendo_conserva_la_presion(self):
        self._abrir_con_pieza_frenada(30)
        _esperar(lambda: self.enviadas[-1][motor.PINZA] > PIEZA_ESTRECHA)
        self.host.activo = False
        self._movimiento("fallo")
        self._comprobar_quieto()

    def test_sin_imagen_nueva_espera_sin_avanzar(self):
        self._conducir()
        _esperar(lambda: self.enviadas[-1][CODO] > 2)
        self.host.activo = False
        _esperar(lambda: self.enviadas[-1][CODO] == self.enviadas[-4][CODO])
        parada = self.enviadas[-1][CODO]
        self.assertLess(parada, 20)
        self.host.activo = True
        self._movimiento("hecho")
        self.assertEqual(self.enviadas[-1][CODO], 20)

    def test_fallo_del_ultimo_envio_no_publica_hecho(self):
        agotado = threading.Event()
        enviar = self.grabador._cliente.send_action

        def _piloto(orden, _=None):
            yield orden
            agotado.set()

        def _enviar(orden):
            if agotado.is_set():
                raise zmq.Again
            return enviar(orden)

        with patch.object(self.grabador._cliente, "send_action", _enviar):
            self.grabador.conducir(_piloto)
            _fase(self.grabador, "pausado")
            self.assertTrue(agotado.is_set())
            self._movimiento("fallo")

    def test_un_fallo_de_envio_lo_cancela(self):
        self._conducir(destino=60)
        with patch.object(self.grabador._cliente, "send_action", side_effect=zmq.Again):
            lectura = self._movimiento("fallo")
        self.assertIn("cortado", lectura.motivo)
        self._comprobar_quieto()

    def test_sin_leader_termina_y_se_sostiene(self):
        self._conducir()
        self.host.maestro.falla = True
        self._movimiento("hecho")
        time.sleep(motor.CADUCIDAD_DATOS + 0.2)
        self.assertEqual(self.grabador.estado()["brazo"], "sostenido")
        self.assertEqual(self.grabador.estado()["fase"], "listo")
        self.grabador.mover_base(0, 1, 0)
        _esperar(lambda: self.enviadas[-1]["y.vel"] == 0.1)
        self.grabador.activar_seguimiento()
        self._comprobar_quieto()
        self.assertTrue(self.grabador.estado()["reconexion"]["disponible"])
        _esperar(lambda: "Corte de leader" in self.grabador.estado()["mensaje"])
        self.host.maestro.falla = False
        _esperar(lambda: "recuperados" in self.grabador.estado()["mensaje"])
        self.grabador.activar_seguimiento()
        _esperar(lambda: self.grabador.estado()["brazo"] == "leader")

    def test_un_leader_lento_en_fallar_no_frena_el_gesto(self):
        intentos = []

        def _fallar_despacio():
            intentos.append(time.monotonic())
            time.sleep(0.2)
            raise OSError("Leader apagado")

        with patch.object(self.host.maestro, "get_action", _fallar_despacio):
            inicio = time.monotonic()
            self._conducir(destino=40)
            self._movimiento("hecho")
            self.assertLess(time.monotonic() - inicio, 4)
        self.assertLess(len(intentos), 5)

    def test_si_mueven_el_brazo_sostenido_no_vuelve_de_golpe(self):
        self._conducir(destino=4)
        self._movimiento("hecho")
        self.host.topes[HOMBRO] = (30.0, 90.0)
        _esperar(lambda: self.grabador.lectura_brazo().fase == "fallo")
        ultima = self._comprobar_fallo("no llega.*shoulder_lift")
        self.assertEqual(ultima[HOMBRO], motor.MARGEN_RETENCION)
        self.host.topes.pop(HOMBRO)
        self._volver_al_leader()

    def test_dos_lecturas_seguidas_no_se_acumulan(self):
        for signo in (1, -1):
            with self.subTest(signo):
                self._conducir(destino=4)
                self._movimiento("hecho")
                self.host.topes[HOMBRO] = (signo * 10,) * 2
                _esperar(
                    lambda valor=signo * 10: self.grabador._postura[HOMBRO] == valor
                )
                self.host.topes[HOMBRO] = (signo * 20,) * 2
                _esperar(lambda: self.grabador.lectura_brazo().fase == "fallo")
                ultima = self._comprobar_fallo("no llega.*shoulder_lift")
                self.assertLessEqual(abs(ultima[HOMBRO]), motor.MARGEN_RETENCION)
                self.host.topes.pop(HOMBRO)
                self._volver_al_leader()
                _esperar(lambda: self.enviadas[-1][HOMBRO] == 0)

    @contextmanager
    def _falsear_medida(self, clave, valor):
        leer = self.grabador._cliente.get_observation

        def _leer():
            imagen = leer()
            if imagen is None or imagen is self.grabador._observacion:
                return imagen
            return imagen | {clave: valor}

        with patch.object(self.grabador._cliente, "get_observation", _leer):
            yield

    def test_p_tras_corte_rechaza_leader_y_medida_lejanos_iguales(self):
        self._conducir(destino=4)
        self._movimiento("hecho")
        self.host.activo = False
        _fase(self.grabador, "pausado")
        self.host.maestro.postura["elbow_flex"] = 80.0
        cantidad = len(self.enviadas)
        with self._falsear_medida(CODO, 80.0):
            self.host.activo = True
            _esperar(
                lambda: self.grabador._postura and self.grabador._postura[CODO] == 80
            )
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "elbow_flex"):
                self.grabador.activar_seguimiento()
        self.host.maestro.postura["elbow_flex"] = 0.0
        _esperar(lambda: self.grabador._postura[CODO] < 5)
        self.assertEqual(len(self.enviadas), cantidad)
        self._volver_al_leader()
        self.assertLessEqual(abs(self.enviadas[cantidad][CODO] - 4), PASO)

    def test_cancelar_abriendo_con_lectura_falsa_conserva_el_agarre(self):
        self._abrir_con_pieza_frenada(30)
        _esperar(lambda: self.enviadas[-1][motor.PINZA] > 9)
        with self._falsear_medida(motor.PINZA, 12.0):
            _esperar(lambda: self.grabador._postura[motor.PINZA] == 12)
            self.grabador.parar_movimiento()
            self._comprobar_quieto()
        self.assertEqual(self.host.postura[motor.PINZA], PIEZA_ESTRECHA)

    def test_lectura_corrupta_en_rango_no_manda_postura_lejana(self):
        for modo, destino, lectura in (
            ("autonomo", 60, -95.0),
            ("sostenido", 4, -95.0),
            ("salto_unico", 60, -14.2),
        ):
            with self.subTest(modo):
                self._conducir(destino=destino)
                if modo == "sostenido":
                    self._movimiento("hecho")
                else:
                    _esperar(lambda: self.enviadas[-1][CODO] > 4)
                self.host.topes[CODO] = (lectura, lectura)
                _esperar(lambda: self.grabador.lectura_brazo().fase == "fallo")
                ultima = self._comprobar_fallo("no llega.*elbow_flex")
                antes = self.enviadas[-2][CODO]
                self.assertLessEqual(abs(ultima[CODO] - antes), motor.MARGEN_RETENCION)
                self.host.topes.pop(CODO)
                _esperar(
                    lambda: (
                        self.grabador.estado()["diferencia_maxima_grados"]
                        < motor.DIFERENCIA_LIMITE
                    )
                )
                self._volver_al_leader()

    def test_pieza_que_cae_abriendo_llega_a_hecho(self):
        self.host.topes[motor.PINZA] = (PIEZA_ESTRECHA, PIEZA_ESTRECHA)
        _esperar(lambda: self.grabador.lectura_brazo().pinza == PIEZA_ESTRECHA)
        self._conducir(destino=15, clave=motor.PINZA)
        _esperar(lambda: self.enviadas[-1][motor.PINZA] >= 14.5)
        self.host.topes.pop(motor.PINZA)
        self.host.postura[motor.PINZA] = 15.0
        self._movimiento("hecho")

    def test_corte_y_pausa_tras_p_no_reabren_la_pinza(self):
        self._abrir_con_pieza_frenada(30)
        _esperar(lambda: self.enviadas[-1][motor.PINZA] > 10)
        self.host.activo = False
        self._movimiento("fallo")
        self._comprobar_quieto()
        self.host.activo = True
        _esperar(lambda: "recuperados" in self.grabador.estado()["mensaje"])
        with _retener_lectura(self.host.maestro):
            self.grabador.activar_seguimiento()
            self.grabador.pausar_seguimiento()
        self._comprobar_quieto()

    def test_corte_de_envio_y_lectura_corrupta_no_dejan_activar_p(self):
        enviar = self.grabador._cliente.send_action
        fallado = threading.Event()

        def _fallar_una_vez(orden):
            if not fallado.is_set():
                fallado.set()
                raise zmq.Again
            return enviar(orden)

        self.host.topes[CODO] = (-500.0, -500.0)
        with patch.object(self.grabador._cliente, "send_action", _fallar_una_vez):
            _fase(self.grabador, "pausado")
        _esperar(lambda: not self.grabador._cortes)
        self.host.maestro.postura["elbow_flex"] = 80.0
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Faltan datos"):
            self.grabador.activar_seguimiento()
        self.assertNotIn(80.0, [orden[CODO] for orden in self.enviadas])

    def test_no_ensena_mientras_alcanza_al_leader(self):
        self._conducir(destino=4)
        self._movimiento("hecho")
        self.host.maestro.postura["gripper"] = 25.0
        _esperar(lambda: self.grabador.estado()["diferencia_maxima_grados"] == 25)
        with _retener_lectura(self.host.maestro):
            self.grabador.activar_seguimiento()
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "alcance al leader"):
                self.grabador.escuchar_brazo(lambda *_: None)

    def test_una_lectura_invalida_no_mueve_el_brazo(self):
        self.host.maestro.falla = True
        self._conducir(destino=60)
        _esperar(lambda: self.enviadas[-1][CODO] > 4)
        self.host.topes[HOMBRO] = (math.nan, math.nan)
        ultima = self._comprobar_fallo("lecturas no son fiables")
        self.assertTrue(all(map(math.isfinite, ultima.values())))
        self.assertLess(ultima[CODO], 60)

    def test_no_empieza_si_no_puede(self):
        self.host.maestro.postura["elbow_flex"] = 28.0
        _esperar(lambda: self.enviadas[-1][CODO] == 28)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "aún se está moviendo"):
            self._conducir()
        _esperar(lambda: abs(self.host.postura[CODO] - 28) < 0.1)

        def _rechazar(orden, _):
            raise ValueError("lejos")

        self.assertRaises(ValueError, self.grabador.conducir, _rechazar)
        self.assertEqual(self.grabador.estado()["brazo"], "leader")
        self._conducir()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "ya se está moviendo"):
            self._conducir()
        self.grabador.pausar_seguimiento()
        self._comprobar_quieto()
        self.assertRaises(motor.OrdenNoPermitida, self._conducir)
        with _retener_lectura(self.host.maestro):
            self.grabador.activar_seguimiento()
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "activando"):
                self._conducir()

    def _comprobar_retencion(self):
        anterior, ultima = self.enviadas[-2:]
        self.assertLess(ultima[CODO], anterior[CODO])
        self.assertEqual(ultima[HOMBRO], -1)
        self.assertEqual(ultima[motor.PINZA], 0)

    def test_error_de_lectura_envia_retencion(self):
        self._conducir(destino=60)
        _esperar(lambda: self.enviadas[-1][CODO] > 4)
        with patch.object(
            self.grabador._cliente, "get_observation", side_effect=OSError
        ):
            _fase(self.grabador, "error")
            self.grabador.cerrar()
        self._comprobar_retencion()

    def test_no_graba_mientras_se_ensena(self):
        self.grabador.escuchar_brazo(lambda *_: None)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "gesto"):
            self.grabador.empezar_episodio(FICHA)
        self.assertTrue(self.grabador.lectura_brazo().escuchando)

    def test_cerrar_a_mitad(self):
        self._conducir(destino=60)
        _esperar(lambda: self.enviadas[-1][CODO] > 4)
        self.grabador.cerrar()
        self._comprobar_retencion()
        cantidad = len(self.enviadas)
        self.assertEqual(self._movimiento("fallo").motivo, "La app se ha cerrado.")
        self.grabador.parar_movimiento()
        time.sleep(0.1)
        self.assertEqual(len(self.enviadas), cantidad)

    def test_un_error_del_motor_no_deja_el_brazo_moviendo(self):
        self._conducir(destino=60)
        with patch.object(self.grabador._cliente, "send_action", side_effect=OSError):
            lectura = self._movimiento("fallo")
        self.assertIn("Control detenido", lectura.motivo)
        self.assertEqual(self.grabador.estado()["fase"], "error")

    def test_un_retraso_de_la_imagen_no_corta_la_ensenanza(self):
        recibidas = []
        self.grabador.escuchar_brazo(lambda *ciclo: recibidas.append(ciclo))
        repetida = self.grabador._observacion
        with patch.object(self.grabador._cliente, "get_observation", lambda: repetida):
            _esperar(lambda: self.grabador.estado()["antiguedad_imagen_ms"] > 200)
            cantidad = len(recibidas)
        self.assertTrue(self.grabador.lectura_brazo().escuchando)
        _esperar(lambda: len(recibidas) > cantidad)

    def test_abrir_la_pinza_sin_imagen_corta_la_ensenanza(self):
        self.grabador.escuchar_brazo(lambda *_: None)
        repetida = self.grabador._observacion
        with patch.object(self.grabador._cliente, "get_observation", lambda: repetida):
            self.host.maestro.postura["gripper"] = 30
            _esperar(lambda: not self.grabador.lectura_brazo().escuchando)
        self.assertLess(self.grabador.estado()["antiguedad_imagen_ms"], 500)

    def test_pinza_en_transicion_no_indica_pieza(self):
        self.host.topes[motor.PINZA] = (PIEZA, 100)
        _esperar(lambda: self.grabador.lectura_brazo().pinza == PIEZA)
        self.host.maestro.postura["gripper"] = 30
        _esperar(lambda: self.host.postura[motor.PINZA] > PIEZA)
        self.assertIsNone(self.grabador.lectura_brazo().pinza)

    def test_el_oyente_recibe_lo_que_hace_el_leader(self):
        recibidas = []
        self.grabador.escuchar_brazo(lambda *ciclo: recibidas.append(ciclo))
        self.host.maestro.postura["elbow_flex"] = 7.0
        _esperar(lambda: recibidas and recibidas[-1][1][CODO] == 7)
        self.assertLess(recibidas[-1][0][CODO], 7)
        self.assertTrue(self.grabador.lectura_brazo().escuchando)
        self.grabador.dejar_de_escuchar()
        cantidad = len(recibidas)
        time.sleep(0.1)
        self.assertEqual(len(recibidas), cantidad)

    def test_una_pausa_o_un_corte_dejan_de_escuchar(self):
        def _cortar():
            self.host.activo = False

        for cortar in (self.grabador.pausar_seguimiento, _cortar):
            with self.subTest(cortar.__name__):
                self.grabador.escuchar_brazo(lambda *_: None)
                cortar()
                _fase(self.grabador, "pausado")
                self.assertFalse(self.grabador.lectura_brazo().escuchando)
                with self.assertRaisesRegex(motor.OrdenNoPermitida, "Pulsa P"):
                    self.grabador.escuchar_brazo(lambda *_: None)
                if self.host.activo:
                    self._volver_al_leader()


class PruebasOrdenEnPausa(unittest.TestCase):
    def setUp(self):
        self.reloj = self.enterContext(patch.object(motor, "time", wraps=time))
        self.ahora = 10.0
        self.postura = dict.fromkeys(motor.RANGO_BRAZO, 0.0) | motor.PLEGADO
        self.grabador = motor.MotorGrabacion(motor.ConfigGrabacion(DIRECCION))
        self.grabador._cliente = Mock()
        self.grabador._articulaciones = tuple(motor.RANGO_BRAZO)
        self.grabador._hilo = Mock()
        self.grabador._maestro = None
        self.grabador.usar_leader(True)
        self.grabador._leader_habilitado = True
        self.enviar = self.grabador._cliente.send_action
        self.enterContext(patch.object(motor, "ruta_estable", return_value="simulado"))
        self.enterContext(patch.object(motor, "_imagenes", return_value={}))
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()

    def _paso(self, segundos=motor.PERIODO, nueva=True):
        self.ahora += segundos
        self.reloj.monotonic.return_value = self.ahora
        if nueva:
            vista = self.postura | motor.BASE_QUIETA | dict.fromkeys(CAMARAS)
            self.grabador._cliente.get_observation.return_value = vista
        self.grabador._paso()

    def _salir(self):
        self.grabador.iniciar_viaje()
        self.grabador.mover_base(1, 0, 0, instante=self.ahora)
        self._paso()
        self._paso()
        self.assertGreater(self.enviar.call_args.args[0]["x.vel"], 0)

    def _desplegar_sin_admin(self):
        self.grabador.usar_leader(False)
        self.postura[HOMBRO] = -70
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self.assertTrue(self.grabador.estado()["necesita_reposo"])
        self.assertFalse(self.grabador.estado()["reconexion"]["disponible"])
        self.assertNotIn(motor.LEADER, self.grabador._cortes)
        self.enviar.assert_not_called()

    def test_reposo_usa_lectura_final_y_conserva_presion(self):
        self.postura[motor.PINZA] = PIEZA
        self.grabador._orden = self.postura | {motor.PINZA: 1.5}
        self._desplegar_sin_admin()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Llevar a reposo"):
            self.grabador.activar_seguimiento()
        planificar = Mock(return_value=[])
        self.grabador.llevar_a_reposo(planificar)
        self.postura[HOMBRO] += motor.VAIVEN_MAXIMO / 2
        self._paso()
        esperada = self.postura | {motor.PINZA: 1.5}
        self.enviar.assert_called_once_with(esperada | motor.BASE_QUIETA)
        self.assertEqual(planificar.call_args.args[0], esperada)

    def test_reposo_exige_quietud_al_pulsar(self):
        self._desplegar_sin_admin()
        self.postura[HOMBRO] += motor.CAMBIO_MAXIMO
        self._paso()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "quieto"):
            self.grabador.llevar_a_reposo(Mock())
        self.enviar.assert_not_called()

    def test_reposo_exige_quietud_al_enviar(self):
        self._desplegar_sin_admin()
        self.grabador.llevar_a_reposo(Mock(return_value=[]))
        self.postura[HOMBRO] += motor.CAMBIO_MAXIMO
        self._paso()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.enviar.assert_not_called()

    def test_reposo_rechaza_corte_reconexion_y_datos_caducados(self):
        self._desplegar_sin_admin()
        self.grabador._cortes[motor.IMAGEN] = self.ahora
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "cortado"):
            self.grabador.llevar_a_reposo(Mock())
        self.grabador.reconectar()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Reconexión"):
            self.grabador.llevar_a_reposo(Mock())
        self.grabador._reconexion = None
        self.grabador._cortes.clear()
        self.reloj.monotonic.return_value += motor.SIN_IMAGEN_MAXIMO + motor.PERIODO
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "recientes"):
            self.grabador.llevar_a_reposo(Mock())
        self.enviar.assert_not_called()

    def test_reposo_parar_antes_y_despues_del_primer_envio(self):
        self._desplegar_sin_admin()

        def piloto(orden, ver):
            return _tramo(orden, HOMBRO, motor.PLEGADO[HOMBRO])

        self.grabador.llevar_a_reposo(piloto)
        self.grabador.parar_movimiento()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self._paso()
        self.enviar.assert_not_called()
        self.grabador.llevar_a_reposo(piloto)
        self._paso()
        self._paso()
        self.grabador.parar_movimiento()
        self._paso()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.enviar.reset_mock()
        self._paso()
        self.enviar.assert_not_called()

    def test_reposo_espera_imagen_reciente_para_enviar(self):
        self._desplegar_sin_admin()
        self.grabador.llevar_a_reposo(Mock(return_value=[]))
        self._paso(motor.SIN_IMAGEN_MAXIMO + motor.PERIODO, nueva=False)
        self.enviar.assert_not_called()
        self._paso()
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)

    def test_reposo_si_el_giro_permite_viajar_pero_impide_soltar(self):
        self.grabador.usar_leader(False)
        self.postura["arm_shoulder_pan.pos"] = -motor.GIRO_PLEGADO
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self.assertTrue(motor.esta_plegado(self.postura))
        self.assertTrue(self.grabador.estado()["necesita_reposo"])
        self.grabador.llevar_a_reposo(Mock(return_value=[]))
        self._paso()
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)

    def test_reposo_rechaza_brazo_plegado(self):
        self.grabador.usar_leader(False)
        self._paso()
        self.assertFalse(self.grabador.estado()["necesita_reposo"])
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "No hace falta"):
            self.grabador.llevar_a_reposo(Mock())
        self.enviar.assert_not_called()

    def test_reposo_si_la_muneca_sostenida_impide_soltar(self):
        giro = "arm_wrist_roll.pos"
        self.postura[giro] = motor.GIRO_PLEGADO
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self.grabador.iniciar_viaje()
        self._paso()
        self.grabador.terminar_viaje()
        self.grabador._orden = self.postura | {giro: motor.GIRO_PLEGADO + PASO}
        self.assertTrue(self.grabador.estado()["necesita_reposo"])
        self.enviar.reset_mock()
        self.grabador.llevar_a_reposo(Mock(return_value=[]))
        self._paso()
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)

    def test_reposo_rechaza_lectura_incompleta(self):
        self._desplegar_sin_admin()
        del self.postura[HOMBRO]
        self._paso()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "recientes"):
            self.grabador.llevar_a_reposo(Mock())
        self.enviar.assert_not_called()

    def test_reposo_rechaza_lectura_invalida_antes_del_envio(self):
        self._desplegar_sin_admin()
        self.grabador.llevar_a_reposo(Mock(return_value=[]))
        self.postura[HOMBRO] = None
        self._paso()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.assertIn("recientes", self.grabador.lectura_brazo().motivo)
        self.enviar.assert_not_called()

    def test_reposo_espera_a_conocer_la_presion(self):
        self._desplegar_sin_admin()
        self.grabador._orden = self.postura | {motor.PINZA: 1.5}
        self.postura[motor.PINZA] = PIEZA
        for _ in range(motor.IMAGENES_QUIETAS - 1):
            self._paso()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "quieto"):
            self.grabador.llevar_a_reposo(Mock())
        self.enviar.assert_not_called()

    def test_reposo_no_se_reanuda_al_recuperar_la_imagen(self):
        self._desplegar_sin_admin()
        self.grabador.llevar_a_reposo(lambda orden, ver: _tramo(orden, HOMBRO, -90))
        self._paso()
        self._paso()
        self._paso(motor.CADUCIDAD_DATOS + motor.PERIODO, nueva=False)
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.enviar.reset_mock()
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self.enviar.assert_not_called()
        self.assertTrue(self.grabador.estado()["necesita_reposo"])

    def test_reposo_no_reintenta_si_falla_el_primer_envio(self):
        self._desplegar_sin_admin()
        self.enviar.side_effect = zmq.Again
        self.grabador.llevar_a_reposo(Mock(return_value=[]))
        self._paso()
        self.enviar.side_effect = None
        self._paso()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.assertEqual(self.grabador.lectura_brazo().fase, "fallo")
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)

    def test_reposo_rechaza_salto_del_piloto(self):
        self._desplegar_sin_admin()
        salto = self.postura | motor.PLEGADO
        self.grabador.llevar_a_reposo(lambda orden, ver: [salto])
        self._paso()
        self._paso()
        self.assertIn("salto brusco", self.grabador.estado()["mensaje"])
        self.assertNotIn("leader", self.grabador.estado()["mensaje"])
        self.assertNotEqual(_brazo(self.enviar.call_args.args[0]), salto)

    def _activar_maestro(self):
        maestro = MaestroLibre()
        maestro.postura = dict(zip(ARTICULACIONES, self.postura.values()))
        self.grabador._maestro = maestro
        self._paso()
        self.grabador.activar_seguimiento()
        self._paso()
        self.enviar.reset_mock()

    def _activar_desplegado(self):
        self.postura[HOMBRO] = -60.0
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self._activar_maestro()

    def test_salida_entre_desactivar_y_pausar(self):
        self._activar_desplegado()
        self.grabador.usar_leader(False)
        with self.assertRaises(motor.OrdenNoPermitida):
            self.grabador.iniciar_viaje()
        self.assertFalse(self.grabador._viajando)
        self._paso()
        self.assertTrue(self.grabador.estado()["necesita_reposo"])

    def test_base_manual_entre_desactivar_y_pausar(self):
        self._activar_desplegado()
        self.grabador.usar_leader(False)
        with self.assertRaises(motor.OrdenNoPermitida):
            self.grabador.mover_base(1, 0, 0)
        self.grabador.mover_base(0, 0, 0)

    def test_desactivar_tras_aceptar_viaje_desplegado_frena_la_base(self):
        self._activar_desplegado()
        self.grabador.iniciar_viaje()
        self.grabador.mover_base(1, 0, 0)
        self.grabador.usar_leader(False)
        self._paso()
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)
        self.assertEqual(self.grabador.estado()["fase"], "pausado")

    def test_desplegado_entre_orden_y_envio_no_mueve_la_base(self):
        self.grabador.usar_leader(False)
        self._paso()
        self._salir()
        self.postura[HOMBRO] += motor.TOLERANCIA_EN_VIAJE + PASO
        self._paso()
        self.assertEqual(self.enviar.call_args.args[0]["x.vel"], 0)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Llevar a reposo"):
            self.grabador.mover_base(1, 0, 0)

    def test_el_brazo_puede_ceder_en_marcha_sin_cancelar_el_viaje(self):
        self.grabador.usar_leader(False)
        self._paso()
        self.postura[HOMBRO] = motor.PLEGADO[HOMBRO] + motor.TOLERANCIA_PLEGADO
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self._salir()
        self.postura[HOMBRO] += motor.CAIDA_BRAZO[HOMBRO]
        self._paso()
        self.assertGreater(self.enviar.call_args.args[0]["x.vel"], 0)
        self.grabador.mover_base(1, 0, 0)

    def test_sin_admin_no_sale_hacia_una_consigna_desplegada(self):
        self.grabador.usar_leader(False)
        self._paso()
        self._salir()
        self.grabador.terminar_viaje()
        self.grabador._orden = self.postura | {
            HOMBRO: self.postura[HOMBRO] + motor.TOLERANCIA_EN_VIAJE + PASO
        }
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Llevar a reposo"):
            self.grabador.iniciar_viaje()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Llevar a reposo"):
            self.grabador.mover_base(1, 0, 0)
        self.assertTrue(self.grabador.estado()["necesita_reposo"])

    def test_fallo_de_partida_cambia_la_ayuda_al_salir_de_admin(self):
        grabador = self.grabador
        grabador.conducir(lambda orden, ver: [orden], probar=True)
        self.postura[HOMBRO] = -60.0
        self._paso()
        self.assertIn("Pulsa P", grabador.estado()["mensaje"])
        self.assertIn("leader", grabador.lectura_brazo().motivo)
        grabador.usar_leader(False)
        for _ in range(2):
            mensaje = grabador.estado()["mensaje"]
            self.assertEqual(mensaje, grabador.lectura_brazo().motivo)
            self.assertIn("desplegado", mensaje)
            self.assertIn("Llevar a reposo", mensaje)
            self.assertNotRegex(mensaje, r"(?i)leader|seguimiento|pulsa(r)? p\b")
            self._paso()
        self.enviar.assert_not_called()

    def test_desactivar_en_viaje_suelta_el_mando_sin_frenar(self):
        grabador = self.grabador
        self._activar_maestro()
        grabador.iniciar_viaje()
        grabador.mover_base(1, 0, 0)
        grabador.usar_leader(False)
        with patch.object(motor, "cerrar_maestro") as cerrar:
            self._paso()
            self.assertEqual(grabador.estado()["brazo"], motor.SOSTENIDO)
            self.assertGreater(self.enviar.call_args.args[0]["x.vel"], 0)
            cerrar.assert_not_called()
            grabador.terminar_viaje()
            self._paso()
            cerrar.assert_not_called()
            self.assertEqual(self.enviar.call_args.args[0]["x.vel"], 0)
            self._paso()
            cerrar.assert_called_once()

    def test_desactivar_al_salir_antes_del_primer_envio(self):
        maestro = MaestroLibre()
        maestro.postura = dict(zip(ARTICULACIONES, self.postura.values()))
        self.grabador._maestro = maestro
        self._paso()
        self.grabador.activar_seguimiento()
        self.grabador.iniciar_viaje()
        self.grabador.mover_base(1, 0, 0)
        self.grabador.usar_leader(False)
        self._paso()
        self.enviar.assert_called_once()
        orden = self.enviar.call_args.args[0]
        self.assertEqual(_brazo(orden), self.postura)
        self.assertGreater(orden["x.vel"], 0)

    def test_desactivar_durante_apertura_no_lee_ni_reabre(self):
        grabador = self.grabador
        grabador.usar_leader(False)
        self._paso()
        maestro = Mock()
        maestro.get_action.return_value = Maestro().get_action()

        def abrir(*args, **opciones):
            grabador.usar_leader(False)
            return maestro

        with (
            patch.object(motor, "conectar_maestro", side_effect=abrir) as conectar,
            patch.object(motor, "cerrar_maestro") as cerrar,
        ):
            grabador.usar_leader(True)
            self._paso()
            self._paso()
            conectar.assert_called_once()
            cerrar.assert_called_once_with(maestro, avisar_leader=False)
            maestro.get_action.assert_not_called()

    def test_p_sin_admin_alterna_base_y_pausa_sin_usb(self):
        self.grabador.usar_leader(False)
        self._paso()
        self.grabador.activar_seguimiento()
        self._paso()
        self.assertEqual(self.grabador.estado()["brazo"], motor.SOSTENIDO)
        self.grabador.activar_seguimiento()
        self._paso()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")

    def test_abrir_espera_viaje_y_movimiento_y_respeta_ultima_peticion(self):
        self.grabador.usar_leader(False)
        self._paso()
        self._salir()
        with patch.object(motor, "conectar_maestro", return_value=Maestro()) as abrir:
            self.grabador.usar_leader(True)
            self._paso()
            abrir.assert_not_called()
            self.assertGreater(self.enviar.call_args.args[0]["x.vel"], 0)
            self.grabador.mover_base(0, 0, 0)
            self._paso()
            self._paso()
            abrir.assert_not_called()
            self.grabador.terminar_viaje()
            self.grabador.conducir(lambda orden, ver: [orden])
            self._paso()
            abrir.assert_not_called()
            self.grabador.usar_leader(False)
            self.grabador.parar_movimiento()
            self._paso()
            self._paso()
            abrir.assert_not_called()
            self.grabador.usar_leader(True)
            self.grabador.usar_leader(True)
            self._paso()
            self._paso()
            abrir.assert_called_once_with(
                self.grabador._config, unittest.mock.ANY, calibrar=False
            )

    def test_desactivar_pausa_antes_de_cerrar(self):
        grabador = self.grabador
        self._activar_maestro()
        fases = []
        with patch.object(
            motor, "cerrar_maestro", lambda _, **opciones: fases.append(grabador._fase)
        ):
            grabador.usar_leader(False)
            self.assertEqual(fases, [])
            self._paso()
            self._paso()
        self.assertEqual(fases, ["pausado"])
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)

    def test_no_admite_movimiento_mientras_cierra_usb(self):
        grabador = self.grabador
        self._activar_maestro()
        grabador.usar_leader(False)

        def cerrar(*args, **opciones):
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "Reconexión"):
                grabador.iniciar_viaje()

        with patch.object(motor, "cerrar_maestro", side_effect=cerrar) as cierre:
            self._paso()
            cierre.assert_called_once()
        self.assertFalse(grabador._viajando)
        self._salir()

    def test_desactivar_sin_usb_quita_el_aviso_y_conserva_el_del_robot(self):
        grabador = self.grabador
        self.assertIn(motor.LEADER, grabador.estado()["mensaje"])
        grabador.usar_leader(False)
        self.assertFalse(grabador.estado()["reconexion"]["disponible"])
        self.assertFalse(grabador.estado()["mensaje"])
        self._paso()
        self.assertFalse(grabador.estado()["mensaje"])
        grabador._cortes[motor.IMAGEN] = self.ahora
        grabador._fallo_reconexion = motor.ROBOT_TARDA
        with patch.object(motor, "conectar_maestro", side_effect=OSError):
            grabador.usar_leader(True)
            self._paso(nueva=False)
        aviso = grabador.estado()["reconexion"]["mensaje"]
        self.assertIn(motor.ROBOT_TARDA, aviso)
        self.assertIn(motor.SUJETAR, aviso)

    def test_sin_leader_ni_salto_desde_una_orden_anterior_lejana(self):
        self.assertIn(motor.LEADER, self.grabador._cortes)
        self.grabador._orden = self.postura | {HOMBRO: -50}
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self.enviar.assert_not_called()
        self._salir()
        self.assertEqual(self.grabador.estado()["brazo"], motor.SOSTENIDO)
        self.assertEqual(self.grabador.estado()["fase"], "listo")
        self.assertEqual(
            self.enviar.call_args_list[0].args[0], self.postura | motor.BASE_QUIETA
        )
        self.assertEqual(_brazo(self.enviar.call_args.args[0]), self.postura)
        self.grabador.pausar_seguimiento()
        self._paso()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.assertEqual(
            self.enviar.call_args.args[0], self.postura | motor.BASE_QUIETA
        )

    def test_arranca_con_el_leader_desenchufado(self):
        config = motor.ConfigGrabacion(DIRECCION)
        grabador = motor.MotorGrabacion(config)
        grabador.usar_leader(True)
        cliente = self.grabador._cliente
        cliente.action_features = motor.RANGO_BRAZO
        with (
            patch.object(motor, "ruta_estable", return_value="simulado"),
            patch.object(motor, "conectar_cliente", return_value=cliente),
            patch.object(motor, "Archivo") as archivo,
            patch.object(
                motor, "conectar_maestro", side_effect=OSError("Sin USB")
            ) as abrir,
            patch.object(threading.Thread, "start"),
        ):
            archivo.return_value.iniciar.return_value = []
            grabador.iniciar()
            abrir.assert_not_called()
            grabador._paso()
            abrir.assert_called_once()
        self.addCleanup(grabador.cerrar)
        self.grabador = grabador
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self.enviar.assert_not_called()
        self._salir()

    def _con_demos(self, *fichas):
        self.grabador._fase = "listo"
        self.grabador._hilo = object()
        self.grabador._escritor = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.grabador._archivo = Mock()
        self.grabador._archivo.recuperar.return_value = fichas
        self.addCleanup(setattr, self.grabador, "_hilo", None)

    def test_cambiar_las_demos_las_suelta_y_las_vuelve_a_contar(self):
        ficha = {"tamano": "2x4", "color": "azul"}
        self._con_demos(ficha, ficha)
        self.grabador._recontar([ficha] * 3)

        def _cambiar():
            self.grabador._archivo.soltar.assert_called_once()
            self.grabador._archivo.recuperar.assert_not_called()
            for orden in (
                lambda: self.grabador.empezar_episodio(None),
                lambda: self.grabador.cambiar_demos(Mock()),
            ):
                with self.assertRaisesRegex(motor.OrdenNoPermitida, "demos guardadas"):
                    orden()

        self.grabador.cambiar_demos(_cambiar)
        estado = self.grabador.estado()
        self.assertEqual(estado["episodios_guardados"], 2)
        self.assertEqual(estado["conteo"]["2x4"]["azul"], 2)

    def test_el_cambio_de_demos_espera_a_lo_que_se_esta_guardando(self):
        self._con_demos()
        guardado = threading.Event()
        self.grabador._escritor.submit(guardado.wait, PLAZO)
        soltar = self.grabador._archivo.soltar
        with ThreadPoolExecutor(max_workers=1) as otro:
            cambio = otro.submit(self.grabador.cambiar_demos, Mock())
            _esperar(lambda: self.grabador._demos_prestadas)
            soltar.assert_not_called()
            guardado.set()
            cambio.result(PLAZO)
        soltar.assert_called_once()

    def test_un_cambio_de_demos_fallido_deja_grabar(self):
        self._con_demos()
        with self.assertRaises(ZeroDivisionError):
            self.grabador.cambiar_demos(lambda: 1 / 0)
        self.assertFalse(self.grabador._demos_prestadas)

    def test_sin_poder_releer_las_demos_no_deja_grabar(self):
        self._con_demos()
        self.grabador._archivo.recuperar.side_effect = ValueError
        with self.assertRaises(ValueError):
            self.grabador.cambiar_demos(Mock())
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "ábrelo"):
            self.grabador.empezar_episodio(None)

    def test_no_cambia_las_demos_mientras_se_graba(self):
        self._con_demos()
        self.grabador._fase = "grabando"
        with self.assertRaises(motor.OrdenNoPermitida):
            self.grabador.cambiar_demos(Mock())
        self.grabador._archivo.soltar.assert_not_called()

    def test_con_pieza_mantiene_la_presion_sin_abrir(self):
        self.postura[motor.PINZA] = PIEZA
        self.grabador._orden = self.postura | {motor.PINZA: 1.5}
        for _ in range(motor.IMAGENES_QUIETAS):
            self._paso()
        self._salir()
        self.assertEqual(self.enviar.call_args.args[0][motor.PINZA], 1.5)

    def test_no_toma_el_mando_sin_saber_cuanto_aprieta_la_pinza(self):
        self.postura[motor.PINZA] = PIEZA
        self.grabador._orden = self.postura | {motor.PINZA: 1.5}
        self.grabador._olvidar_postura()
        for _ in range(motor.IMAGENES_QUIETAS - 1):
            self._paso()
            with self.assertRaisesRegex(motor.OrdenNoPermitida, "quieto"):
                self.grabador.iniciar_viaje()
        self._paso()
        self._salir()
        self.assertEqual(self.enviar.call_args.args[0][motor.PINZA], 1.5)

    def test_una_pinza_vacia_que_tiembla_no_impide_tomar_el_mando(self):
        self.grabador._orden = self.postura | {motor.PINZA: 1.5}
        self.grabador._olvidar_postura()
        self.postura[motor.PINZA] = 1.5
        self._paso()
        for paso in range(2 * motor.IMAGENES_QUIETAS):
            self.postura[motor.PINZA] = 1.5 + (0.35 if paso % 2 else -0.35)
            self._paso()
        self.assertIsNone(self.grabador._pinza_quieta)
        self._salir()

    def test_un_retraso_corriente_de_la_wifi_no_rechaza_la_orden(self):
        self.reloj.monotonic.return_value += 3 * motor.SIN_IMAGEN_MAXIMO
        self.grabador.iniciar_viaje()
        self.reloj.monotonic.return_value += motor.CADUCIDAD_DATOS
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Faltan datos"):
            self.grabador.iniciar_viaje()

    def test_no_arranca_hasta_tener_una_imagen_reciente(self):
        self.ahora += 3 * motor.SIN_IMAGEN_MAXIMO
        self.reloj.monotonic.return_value = self.ahora
        self.grabador.iniciar_viaje()
        self._paso(nueva=False)
        self.enviar.assert_not_called()
        self.assertEqual(self.grabador.estado()["fase"], "listo")
        self._paso()
        self.enviar.assert_called_once_with(self.postura | motor.BASE_QUIETA)

    def test_escape_antes_del_primer_envio(self):
        self.grabador.iniciar_viaje()
        self.grabador.pausar_seguimiento()
        self._paso()
        self.enviar.assert_not_called()
        self.assertEqual(self.grabador.estado()["fase"], "pausado")

    def test_si_se_despliega_antes_del_primer_envio_no_manda_nada(self):
        self.grabador.iniciar_viaje()
        self.postura[HOMBRO] = -70
        self._paso()
        self.assertRegex(
            self.grabador.estado()["mensaje"], r"desplegado \(.+ a 3\d\.\d°\)"
        )
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "desplegado.*Pulsa P"):
            self.grabador.iniciar_viaje()
        self.enviar.assert_not_called()

    def test_rechaza_datos_viejos_corte_reconexion_y_episodio(self):
        self._paso(motor.CADUCIDAD_DATOS + motor.PERIODO, nueva=False)
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "cortado"):
            self.grabador.iniciar_viaje()
        self.grabador.reconectar()
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "Reconexión"):
            self.grabador.iniciar_viaje()
        self.grabador._reconexion = None
        for fase in ("grabando", "revision", "guardando"):
            self.grabador._fase = fase
            with self.assertRaisesRegex(motor.OrdenNoPermitida, fase):
                self.grabador.iniciar_viaje()
        self.enviar.assert_not_called()

    def test_no_interrumpe_la_ensenanza(self):
        self.grabador._fase = "listo"
        self.grabador.escuchar_brazo(Mock())
        with self.assertRaisesRegex(motor.OrdenNoPermitida, "gesto"):
            self.grabador.iniciar_viaje()
        self.assertTrue(self.grabador.dejar_de_escuchar())
        self.enviar.assert_not_called()

    def test_un_segundo_sin_imagen_no_repite_velocidad_anterior(self):
        self._salir()
        antes = self.ahora
        self.enviar.reset_mock()
        registro = io.StringIO()
        with redirect_stderr(registro):
            self._paso(0.6, nueva=False)
            self.assertEqual(self.grabador.estado()["mensaje"], motor.ESPERA_WIFI)
            self.grabador.mover_base(1, 0, 0, instante=self.ahora)
            self._paso(0.4)
        self.assertIn("Inicio de corte", registro.getvalue())
        self.assertIn(
            "Fin de corte de imagen del robot, fase listo, duración 1.000 s",
            registro.getvalue(),
        )
        self.grabador.mover_base(1, 0, 0, instante=antes)
        self._paso()
        for llamada in self.enviar.call_args_list:
            self.assertEqual(llamada.args[0], self.postura | motor.BASE_QUIETA)
        self.grabador.mover_base(1, 0, 0, instante=self.ahora)
        self._paso()
        self.assertGreater(self.enviar.call_args.args[0]["x.vel"], 0)

    def test_corte_largo_aunque_vuelva_la_imagen_en_el_mismo_ciclo(self):
        self._salir()
        self._paso(motor.CORTE_BREVE_S + motor.PERIODO)
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.assertEqual(
            self.enviar.call_args.args[0], self.postura | motor.BASE_QUIETA
        )

    def test_fallo_breve_de_envio_no_salta_un_paso_de_soltar(self):
        self._salir()
        self.grabador.conducir(lambda orden, _: _tramo(orden, HOMBRO, -99))
        self.enviar.side_effect = zmq.Again
        self._paso()
        fallida = self.enviar.call_args.args[0]
        self.enviar.side_effect = None
        self._paso()
        self.assertEqual(
            self.enviar.call_args.args[0], self.postura | motor.BASE_QUIETA
        )
        self._paso()
        self.assertEqual(self.enviar.call_args.args[0], fallida)
        self.assertEqual(self.grabador.lectura_brazo().fase, "moviendo")

    def test_envio_cortado_con_imagen_viva_tambien_tiene_limite(self):
        self._salir()
        self.enviar.side_effect = zmq.Again
        self._paso()
        self._paso(0.5)
        self.assertIsNotNone(self.grabador.estado()["espera_wifi"])
        self._paso(motor.CORTE_BREVE_S)
        self.assertEqual(self.grabador.estado()["fase"], "pausado")

    def test_un_retraso_corriente_no_frena_la_base(self):
        self._salir()
        self.enviar.reset_mock()
        for _ in range(3):
            self._paso(0.1, nueva=False)
            self.grabador.mover_base(1, 0, 0, instante=self.ahora)
            self._paso(nueva=False)
            self.assertGreater(self.enviar.call_args.args[0]["x.vel"], 0)
        self.assertIsNone(self.grabador.estado()["espera_wifi"])

    def test_la_vista_frontal_caduca_antes_que_la_conexion(self):
        self.assertEqual(self.grabador.vista_frontal()[0], self.ahora)
        self._paso(motor.CADUCIDAD_BASE + motor.PERIODO, nueva=False)
        self.assertIsNone(self.grabador.vista_frontal())

    def test_parar_en_plena_espera(self):
        self._salir()
        self._paso(motor.CADUCIDAD_DATOS + motor.PERIODO, nueva=False)
        self.assertEqual(self.grabador.estado()["mensaje"], motor.ESPERA_WIFI)
        self.grabador.terminar_viaje()
        self._paso(nueva=False)
        self.assertEqual(self.grabador.estado()["fase"], "pausado")
        self.enviar.reset_mock()
        self._paso()
        self.enviar.assert_not_called()


# --- Entrada ---

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--hijo":
        _matar(Path(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "--interrumpir":
        _matar_durante_escritura(Path(sys.argv[2]))
    else:
        unittest.main()
