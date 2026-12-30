from __future__ import annotations

import asyncio
import http.client
import json
import re
import shutil
import socket
import subprocess
import threading
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from importlib.util import find_spec
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import uvicorn
import websockets
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import ConnectionClosed, InvalidStatus

import grabacion_servidor
import malla
import malla_vista
from brazo import Brazo
from grabacion_demo import BrazoFalso, MotorGrabacionFalso, _camara_simulada
from grabacion_motor import IMAGENES_QUIETAS
from grabacion_motor_test import HostConBrazo, _esperar, _espiar_envios, _fase, _sesion
from grabacion_servidor import (
    CABECERA_CLIENTE,
    CABECERA_TOKEN,
    CODIGO_WS_OTRA_PESTANA,
    CODIGO_WS_SIN_LATIDO,
    HOST_LOCAL,
    HTTP_CONFLICTO,
    HTTP_NO_DISPONIBLE,
    HTTP_OK,
    HTTP_PETICION_INVALIDA,
    HTTP_PROHIBIDO,
    RUTA_PANEL_HTML,
    TIMEOUT_CIERRE_SEGUNDOS,
    ConfiguracionServidor,
    ContextoServidor,
    PuertoOcupadoError,
    SesionControl,
    _accion_ir,
    _accion_plan,
    _crear_interprete_ia,
    _enviar_geometria,
    _estado_navegacion,
    _mantener_sesion,
    _ruta_empezar,
    _ruta_salida,
    arrancar_servidor,
    crear_aplicacion,
)
from interprete_ia import ErrorInterprete
from malla import Postura
from malla_test import _malla_real
from navegacion import PARADA
from recogida import Recogida
from tripode import LecturaNavegacion, Tripode

# --- Constantes ---

RUTA_GRABAR = "/api/yolo/grabar"
RUTA_PARAR = "/api/yolo/parar"
RUTA_IR = "/api/base/ir"
RUTA_PLAN = "/api/base/plan"
GIRO = {"accion": "girar", "grados": -90}
RUTA_VELOCIDAD = "/api/base/velocidad"
RUTA_PARAR_VIAJE = "/api/base/parar"
RUTA_PLEGAR = "/api/base/plegar"
RUTA_MODELO = "/api/brazo/modelo/"
RUTA_SOLTAR = "/api/brazo/soltar"
RUTA_REPOSO = "/api/brazo/reposo"
RUTAS_BRAZO = {
    orden: f"/api/brazo/{orden}"
    for orden in (
        "ensenar",
        "guardar",
        "descartar",
        "soltar",
        "modelo/pi05",
        "modelo/vla_jepa",
    )
}
CASILLA = {"casilla": "g11"}
MILISEGUNDOS = 1000
ETIQUETAS = {"luz": "mezcla", "uso": "validar"}
TOKEN_PRUEBA = "token-secreto-de-prueba-123456"
PIN_PRUEBA = "1234"
RUTA_ADMIN_ENTRAR = "/api/admin/entrar"
RUTA_ADMIN_SALIR = "/api/admin/salir"
RUTAS_SOLO_ADMIN = (
    "/api/empezar",
    "/api/terminar",
    "/api/guardar",
    "/api/descartar",
    RUTA_GRABAR,
    RUTA_PARAR,
    *RUTAS_BRAZO.values(),
)
HTTP_DEMASIADAS_PETICIONES = 429
FOTOGRAMA_PRUEBA = b"\xff\xd8\xff\xe0JPEG_PRUEBA\xff\xd9"
ESPERA_ARRANQUE_SEGUNDOS = 3.0
RETRASO_CADUCADO_MS = 600
LATIDO_CORTO_SEGUNDOS = 0.35
LATIDO_NORMAL_PRUEBA_S = 0.9
MARGEN_LATIDO_PRUEBA_S = 0.1
HTTP_NO_ENCONTRADO = 404
LIMITE_CIERRE_SEGUNDOS = 5.0


# --- Preparación ---


def setUpModule():
    """Las órdenes rechazadas y el modo admin no deben tocar archivos reales."""
    carpeta = TemporaryDirectory()
    unittest.addModuleCleanup(carpeta.cleanup)
    for objetivo, nombre in (
        ("grabacion_servidor.RUTA_ORDENES", "o.jsonl"),
        ("grabacion_servidor.RUTA_ARCHIVO_ADMIN", "admin.json"),
        ("modo_admin.RUTA_ARCHIVO_ADMIN", "admin.json"),
    ):
        parche = patch(objetivo, Path(carpeta.name) / nombre)
        parche.start()
        unittest.addModuleCleanup(parche.stop)


# --- Tipos ---


class OrdenNoPermitida(Exception):
    pass


class MotorEspia:
    def __init__(self) -> None:
        self.fase = "pausado"
        self.brazo = "leader"
        self.inicios = 0
        self.cierres = 0
        self.hilo_inicio: int | None = None
        self.hilo_cierre: int | None = None
        self.movimientos: list[tuple[float, float, float]] = []
        self.ultima_ficha: Any = None
        self.congelar_camara = False
        self.viajando = False

    def iniciar(self) -> None:
        self.inicios += 1
        self.hilo_inicio = threading.get_ident()

    def cerrar(self) -> None:
        self.cierres += 1
        self.hilo_cierre = threading.get_ident()

    def estado(self) -> dict[str, Any]:
        return {
            "fase": self.fase,
            "brazo": self.brazo,
            "mensaje": "",
            "segundos_episodio": 0.0,
            "fotogramas_episodio": 0,
            "fps_real": 30.0,
            "fotogramas_repetidos_pct": 0.0,
            "antiguedad_imagen_ms": 10,
            "diferencia_maxima_grados": 2.0,
            "articulacion_mas_lejana": "shoulder_lift",
            "episodios_guardados": 0,
            "conteo": {},
            "ultimo_episodio": None,
            "carpeta_dataset": "/tmp/prueba",
        }

    def fotograma(self, camara: str) -> bytes | None:
        if self.congelar_camara:
            return None
        return FOTOGRAMA_PRUEBA if camara in ("front", "wrist") else None

    def iniciar_viaje(self) -> None:
        self.viajando = True
        if self.fase == "pausado":
            self.fase = "listo"
            self.brazo = "sostenido"

    def terminar_viaje(self) -> None:
        self.viajando = False

    def activar_seguimiento(self) -> None:
        if self.fase != "pausado":
            raise OrdenNoPermitida("Solo desde pausa")
        self.fase = "listo"

    def reconectar(self) -> None:
        raise OrdenNoPermitida("Ahora no hay nada que reconectar.")

    def pausar_seguimiento(self) -> None:
        if self.fase != "listo":
            raise OrdenNoPermitida("Solo desde listo")
        self.fase = "pausado"
        self.brazo = "leader"

    def empezar_episodio(self, ficha: Any) -> None:
        if self.fase != "listo":
            raise OrdenNoPermitida("Debes activar seguimiento antes de grabar")
        self.ultima_ficha = ficha
        self.fase = "grabando"

    def terminar_episodio(self) -> None:
        if self.fase != "grabando":
            raise OrdenNoPermitida("No está grabando")
        self.fase = "revision"

    def guardar_episodio(self) -> None:
        if self.fase != "revision":
            raise OrdenNoPermitida("No está en revisión")
        self.fase = "listo"

    def descartar_episodio(self) -> None:
        if self.fase not in ("grabando", "revision"):
            raise OrdenNoPermitida("Nada que descartar")
        self.fase = "listo"

    def mover_base(
        self, avance: float, lateral: float, giro: float, *, instante=None
    ) -> None:
        if self.fase != "listo":
            raise OrdenNoPermitida("La base solo se mueve en listo")
        self.movimientos.append((avance, lateral, giro))


class BrazoEspia:
    """Doble de `Brazo`: al cancelar un gesto deja el motor en pausa, como el real."""

    def __init__(self, motor: MotorEspia) -> None:
        self.motor = motor
        self.llamadas: list[str] = []
        self.fallo: Exception | None = None

    @property
    def moviendo(self) -> bool:
        return self.motor.brazo == "autonomo"

    @moviendo.setter
    def moviendo(self, valor: bool) -> None:
        self.motor.brazo = "autonomo" if valor else "leader"

    def _anotar(self, orden: str) -> None:
        self.llamadas.append(orden)
        if self.fallo:
            raise self.fallo

    def cambiar_modelo(self, nombre):
        self._anotar("modelo/" + nombre)

    def ensenar(self) -> None:
        self._anotar("ensenar")

    def guardar(self) -> None:
        self._anotar("guardar")

    def descartar(self) -> None:
        self._anotar("descartar")

    def llevar_a_reposo(self):
        self._anotar("reposo")
        self.motor.fase = "listo"
        self.moviendo = True

    def soltar(self, *, probar=False) -> None:
        self._anotar("soltar")
        self.moviendo = True

    def cancelar(self) -> None:
        self._anotar("cancelar")

    def parar(self) -> None:
        self._anotar("parar")
        if self.moviendo:
            self.moviendo = False
            self.motor.fase = "pausado"

    def volviendo(self) -> bool:
        return self.moviendo and "plegar" in self.llamadas

    def plegar(self) -> bool:
        self._anotar("plegar")
        return self.moviendo and self.llamadas.count("plegar") == 1

    def disponible(self) -> str:
        return "Sin agarre."

    def estado(self) -> SimpleNamespace:
        return SimpleNamespace(fase="moviendo" if self.moviendo else "quieto")

    def panel(self) -> dict[str, Any]:
        if self.fallo:
            raise self.fallo
        return {
            "aprendido": True,
            "ensenando": False,
            "moviendo": self.moviendo,
            "segundos": 0.0,
            "mensaje": "",
        }


# --- Internas ---


def _buscar_puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conector:
        conector.bind((HOST_LOCAL, 0))
        return int(conector.getsockname()[1])


def _peticion_http(
    puerto: int,
    metodo: str,
    ruta: str,
    cabeceras: dict[str, str],
    cuerpo: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conexion = http.client.HTTPConnection(HOST_LOCAL, puerto, timeout=3)
    datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
    cabeceras_envio = dict(cabeceras)
    if datos is not None:
        cabeceras_envio.setdefault("Content-Type", "application/json")
    try:
        conexion.putrequest(metodo, ruta, skip_host=True)
        for clave, valor in cabeceras_envio.items():
            conexion.putheader(clave, valor)
        if datos is not None:
            conexion.putheader("Content-Length", str(len(datos)))
        conexion.endheaders(datos)
        respuesta = conexion.getresponse()
        return respuesta.status, dict(respuesta.getheaders()), respuesta.read()
    finally:
        conexion.close()


async def _leer_hasta_tipo(conexion: Any, tipo: str) -> dict[str, Any]:
    while True:
        paquete = json.loads(await asyncio.wait_for(conexion.recv(), timeout=2.0))
        if paquete.get("tipo") == tipo:
            return paquete


def _extraer_script_panel() -> str:
    html = Path(RUTA_PANEL_HTML).read_text(encoding="utf-8")
    coincidencia = re.search(
        r'<script type="module">(.*?)</script>', html, flags=re.DOTALL
    )
    if coincidencia is None:
        raise AssertionError(
            "No se encontró el bloque <script> en grabacion_panel.html"
        )
    return coincidencia.group(1)


class _ServidorPrueba:
    def __init__(
        self,
        motor: MotorEspia,
        gestionar_motor: bool = True,
        tiempo_sin_latido: float = 5.0,
    ) -> None:
        self.puerto = _buscar_puerto_libre()
        self.motor = motor
        self.hilo_bucle: int | None = None
        self._carpeta_admin = TemporaryDirectory()
        configuracion = ConfiguracionServidor(
            puerto=self.puerto,
            token=TOKEN_PRUEBA,
            abrir_navegador=False,
            gestionar_motor=gestionar_motor,
            tiempo_sin_latido=tiempo_sin_latido,
            ruta_admin=Path(self._carpeta_admin.name) / "admin.json",
        )
        aplicacion = crear_aplicacion(motor, configuracion)
        ajustes = uvicorn.Config(
            aplicacion,
            host=HOST_LOCAL,
            port=self.puerto,
            log_level="error",
            timeout_graceful_shutdown=TIMEOUT_CIERRE_SEGUNDOS,
        )
        self.servidor = uvicorn.Server(ajustes)
        self.servidor.install_signal_handlers = lambda: None
        self._hilo = threading.Thread(target=self._ejecutar, daemon=True)

    def _ejecutar(self) -> None:
        self.hilo_bucle = threading.get_ident()
        self.servidor.run()

    def iniciar(self) -> None:
        self._hilo.start()
        limite = time.monotonic() + ESPERA_ARRANQUE_SEGUNDOS
        while not self.servidor.started and time.monotonic() < limite:
            time.sleep(0.02)
        if not self.servidor.started:
            raise RuntimeError("El servidor de prueba no arrancó a tiempo")

    def detener(self) -> None:
        self.servidor.should_exit = True
        self._hilo.join(timeout=LIMITE_CIERRE_SEGUNDOS)
        self._carpeta_admin.cleanup()


@contextmanager
def _panel_yolo(tripode=None, ajustes=None, motor=None, admin=False):
    with TemporaryDirectory() as carpeta_admin:
        ajustes = ajustes or ConfiguracionServidor(token=TOKEN_PRUEBA)
        if ajustes.ruta_admin is None:
            ajustes = replace(ajustes, ruta_admin=Path(carpeta_admin) / "admin.json")
        origen = f"http://{HOST_LOCAL}:{ajustes.puerto}"
        aplicacion = crear_aplicacion(motor or MotorEspia(), ajustes, tripode)
        opciones = {"use_uvloop": find_spec("uvloop") is not None}
        with (
            TestClient(
                aplicacion,
                base_url=origen,
                headers={"Origin": origen, "Host": f"{HOST_LOCAL}:{ajustes.puerto}"},
                backend_options=opciones,
            ) as cliente,
            cliente.websocket_connect(f"/ws/control?token={TOKEN_PRUEBA}") as control,
        ):
            sesion = control.receive_json()
            cliente.headers.update(
                {CABECERA_TOKEN: TOKEN_PRUEBA, CABECERA_CLIENTE: sesion["cliente_id"]}
            )
            if admin:
                respuesta = cliente.post(
                    RUTA_ADMIN_ENTRAR, json={"pin": PIN_PRUEBA, "recordar": False}
                )
                assert respuesta.status_code == HTTP_OK
            yield cliente, control


def _salida(cliente, ruta, cuerpo=None):
    version = cliente.app.state.contexto.version_base
    return cliente.post(ruta, json={**(cuerpo or {}), "version_base": version})


def _mensaje_control(control, tipo):
    while (mensaje := control.receive_json())["tipo"] != tipo:
        continue
    return mensaje


def _enviar_tecla(control, secuencia, avance):
    control.send_json(
        {
            "tipo": "mover_base",
            "secuencia": secuencia,
            "avance": avance,
            "giro": 0,
            "lateral": 0,
            "enviado_ms": time.time() * MILISEGUNDOS,
        }
    )


def _tecla(control, secuencia, avance):
    _enviar_tecla(control, secuencia, avance)
    return _mensaje_control(control, "movimiento")


# --- Pruebas ---


class NavegacionTest(unittest.TestCase):
    def setUp(self):
        calculada = _malla_real()
        self.ajustes_latido = ConfiguracionServidor(
            token=TOKEN_PRUEBA,
            tiempo_sin_latido=LATIDO_NORMAL_PRUEBA_S,
            tiempo_sin_latido_viaje=LATIDO_CORTO_SEGUNDOS,
        )
        self.tripode = Mock(spec=Tripode)
        self.tripode.piezas.return_value = ()
        self.tripode.estado.return_value = {"malla_vigente": True}
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(), calculada, Postura(60, 60, 0)
        )

    def _salir(self, cliente):
        self.assertEqual(cliente.post("/api/activar").status_code, HTTP_OK)
        self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)
        return cliente.app.state.contexto

    def test_sin_token_y_cabeceras_invalidas(self):
        with _panel_yolo(self.tripode) as (cliente, _):
            for ruta in (RUTA_IR, RUTA_PLAN, RUTA_VELOCIDAD, RUTA_PARAR_VIAJE):
                self._verificar_cabeceras(cliente, ruta)
            del cliente.headers[CABECERA_TOKEN]
            for ruta in (RUTA_IR, RUTA_PLAN, RUTA_VELOCIDAD, RUTA_PARAR_VIAJE):
                self.assertEqual(
                    cliente.post(ruta, json=CASILLA).status_code, HTTP_PROHIBIDO
                )

    def _verificar_cabeceras(self, cliente, ruta):
        for cabecera in ("Host", "Origin", CABECERA_CLIENTE):
            respuesta = cliente.post(ruta, headers={cabecera: "otro"}, json=CASILLA)
            esperado = (
                HTTP_CONFLICTO if cabecera == CABECERA_CLIENTE else HTTP_PROHIBIDO
            )
            self.assertEqual(respuesta.status_code, esperado)

    def test_fase_casilla_y_parada_idempotente(self):
        with _panel_yolo(self.tripode) as (cliente, _):
            self.assertEqual(
                _salida(cliente, RUTA_IR, {}).status_code, HTTP_PETICION_INVALIDA
            )
            contexto = cliente.app.state.contexto
            self.assertEqual(contexto.motor.fase, "pausado")
            self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)
            self.assertEqual(contexto.motor.brazo, "sostenido")
            self.assertEqual(
                _salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_CONFLICTO
            )
            for _ in range(2):
                self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            self.assertFalse(contexto.navegacion.estado()["activo"])
            self.assertEqual(contexto.motor.movimientos[-1], PARADA)

    def test_interpretar_latido_y_recargar_no_activan_la_base(self):
        motor = MotorEspia()
        with _panel_yolo(self.tripode, motor=motor) as (cliente, control):
            control.send_json({"tipo": "latido"})
            with patch("configuracion_ia.conexion_activa", return_value=None):
                respuesta = cliente.post(
                    "/api/voz/interpretar", json={"texto": "ve a G11"}
                )
            self.assertEqual(respuesta.status_code, HTTP_OK)
            self.assertEqual(motor.fase, "pausado")
            self.assertFalse(motor.viajando)
            self.assertFalse(motor.movimientos)
        with _panel_yolo(self.tripode, motor=motor):
            self.assertEqual(motor.fase, "pausado")
            self.assertFalse(motor.viajando)

    def test_velocidad(self):
        with _panel_yolo(self.tripode) as (cliente, _):
            navegacion = cliente.app.state.contexto.navegacion
            for cuerpo, esperado in (
                ({}, HTTP_PETICION_INVALIDA),
                ({"cm_s": True}, HTTP_PETICION_INVALIDA),
                ({"cm_s": 16}, HTTP_CONFLICTO),
                ({"cm_s": 12}, HTTP_OK),
            ):
                respuesta = cliente.post(RUTA_VELOCIDAD, json=cuerpo)
                self.assertEqual(respuesta.status_code, esperado)
            self.assertEqual(navegacion.estado()["velocidad_maxima_cm_s"], 12)

    def test_girar_y_parar(self):
        with _panel_yolo(self.tripode) as (cliente, _):
            for pasos in (None, [], [{"accion": "girar", "grados": 270}], [GIRO] * 11):
                respuesta = _salida(cliente, RUTA_PLAN, {"pasos": pasos})
                self.assertEqual(respuesta.status_code, HTTP_PETICION_INVALIDA)
            orden = {"pasos": [GIRO, {"accion": "volver"}]}
            self.assertEqual(cliente.app.state.contexto.motor.fase, "pausado")
            self.assertEqual(_salida(cliente, RUTA_PLAN, orden).status_code, HTTP_OK)
            contexto = cliente.app.state.contexto
            self.assertEqual(
                contexto.navegacion.estado()["destino"], "Girar 90° a la derecha"
            )
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            self.assertEqual(contexto.motor.movimientos[-1], PARADA)

    def test_clic_rechaza_version_anterior_y_resuelve_casilla_del_deposito(self):
        calculada = _malla_real()
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(),
            calculada,
            Postura(60, 60, 0),
            Postura(119, 69, 88),
            version_malla="actual",
        )
        with _panel_yolo(self.tripode) as (cliente, control):
            self.assertEqual(cliente.post("/api/activar").status_code, HTTP_OK)
            orden = {"casilla": "L7", "version_malla": "anterior"}
            rechazada = _salida(cliente, RUTA_IR, orden)
            self.assertEqual(rechazada.status_code, HTTP_CONFLICTO)
            self.assertIn("Cambió la malla", rechazada.json()["error"])
            anotada = json.loads(
                grabacion_servidor.RUTA_ORDENES.read_text(
                    encoding="utf-8"
                ).splitlines()[-1]
            )
            self.assertEqual(anotada["motivo"], rechazada.json()["error"])
            self.assertEqual(anotada["motor"]["fase"], "listo")
            self.assertEqual(anotada["rechazada"]["casilla"], "L7")
            self.assertEqual(cliente.app.state.contexto.motor.movimientos, [])
            orden["version_malla"] = "actual"
            self.assertEqual(_salida(cliente, RUTA_IR, orden).status_code, HTTP_OK)
            viaje = _mensaje_control(control, "estado")["navegacion"]
            self.assertEqual(viaje["destino"], "Depósito")
            self.assertEqual(viaje["casilla"], "L7")
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)

    def test_deposito_por_la_misma_ruta_de_control(self):
        calculada = _malla_real()
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(), calculada, Postura(60, 60, 0), Postura(119, 69, 88)
        )
        with _panel_yolo(self.tripode) as (cliente, control):
            self.assertEqual(cliente.post("/api/activar").status_code, HTTP_OK)
            respuesta = _salida(cliente, RUTA_IR, {"casilla": "Depósito"})
            self.assertEqual(respuesta.status_code, HTTP_OK)
            viaje = _mensaje_control(control, "estado")["navegacion"]
            self.assertEqual(viaje["destino"], "Depósito")
            self.assertIn("espera", viaje["mensaje"])
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            self.assertEqual(cliente.app.state.contexto.motor.movimientos[-1], PARADA)

    def test_latido_no_frena_tecla_manual_cancela_antes_de_mover(self):
        with _panel_yolo(self.tripode) as (cliente, control):
            contexto = self._salir(cliente)
            viaje = _mensaje_control(control, "estado")["navegacion"]
            self.assertTrue(viaje["activo"])
            self.assertEqual(viaje["destino"], "G11")
            self.assertTrue(_tecla(control, 1, 0)["aceptada"])
            self.assertTrue(contexto.navegacion.estado()["activo"])
            self.assertTrue(_tecla(control, 2, 1)["aceptada"])
            self.assertFalse(contexto.navegacion.estado()["activo"])
            movimientos = contexto.motor.movimientos
            self.assertTrue(movimientos[1:-2])
            self.assertNotIn(PARADA, movimientos[1:-2])
            self.assertEqual(movimientos[-2:], [PARADA, (1, 0, 0)])

    def test_desconexion_cancela_antes_de_pausar(self):
        with _panel_yolo(self.tripode) as (cliente, control):
            contexto = self._salir(cliente)
            control.close()
            limite = time.monotonic() + ESPERA_ARRANQUE_SEGUNDOS
            while contexto.motor.fase == "listo":
                self.assertLess(time.monotonic(), limite)
                time.sleep(0.01)
            self.assertFalse(contexto.navegacion.estado()["activo"])
            self.assertEqual(contexto.motor.movimientos[-1], PARADA)

    def test_tecla_caducada_para_el_viaje_sin_aplicar_su_movimiento(self):
        with _panel_yolo(self.tripode) as (cliente, control):
            contexto = self._salir(cliente)
            _mensaje_control(control, "estado")
            control.send_json(
                {
                    "tipo": "mover_base",
                    "secuencia": 1,
                    "avance": 0,
                    "lateral": 1,
                    "giro": 0,
                    "enviado_ms": time.time() * MILISEGUNDOS - RETRASO_CADUCADO_MS,
                }
            )
            respuesta = _mensaje_control(control, "movimiento")
            self.assertFalse(respuesta["aceptada"])
            self.assertEqual(respuesta["motivo"], "Orden caducada")
            self.assertFalse(contexto.navegacion.estado()["activo"])
            self.assertNotIn((0, 1, 0), contexto.motor.movimientos)
            self.assertEqual(contexto.motor.movimientos[-1], PARADA)

    def test_latido_vencido_cancela_envio_y_recepcion_antes_de_cerrar(self):
        ajustes = ConfiguracionServidor(tiempo_sin_latido=LATIDO_CORTO_SEGUNDOS)
        sesion = SesionControl("cliente")
        contexto = ContextoServidor(
            MotorEspia(), ajustes, cliente_activo=sesion.cliente_id
        )
        tareas = []

        async def bloquear(*_argumentos):
            tareas.append(asyncio.current_task())
            await asyncio.Future()

        async def cerrar(code, reason):
            self.assertEqual(code, CODIGO_WS_SIN_LATIDO)
            self.assertEqual(len(tareas), 2)
            self.assertTrue(all(tarea.cancelled() for tarea in tareas))

        conexion = AsyncMock()
        conexion.receive_json.side_effect = bloquear
        conexion.send_json.side_effect = bloquear
        conexion.close.side_effect = cerrar
        asyncio.run(_mantener_sesion(conexion, sesion, contexto))
        conexion.close.assert_awaited_once()

    def test_salir_acorta_el_plazo_de_una_espera_ya_iniciada(self):
        with _panel_yolo(self.tripode, self.ajustes_latido) as (cliente, control):
            _mensaje_control(control, "estado")
            inicio = time.monotonic()
            contexto = self._salir(cliente)
            with self.assertRaises(WebSocketDisconnect) as cierre:
                _mensaje_control(control, "movimiento")
            self.assertLess(
                time.monotonic() - inicio,
                LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S,
            )
            self.assertEqual(cierre.exception.code, CODIGO_WS_SIN_LATIDO)
            self.assertFalse(contexto.navegacion.estado()["activo"])
            self.assertEqual(contexto.motor.movimientos[-1], PARADA)

    def test_latido_renueva_el_plazo_durante_el_viaje(self):
        with _panel_yolo(self.tripode, self.ajustes_latido) as (cliente, control):
            contexto = self._salir(cliente)
            time.sleep(LATIDO_CORTO_SEGUNDOS / 2)
            inicio = time.monotonic()
            control.send_json({"tipo": "latido"})
            with self.assertRaises(WebSocketDisconnect):
                _mensaje_control(control, "movimiento")
            duracion = time.monotonic() - inicio
            self.assertAlmostEqual(
                duracion, LATIDO_CORTO_SEGUNDOS, delta=MARGEN_LATIDO_PRUEBA_S
            )
            self.assertFalse(contexto.navegacion.estado()["activo"])

    def test_sesion_abierta_sin_latido_reciente_no_arranca_hasta_recibirlo(self):
        with _panel_yolo(self.tripode, self.ajustes_latido) as (cliente, control):
            self.assertEqual(cliente.post("/api/activar").status_code, HTTP_OK)
            time.sleep(LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S)
            respuesta = _salida(cliente, RUTA_IR, CASILLA)
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertIn("latido", respuesta.json()["error"])
            self.assertEqual(cliente.app.state.contexto.motor.movimientos, [])
            self.assertTrue(_tecla(control, 1, 0)["aceptada"])
            self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)

    def test_al_parar_se_recupera_el_plazo_normal_sin_otro_latido(self):
        with _panel_yolo(self.tripode, self.ajustes_latido) as (cliente, control):
            inicio = time.monotonic()
            self._salir(cliente)
            _mensaje_control(control, "estado")
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            with self.assertRaises(WebSocketDisconnect):
                _mensaje_control(control, "movimiento")
            duracion = time.monotonic() - inicio
            self.assertAlmostEqual(
                duracion, LATIDO_NORMAL_PRUEBA_S, delta=MARGEN_LATIDO_PRUEBA_S
            )

    def test_pausa_y_demo_cancelan_el_viaje(self):
        with _panel_yolo(self.tripode, admin=True) as (cliente, _):
            contexto = self._salir(cliente)
            self.assertEqual(cliente.post("/api/pausar").status_code, HTTP_OK)
            self.assertFalse(contexto.navegacion.estado()["activo"])
            self._salir(cliente)
            ficha = {"tamano": "2x2", "color": "azul"}
            self.assertEqual(
                cliente.post("/api/empezar", json=ficha).status_code, HTTP_OK
            )
            self.assertFalse(contexto.navegacion.estado()["activo"])
            self.assertEqual(contexto.motor.movimientos[-1], PARADA)

    def test_pausar_no_falla_si_cortar_el_viaje_ya_pausa_el_motor(self):
        with _panel_yolo(self.tripode) as (cliente, _):
            motor = self._salir(cliente).motor
            with patch.object(motor, "terminar_viaje", motor.pausar_seguimiento):
                self.assertEqual(cliente.post("/api/pausar").status_code, HTTP_OK)
            self.assertEqual(motor.estado()["fase"], "pausado")

    def test_parar_invalida_una_salida_aun_leyendo_el_cuerpo(self):
        for preparar, orden in (
            (_accion_ir, CASILLA),
            (_accion_plan, {"pasos": [GIRO]}),
        ):
            with self.subTest(orden=orden):
                self._verificar_parada_leyendo_cuerpo(preparar, orden)

    def _verificar_parada_leyendo_cuerpo(self, preparar, orden):
        with _panel_yolo(self.tripode) as (cliente, _):
            contexto = cliente.app.state.contexto
            cliente.post("/api/activar")
            cabeceras = Headers(dict(cliente.headers))

            cuerpo = {**orden, "version_base": contexto.version_base}

            async def recibir():
                contexto.parar_viaje()
                return {"type": "http.request", "body": json.dumps(cuerpo).encode()}

            peticion = Request({"type": "http", "headers": cabeceras.raw}, recibir)
            respuesta = asyncio.run(_ruta_salida(peticion, contexto, preparar))
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertEqual(contexto.motor.movimientos, [])

    def test_cierre_de_aplicacion_detiene_antes_de_cerrar_tripode(self):
        motor = MotorEspia()
        aplicacion = crear_aplicacion(motor, tripode=self.tripode)
        navegacion = aplicacion.state.contexto.navegacion
        activo_al_cerrar = []
        self.tripode.cerrar.side_effect = lambda: activo_al_cerrar.append(
            navegacion.estado()["activo"]
        )

        opciones = {"use_uvloop": find_spec("uvloop") is not None}
        with TestClient(aplicacion, backend_options=opciones):
            motor.activar_seguimiento()
            navegacion.ir("G11")
            self.assertTrue(navegacion.estado()["activo"])
        self.assertEqual(activo_al_cerrar, [False])
        self.assertEqual(motor.movimientos[-1], PARADA)


class BrazoTest(unittest.TestCase):
    def setUp(self):
        calculada = _malla_real()
        self.tripode = Mock(spec=Tripode)
        self.tripode.piezas.return_value = ()
        self.tripode.estado.return_value = {"malla_vigente": True}
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(), calculada, Postura(60, 60, 0)
        )
        self.ajustes = ConfiguracionServidor(
            token=TOKEN_PRUEBA,
            crear_brazo=BrazoEspia,
            tiempo_sin_latido=LATIDO_NORMAL_PRUEBA_S,
            tiempo_sin_latido_viaje=LATIDO_CORTO_SEGUNDOS,
        )

    @contextmanager
    def _panel(self, soltando=True):
        ajustes = replace(self.ajustes, tiempo_sin_latido=ESPERA_ARRANQUE_SEGUNDOS)
        ajustes = replace(ajustes, tiempo_sin_latido_viaje=ESPERA_ARRANQUE_SEGUNDOS)
        with _panel_yolo(self.tripode, ajustes, admin=True) as (cliente, control):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            if soltando:
                self.assertEqual(_salida(cliente, RUTA_SOLTAR).status_code, HTTP_OK)
            yield cliente, control, contexto

    def _verificar_cortado(self, contexto):
        self.assertEqual(contexto.brazo.llamadas.count("parar"), 1)
        self.assertFalse(contexto.brazo.moviendo)
        self.assertEqual(contexto.motor.fase, "pausado")

    def _esperar_que(self, condicion):
        limite = time.monotonic() + ESPERA_ARRANQUE_SEGUNDOS
        while not condicion():
            self.assertLess(time.monotonic(), limite)
            time.sleep(0.01)

    def _esperar_sesion_libre(self, contexto):
        self._esperar_que(
            lambda: not contexto.cliente_activo and contexto.motor.fase == "pausado"
        )

    def test_cada_ruta_exige_token_cabeceras_y_cliente_activo(self):
        with self._panel(soltando=False) as (cliente, _, contexto):
            for ruta in (*RUTAS_BRAZO.values(), RUTA_REPOSO):
                for cabecera, esperado in (
                    ("Host", HTTP_PROHIBIDO),
                    ("Origin", HTTP_PROHIBIDO),
                    (CABECERA_TOKEN, HTTP_PROHIBIDO),
                    (CABECERA_CLIENTE, HTTP_CONFLICTO),
                ):
                    respuesta = cliente.post(ruta, headers={cabecera: "otro"})
                    self.assertEqual(respuesta.status_code, esperado)
            self.assertEqual(contexto.brazo.llamadas, [])

    def test_no_cambia_modelo_con_brazo_o_viaje_en_marcha(self):
        with self._panel() as (cliente, _, contexto):
            respuesta = cliente.post(RUTA_MODELO + "vla_jepa")
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertEqual(contexto.brazo.llamadas, ["soltar"])
        with self._panel(soltando=False) as (cliente, _, contexto):
            self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)
            respuesta = cliente.post(RUTA_MODELO + "pi05")
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertNotIn("modelo/pi05", contexto.brazo.llamadas)

    def test_no_cambia_modelo_durante_recogida_con_brazo_quieto(self):
        with self._panel(soltando=False) as (cliente, _, contexto):
            estado = contexto.navegacion.estado()
            estado.update(activo=True, recogida={"fase": "buscando"})
            with patch.object(contexto.navegacion, "estado", return_value=estado):
                respuesta = cliente.post(RUTA_MODELO + "vla_jepa")
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertEqual(contexto.brazo.llamadas, [])

    def test_cada_ruta_llega_al_brazo_y_devuelve_su_motivo(self):
        motivos = OrdenNoPermitida("Pulsa P antes."), ValueError("No abre la pinza.")
        for orden, ruta in RUTAS_BRAZO.items():
            with self.subTest(orden=orden), self._panel(soltando=False) as panel:
                cliente, _, contexto = panel
                self.assertEqual(_salida(cliente, ruta).json(), {"aceptada": True})
                self.assertEqual(contexto.brazo.llamadas, [orden])
                contexto.brazo.moviendo = False
                for motivo in motivos:
                    contexto.brazo.fallo = motivo
                    respuesta = _salida(cliente, ruta)
                    self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
                    self.assertEqual(respuesta.json(), {"error": str(motivo)})
                contexto.brazo.fallo = None

    def test_sin_brazo_se_rechaza_en_llano(self):
        with _panel_yolo(self.tripode, admin=True) as (cliente, control):
            self.assertIsNone(_mensaje_control(control, "estado")["brazo"])
            for ruta in RUTAS_BRAZO.values():
                respuesta = _salida(cliente, ruta)
                self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
                self.assertIn("no está disponible", respuesta.json()["error"])

    def test_el_estado_lleva_el_brazo_y_su_fallo_no_corta_la_sesion(self):
        with self._panel() as (_, control, contexto):
            brazo = _mensaje_control(control, "estado")["brazo"]
            self.assertTrue(brazo["moviendo"])
            contexto.brazo.fallo = RuntimeError("bus")
            while _mensaje_control(control, "estado")["brazo"] is not None:
                continue
            self.assertIsNone(_mensaje_control(control, "estado")["brazo"])
            contexto.brazo.fallo = None

    def test_un_viaje_y_un_gesto_no_se_pisan(self):
        with self._panel() as (cliente, _, contexto):
            for ruta, cuerpo in (
                (RUTA_IR, CASILLA),
                (RUTA_PLAN, {"pasos": [GIRO]}),
                (RUTA_SOLTAR, {}),
            ):
                respuesta = _salida(cliente, ruta, cuerpo)
                self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
                self.assertIn("brazo se está moviendo", respuesta.json()["error"])
            contexto.brazo.moviendo = False
            self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)
            respuesta = _salida(cliente, RUTA_SOLTAR)
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertIn("viaje en curso", respuesta.json()["error"])
            self.assertEqual(contexto.brazo.llamadas, ["soltar"])

    def test_parar_y_pausar_cortan_el_gesto(self):
        for ruta in (RUTA_PARAR_VIAJE, "/api/pausar"):
            with self.subTest(ruta=ruta), self._panel() as (cliente, _, contexto):
                self.assertEqual(cliente.post(ruta).status_code, HTTP_OK)
                self._verificar_cortado(contexto)

    def test_el_parar_del_operador_pliega_y_repetido_lo_deja_quieto(self):
        with self._panel() as (cliente, _, contexto):
            contexto.navegacion.cancelar = Mock()
            version = contexto.version_base
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            contexto.navegacion.cancelar.assert_called_once()
            self.assertGreater(contexto.version_base, version)
            self.assertNotIn("parar", contexto.brazo.llamadas)
            self.assertEqual(contexto.motor.fase, "listo")
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            self._verificar_cortado(contexto)
            del contexto.navegacion.cancelar

    def test_parar_mientras_se_pliega_solo_corta_la_orden_y_no_el_brazo(self):
        with self._panel() as (cliente, _, contexto):
            contexto.brazo.plegar()
            contexto.navegacion.cancelar = Mock()
            contexto.navegacion.estado = Mock(return_value={"activo": True})
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            contexto.navegacion.cancelar.assert_called_once()
            self.assertNotIn("parar", contexto.brazo.llamadas)
            contexto.navegacion.estado.return_value = {"activo": False}
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            del contexto.navegacion.cancelar, contexto.navegacion.estado
            self._verificar_cortado(contexto)

    def test_si_no_se_puede_plegar_se_para_todo(self):
        with self._panel() as (cliente, _, contexto):
            contexto.brazo.plegar = Mock(side_effect=RuntimeError("bus"))
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            self._verificar_cortado(contexto)

    def test_plegando_corta_el_brazo_si_falla_la_base(self):
        with self._panel() as (_, _, contexto):
            contexto.navegacion.cancelar = Mock(side_effect=RuntimeError("base"))
            with self.assertRaises(RuntimeError):
                contexto.parar_y_plegar()
            del contexto.navegacion.cancelar
            self._verificar_cortado(contexto)

    def test_parar_corta_el_brazo_aunque_falle_la_base(self):
        with self._panel() as (_, _, contexto):
            contexto.navegacion.cancelar = Mock(side_effect=RuntimeError("base"))
            with self.assertRaises(RuntimeError):
                contexto.parar_viaje()
            del contexto.navegacion.cancelar
            self._verificar_cortado(contexto)

    def test_sin_gesto_parar_no_pausa_y_pausar_si(self):
        with self._panel(soltando=False) as (cliente, _, contexto):
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            self.assertEqual(contexto.motor.fase, "listo")
            self.assertEqual(cliente.post("/api/pausar").status_code, HTTP_OK)
            self.assertEqual(contexto.motor.fase, "pausado")
            self.assertEqual(cliente.post("/api/pausar").status_code, HTTP_CONFLICTO)

    def test_empezar_una_demo_corta_el_gesto(self):
        with self._panel() as (cliente, _, contexto):
            ficha = {"tamano": "2x2", "color": "azul"}
            respuesta = cliente.post("/api/empezar", json=ficha)
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self._verificar_cortado(contexto)

    def test_una_tecla_de_la_base_corta_el_gesto_y_la_parada_no(self):
        with self._panel() as (_, control, contexto):
            self.assertTrue(_tecla(control, 1, 0)["aceptada"])
            self.assertTrue(contexto.brazo.moviendo)
            self.assertFalse(_tecla(control, 2, 1)["aceptada"])
            self._verificar_cortado(contexto)
            self.assertNotIn((1, 0, 0), contexto.motor.movimientos)

    def _tecla_caducada(self, control):
        caducada = time.time() * MILISEGUNDOS - RETRASO_CADUCADO_MS
        orden = {"tipo": "mover_base", "secuencia": 1, "enviado_ms": caducada}
        control.send_json({**orden, "avance": 1, "lateral": 0, "giro": 0})

    def test_una_tecla_caducada_corta_el_gesto(self):
        with self._panel() as (_, control, contexto):
            self._tecla_caducada(control)
            self.assertFalse(_mensaje_control(control, "movimiento")["aceptada"])
            self._verificar_cortado(contexto)

    def test_si_el_brazo_no_obedece_a_la_tecla_se_pausa_y_se_rechaza(self):
        for pulsar in (lambda c: _enviar_tecla(c, 1, 1), self._tecla_caducada):
            with self.subTest(pulsar=pulsar), self._panel() as (_, control, contexto):
                contexto.brazo.parar = Mock(side_effect=RuntimeError("bus"))
                pulsar(control)
                self._esperar_que(lambda: contexto.motor.fase == "pausado")
                del contexto.brazo.parar
                self.assertIsNotNone(contexto.cliente_activo)
                respuesta = _mensaje_control(control, "movimiento")
                self.assertFalse(respuesta["aceptada"])
                self.assertIn("No se pudo parar el brazo", respuesta["motivo"])
                self.assertNotIn((1, 0, 0), contexto.motor.movimientos)

    def test_si_tampoco_se_puede_pausar_se_cierra_la_sesion(self):
        with self._panel() as (_, control, contexto):
            contexto.brazo.parar = Mock(side_effect=RuntimeError("bus"))
            contexto.motor.pausar_seguimiento = Mock(side_effect=RuntimeError("bus"))
            _enviar_tecla(control, 1, 1)
            self._esperar_que(lambda: contexto.cliente_activo is None)
            del contexto.brazo.parar, contexto.motor.pausar_seguimiento

    def test_una_salida_anterior_a_la_ultima_parada_no_arranca(self):
        paradas = (
            lambda cliente, _: cliente.post(RUTA_PARAR_VIAJE),
            lambda cliente, _: cliente.post("/api/pausar"),
            lambda _, control: _tecla(control, 1, 1),
        )
        salidas = (
            (RUTA_IR, CASILLA),
            (RUTA_PLAN, {"pasos": [GIRO]}),
            (RUTA_SOLTAR, {}),
        )
        for parar, (ruta, orden) in product(paradas, salidas):
            with self.subTest(ruta=ruta), self._panel(soltando=False) as panel:
                self._verificar_salida_tardia(panel, parar, (ruta, orden))

    def _verificar_salida_tardia(self, panel, parar, salida):
        cliente, control, contexto = panel
        ruta, orden = salida
        version = _mensaje_control(control, "estado").get("version_base")
        parar(cliente, control)
        contexto.motor.fase = "listo"
        for cuerpo in ({**orden, "version_base": version}, orden):
            respuesta = cliente.post(ruta, json=cuerpo)
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertIn("anulada por una parada", respuesta.json()["error"])
        self.assertFalse(contexto.en_marcha())
        self.assertNotIn("soltar", contexto.brazo.llamadas)
        while (nueva := _mensaje_control(control, "estado"))["version_base"] == version:
            continue
        actual = {**orden, "version_base": nueva["version_base"]}
        self.assertEqual(cliente.post(ruta, json=actual).status_code, HTTP_OK)

    def test_cerrar_la_pestana_corta_el_gesto(self):
        with self._panel() as (_, control, contexto):
            control.close()
            self._esperar_sesion_libre(contexto)
            self._verificar_cortado(contexto)

    def test_si_el_corte_falla_la_sesion_se_libera_y_el_motor_se_pausa(self):
        with self._panel() as (_, control, contexto):
            contexto.brazo.fallo = RuntimeError("bus")
            control.close()
            self._esperar_sesion_libre(contexto)
            contexto.brazo.fallo = None

    def test_reposo_sin_admin_parar_y_peticion_atrasada(self):
        for ruta in (RUTA_PLEGAR, RUTA_PARAR_VIAJE):
            with self.subTest(primera_parada=ruta), TemporaryDirectory() as carpeta:
                self._parar_reposo_real(Path(carpeta), ruta)

    def _parar_reposo_real(self, carpeta, primera_parada):
        ajustes = ConfiguracionServidor(
            token=TOKEN_PRUEBA,
            crear_brazo=lambda motor: Brazo(motor, carpeta / "soltar.json"),
        )
        with (
            _sesion(carpeta / "datos", HostConBrazo, admin=False) as (motor, _),
            _panel_yolo(self.tripode, ajustes, motor) as (cliente, _),
        ):
            contexto = cliente.app.state.contexto
            version = contexto.version_base
            enviadas = _espiar_envios(motor)
            self.assertEqual(_salida(cliente, RUTA_REPOSO).status_code, HTTP_OK)
            _esperar(lambda: len(enviadas) > 1)
            self.assertTrue(contexto.brazo.volviendo())
            self.assertEqual(cliente.post(primera_parada).status_code, HTTP_OK)
            _fase(motor, "pausado")
            cantidad = len(enviadas)
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            self.assertEqual(motor.estado()["fase"], "pausado")
            self.assertEqual(contexto.brazo.estado().fase, "quieto")
            tardia = cliente.post(RUTA_REPOSO, json={"version_base": version})
            self.assertEqual(tardia.status_code, HTTP_CONFLICTO)
            self.assertEqual(len(enviadas), cantidad)
            self.assertTrue(motor.estado()["necesita_reposo"])
            self.assertFalse(contexto.brazo.plegar())
            _esperar(lambda: motor._estables >= IMAGENES_QUIETAS)
            self.assertEqual(_salida(cliente, RUTA_REPOSO).status_code, HTTP_OK)
            _esperar(lambda: len(enviadas) > cantidad)

    def test_reposo_rechaza_viaje_y_latido_vencido(self):
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, _):
            contexto = cliente.app.state.contexto
            with patch.object(
                contexto.navegacion, "estado", return_value={"activo": True}
            ):
                respuesta = _salida(cliente, RUTA_REPOSO)
                self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
                self.assertIn("viaje", respuesta.json()["error"])
            contexto.ultimo_latido -= LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S
            respuesta = _salida(cliente, RUTA_REPOSO)
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertIn("latido", respuesta.json()["error"])
            self.assertEqual(contexto.brazo.llamadas, [])

    def test_reposo_pierde_latido_y_se_para(self):
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, control):
            contexto = cliente.app.state.contexto
            inicio = time.monotonic()
            self.assertEqual(_salida(cliente, RUTA_REPOSO).status_code, HTTP_OK)
            with self.assertRaises(WebSocketDisconnect) as cierre:
                _mensaje_control(control, "movimiento")
            self.assertLess(
                time.monotonic() - inicio,
                LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S,
            )
            self.assertEqual(cierre.exception.code, CODIGO_WS_SIN_LATIDO)
            self._verificar_cortado(contexto)

    def test_sin_latido_el_gesto_se_corta_en_el_plazo_corto(self):
        with _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, control):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            _mensaje_control(control, "estado")
            inicio = time.monotonic()
            self.assertEqual(_salida(cliente, RUTA_SOLTAR).status_code, HTTP_OK)
            with self.assertRaises(WebSocketDisconnect) as cierre:
                _mensaje_control(control, "movimiento")
            self.assertLess(
                time.monotonic() - inicio,
                LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S,
            )
            self.assertEqual(cierre.exception.code, CODIGO_WS_SIN_LATIDO)
            self._verificar_cortado(contexto)

    def test_aunque_falle_el_panel_del_brazo_se_mantiene_el_plazo_corto(self):
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, control):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            contexto.brazo.panel = Mock(side_effect=RuntimeError("bus"))
            contexto.brazo.estado = Mock(side_effect=RuntimeError("bus"))
            inicio = time.monotonic()
            contexto.brazo.moviendo = True
            contexto.cambio_plazo.set()
            with self.assertRaises(WebSocketDisconnect):
                _mensaje_control(control, "movimiento")
            self.assertLess(
                time.monotonic() - inicio,
                LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S,
            )
            self._verificar_cortado(contexto)

    def test_al_plegar_rige_el_plazo_corto(self):
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, control):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            contexto.navegacion._viaje = Mock(spec=Recogida)

            def plegar():
                contexto.brazo.moviendo = True
                return True

            contexto.brazo.plegar = plegar
            inicio = time.monotonic()
            self.assertEqual(_salida(cliente, RUTA_PLEGAR).status_code, HTTP_OK)
            with self.assertRaises(WebSocketDisconnect):
                _mensaje_control(control, "movimiento")
            self.assertLess(
                time.monotonic() - inicio,
                LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S,
            )
            self._verificar_cortado(contexto)

    def test_con_latido_el_gesto_dura_mas_que_el_plazo(self):
        with _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, control):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            self.assertEqual(_salida(cliente, RUTA_SOLTAR).status_code, HTTP_OK)
            fin = time.monotonic() + 2 * LATIDO_NORMAL_PRUEBA_S
            while time.monotonic() < fin:
                control.send_json({"tipo": "latido"})
                time.sleep(LATIDO_CORTO_SEGUNDOS / 3)
            self.assertTrue(contexto.brazo.moviendo)
            self.assertEqual(contexto.brazo.llamadas, ["soltar"])

    def test_sin_latido_reciente_no_empieza_a_soltar(self):
        with _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, _):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            time.sleep(LATIDO_CORTO_SEGUNDOS + MARGEN_LATIDO_PRUEBA_S)
            respuesta = _salida(cliente, RUTA_SOLTAR)
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertIn("latido", respuesta.json()["error"])
            self.assertEqual(contexto.brazo.llamadas, [])

    def test_para_dentro_de_una_frase_cuenta_mientras_se_mueve_el_brazo(self):
        with self._panel() as (cliente, _, contexto):
            orden = {"texto": "oye para"}
            respuesta = cliente.post("/api/voz/interpretar", json=orden)
            self.assertEqual(respuesta.json()["orden"], {"accion": "parar"})
            contexto.brazo.moviendo = False
            with patch("configuracion_ia.conexion_activa", return_value=None):
                respuesta = cliente.post("/api/voz/interpretar", json=orden)
            self.assertIsNone(respuesta.json()["orden"])

    def test_al_cerrar_la_app_el_brazo_se_corta_antes_que_el_motor(self):
        for fallo in (None, RuntimeError("bus")):
            with self.subTest(fallo=fallo):
                self._verificar_cierre(fallo)

    def _verificar_cierre(self, fallo):
        motor = MotorEspia()
        cortes_al_cerrar = []
        ajustes = replace(self.ajustes, gestionar_motor=True)
        aplicacion = crear_aplicacion(motor, ajustes, self.tripode)
        brazo = aplicacion.state.contexto.brazo
        motor.cerrar = lambda: cortes_al_cerrar.append(brazo.llamadas.copy())
        opciones = {"use_uvloop": find_spec("uvloop") is not None}
        with TestClient(aplicacion, backend_options=opciones):
            brazo.moviendo = True
            brazo.fallo = fallo
        self.assertEqual(cortes_al_cerrar, [["parar"]])

    @contextmanager
    def _demo(self):
        ajustes = replace(self.ajustes, crear_brazo=BrazoFalso)
        with _panel_yolo(self.tripode, ajustes, MotorGrabacionFalso(), admin=True) as (
            cliente,
            _,
        ):

            def pedir(orden):
                return _salida(cliente, RUTAS_BRAZO.get(orden, orden))

            yield pedir, cliente.app.state.contexto

    def test_demo_sin_agarre_rechaza_cambiar_modelo(self):
        with self._demo() as (pedir, contexto):
            self.assertIsNone(contexto.panel_brazo()["agarre"])
            respuesta = pedir("modelo/vla_jepa")
            self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
            self.assertEqual(respuesta.json(), {"error": contexto.brazo.disponible()})

    def test_demo_ensena_sin_robot(self):
        with self._demo() as (pedir, contexto):
            self.assertIn("pulsa P", pedir("ensenar").json()["error"])
            pedir("/api/activar")
            self.assertIn("Enséñame", pedir("soltar").json()["error"])
            self.assertEqual(pedir("ensenar").status_code, HTTP_OK)
            self.assertTrue(contexto.panel_brazo()["ensenando"])
            self.assertIn("corto", pedir("guardar").json()["error"])
            self.assertEqual(pedir("ensenar").status_code, HTTP_OK)
            self.assertEqual(pedir("descartar").status_code, HTTP_OK)
            self.assertFalse(contexto.panel_brazo()["ensenando"])
            self.assertFalse(contexto.panel_brazo()["aprendido"])

    def test_demo_prueba_el_gesto_sin_robot(self):
        with self._demo() as (pedir, contexto):
            pedir("/api/activar")
            pedir("ensenar")
            with patch("grabacion_demo.DURACION_MINIMA_SEGUNDOS", 0):
                self.assertEqual(pedir("guardar").status_code, HTTP_OK)
            self.assertEqual(pedir("soltar").status_code, HTTP_OK)
            self.assertEqual(contexto.motor.estado()["brazo"], "autonomo")
            self.assertEqual(pedir(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            self.assertEqual(contexto.motor.estado()["fase"], "pausado")
            self.assertEqual(pedir("soltar").status_code, HTTP_OK)
            with patch("grabacion_demo.DURACION_GESTO_SEGUNDOS", 0):
                self.assertFalse(contexto.panel_brazo()["moviendo"])
            estado = contexto.motor.estado()
            self.assertEqual((estado["fase"], estado["brazo"]), ("listo", "sostenido"))
            self.assertEqual(pedir("/api/activar").status_code, HTTP_OK)
            self.assertEqual(contexto.motor.estado()["brazo"], "leader")


class GeometriaTest(unittest.IsolatedAsyncioTestCase):
    async def test_solo_envia_cambios_y_retira_si_pierde_malla(self):
        conexion = AsyncMock()
        primera = LecturaNavegacion(0, _malla_real(), None, version_malla="inicial")
        nueva = LecturaNavegacion(
            1, _malla_real((60, -160, 140)), None, version_malla="nueva"
        )
        version = None
        for lectura in (primera, primera, nueva, None, None, nueva):
            version = await _enviar_geometria(conexion, lectura, version)
        mensajes = [llamada.args[0] for llamada in conexion.send_json.await_args_list]
        self.assertEqual(
            [m["version_malla"] for m in mensajes], ["inicial", "nueva", None, "nueva"]
        )
        self.assertNotEqual(
            mensajes[0]["casillas"]["G11"], mensajes[1]["casillas"]["G11"]
        )
        self.assertIsNone(mensajes[2]["casillas"])


class RobotEnVistaTest(unittest.TestCase):
    def _pixel(self, lectura):
        contexto = Mock()
        contexto.navegacion.estado.return_value = {"activo": True}
        contexto.tripode.lectura_navegacion.return_value = lectura
        return _estado_navegacion(contexto)["robot_pixel"]

    def test_pixel_del_robot_cae_en_su_casilla(self):
        calculada = _malla_real()
        robot = malla.Postura(65, 105, 90)
        x, y = self._pixel(LecturaNavegacion(0, calculada, robot))
        contorno = malla_vista.casillas_proyectadas(calculada)["G11"]
        columnas, filas = zip(*contorno, strict=True)
        self.assertTrue(min(columnas) < x < max(columnas))
        self.assertTrue(min(filas) < y < max(filas))

    def test_un_fallo_del_zoom_no_llega_al_control(self):
        robot = malla.Postura(65, 105, 90)
        self.assertIsNone(self._pixel(LecturaNavegacion(0, None, robot)))
        perdido = malla.Postura(float("nan"), 0, 0)
        self.assertIsNone(self._pixel(LecturaNavegacion(0, _malla_real(), perdido)))

    def test_sin_robot_o_sin_malla_no_hay_pixel(self):
        self.assertIsNone(self._pixel(None))
        self.assertIsNone(self._pixel(LecturaNavegacion(0, _malla_real(), None)))


class YoloTest(unittest.TestCase):
    def setUp(self):
        carpeta = TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ruta = Path(carpeta.name) / "malla.json"
        malla.guardar(_malla_real(), ruta)
        self.enterContext(patch.object(malla_vista, "RUTA_MALLA", ruta))
        self.tripode = Tripode(carpeta.name, _camara_simulada)

    def test_sin_tripode(self):
        with _panel_yolo() as (cliente, control):
            mensaje = control.receive_json()
            self.assertFalse(mensaje.pop("navegacion")["activo"])
            self.assertFalse(mensaje.pop("puesta_en_marcha")["hoja"]["activo"])
            self.assertEqual(
                mensaje,
                {
                    "tipo": "estado",
                    "estado": MotorEspia().estado(),
                    "version_base": 0,
                    "yolo": None,
                    "brazo": None,
                    "admin": {"activo": False, "pin_creado": False},
                },
            )
            self.assertEqual(
                cliente.post(
                    RUTA_ADMIN_ENTRAR, json={"pin": PIN_PRUEBA, "recordar": False}
                ).status_code,
                HTTP_OK,
            )
            respuesta = cliente.post(RUTA_GRABAR, json=ETIQUETAS)
            self.assertEqual(respuesta.status_code, HTTP_NO_DISPONIBLE)
            self.assertIn("error", respuesta.json())
            self.assertEqual(cliente.post(RUTA_PARAR).status_code, HTTP_CONFLICTO)
            self.assertEqual(cliente.post("/api/activar").status_code, HTTP_OK)

    def test_validacion(self):
        with _panel_yolo(self.tripode, admin=True) as (cliente, _):
            for ruta in (RUTA_GRABAR, RUTA_PARAR):
                token = cliente.post(
                    ruta, headers={CABECERA_TOKEN: "otro"}, json=ETIQUETAS
                )
                self.assertEqual(token.status_code, HTTP_PROHIBIDO)
                otro = cliente.post(
                    ruta, headers={CABECERA_CLIENTE: "otro"}, json=ETIQUETAS
                )
                self.assertEqual(otro.status_code, HTTP_CONFLICTO)
            for datos in ({}, {**ETIQUETAS, "uso": []}, {**ETIQUETAS, "luz": "otra"}):
                respuesta = cliente.post(RUTA_GRABAR, json=datos)
                self.assertEqual(respuesta.status_code, HTTP_PETICION_INVALIDA)
                self.assertIn("error", respuesta.json())

    def test_casillas_en_el_socket_del_tripode_antes_de_la_imagen(self):
        with _panel_yolo(self.tripode) as (cliente, control):
            limite = time.monotonic() + ESPERA_ARRANQUE_SEGUNDOS
            while not control.receive_json()["yolo"]["malla_vigente"]:
                self.assertLess(time.monotonic(), limite)
            ruta = f"/ws/camara/tripode?token={TOKEN_PRUEBA}&casillas=1"
            with cliente.websocket_connect(ruta) as camara:
                geometria = camara.receive_json()
                lectura = self.tripode.lectura_navegacion()
                self.assertTrue(geometria["version_malla"])
                self.assertEqual(geometria["version_malla"], lectura.version_malla)
                self.assertIn("G11", geometria["casillas"])
                self.assertTrue(camara.receive_bytes().startswith(b"\xff\xd8"))
                self.assertTrue(camara.receive_bytes().startswith(b"\xff\xd8"))

    def test_camara_estado_y_ordenes(self):
        with _panel_yolo(self.tripode, admin=True) as (cliente, control):
            limite = time.monotonic() + ESPERA_ARRANQUE_SEGUNDOS
            while not (estado := control.receive_json()["yolo"])["disponible"]:
                self.assertLess(time.monotonic(), limite, estado)
            self.assertTrue(estado["malla_vigente"])
            ruta = f"/ws/camara/tripode?token={TOKEN_PRUEBA}"
            with cliente.websocket_connect(ruta) as camara:
                self.assertTrue(camara.receive_bytes().startswith(b"\xff\xd8"))
            inicio = cliente.post(RUTA_GRABAR, json=ETIQUETAS)
            self.assertEqual(inicio.status_code, HTTP_OK)
            self.assertTrue(inicio.json()["yolo"]["grabando"])
            repetida = cliente.post(RUTA_GRABAR, json=ETIQUETAS)
            self.assertEqual(repetida.status_code, HTTP_CONFLICTO)
            parada = cliente.post(RUTA_PARAR)
            self.assertEqual(parada.status_code, HTTP_OK)
            self.assertEqual(len(parada.json()["yolo"]["videos"]), 1)
            self.assertEqual(cliente.post(RUTA_PARAR).status_code, HTTP_CONFLICTO)
            self.assertEqual(
                cliente.post(RUTA_GRABAR, json=ETIQUETAS).status_code, HTTP_OK
            )
        self.assertFalse(self.tripode.estado()["disponible"])
        self.assertEqual(len(self.tripode.estado()["videos"]), 2)


class FichaEpisodioTest(unittest.TestCase):
    def test_pieza_inexistente_devuelve_400(self) -> None:
        motor = MotorEspia()
        configuracion = ConfiguracionServidor(token=TOKEN_PRUEBA)
        contexto = ContextoServidor(motor, configuracion, cliente_activo="cliente")
        host = f"{HOST_LOCAL}:{configuracion.puerto}"
        cabeceras = Headers(
            {
                "Host": host,
                "Origin": f"http://{host}",
                CABECERA_TOKEN: TOKEN_PRUEBA,
                CABECERA_CLIENTE: "cliente",
            }
        )

        async def recibir():
            ficha = {"tamano": "2x4", "color": "naranja", "lugar": "malla"}
            return {"type": "http.request", "body": json.dumps(ficha).encode()}

        peticion = Request({"type": "http", "headers": cabeceras.raw}, recibir)
        respuesta = asyncio.run(_ruta_empezar(peticion, contexto))
        self.assertEqual(respuesta.status_code, HTTP_PETICION_INVALIDA)
        self.assertEqual(
            json.loads(respuesta.body)["error"], "Tamaño, color o lugar inválido"
        )
        self.assertIsNone(motor.ultima_ficha)

    def test_ficha_activa_por_fase(self):
        from grabacion_demo import MotorGrabacionFalso

        ficha = {"tamano": "2x4", "color": "verde", "lugar": "malla"}
        for fase in ("grabando", "revision", "guardando"):
            estado = MotorGrabacionFalso(fase).estado()
            self.assertEqual(estado["ficha_activa"], ficha, fase)
        for fase in ("pausado", "listo", "error"):
            self.assertIsNone(MotorGrabacionFalso(fase).estado()["ficha_activa"], fase)


class GrabacionServidorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.motor = MotorEspia()
        self.entorno = _ServidorPrueba(self.motor, gestionar_motor=True)
        self.entorno.iniciar()
        self.puerto = self.entorno.puerto
        self.host_ok = f"{HOST_LOCAL}:{self.puerto}"
        self.origen_ok = f"http://{HOST_LOCAL}:{self.puerto}"

    def tearDown(self) -> None:
        self.entorno.detener()

    def _cabeceras_validas(self, cliente_id: str) -> dict[str, str]:
        return {
            "Host": self.host_ok,
            "Origin": self.origen_ok,
            CABECERA_TOKEN: TOKEN_PRUEBA,
            CABECERA_CLIENTE: cliente_id,
        }

    def test_panel_html_y_cabeceras_host(self) -> None:
        estado, cabeceras, cuerpo = _peticion_http(
            self.puerto, "GET", "/", {"Host": self.host_ok}
        )
        self.assertEqual(estado, HTTP_OK)
        self.assertIn(TOKEN_PRUEBA.encode("utf-8"), cuerpo)
        self.assertEqual(cabeceras.get("x-frame-options"), "DENY")

        estado_malo, _, _ = _peticion_http(
            self.puerto, "GET", "/", {"Host": "evil.example:8790"}
        )
        self.assertEqual(estado_malo, HTTP_PROHIBIDO)

    def test_ruta_http_mover_base_eliminada(self) -> None:
        codigo, _, _ = _peticion_http(
            self.puerto, "POST", "/api/mover_base", {"Host": self.host_ok}, {}
        )
        self.assertEqual(codigo, HTTP_NO_ENCONTRADO)

    def test_validacion_token_host_y_origin_en_ordenes(self) -> None:
        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/control?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok) as conexion:
                paquete = json.loads(await conexion.recv())
                cliente_id = paquete["cliente_id"]

                cabeceras_sin_token = {
                    "Host": self.host_ok,
                    "Origin": self.origen_ok,
                    CABECERA_CLIENTE: cliente_id,
                }
                codigo, _, _ = _peticion_http(
                    self.puerto, "POST", "/api/activar", cabeceras_sin_token, {}
                )
                self.assertEqual(codigo, HTTP_PROHIBIDO)

                cabeceras_host_malo = self._cabeceras_validas(cliente_id)
                cabeceras_host_malo["Host"] = "atacante.local:8790"
                codigo, _, _ = _peticion_http(
                    self.puerto, "POST", "/api/activar", cabeceras_host_malo, {}
                )
                self.assertEqual(codigo, HTTP_PROHIBIDO)

                cabeceras_origen_malo = self._cabeceras_validas(cliente_id)
                cabeceras_origen_malo["Origin"] = "http://atacante.local"
                codigo, _, _ = _peticion_http(
                    self.puerto, "POST", "/api/activar", cabeceras_origen_malo, {}
                )
                self.assertEqual(codigo, HTTP_PROHIBIDO)

        asyncio.run(_flujo())

    def test_validacion_websocket_rechaza_token_u_origin_invalido(self) -> None:
        async def _flujo() -> None:
            url_mal_token = f"ws://{self.host_ok}/ws/control?token=invalido"
            with self.assertRaises((InvalidStatus, ConnectionClosed)):
                async with websockets.connect(url_mal_token, origin=self.origen_ok):
                    pass

            url_ok = f"ws://{self.host_ok}/ws/control?token={TOKEN_PRUEBA}"
            with self.assertRaises((InvalidStatus, ConnectionClosed)):
                async with websockets.connect(
                    url_ok, origin="http://otro-sitio.example"
                ):
                    pass

        asyncio.run(_flujo())

    def test_orden_no_permitida_devuelve_409(self) -> None:
        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/control?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok) as conexion:
                cliente_id = json.loads(await conexion.recv())["cliente_id"]
                _peticion_http(
                    self.puerto,
                    "POST",
                    RUTA_ADMIN_ENTRAR,
                    self._cabeceras_validas(cliente_id),
                    {"pin": PIN_PRUEBA, "recordar": False},
                )
                cuerpo = {"tamano": "2x2", "color": "azul", "lugar": "malla"}
                codigo, _, datos = _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/empezar",
                    self._cabeceras_validas(cliente_id),
                    cuerpo,
                )
                self.assertEqual(codigo, HTTP_CONFLICTO)
                self.assertIn("activar seguimiento", json.loads(datos)["error"])

                codigo_ok, _, _ = _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/activar",
                    self._cabeceras_validas(cliente_id),
                    {},
                )
                self.assertEqual(codigo_ok, HTTP_OK)

                codigo_empezar, _, _ = _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/empezar",
                    self._cabeceras_validas(cliente_id),
                    cuerpo,
                )
                self.assertEqual(codigo_empezar, HTTP_OK)
                self.assertEqual(self.motor.fase, "grabando")

        asyncio.run(_flujo())

    def test_movimiento_por_ws_secuencia_y_caducidad(self) -> None:
        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/control?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok) as conexion:
                cliente_id = json.loads(await conexion.recv())["cliente_id"]
                _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/activar",
                    self._cabeceras_validas(cliente_id),
                    {},
                )

                ahora_ms = time.time() * 1000.0
                await conexion.send(
                    json.dumps(
                        {
                            "tipo": "mover_base",
                            "secuencia": 2,
                            "avance": 0.5,
                            "lateral": 0.0,
                            "giro": 0.0,
                            "enviado_ms": ahora_ms,
                        }
                    )
                )
                respuesta_ok = await _leer_hasta_tipo(conexion, "movimiento")
                self.assertTrue(respuesta_ok["aceptada"])
                self.assertEqual(self.motor.movimientos, [(0.5, 0.0, 0.0)])

                await conexion.send(
                    json.dumps(
                        {
                            "tipo": "mover_base",
                            "secuencia": 2,
                            "avance": 0.0,
                            "lateral": 0.0,
                            "giro": 0.0,
                            "enviado_ms": time.time() * 1000.0,
                        }
                    )
                )
                respuesta_parada_vieja = await _leer_hasta_tipo(conexion, "movimiento")
                self.assertFalse(respuesta_parada_vieja["aceptada"])
                self.assertEqual(self.motor.movimientos, [(0.5, 0.0, 0.0)])

                await conexion.send(
                    json.dumps(
                        {
                            "tipo": "mover_base",
                            "secuencia": 1,
                            "avance": 0.2,
                            "lateral": 0.0,
                            "giro": 0.0,
                            "enviado_ms": time.time() * 1000.0,
                        }
                    )
                )
                respuesta_atrasada = await _leer_hasta_tipo(conexion, "movimiento")
                self.assertFalse(respuesta_atrasada["aceptada"])

                await conexion.send(
                    json.dumps(
                        {
                            "tipo": "mover_base",
                            "secuencia": 3,
                            "avance": 0.8,
                            "lateral": 0.0,
                            "giro": 0.0,
                            "enviado_ms": time.time() * 1000.0 - RETRASO_CADUCADO_MS,
                        }
                    )
                )
                respuesta_caducada = await _leer_hasta_tipo(conexion, "movimiento")
                self.assertFalse(respuesta_caducada["aceptada"])
                self.assertEqual(self.motor.movimientos, [(0.5, 0.0, 0.0)])

                await conexion.send(
                    json.dumps(
                        {
                            "tipo": "mover_base",
                            "secuencia": 4,
                            "avance": 0.0,
                            "lateral": 0.0,
                            "giro": 0.0,
                            "enviado_ms": time.time() * 1000.0 - RETRASO_CADUCADO_MS,
                        }
                    )
                )
                respuesta_parada_nueva = await _leer_hasta_tipo(conexion, "movimiento")
                self.assertTrue(respuesta_parada_nueva["aceptada"])
                self.assertEqual(self.motor.movimientos[-1], (0.0, 0.0, 0.0))

        asyncio.run(_flujo())

    def test_segunda_pestana_pausa_en_listo_y_no_en_grabando(self) -> None:
        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/control?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok) as primera:
                cliente_id = json.loads(await primera.recv())["cliente_id"]
                _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/activar",
                    self._cabeceras_validas(cliente_id),
                    {},
                )

                async with websockets.connect(url, origin=self.origen_ok) as segunda:
                    with self.assertRaises(ConnectionClosed) as cierre:
                        await segunda.recv()
                    codigo_cierre = (
                        cierre.exception.rcvd.code if cierre.exception.rcvd else None
                    )
                    self.assertEqual(codigo_cierre, CODIGO_WS_OTRA_PESTANA)

                codigo_otro, _, _ = _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/pausar",
                    self._cabeceras_validas("cliente-ajeno"),
                    {},
                )
                self.assertEqual(codigo_otro, HTTP_CONFLICTO)

            await asyncio.sleep(0.1)
            self.assertIn((0.0, 0.0, 0.0), self.motor.movimientos)
            self.assertEqual(self.motor.fase, "pausado")

            async with websockets.connect(url, origin=self.origen_ok) as tercera:
                cliente_id = json.loads(await tercera.recv())["cliente_id"]
                _peticion_http(
                    self.puerto,
                    "POST",
                    RUTA_ADMIN_ENTRAR,
                    self._cabeceras_validas(cliente_id),
                    {"pin": PIN_PRUEBA, "recordar": False},
                )
                _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/activar",
                    self._cabeceras_validas(cliente_id),
                    {},
                )
                ficha = {"tamano": "2x2", "color": "azul", "lugar": "malla"}
                _peticion_http(
                    self.puerto,
                    "POST",
                    "/api/empezar",
                    self._cabeceras_validas(cliente_id),
                    ficha,
                )
                self.assertEqual(self.motor.fase, "grabando")

            await asyncio.sleep(0.1)
            self.assertEqual(self.motor.fase, "grabando")

        asyncio.run(_flujo())

    def test_desconexion_en_guardando_pausa_solo_si_no_vuelve_cliente(self) -> None:
        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/control?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok) as primera:
                await primera.recv()
                self.motor.fase = "guardando"

            await asyncio.sleep(0.08)
            self.motor.fase = "listo"
            await asyncio.sleep(0.25)
            self.assertEqual(self.motor.fase, "pausado")

            async with websockets.connect(url, origin=self.origen_ok) as segunda:
                await segunda.recv()
                self.motor.fase = "guardando"

            await asyncio.sleep(0.05)
            async with websockets.connect(url, origin=self.origen_ok) as tercera:
                await tercera.recv()
                self.motor.fase = "listo"
                await asyncio.sleep(0.25)
                self.assertEqual(self.motor.fase, "listo")

        asyncio.run(_flujo())

    def test_reserva_liberada_por_falta_de_latido(self) -> None:
        motor_latido = MotorEspia()
        entorno_latido = _ServidorPrueba(
            motor_latido,
            gestionar_motor=False,
            tiempo_sin_latido=LATIDO_CORTO_SEGUNDOS,
        )
        entorno_latido.iniciar()
        try:
            host = f"{HOST_LOCAL}:{entorno_latido.puerto}"
            origen = f"http://{host}"
            url = f"ws://{host}/ws/control?token={TOKEN_PRUEBA}"

            async def _flujo() -> None:
                async with websockets.connect(url, origin=origen) as muerta:
                    await muerta.recv()
                    with self.assertRaises(ConnectionClosed) as cierre:
                        while True:
                            await muerta.recv()
                    codigo = (
                        cierre.exception.rcvd.code if cierre.exception.rcvd else None
                    )
                    self.assertEqual(codigo, CODIGO_WS_SIN_LATIDO)

                async with websockets.connect(url, origin=origen) as nueva:
                    paquete = json.loads(await nueva.recv())
                    self.assertEqual(paquete["tipo"], "sesion")

            asyncio.run(_flujo())
        finally:
            entorno_latido.detener()

    def test_cierre_con_camara_congelada_y_motor_en_error_en_menos_de_5s(self) -> None:
        self.motor.congelar_camara = True
        self.motor.fase = "error"

        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/camara/front?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok):
                inicio = time.monotonic()
                self.entorno.detener()
                duracion = time.monotonic() - inicio
                self.assertLess(duracion, LIMITE_CIERRE_SEGUNDOS)
                self.assertEqual(self.motor.cierres, 1)

        asyncio.run(_flujo())

    def test_websocket_camara_envia_fotograma(self) -> None:
        async def _flujo() -> None:
            url = f"ws://{self.host_ok}/ws/camara/front?token={TOKEN_PRUEBA}"
            async with websockets.connect(url, origin=self.origen_ok) as camara:
                datos = await asyncio.wait_for(camara.recv(), timeout=2.0)
                self.assertEqual(datos, FOTOGRAMA_PRUEBA)

        asyncio.run(_flujo())

    def test_ciclo_vida_fuera_del_bucle_y_cierre_limpio(self) -> None:
        self.assertEqual(self.motor.inicios, 1)
        self.assertNotEqual(self.motor.hilo_inicio, self.entorno.hilo_bucle)
        self.entorno.detener()
        self.assertEqual(self.motor.cierres, 1)
        self.assertNotEqual(self.motor.hilo_cierre, self.entorno.hilo_bucle)

    def test_puerto_ocupado_da_error_claro(self) -> None:
        configuracion = ConfiguracionServidor(
            puerto=self.puerto, abrir_navegador=False, gestionar_motor=False
        )
        with self.assertRaises(PuertoOcupadoError) as error:
            arrancar_servidor(self.motor, configuracion)
        self.assertIn("ocupado", str(error.exception))


class GrabacionPanelJsTest(unittest.TestCase):
    def test_js_real_modificadores_doble_retroceso_y_accion_unica(self) -> None:
        if shutil.which("node") is None:
            self.skipTest("Node no está disponible en el sistema")
        codigo_panel = _extraer_script_panel()
        banco_pruebas = """
const assert = require("assert");
const listeners = {};
const elementosPorId = {};
const botonesBase = [];
const peticiones = [];
const sockets = [];
let tiempoActual = 10000;
Date.now = () => tiempoActual;

function crearListaClases() {
  const clases = new Set();
  return {
    add: (...c) => c.forEach((x) => clases.add(x)),
    remove: (...c) => c.forEach((x) => clases.delete(x)),
    toggle: (c, f) => (f === undefined ? (clases.has(c) ? clases.delete(c) : clases.add(c)) : (f ? clases.add(c) : clases.delete(c))),
    contains: (c) => clases.has(c),
  };
}

function crearElemento(id) {
  const elemento = {
    id,
    textContent: "",
    value: "",
    disabled: false,
    className: "",
    style: {},
    dataset: {},
    children: [],
    classList: crearListaClases(),
    listeners: {},
    appendChild(hijo) { this.children.push(hijo); return hijo; },
    addEventListener(tipo, fn) { this.listeners[tipo] = fn; },
    getAttribute(nombre) { return nombre === "content" ? "tok-js" : (this._attrs && this._attrs[nombre]) || ""; },
    setAttribute(nombre, valor) { this._attrs = { ...this._attrs, [nombre]: String(valor) }; },
    getContext() { return { drawImage() {} }; },
    blur() {},
  };
  if (id) elementosPorId[id] = elemento;
  return elemento;
}

for (const id of [
  "barra-fase", "fase-icono", "fase-titulo", "fase-mensaje", "cronometro", "boton-silencio",
  "lienzo-frontal", "lienzo-muneca", "aviso-retraso-frontal", "aviso-retraso-muneca",
  "aviso-postura", "postura-texto", "postura-grados", "boton-principal", "texto-boton-principal",
  "boton-guardar", "boton-descartar", "texto-boton-descartar", "boton-pausa", "texto-boton-pausa",
  "aviso-error-accion", "etiqueta-estado-base", "contenedor-tamanos", "contenedor-colores",
  "etiqueta-propuesta", "campo-lugar", "bloque-ultima-demo", "etiqueta-total-demos",
  "barra-progreso-relleno", "cabecera-tabla", "cuerpo-tabla", "capa-desconexion",
  "titulo-desconexion", "texto-desconexion", "boton-reintentar",
  "aviso-reconexion", "texto-reconexion", "boton-reconectar",
  "resaltes-tripode", "rotulo-tripode", "casilla-cursor", "casilla-destino", "nombre-casilla",
  "pestana-agarre", "pestana-yolo", "pestana-ordenes", "pestana-configuracion",
  "vista-agarre", "vista-yolo", "vista-configuracion", "contenedor-voz",
  "vista-ordenes", "vista-tripode", "ordenes-estado-base",
  "lienzo-tripode", "campo-casilla", "boton-ir", "boton-deposito", "boton-mas-lento", "boton-mas-rapido", "velocidad-maxima", "velocidad-real", "boton-parar-viaje", "boton-reposo", "progreso-recogida", "estado-viaje", "error-viaje",
]) {
  crearElemento(id);
}
for (const tecla of ["KeyW", "KeyS", "KeyA", "KeyD", "KeyZ", "KeyX"]) {
  const b = crearElemento("");
  b._attrs = { "data-tecla": tecla };
  botonesBase.push(b);
}
const tablaElemento = crearElemento("tabla");
const metaToken = crearElemento("meta");

global.localStorage = { _d: {}, getItem(k) { return this._d[k] || null; }, setItem(k, v) { this._d[k] = String(v); } };
global.document = {
  hidden: false,
  activeElement: null,
  getElementById: (id) => elementosPorId[id],
  querySelector: (sel) => (sel.includes("token-sesion") ? metaToken : tablaElemento),
  querySelectorAll: () => botonesBase,
  createElement: () => crearElemento(""),
  addEventListener: (t, fn) => { listeners["doc:" + t] = fn; },
};
global.window = {
  location: { host: "127.0.0.1:8790" },
  addEventListener: (t, fn) => { listeners["win:" + t] = fn; },
};
global.WebSocket = class FakeWS {
  static OPEN = 1;
  constructor(url) { this.url = url; this.readyState = 1; this.enviados = []; sockets.push(this); }
  send(datos) { this.enviados.push(JSON.parse(datos)); }
  close() { this.readyState = 3; }
};
global.Blob = class {};
let resolverFetchActual = null;
global.fetch = (ruta, opciones) => {
  peticiones.push({ ruta, opciones });
  return new Promise((resolve) => {
    resolverFetchActual = () => resolve({ ok: true, json: async () => ({ aceptada: true }) });
  });
};
global.setInterval = () => 1;
global.clearInterval = () => {};
global.setTimeout = () => 1;
global.clearTimeout = () => {};

__CODIGO_PANEL__

const wsControl = sockets[0];
const estadoBase = {
  fase: "listo", mensaje: "", segundos_episodio: 0, fotogramas_episodio: 0, fps_real: 30,
  fotogramas_repetidos_pct: 0, antiguedad_imagen_ms: 10, diferencia_maxima_grados: 1,
  articulacion_mas_lejana: "gripper", episodios_guardados: 0, conteo: {}, ultimo_episodio: null,
};
aplicarModoAdmin({ activo: true, pin_creado: true });
cambiarPestana("agarre");
wsControl.onmessage({ data: JSON.stringify({ tipo: "sesion", cliente_id: "c1", estado: estadoBase, admin: { activo: true, pin_creado: true } }) });

function tecla(code, extras = {}) {
  let prevenido = false;
  const ev = { code, key: extras.key || code, repeat: false, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...extras, preventDefault() { prevenido = true; } };
  listeners["win:keydown"](ev);
  return prevenido;
}

// 1. Modificadores ignorados y paran la base
tecla("KeyW");
assert.strictEqual(wsControl.enviados.length, 1);
assert.strictEqual(wsControl.enviados[0].avance, 1);
tecla("KeyW", { ctrlKey: true });
assert.strictEqual(wsControl.enviados.length, 2);
assert.strictEqual(wsControl.enviados[1].avance, 0);
tecla("KeyP", { ctrlKey: true });
assert.strictEqual(peticiones.length, 0);

// 1b. Botones de direccion: solo boton principal, puntero primario y sin modificadores
const botonW = botonesBase[0];
const enviadosAntes = wsControl.enviados.length;
botonW.listeners.pointerdown({ isPrimary: true, button: 2, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, preventDefault() {} });
botonW.listeners.pointerdown({ isPrimary: false, button: 0, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, preventDefault() {} });
botonW.listeners.pointerdown({ isPrimary: true, button: 0, ctrlKey: true, altKey: false, metaKey: false, shiftKey: false, preventDefault() {} });
assert.strictEqual(wsControl.enviados.length, enviadosAntes);
botonW.listeners.pointerdown({ isPrimary: true, button: 0, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, preventDefault() {} });
assert.strictEqual(wsControl.enviados.length, enviadosAntes + 1);
assert.strictEqual(wsControl.enviados[wsControl.enviados.length - 1].avance, 1);
botonW.listeners.pointerup({});

// 2. Space/Enter siempre preventDefault incluso con repeat
assert.strictEqual(tecla("Space", { repeat: true }), true);
assert.strictEqual(tecla("Enter", { repeat: true }), true);
assert.strictEqual(peticiones.length, 0);

// 3. Una sola accion pendiente a la vez + ignorar respuesta de conexion anterior
tecla("Space");
assert.strictEqual(peticiones.length, 1);
assert.strictEqual(peticiones[0].ruta, "/api/empezar");
tecla("KeyP");
assert.strictEqual(peticiones.length, 1);
const resolverViejo = resolverFetchActual;
wsControl.onclose({ code: 1006 });
resolverViejo();

// Reconexion en grabando: doble RETROCESO requerido en < 2 s
const wsNuevo = sockets[sockets.length - 1];
wsControl.onmessage({ data: JSON.stringify({ tipo: "sesion", cliente_id: "c2", estado: { ...estadoBase, fase: "grabando" } }) });
// Forzar reconexion directa con conectarControl
conectarControl();
const wsActivo = sockets[sockets.length - 1];
wsActivo.onmessage({ data: JSON.stringify({ tipo: "sesion", cliente_id: "c2", estado: { ...estadoBase, fase: "grabando" } }) });

tecla("Backspace");
assert.strictEqual(peticiones.length, 1);
assert.strictEqual(elementosPorId["aviso-error-accion"].textContent, "Pulsa otra vez para descartar");
tiempoActual += 2500;
tecla("Backspace");
assert.strictEqual(peticiones.length, 1);
tiempoActual += 500;
tecla("Backspace");
assert.strictEqual(peticiones.length, 2);
assert.strictEqual(peticiones[1].ruta, "/api/descartar");

// 4. Ficha bloqueada en grabando
assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);
assert.strictEqual(elementosPorId["contenedor-tamanos"].children[0].disabled, true);

// 5. La pieza elegida no cambia al guardar; al abrir se recupera la de la ultima demo
function recibir(cambios) {
  wsActivo.onmessage({ data: JSON.stringify({ tipo: "estado", estado: { ...estadoBase, ...cambios } }) });
}
const pieza = () => [aplicacion.tamanoSeleccionado, aplicacion.colorSeleccionado];
const conteoMorado = { "2x4": { morado: 1 } };
recibir({ fase: "listo" });
seleccionarPieza("2x4", "morado");
recibir({ fase: "grabando" });
seleccionarPieza("2x2", "azul");
assert.deepStrictEqual(pieza(), ["2x4", "morado"]);
recibir({ episodios_guardados: 1, conteo: conteoMorado, ultimo_episodio: { indice: 0, tamano: "2x4", color: "morado", segundos: 9 } });
assert.deepStrictEqual(pieza(), ["2x4", "morado"]);
aplicacion.piezaRecuperada = false;
recibir({ episodios_guardados: 2, conteo: conteoMorado, ultimo_episodio: { indice: 1, tamano: "2x6", color: "naranja", segundos: 9 } });
assert.deepStrictEqual(pieza(), ["2x6", "naranja"]);

// 6. Solo piezas que existen: al cambiar a un tamano sin ese color hay que elegir otro
recibir({ fase: "listo" });
aplicacion.accionEnCurso = false;
seleccionarPieza("2x4", "naranja");
assert.deepStrictEqual(pieza(), ["2x4", null]);
const peticionesAntes = peticiones.length;
tecla("Space");
assert.strictEqual(peticiones.length, peticionesAntes);
assert.ok(elementosPorId["aviso-error-accion"].textContent.includes("Elige el color"));
seleccionarPieza("2x4", "blanco");
tecla("Space");
assert.strictEqual(peticiones.length, peticionesAntes + 1);
assert.strictEqual(JSON.parse(peticiones[peticionesAntes].opciones.body).color, "blanco");
assert.strictEqual(OBJETIVO_TOTAL, 72);
console.log("JS_OK");
""".replace("__CODIGO_PANEL__", codigo_panel)

        resultado = subprocess.run(
            ["node", "-e", banco_pruebas],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(
            resultado.returncode,
            0,
            f"STDERR:\n{resultado.stderr}\nSTDOUT:\n{resultado.stdout}",
        )
        self.assertIn("JS_OK", resultado.stdout)

    def test_rutas_configuracion_y_voz_integradas(self) -> None:
        motor = MotorEspia()
        configuracion = ConfiguracionServidor(puerto=8790, token="tok-integracion")
        aplicacion = crear_aplicacion(motor, configuracion)
        opciones = {"use_uvloop": find_spec("uvloop") is not None}
        with TestClient(aplicacion, backend_options=opciones) as cliente:
            js_conf = cliente.get(
                "/configuracion_panel.js",
                headers={"host": "127.0.0.1:8790"},
            )
            self.assertEqual(js_conf.status_code, 200)
            self.assertIn("montarConfiguracion", js_conf.text)

            js_voz = cliente.get(
                "/voz_panel.js",
                headers={"host": "127.0.0.1:8790"},
            )
            self.assertEqual(js_voz.status_code, 200)
            self.assertIn("montarVoz", js_voz.text)

            sin_token = cliente.post(
                "/api/configuracion/ia/listar",
                headers={
                    "host": "127.0.0.1:8790",
                    "origin": "http://127.0.0.1:8790",
                },
            )
            self.assertEqual(sin_token.status_code, 403)

            with cliente.websocket_connect(
                "/ws/control?token=tok-integracion",
                headers={
                    "host": "127.0.0.1:8790",
                    "origin": "http://127.0.0.1:8790",
                },
            ) as websocket:
                sesion = websocket.receive_json()
                cabeceras = {
                    "host": "127.0.0.1:8790",
                    "origin": "http://127.0.0.1:8790",
                    "x-token-sesion": "tok-integracion",
                    "x-cliente-id": sesion["cliente_id"],
                }
                estado_voz = cliente.post("/api/voz/estado", headers=cabeceras)
                self.assertEqual(estado_voz.status_code, 200)
                self.assertIn("disponible", estado_voz.json())

                parar = cliente.post("/api/base/parar", headers=cabeceras, json={})
                self.assertEqual(parar.status_code, 200)


class RegistroOrdenesTest(unittest.TestCase):
    def test_anota_lo_que_recibio_y_contesto_la_ia(self) -> None:
        respuesta = {"accion": "ninguna", "pasos": [], "motivo": "No veo piezas."}
        situacion = {"casilla": "G7"}
        with (
            TemporaryDirectory() as carpeta,
            patch(
                "grabacion_servidor.RUTA_ORDENES", Path(carpeta) / "lekiwi" / "o.jsonl"
            ) as ruta,
            patch("grabacion_servidor.describir_situacion", return_value=situacion),
            patch("configuracion_ia.conexion_activa", return_value={"modelo": "m"}),
            patch("interprete_ia.interpretar_con_ia", return_value=respuesta),
        ):
            contexto = Mock()
            contexto.tripode.resumen_ruedas.return_value = {"escala_giro": 1.1}
            interpretar = _crear_interprete_ia(contexto)
            self.assertEqual(interpretar("¿qué ves?"), respuesta)
            contexto.tripode = None
            interpretar("ve a G7")
            lineas = [json.loads(linea) for linea in ruta.read_text().splitlines()]
        self.assertEqual([linea["texto"] for linea in lineas], ["¿qué ves?", "ve a G7"])
        self.assertEqual(lineas[0]["situacion"], situacion)
        self.assertEqual(lineas[0]["respuesta"], respuesta)
        ruedas = [linea["ruedas"] for linea in lineas]
        self.assertEqual(ruedas, [{"escala_giro": 1.1}, None])
        self.assertGreaterEqual(lineas[0]["segundos"], 0)

    def test_anota_tambien_cuando_la_ia_no_contesta(self) -> None:
        error = ErrorInterprete("La IA ha tardado demasiado en responder.")
        with (
            TemporaryDirectory() as carpeta,
            patch("grabacion_servidor.RUTA_ORDENES", Path(carpeta) / "o.jsonl") as ruta,
            patch("grabacion_servidor.describir_situacion", return_value={}),
            patch("configuracion_ia.conexion_activa", return_value={"modelo": "m"}),
            patch("interprete_ia.interpretar_con_ia", side_effect=error),
        ):
            with self.assertRaises(ErrorInterprete):
                _crear_interprete_ia(Mock())("ve a G7")
            linea = json.loads(ruta.read_text())
        self.assertEqual((linea["texto"], linea["error"]), ("ve a G7", str(error)))
        self.assertIn("segundos", linea)


class ModoAdminServidorTest(unittest.TestCase):
    def setUp(self) -> None:
        calculada = _malla_real()
        self.tripode = Mock(spec=Tripode)
        self.tripode.piezas.return_value = ()
        self.tripode.estado.return_value = {"malla_vigente": True, "grabando": False}
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(), calculada, Postura(60, 60, 0)
        )
        self.ajustes = ConfiguracionServidor(
            token=TOKEN_PRUEBA,
            crear_brazo=BrazoEspia,
        )

    def test_arranca_en_usuario_y_bloquea_todas_las_rutas_admin_con_403(self) -> None:
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, control):
            estado = _mensaje_control(control, "estado")
            self.assertEqual(estado["admin"], {"activo": False, "pin_creado": False})
            for ruta in RUTAS_SOLO_ADMIN:
                with self.subTest(ruta=ruta):
                    respuesta = _salida(cliente, ruta, ETIQUETAS)
                    self.assertEqual(respuesta.status_code, HTTP_PROHIBIDO)
                    self.assertIn("modo admin", respuesta.json()["error"])
            self.assertEqual(cliente.post("/api/activar").status_code, HTTP_OK)
            self.assertEqual(cliente.post("/api/pausar").status_code, HTTP_OK)
            self.assertEqual(
                cliente.post(RUTA_VELOCIDAD, json={"cm_s": 10}).status_code, HTTP_OK
            )
            self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
            self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
            self.assertEqual(cliente.post("/api/voz/estado").status_code, HTTP_OK)

    def test_rutas_admin_exigen_cabeceras_token_y_cliente(self) -> None:
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, _):
            for ruta in (RUTA_ADMIN_ENTRAR, RUTA_ADMIN_SALIR):
                for cabecera, esperado in (
                    ("Host", HTTP_PROHIBIDO),
                    ("Origin", HTTP_PROHIBIDO),
                    (CABECERA_TOKEN, HTTP_PROHIBIDO),
                    (CABECERA_CLIENTE, HTTP_CONFLICTO),
                ):
                    respuesta = cliente.post(
                        ruta, headers={cabecera: "otro"}, json={"pin": PIN_PRUEBA}
                    )
                    self.assertEqual(respuesta.status_code, esperado)

    def test_entrar_salir_recordar_bloqueo_y_usar_leader(self) -> None:
        class MotorConLeader(MotorEspia):
            def __init__(self) -> None:
                super().__init__()
                self.leader_estados: list[bool] = []

            def usar_leader(self, activo: bool) -> None:
                self.leader_estados.append(activo)

        with TemporaryDirectory() as carpeta:
            ruta_admin = Path(carpeta) / "admin.json"
            ajustes = replace(self.ajustes, ruta_admin=ruta_admin)
            motor = MotorConLeader()
            with _panel_yolo(self.tripode, ajustes, motor=motor) as (cliente, _):
                self.assertEqual(motor.leader_estados, [False])
                desajuste = cliente.post(
                    RUTA_ADMIN_ENTRAR,
                    json={"pin": "1234", "confirmacion": "9999", "recordar": False},
                )
                self.assertEqual(desajuste.status_code, HTTP_PETICION_INVALIDA)

                entrada = cliente.post(
                    RUTA_ADMIN_ENTRAR,
                    json={"pin": "1234", "confirmacion": "1234", "recordar": True},
                )
                self.assertEqual(entrada.status_code, HTTP_OK)
                self.assertEqual(
                    entrada.json(), {"admin": {"activo": True, "pin_creado": True}}
                )
                self.assertNotIn("1234", entrada.text)
                self.assertEqual(motor.leader_estados, [False, True])

            motor_reinicio = MotorConLeader()
            with _panel_yolo(self.tripode, ajustes, motor=motor_reinicio) as (
                cliente,
                control,
            ):
                self.assertEqual(motor_reinicio.leader_estados, [True])
                self.assertEqual(
                    _mensaje_control(control, "estado")["admin"],
                    {"activo": True, "pin_creado": True},
                )
                salida = cliente.post(RUTA_ADMIN_SALIR)
                self.assertEqual(salida.status_code, HTTP_OK)
                self.assertEqual(
                    salida.json(), {"admin": {"activo": False, "pin_creado": True}}
                )
                self.assertEqual(motor_reinicio.leader_estados, [True, False])

                for _ in range(5):
                    fallo = cliente.post(
                        RUTA_ADMIN_ENTRAR, json={"pin": "0000", "recordar": False}
                    )
                    self.assertEqual(fallo.status_code, HTTP_PROHIBIDO)
                bloqueado = cliente.post(
                    RUTA_ADMIN_ENTRAR, json={"pin": "1234", "recordar": False}
                )
                self.assertEqual(bloqueado.status_code, HTTP_DEMASIADAS_PETICIONES)

    def test_no_se_puede_salir_a_mitad_de_demo_yolo_o_gesto(self) -> None:
        with _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, _):
            contexto = cliente.app.state.contexto
            for fase in ("grabando", "revision", "guardando"):
                contexto.motor.fase = fase
                respuesta = cliente.post(RUTA_ADMIN_SALIR)
                self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
                self.assertIn("demo", respuesta.json()["error"])
                self.assertTrue(contexto.admin.activo)
            contexto.motor.fase = "listo"

            self.tripode.estado.return_value = {"malla_vigente": True, "grabando": True}
            respuesta_yolo = cliente.post(RUTA_ADMIN_SALIR)
            self.assertEqual(respuesta_yolo.status_code, HTTP_CONFLICTO)
            self.assertIn("YOLO", respuesta_yolo.json()["error"])
            self.assertTrue(contexto.admin.activo)
            self.tripode.estado.return_value = {
                "malla_vigente": True,
                "grabando": False,
            }

            with patch.object(
                contexto.brazo,
                "panel",
                return_value={"ensenando": True, "moviendo": False},
            ):
                respuesta_gesto = cliente.post(RUTA_ADMIN_SALIR)
            self.assertEqual(respuesta_gesto.status_code, HTTP_CONFLICTO)
            self.assertIn("gesto", respuesta_gesto.json()["error"])
            self.assertTrue(contexto.admin.activo)

            self.assertEqual(cliente.post(RUTA_ADMIN_SALIR).status_code, HTTP_OK)
            self.assertFalse(contexto.admin.activo)

    def test_salir_vuelve_a_pi05_y_bloquea_con_409_si_no_puede_cambiar(self) -> None:
        class BrazoConModelo(BrazoEspia):
            def __init__(self, motor: MotorEspia) -> None:
                super().__init__(motor)
                self.modelo = "vla_jepa"
                self.fallo_modelo: Exception | None = None

            def cambiar_modelo(self, nombre: str) -> None:
                self.llamadas.append("modelo/" + nombre)
                if self.fallo_modelo is not None:
                    raise self.fallo_modelo
                self.modelo = nombre

            def panel(self) -> dict[str, Any]:
                datos = super().panel()
                datos["agarre"] = {"modelo": self.modelo, "motivo": None}
                return datos

        ajustes = replace(self.ajustes, crear_brazo=BrazoConModelo)
        with _panel_yolo(self.tripode, ajustes, admin=True) as (cliente, _):
            contexto = cliente.app.state.contexto
            contexto.brazo.modelo = "vla_jepa"
            contexto.brazo.llamadas.clear()

            self.assertEqual(_salida(cliente, RUTA_IR, CASILLA).status_code, HTTP_OK)
            en_marcha = cliente.post(RUTA_ADMIN_SALIR)
            self.assertEqual(en_marcha.status_code, HTTP_CONFLICTO)
            self.assertIn("Parar", en_marcha.json()["error"])
            self.assertTrue(contexto.admin.activo)
            self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)

            contexto.brazo.fallo_modelo = OrdenNoPermitida(
                "No he podido guardar el modelo en agarre.json."
            )
            fallo_archivo = cliente.post(RUTA_ADMIN_SALIR)
            self.assertEqual(fallo_archivo.status_code, HTTP_CONFLICTO)
            self.assertIn("agarre.json", fallo_archivo.json()["error"])
            self.assertTrue(contexto.admin.activo)
            contexto.brazo.fallo_modelo = None

            contexto.brazo.llamadas.clear()
            salida = cliente.post(RUTA_ADMIN_SALIR)
            self.assertEqual(salida.status_code, HTTP_OK)
            self.assertFalse(contexto.admin.activo)
            self.assertEqual(contexto.brazo.modelo, "pi05")
            self.assertEqual(contexto.brazo.llamadas, ["modelo/pi05"])

        with _panel_yolo(self.tripode, admin=True) as (cliente, _):
            self.assertIsNone(cliente.app.state.contexto.brazo)
            self.assertEqual(cliente.post(RUTA_ADMIN_SALIR).status_code, HTTP_OK)

    def test_arranque_sin_admin_activa_pi05_y_avisa_si_falla_sin_impedir_arranque(
        self,
    ) -> None:
        eventos: list[str] = []

        class MotorRastreado(MotorEspia):
            def iniciar(self) -> None:
                super().iniciar()
                eventos.append("iniciar")

        class BrazoArranque(BrazoEspia):
            fallo_inicio: Exception | None = None

            def __init__(self, motor: MotorEspia) -> None:
                super().__init__(motor)
                self.modelo = "vla_jepa"

            def cambiar_modelo(self, nombre: str) -> None:
                eventos.append("modelo:" + nombre)
                if self.fallo_inicio is not None:
                    raise self.fallo_inicio
                self.modelo = nombre

            def panel(self) -> dict[str, Any]:
                return {"agarre": {"modelo": self.modelo, "motivo": None}}

        ajustes = replace(self.ajustes, gestionar_motor=True, crear_brazo=BrazoArranque)
        with _panel_yolo(self.tripode, ajustes, motor=MotorRastreado()) as (cliente, _):
            self.assertEqual(eventos, ["iniciar", "modelo:pi05"])
            self.assertEqual(cliente.app.state.contexto.brazo.modelo, "pi05")

        eventos.clear()
        BrazoArranque.fallo_inicio = OrdenNoPermitida(
            "No he podido guardar el modelo en agarre.json."
        )
        try:
            with (
                patch("sys.stderr") as stderr_falso,
                _panel_yolo(self.tripode, ajustes, motor=MotorRastreado()) as (
                    cliente,
                    _,
                ),
            ):
                self.assertEqual(eventos, ["iniciar", "modelo:pi05"])
                self.assertFalse(cliente.app.state.contexto.admin.activo)
                escrito = "".join(
                    llamada.args[0] for llamada in stderr_falso.write.call_args_list
                )
                self.assertIn("agarre.json", escrito)
        finally:
            BrazoArranque.fallo_inicio = None

        with TemporaryDirectory() as carpeta:
            ruta_admin = Path(carpeta) / "admin.json"
            ajustes_recordar = replace(ajustes, ruta_admin=ruta_admin)
            with _panel_yolo(
                self.tripode, ajustes_recordar, motor=MotorRastreado()
            ) as (cliente, _):
                self.assertEqual(
                    cliente.post(
                        RUTA_ADMIN_ENTRAR, json={"pin": PIN_PRUEBA, "recordar": True}
                    ).status_code,
                    HTTP_OK,
                )
            eventos.clear()
            with _panel_yolo(
                self.tripode, ajustes_recordar, motor=MotorRastreado()
            ) as (cliente, _):
                self.assertTrue(cliente.app.state.contexto.admin.activo)
                self.assertEqual(eventos, ["iniciar"])
                self.assertEqual(cliente.app.state.contexto.brazo.modelo, "vla_jepa")

    def test_error_escritura_admin_devuelve_409_al_entrar_y_aviso_al_salir(
        self,
    ) -> None:
        with _panel_yolo(self.tripode, self.ajustes) as (cliente, _):
            with patch(
                "modo_admin._escribir_archivo_atomico",
                side_effect=OSError("disco lleno"),
            ):
                fallo_entrar = cliente.post(
                    RUTA_ADMIN_ENTRAR, json={"pin": PIN_PRUEBA, "recordar": True}
                )
            self.assertEqual(fallo_entrar.status_code, HTTP_CONFLICTO)
            self.assertIn("No se pudo guardar", fallo_entrar.json()["error"])
            self.assertFalse(cliente.app.state.contexto.admin.activo)

            self.assertEqual(
                cliente.post(
                    RUTA_ADMIN_ENTRAR, json={"pin": PIN_PRUEBA, "recordar": True}
                ).status_code,
                HTTP_OK,
            )
            with patch(
                "modo_admin._escribir_archivo_atomico",
                side_effect=OSError("solo lectura"),
            ):
                salida = cliente.post(RUTA_ADMIN_SALIR)
            self.assertEqual(salida.status_code, HTTP_OK)
            self.assertEqual(
                salida.json()["admin"], {"activo": False, "pin_creado": True}
            )
            self.assertIn("próximo arranque", salida.json().get("aviso", ""))
            self.assertFalse(cliente.app.state.contexto.admin.activo)


class ModelosYDemosTest(unittest.TestCase):
    def setUp(self) -> None:
        self._carpeta = TemporaryDirectory()
        self.addCleanup(self._carpeta.cleanup)
        self.base = Path(self._carpeta.name)
        calculada = _malla_real()
        self.tripode = Mock(spec=Tripode)
        self.tripode.piezas.return_value = ()
        self.tripode.estado.return_value = {"malla_vigente": True, "grabando": False}
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(), calculada, Postura(60, 60, 0)
        )
        self.ruta_agarre = self.base / "agarre.json"
        self.carpeta_jepa = self.base / "vla_jepa_agarre"
        self.ajustes = ConfiguracionServidor(
            puerto=8790,
            token=TOKEN_PRUEBA,
            ruta_admin=self.base / "admin.json",
            crear_brazo=BrazoEspia,
        )

    def _escribir_agarre(self, direccion: str) -> None:
        self.ruta_agarre.write_text(
            json.dumps({"direccion": direccion, "modelo": "pi05"}), encoding="utf-8"
        )

    def _gestor_falso(self, tarea: str | None = None):
        class GestorFalso:
            def __init__(self) -> None:
                self.tarea = tarea
                self.llamadas: list[tuple[str, str]] = []
                self.error: Exception | None = None

            def ocupado(self) -> bool:
                return self.tarea is not None

            def estado(self) -> dict[str, Any]:
                return {
                    "elegido": "last",
                    "modelos": [{"id": "last", "nombre": "pi0.5 (el nuestro)"}],
                    "tarea": self.tarea,
                    "hecho": 3_200_000_000 if self.tarea == "añadiendo" else 0,
                    "total": 9_400_000_000 if self.tarea == "añadiendo" else 0,
                    "aviso": "",
                }

            def anadir(self, origen: str) -> None:
                if self.error:
                    raise self.error
                self.llamadas.append(("anadir", origen))

            def cambiar(self, identificador: str) -> None:
                if self.error:
                    raise self.error
                self.llamadas.append(("cambiar", identificador))

        return GestorFalso()

    def test_modelos_y_demos_solo_responden_en_modo_admin_y_validan_cabeceras(
        self,
    ) -> None:
        self._escribir_agarre("tcp/127.0.0.1:7447")
        with (
            patch.object(grabacion_servidor, "RUTA_AGARRE", self.ruta_agarre),
            patch.object(grabacion_servidor, "CARPETA_VLA_JEPA", self.carpeta_jepa),
            _panel_yolo(self.tripode, self.ajustes, admin=False) as (cliente, _),
        ):
            self.assertEqual(cliente.get("/api/modelos").status_code, HTTP_PROHIBIDO)
            for ruta, cuerpo in (
                ("/api/modelos/anadir", {"origen": "usuario/mi-agarre"}),
                ("/api/modelos/elegir", {"id": "last"}),
                ("/api/modelos/quitar", {"id": "1"}),
                ("/api/demos/abrir", {}),
            ):
                self.assertEqual(
                    _salida(cliente, ruta, cuerpo).status_code, HTTP_PROHIBIDO, ruta
                )

            self.assertEqual(
                cliente.post(RUTA_ADMIN_ENTRAR, json={"pin": PIN_PRUEBA}).status_code,
                HTTP_OK,
            )
            self.assertEqual(cliente.get("/api/modelos").status_code, HTTP_OK)
            self.assertEqual(
                cliente.get(
                    "/api/modelos", headers={"Origin": "http://mal"}
                ).status_code,
                HTTP_PROHIBIDO,
            )
            self.assertEqual(
                cliente.get(
                    "/api/modelos", headers={CABECERA_TOKEN: "mal"}
                ).status_code,
                HTTP_PROHIBIDO,
            )
            self.assertEqual(
                cliente.get(
                    "/api/modelos", headers={CABECERA_CLIENTE: "otro"}
                ).status_code,
                HTTP_CONFLICTO,
            )
            self.assertEqual(
                cliente.post(
                    "/api/modelos/anadir",
                    json={"origen": "usuario/mi-agarre", "version_base": 999},
                ).status_code,
                HTTP_CONFLICTO,
            )
            self.assertEqual(cliente.get("/modelos_panel.js").status_code, HTTP_OK)

    def test_modelos_propios_solo_en_local_y_vla_jepa_segun_equipo_y_carpeta(
        self,
    ) -> None:
        self._escribir_agarre("tcp/10.0.0.5:7447")
        with (
            patch.object(grabacion_servidor, "RUTA_AGARRE", self.ruta_agarre),
            patch.object(grabacion_servidor, "CARPETA_VLA_JEPA", self.carpeta_jepa),
            _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, _),
        ):
            contexto = cliente.app.state.contexto
            estado = cliente.get("/api/modelos").json()
            self.assertFalse(estado["disponible"])
            self.assertEqual(
                _salida(cliente, "/api/modelos/anadir", {"origen": "a/b"}).status_code,
                HTTP_CONFLICTO,
            )
            panel_con_agarre = {"agarre": {"modelo": "pi05", "motivo": None}}
            with patch.object(contexto.brazo, "panel", return_value=panel_con_agarre):
                self.assertTrue(contexto.panel_brazo()["agarre"]["vla_jepa"])
            self.assertEqual(
                cliente.post(RUTA_MODELO + "vla_jepa").status_code, HTTP_OK
            )

        self._escribir_agarre("tcp/127.0.0.1:7447")
        with (
            patch.object(grabacion_servidor, "RUTA_AGARRE", self.ruta_agarre),
            patch.object(grabacion_servidor, "CARPETA_VLA_JEPA", self.carpeta_jepa),
            _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, _),
        ):
            contexto = cliente.app.state.contexto
            self.assertTrue(cliente.get("/api/modelos").json()["disponible"])
            panel_con_agarre = {"agarre": {"modelo": "pi05", "motivo": None}}
            with patch.object(contexto.brazo, "panel", return_value=panel_con_agarre):
                self.assertFalse(contexto.panel_brazo()["agarre"]["vla_jepa"])
            self.assertEqual(
                cliente.post(RUTA_MODELO + "vla_jepa").status_code, HTTP_CONFLICTO
            )
            self.carpeta_jepa.mkdir()
            with patch.object(contexto.brazo, "panel", return_value=panel_con_agarre):
                self.assertTrue(contexto.panel_brazo()["agarre"]["vla_jepa"])
            self.assertEqual(
                cliente.post(RUTA_MODELO + "vla_jepa").status_code, HTTP_OK
            )

    def test_no_permite_anadir_ni_cambiar_con_viaje_o_grabacion_y_propaga_error_modelo(
        self,
    ) -> None:
        self._escribir_agarre("tcp/127.0.0.1:7447")
        with (
            patch.object(grabacion_servidor, "RUTA_AGARRE", self.ruta_agarre),
            _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, _),
        ):
            contexto = cliente.app.state.contexto
            gestor = self._gestor_falso()
            contexto.modelos = gestor
            viaje_activo = {**contexto.navegacion.estado(), "activo": True}
            with patch.object(contexto.navegacion, "estado", return_value=viaje_activo):
                self.assertEqual(
                    _salida(
                        cliente, "/api/modelos/anadir", {"origen": "a/b"}
                    ).status_code,
                    HTTP_CONFLICTO,
                )
                self.assertEqual(
                    _salida(cliente, "/api/modelos/elegir", {"id": "last"}).status_code,
                    HTTP_CONFLICTO,
                )
            self.assertEqual(gestor.llamadas, [])

            contexto.motor.fase = "grabando"
            self.assertEqual(
                _salida(cliente, "/api/modelos/anadir", {"origen": "a/b"}).status_code,
                HTTP_CONFLICTO,
            )
            contexto.motor.fase = "listo"

            self.assertEqual(
                _salida(cliente, "/api/modelos/anadir", {"origen": "a/b"}).status_code,
                HTTP_OK,
            )
            self.assertEqual(
                _salida(cliente, "/api/modelos/elegir", {"id": "last"}).status_code,
                HTTP_OK,
            )
            self.assertEqual(gestor.llamadas, [("anadir", "a/b"), ("cambiar", "last")])
            with patch("modelos_agarre.quitar") as quitar:
                self.assertEqual(
                    _salida(cliente, "/api/modelos/quitar", {"id": "123"}).status_code,
                    HTTP_OK,
                )
                quitar.assert_called_once_with("123")

            gestor.error = grabacion_servidor.modelos_agarre.ErrorModelo(
                "Escríbelo así: usuario/nombre-del-modelo."
            )
            error = _salida(cliente, "/api/modelos/anadir", {"origen": "mal"})
            self.assertEqual(error.status_code, HTTP_CONFLICTO)
            self.assertEqual(
                error.json()["error"], "Escríbelo así: usuario/nombre-del-modelo."
            )

    def test_ocupado_bloquea_viaje_recogida_y_grabacion_pero_permite_parar_y_reposo(
        self,
    ) -> None:
        self._escribir_agarre("tcp/127.0.0.1:7447")
        with (
            patch.object(grabacion_servidor, "RUTA_AGARRE", self.ruta_agarre),
            _panel_yolo(self.tripode, self.ajustes, admin=True) as (cliente, control),
        ):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"
            for tarea, palabra in (("añadiendo", "wifi"), ("cambiando", "agarre")):
                contexto.modelos = self._gestor_falso(tarea=tarea)
                for ruta, cuerpo in (
                    (RUTA_IR, CASILLA),
                    (RUTA_PLAN, {"pasos": [GIRO]}),
                    (RUTA_SOLTAR, {}),
                ):
                    respuesta = _salida(cliente, ruta, cuerpo)
                    self.assertEqual(
                        respuesta.status_code, HTTP_CONFLICTO, (tarea, ruta)
                    )
                    self.assertIn(palabra, respuesta.json()["error"].lower())

                demo = cliente.post(
                    "/api/empezar",
                    json={"tamano": "2x2", "color": "azul", "lugar": "malla"},
                )
                self.assertEqual(demo.status_code, HTTP_CONFLICTO)
                self.assertIn(palabra, demo.json()["error"].lower())

                yolo = cliente.post(RUTA_GRABAR, json=ETIQUETAS)
                self.assertEqual(yolo.status_code, HTTP_CONFLICTO)
                self.assertIn(palabra, yolo.json()["error"].lower())

                self.assertEqual(_salida(cliente, RUTA_REPOSO).status_code, HTTP_OK)
                self.assertEqual(cliente.post(RUTA_PARAR_VIAJE).status_code, HTTP_OK)
                self.assertEqual(cliente.post(RUTA_PLEGAR).status_code, HTTP_OK)
                contexto.motor.fase = "listo"
                self.assertEqual(cliente.post("/api/pausar").status_code, HTTP_OK)
                contexto.motor.fase = "listo"

            estado_ws = _mensaje_control(control, "estado")
            self.assertIn("agarre", estado_ws.get("modelos_ocupado", "").lower())

    def test_abrir_carpeta_demos_avisa_si_no_existe_y_usa_xdg_open_si_existe(
        self,
    ) -> None:
        carpeta = self.base / "mis_demos"

        class MotorConCarpeta(MotorEspia):
            def estado(self) -> dict[str, Any]:
                return {**super().estado(), "carpeta_dataset": str(carpeta)}

        with (
            _panel_yolo(
                self.tripode, self.ajustes, motor=MotorConCarpeta(), admin=True
            ) as (cliente, _),
            patch("grabacion_servidor.subprocess.Popen") as popen,
        ):
            sin_demos = _salida(cliente, "/api/demos/abrir")
            self.assertEqual(sin_demos.status_code, HTTP_CONFLICTO)
            self.assertEqual(
                sin_demos.json()["error"], "Todavía no has grabado ninguna demo."
            )
            popen.assert_not_called()

            carpeta.mkdir()
            ok = _salida(cliente, "/api/demos/abrir")
            self.assertEqual(ok.status_code, HTTP_OK)
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0], ["xdg-open", str(carpeta)])


class PuestaEnMarchaDemosEInformeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._carpeta = TemporaryDirectory()
        self.addCleanup(self._carpeta.cleanup)
        self.base = Path(self._carpeta.name)
        self.calculada = _malla_real()
        self.esquinas_robot = self.calculada.a_pixel(
            [
                [65.5, 65.5, 9.0],
                [65.5, 54.5, 9.0],
                [54.5, 54.5, 9.0],
                [54.5, 65.5, 9.0],
            ]
        )
        self.tripode = Mock(spec=Tripode)
        self.tripode.piezas.return_value = ()
        self.tripode.estado.return_value = {
            "disponible": True,
            "malla_vigente": True,
            "malla": {"estado": "vigente", "referencias": 4, "mensaje": None},
            "grabando": False,
        }
        self.tripode.lectura_navegacion.side_effect = lambda: LecturaNavegacion(
            time.monotonic(),
            self.calculada,
            Postura(60, 60, 0),
            esquinas_robot=self.esquinas_robot,
        )
        self.ruta_hoja = self.base / "hoja_robot.json"
        self.canal = self.base / "canal_robot"
        self.canal.mkdir()
        self.ajustes = ConfiguracionServidor(
            puerto=8790,
            token=TOKEN_PRUEBA,
            ruta_admin=self.base / "admin.json",
            crear_brazo=BrazoEspia,
            canal=self.canal,
            ruta_hoja=self.ruta_hoja,
        )

    def test_demos_rechaza_sin_admin_y_valida_cabeceras(self) -> None:
        with _panel_yolo(self.tripode, self.ajustes, admin=False) as (cliente, _):
            self.assertEqual(cliente.get("/api/demos").status_code, HTTP_PROHIBIDO)
            for ruta, cuerpo in (
                ("/api/demos/borrar", {"numero": 0}),
                ("/api/demos/deshacer", {}),
                ("/api/demos/nuevo", {}),
                ("/api/demos/volver", {"nombre": "agarre_lego_20261230-100000"}),
            ):
                self.assertEqual(
                    cliente.post(ruta, json=cuerpo).status_code, HTTP_PROHIBIDO, ruta
                )
            self.assertEqual(
                cliente.get("/puesta_en_marcha_panel.js").status_code, HTTP_OK
            )
            self.assertEqual(cliente.get("/demos_panel.js").status_code, HTTP_OK)

    def test_demos_usa_cambiar_demos_propaga_errores_y_no_bloquea_latido(self) -> None:
        en_curso = threading.Event()
        soltar = threading.Event()
        llamadas: list[str] = []

        class ErrorDemosFalso(Exception):
            pass

        class MotorConDemos(MotorEspia):
            def cambiar_demos(self, cambiar):
                llamadas.append("cambiar_demos")
                en_curso.set()
                soltar.wait(timeout=10.0)
                cambiar()

        demos_falso = SimpleNamespace(
            ErrorDemos=ErrorDemosFalso,
            listar=Mock(
                return_value=[
                    {
                        "numero": 0,
                        "pieza": "2x2",
                        "color": "azul",
                        "lugar": "malla",
                        "segundos": 4.2,
                    }
                ]
            ),
            listar_apartados=Mock(
                return_value=[{"nombre": "agarre_lego_20261230-100000", "demos": 3}]
            ),
            puede_deshacer=Mock(return_value=True),
            borrar=Mock(return_value=None),
            deshacer_borrado=Mock(return_value=None),
            empezar_nuevo=Mock(return_value="agarre_lego_20261230-120000"),
            volver_a=Mock(return_value="agarre_lego_20261230-120500"),
        )
        ajustes_latido = replace(
            self.ajustes, tiempo_sin_latido=2.0, tiempo_sin_latido_viaje=2.0
        )
        motor = MotorConDemos()
        motor.fase = "listo"
        with (
            patch.object(grabacion_servidor, "demos", demos_falso),
            _panel_yolo(self.tripode, ajustes_latido, motor=motor, admin=True) as (
                cliente,
                control,
            ),
        ):
            listado = cliente.get("/api/demos")
            self.assertEqual(listado.status_code, HTTP_OK)
            self.assertEqual(listado.json()["puede_deshacer"], True)
            self.assertEqual(llamadas, [])

            respuestas: list[Any] = []
            hilo = threading.Thread(
                target=lambda: respuestas.append(
                    cliente.post("/api/demos/borrar", json={"numero": 0})
                )
            )
            hilo.start()
            self.assertTrue(en_curso.wait(timeout=5.0))

            # El bucle asyncio y el latido siguen vivos mientras cambiar_demos tarda.
            for _ in range(12):
                control.send_json({"tipo": "latido"})
                time.sleep(0.2)
            # Los primeros estados sin leer pueden ser de antes del borrado.
            self.assertTrue(
                any(
                    _mensaje_control(control, "estado").get("demos_ocupado")
                    for _ in range(100)
                )
            )
            self.assertEqual(
                cliente.post(
                    "/api/empezar",
                    json={"tamano": "2x2", "color": "azul", "lugar": "malla"},
                ).status_code,
                HTTP_CONFLICTO,
            )
            self.assertEqual(cliente.post(RUTA_ADMIN_SALIR).status_code, HTTP_CONFLICTO)

            soltar.set()
            hilo.join(timeout=5.0)
            self.assertEqual(respuestas[0].status_code, HTTP_OK)
            self.assertEqual(llamadas, ["cambiar_demos"])
            demos_falso.borrar.assert_called_once_with(0, Path("/tmp/prueba"))

            motor.fase = "grabando"
            self.assertEqual(
                cliente.post("/api/demos/nuevo").status_code, HTTP_CONFLICTO
            )
            motor.fase = "listo"

            demos_falso.deshacer_borrado.side_effect = ErrorDemosFalso(
                "No hay ningún borrado que deshacer."
            )
            fallo_demos = cliente.post("/api/demos/deshacer")
            self.assertEqual(fallo_demos.status_code, HTTP_CONFLICTO)
            self.assertEqual(
                fallo_demos.json()["error"], "No hay ningún borrado que deshacer."
            )

            motor.cambiar_demos = Mock(
                side_effect=OrdenNoPermitida("No se puede hacer eso en fase grabando.")
            )
            fallo_motor = cliente.post("/api/demos/nuevo")
            self.assertEqual(fallo_motor.status_code, HTTP_CONFLICTO)
            self.assertEqual(
                fallo_motor.json()["error"], "No se puede hacer eso en fase grabando."
            )

    def test_aprendizaje_rechaza_viaje_grabacion_y_cambio_de_modelo(self) -> None:
        with _panel_yolo(self.tripode, self.ajustes, admin=False) as (cliente, _):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"

            contexto.navegacion._viaje = SimpleNamespace(casilla="G11", progreso=None)
            self.assertEqual(
                _salida(cliente, "/api/hoja/aprender").status_code, HTTP_CONFLICTO
            )
            contexto.navegacion._viaje = None

            contexto.motor.fase = "grabando"
            self.assertEqual(
                _salida(cliente, "/api/hoja/aprender").status_code, HTTP_CONFLICTO
            )
            contexto.motor.fase = "listo"

            self.tripode.estado.return_value = {
                **self.tripode.estado.return_value,
                "grabando": True,
            }
            self.assertEqual(
                _salida(cliente, "/api/hoja/aprender").status_code, HTTP_CONFLICTO
            )
            self.tripode.estado.return_value = {
                **self.tripode.estado.return_value,
                "grabando": False,
            }

            with patch.object(
                contexto, "motivo_modelos_ocupado", return_value="Cambiando modelo."
            ):
                respuesta = _salida(cliente, "/api/hoja/aprender")
                self.assertEqual(respuesta.status_code, HTTP_CONFLICTO)
                self.assertEqual(respuesta.json()["error"], "Cambiando modelo.")

    def test_parar_pausar_y_cierre_detienen_aprendizaje_calculando_sin_cerrojo(
        self,
    ) -> None:
        calculando = threading.Event()
        liberar_calculo = threading.Event()

        def _evaluar_lento(_lecturas, _forma_actual):
            calculando.set()
            liberar_calculo.wait(timeout=2.0)
            return SimpleNamespace(
                forma=grabacion_servidor.hoja_robot.FormaHoja((9.0, 9.0, 9.0, 9.0))
            ), "Hecho"

        with (
            patch("aprender_hoja.evaluar_aprendizaje", side_effect=_evaluar_lento),
            _panel_yolo(self.tripode, self.ajustes, admin=False) as (cliente, _),
        ):
            contexto = cliente.app.state.contexto
            contexto.motor.fase = "listo"

            def _simular_giro_terminado(_pasos):
                contexto.navegacion._mensaje = "Hecho."

            with patch.object(
                contexto.navegacion, "ejecutar", side_effect=_simular_giro_terminado
            ):
                inicio = _salida(cliente, "/api/hoja/aprender")
                self.assertEqual(inicio.status_code, HTTP_OK)
                self.assertTrue(calculando.wait(timeout=2.0))
                self.assertEqual(contexto.hoja.estado()["fase"], "calculando")

                # Parar en otro hilo no bloquea consultas de estado con ningún cerrojo.
                hilo_parar = threading.Thread(
                    target=contexto.parar_viaje,
                    args=("Detenido en cálculo.",),
                )
                hilo_parar.start()
                limite = time.monotonic() + 1.0
                while contexto.hoja.estado()["activo"]:
                    self.assertLess(time.monotonic(), limite)
                    time.sleep(0.01)
                self.assertEqual(contexto.hoja.estado()["fase"], "detenido")
                liberar_calculo.set()
                hilo_parar.join(timeout=2.0)
                self.assertFalse(self.ruta_hoja.exists())

                calculando.clear()
                liberar_calculo.clear()
                self.assertEqual(
                    _salida(cliente, "/api/hoja/aprender").status_code, HTTP_OK
                )
                self.assertTrue(calculando.wait(timeout=2.0))
                respuestas_pausa: list[Any] = []
                hilo_pausa = threading.Thread(
                    target=lambda: respuestas_pausa.append(cliente.post("/api/pausar"))
                )
                hilo_pausa.start()
                limite = time.monotonic() + 1.0
                while contexto.hoja.estado()["activo"]:
                    self.assertLess(time.monotonic(), limite)
                    time.sleep(0.01)
                self.assertEqual(contexto.hoja.estado()["fase"], "detenido")
                liberar_calculo.set()
                hilo_pausa.join(timeout=2.0)
                self.assertEqual(respuestas_pausa[0].status_code, HTTP_OK)
                self.assertFalse(self.ruta_hoja.exists())

        # Al salir del contexto lifespan se llama a parar() en el cierre.
        with _panel_yolo(self.tripode, self.ajustes, admin=False) as (cliente, _):
            parar_cierre = Mock(wraps=cliente.app.state.contexto.hoja.parar)
            cliente.app.state.contexto.hoja.parar = parar_cierre
        self.assertGreaterEqual(parar_cierre.call_count, 1)

    def test_informe_usa_canal_sin_admin_y_version_prefiere_instalado(self) -> None:
        raiz_falsa = self.base / "repo"
        raiz_falsa.mkdir()
        (raiz_falsa / "VERSION").write_text("2026.12.30\n", encoding="utf-8")
        self.assertEqual(
            grabacion_servidor._leer_version_instalada(raiz_falsa), "2026.12.30"
        )
        (raiz_falsa / ".instalado").write_text("2027.01.02\n", encoding="utf-8")
        self.assertEqual(
            grabacion_servidor._leer_version_instalada(raiz_falsa), "2027.01.02"
        )

        capturadas: list[Any] = []

        def _generar_falso(ajustes):
            capturadas.append(ajustes)
            return "Informe de prueba\n"

        with (
            patch.object(grabacion_servidor, "RAIZ_REPO", raiz_falsa),
            patch("informe.generar_informe", side_effect=_generar_falso),
            _panel_yolo(self.tripode, self.ajustes, admin=False) as (cliente, _),
        ):
            self.assertEqual(cliente.app.state.contexto.version_instalada, "2027.01.02")
            respuesta = cliente.post("/api/configuracion/informe", json={})
            self.assertEqual(respuesta.status_code, HTTP_OK)
            self.assertEqual(respuesta.json(), {"informe": "Informe de prueba\n"})
            self.assertEqual(len(capturadas), 1)
            self.assertEqual(capturadas[0].canal, self.canal)
            self.assertEqual(
                cliente.post(
                    "/api/configuracion/informe",
                    headers={CABECERA_TOKEN: "invalido"},
                    json={},
                ).status_code,
                HTTP_PROHIBIDO,
            )


if __name__ == "__main__":
    unittest.main()
