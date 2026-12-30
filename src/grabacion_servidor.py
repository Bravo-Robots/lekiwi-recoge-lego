from __future__ import annotations

import argparse
import asyncio
import json
import math
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

import aprender_hoja
import hoja_robot
import informe
import modelos_agarre
import registro_intentos
from malla_vista import casillas_proyectadas, pixel_de_postura
from modo_admin import RUTA_ARCHIVO_ADMIN, ErrorModoAdmin, ModoAdmin
from navegacion import Navegacion, ViajeRechazado
from plan_ordenes import validar_plan
from situacion_ia import describir_situacion
from tripode import (
    CARPETA_VIDEOS,
    LUCES,
    USOS,
    ConflictoVideo,
    Tripode,
    TripodeNoDisponible,
)
from velocimetro import Velocimetro

try:
    import demos
except Exception:  # noqa: BLE001
    demos = None  # type: ignore[assignment]

# --- Constantes ---

HOST_LOCAL = "127.0.0.1"
PUERTO_DEFECTO = 8790
CARPETA_DATASET_DEFECTO = Path.home() / "lekiwi-datasets" / "agarre_lego"
RUTA_ORDENES = Path.home() / ".local" / "state" / "lekiwi" / "ordenes.jsonl"
RAIZ_REPO = Path(__file__).resolve().parents[1]
ARCHIVO_INSTALADO = ".instalado"
ARCHIVO_VERSION = "VERSION"
RUTA_PANEL_HTML = Path(__file__).with_name("grabacion_panel.html")
RUTA_CONFIGURACION_JS = Path(__file__).with_name("configuracion_panel.js")
RUTA_VOZ_JS = Path(__file__).with_name("voz_panel.js")
RUTA_BRAZO_JS = Path(__file__).with_name("brazo_panel.js")
RUTA_MODELOS_JS = Path(__file__).with_name("modelos_panel.js")
RUTA_PUESTA_EN_MARCHA_JS = Path(__file__).with_name("puesta_en_marcha_panel.js")
RUTA_DEMOS_JS = Path(__file__).with_name("demos_panel.js")
RUTA_AGARRE = Path.home() / ".config" / "lekiwi" / "agarre.json"
CARPETA_VLA_JEPA = Path.home() / "agarre_lego_gx10" / "outputs" / "vla_jepa_agarre"
MARCADOR_TOKEN = "__TOKEN_SESION__"

# La demo debe funcionar sin las dependencias de grabacion_dataset.
PIEZAS_REALES = {
    "2x2": ("azul", "amarillo", "morado"),
    "2x4": ("verde", "morado", "blanco"),
    "2x6": ("azul", "amarillo", "naranja"),
}
TAMANOS = tuple(PIEZAS_REALES)
COLORES = ("azul", "amarillo", "naranja", "verde", "morado", "blanco")
CAMARAS_VALIDAS = ("front", "wrist")

CABECERA_TOKEN = "x-token-sesion"
CABECERA_CLIENTE = "x-cliente-id"
PARAMETRO_TOKEN = "token"

BYTES_TOKEN = 32
BYTES_CLIENTE = 16
INTERVALO_ESTADO_SEGUNDOS = 0.1
INTERVALO_CAMARA_SEGUNDOS = 0.04
ESPERA_NAVEGADOR_SEGUNDOS = 0.35
TIEMPO_SIN_LATIDO_SEGUNDOS = 5.0
TIEMPO_SIN_LATIDO_VIAJE_SEGUNDOS = 2.0
TIMEOUT_CIERRE_SEGUNDOS = 3

MAX_RETRASO_MOVIMIENTO_MS = 200.0
MAX_ADELANTO_RELOJ_MS = 500.0
LIMITE_VELOCIDAD_BASE = 1.0
BRAZO_AUTONOMO = "autonomo"
SALIDA_ANULADA = "Orden anulada por una parada. Repítela si aún la quieres."
MODELOS_AGARRE = ("pi05", "vla_jepa")
MODELO_AGARRE_USUARIO = MODELOS_AGARRE[0]
BRAZO_SIN_PARAR = "No se pudo parar el brazo. Todo queda en pausa."
MAX_LONGITUD_LUGAR = 64

CODIGO_WS_NO_AUTORIZADO = 4003
CODIGO_WS_SIN_LATIDO = 4008
PANEL_CERRADO = "Se ha cerrado la conexión con la página de la app."
PANEL_DORMIDO = "La página de la app ha dejado de responder. ¿Se bloqueó la pantalla?"
CODIGO_WS_OTRA_PESTANA = 4009

HTTP_OK = 200
HTTP_PETICION_INVALIDA = 400
HTTP_PROHIBIDO = 403
HTTP_NO_ENCONTRADO = 404
HTTP_CONFLICTO = 409
HTTP_NO_DISPONIBLE = 503

MENSAJE_SOLO_ADMIN = "Hace falta activar el modo admin en Configuración."
MOTIVOS_BLOQUEO_SALIDA_DEMO = {
    "grabando": "No se puede salir del modo admin mientras se graba una demo.",
    "revision": (
        "No se puede salir del modo admin con una demo pendiente de guardar o descartar."
    ),
    "guardando": "No se puede salir del modo admin mientras se guarda una demo.",
}
MOTIVO_BLOQUEO_SALIDA_YOLO = (
    "No se puede salir del modo admin mientras se graba un vídeo YOLO."
)
MOTIVO_BLOQUEO_SALIDA_GESTO = (
    "No se puede salir del modo admin mientras enseñas el gesto de soltar."
)
MOTIVO_BLOQUEO_SALIDA_DEMOS = (
    "No se puede salir del modo admin mientras se cambian las demos guardadas."
)
MOTIVO_DEMOS_OCUPADO = "Se están cambiando las demos guardadas. Espera a que acabe."
MOTIVO_HOJA_ACTIVA = (
    "Se está aprendiendo el marcador del robot. Espera a que acabe o pulsa Parar."
)
MOTIVO_HOJA_CON_YOLO = "Para el vídeo YOLO antes de aprender el marcador del robot."
MENSAJE_DEMOS_NO_DISPONIBLE = "La gestión de demos no está disponible en este entorno."
MENSAJE_MOTOR_SIN_DEMOS = "Este modo no permite modificar las demos guardadas."
FASES_CON_GRABACION_ACTIVA = ("grabando", "revision", "guardando")
MOTIVO_DESCARGA_MODELO = (
    "Se está descargando un modelo y satura la wifi del robot. Espera a que acabe."
)
MOTIVO_CAMBIO_MODELO = (
    "Se está cambiando el modelo de agarre y ahora no hay agarre. Espera a que acabe."
)
MENSAJE_SIN_DEMOS = "Todavía no has grabado ninguna demo."
MENSAJE_SOLO_LOCAL = "Los modelos propios solo están disponibles cuando el agarre se sirve en este ordenador."
MENSAJE_SIN_VLA_JEPA = "VLA-JEPA no está disponible en este ordenador."


# --- Tipos ---


class PuertoOcupadoError(RuntimeError):
    pass


@dataclass(frozen=True)
class FichaEpisodioLocal:
    tamano: str
    color: str
    lugar: str


@dataclass(frozen=True)
class ConfiguracionServidor:
    puerto: int = PUERTO_DEFECTO
    token: str = field(default_factory=lambda: secrets.token_urlsafe(BYTES_TOKEN))
    abrir_navegador: bool = False
    gestionar_motor: bool = False
    clase_ficha: type[Any] = FichaEpisodioLocal
    crear_brazo: Callable[[Any], Any] | None = None
    tiempo_sin_latido: float = TIEMPO_SIN_LATIDO_SEGUNDOS
    tiempo_sin_latido_viaje: float = TIEMPO_SIN_LATIDO_VIAJE_SEGUNDOS
    ruta_admin: Path | None = None
    canal: Path | None = None
    ruta_hoja: Path | None = None


@dataclass
class ContextoServidor:
    motor: Any
    configuracion: ConfiguracionServidor
    tripode: Tripode | None = None
    cliente_activo: str | None = None
    bloqueo_cliente: asyncio.Lock = field(default_factory=asyncio.Lock)
    tarea_pausa_guardado: asyncio.Task[None] | None = None
    error_inicio: Exception | None = None
    admin: ModoAdmin = field(init=False)
    brazo: Any = field(init=False)
    navegacion: Navegacion = field(init=False)
    hoja: aprender_hoja.AprendizajeHoja = field(init=False)
    modelos: Any = field(default_factory=modelos_agarre.GestorModelos)
    velocimetro: Velocimetro = field(default_factory=Velocimetro)
    version_base: int = 0
    demos_ocupado: bool = False
    version_instalada: str = field(init=False)
    ultimo_latido: float = field(default_factory=time.monotonic)
    cambio_plazo: asyncio.Event = field(default_factory=asyncio.Event)
    _en_parada_hoja: threading.local = field(default_factory=threading.local)
    _iniciando_hoja: threading.local = field(default_factory=threading.local)
    _cache_ia: tuple[Any, bool] = (None, False)
    _cache_hoja: tuple[Any, bool] = (None, False)
    _ruta_hoja: Path = field(init=False)

    def __post_init__(self):
        ruta_admin = self.configuracion.ruta_admin or RUTA_ARCHIVO_ADMIN
        self.admin = ModoAdmin(ruta_admin)
        crear_brazo = self.configuracion.crear_brazo
        self.brazo = crear_brazo(self.motor) if crear_brazo else None
        self.navegacion = Navegacion(self.motor, self.tripode, brazo=self.brazo)
        self.navegacion.anotar_intento = registro_intentos.anotar
        self._ruta_hoja = self.configuracion.ruta_hoja or hoja_robot.RUTA_HOJA_ROBOT
        self.version_instalada = _leer_version_instalada(RAIZ_REPO)
        entorno_hoja = aprender_hoja.EntornoHoja(
            estado_motor=self.motor.estado,
            estado_navegacion=self.navegacion.estado,
            ejecutar_pasos=self.ejecutar,
            parar_giro=self.parar_viaje,
            leer_vista=self._leer_vista_robot,
            velocidad_actual=partial(_velocidad_medida, self),
            restaurar_velocidad=self.navegacion.fijar_velocidad,
        )
        self.hoja = aprender_hoja.AprendizajeHoja(entorno_hoja, ruta=self._ruta_hoja)

    def panel_brazo(self):
        # Es informativo: un fallo del brazo no puede cerrar la sesión de control.
        with suppress(Exception):
            panel = self.brazo.panel() if self.brazo else None
            if isinstance(panel, dict) and isinstance(panel.get("agarre"), dict):
                return {
                    **panel,
                    "agarre": {
                        **panel["agarre"],
                        "vla_jepa": self.vla_jepa_disponible(),
                    },
                }
            return panel
        return None

    def agarre_local(self) -> bool:
        return _agarre_es_local(RUTA_AGARRE)

    def vla_jepa_disponible(self) -> bool:
        return not self.agarre_local() or CARPETA_VLA_JEPA.exists()

    def motivo_modelos_ocupado(self) -> str | None:
        if not self.modelos.ocupado():
            return None
        if self.modelos.estado().get("tarea") == "añadiendo":
            return MOTIVO_DESCARGA_MODELO
        return MOTIVO_CAMBIO_MODELO

    def exigir_modelos_libres(self) -> None:
        motivo = self.motivo_modelos_ocupado()
        if motivo:
            raise ViajeRechazado(motivo)

    def brazo_moviendo(self):
        # Se pregunta al motor, que es quien lo mueve: `panel()` es informativo y puede fallar.
        return self.motor.estado().get("brazo") == BRAZO_AUTONOMO

    def hoja_activa(self) -> bool:
        if getattr(self._iniciando_hoja, "activo", False):
            return False
        return bool(self.hoja.estado().get("activo"))

    def en_marcha(self):
        return (
            self.navegacion.estado()["activo"]
            or self.brazo_moviendo()
            or self.hoja_activa()
        )

    def _leer_vista_robot(self) -> aprender_hoja.VistaRobot | None:
        if self.tripode is None:
            return None
        lectura = self.tripode.lectura_navegacion()
        if lectura is None:
            return None
        return aprender_hoja.VistaRobot(
            instante=lectura.instante,
            calculada=lectura.calculada,
            esquinas=lectura.esquinas_robot,
            postura=lectura.robot,
        )

    def ia_configurada(self) -> bool:
        clave, valor = _comprobar_ia_en_cache(self._cache_ia)
        self._cache_ia = (clave, valor)
        return valor

    def hoja_aprendida(self) -> bool:
        clave = (self._ruta_hoja, _firma_archivo(self._ruta_hoja))
        if clave != self._cache_hoja[0]:
            aprendida = hoja_robot.cargar_si_existe(self._ruta_hoja) is not None
            self._cache_hoja = (clave, aprendida)
        return self._cache_hoja[1]

    def estado_puesta_en_marcha(self) -> dict[str, Any]:
        return {
            "ia": self.ia_configurada(),
            "hoja_aprendida": self.hoja_aprendida(),
            "hoja": self.hoja.estado(),
        }

    def aprender_hoja(self) -> None:
        self.exigir_modelos_libres()
        if self.demos_ocupado:
            raise ViajeRechazado(MOTIVO_DEMOS_OCUPADO)
        if self.tripode and self.tripode.estado().get("grabando"):
            raise ViajeRechazado(MOTIVO_HOJA_CON_YOLO)
        if self.plazo_latido(viajando=True) <= 0:
            raise ViajeRechazado(
                "Falta un latido reciente del panel para ponerse en marcha."
            )
        self._iniciando_hoja.activo = True
        try:
            self.hoja.empezar()
        finally:
            self._iniciando_hoja.activo = False

    def plazo_latido(self, viajando):
        normal = self.configuracion.tiempo_sin_latido
        limite = (
            min(normal, self.configuracion.tiempo_sin_latido_viaje)
            if viajando
            else normal
        )
        return self.ultimo_latido + limite - time.monotonic()

    def _salir(self, orden):
        if self.plazo_latido(viajando=True) <= 0:
            raise ViajeRechazado(
                "Falta un latido reciente del panel para ponerse en marcha."
            )
        if self.hoja_activa():
            raise ViajeRechazado(MOTIVO_HOJA_ACTIVA)
        if self.brazo_moviendo():
            raise ViajeRechazado(
                "El brazo se está moviendo. Espera a que acabe o pulsa Parar."
            )
        if (self.panel_brazo() or {}).get("ensenando"):
            raise ViajeRechazado("Guarda o descarta antes el gesto que enseñas.")
        orden()
        self.cambio_plazo.set()

    def ir(self, casilla, version_malla=None):
        self.exigir_modelos_libres()
        self._salir(partial(self.navegacion.ir, casilla, version_malla))

    def ejecutar(self, pasos):
        self.exigir_modelos_libres()
        self._salir(partial(self.navegacion.ejecutar, pasos))

    def soltar(self):
        self.exigir_modelos_libres()
        if self.navegacion.estado()["activo"]:
            raise ViajeRechazado("Hay un viaje en curso. Pulsa Parar antes de soltar.")
        self._salir(partial(self.brazo.soltar, probar=True))

    def llevar_a_reposo(self):
        if self.brazo is None:
            raise ViajeRechazado("El brazo no está disponible.")
        if self.navegacion.estado()["activo"]:
            raise ViajeRechazado("Hay un viaje en curso. Pulsa Parar antes de plegar.")
        self._salir(self.brazo.llevar_a_reposo)

    def _parar_hoja(self, mensaje: str) -> None:
        if getattr(self._en_parada_hoja, "activo", False):
            return
        if not self.hoja_activa():
            return
        self._en_parada_hoja.activo = True
        try:
            self.hoja.parar(mensaje)
        finally:
            self._en_parada_hoja.activo = False

    def parar_viaje(self, mensaje="Viaje detenido por el operador."):
        self.version_base += 1
        try:
            self.navegacion.cancelar(mensaje)
        finally:
            try:
                if self.brazo:
                    self.brazo.parar()
            finally:
                self._parar_hoja(mensaje)

    def parar_y_plegar(self):
        """El Parar del operador: el brazo vuelve a reposo. Otro mientras vuelve lo deja ahí."""
        plegando = False
        with suppress(Exception):
            # Tras un agarre fallido se pliega él solo: el primer Parar corta la orden, no eso.
            viajando = self.navegacion.estado()["activo"]
            if self.brazo.volviendo():
                plegando = viajando
            elif viajando or self.brazo_moviendo():
                plegando = self.brazo.plegar()
        if not plegando:
            self.parar_viaje()
            return
        self.version_base += 1
        # El brazo puede haber arrancado ahora: desde ya rige el plazo corto del latido.
        self.cambio_plazo.set()
        try:
            self.navegacion.cancelar()
        except Exception:
            self.brazo.parar()
            raise
        finally:
            self._parar_hoja("Viaje detenido por el operador.")

    def pausar(self):
        en_marcha = (
            self.brazo_moviendo()
            or self.navegacion.estado()["activo"]
            or self.hoja_activa()
        )
        try:
            self.parar_viaje("Viaje cancelado por pausa.")
        finally:
            # Cortarlo puede dejar ya el motor en pausa y pedirla otra vez sería un error.
            if en_marcha:
                _pausar_si_listo(self.motor)
            else:
                self.motor.pausar_seguimiento()


@dataclass
class SesionControl:
    cliente_id: str
    ultima_secuencia: int = 0


# --- Internas ---


def _firma_archivo(ruta: Path) -> tuple[int, int] | None:
    try:
        datos = ruta.stat()
    except OSError:
        return None
    return (datos.st_mtime_ns, datos.st_size)


def _leer_version_instalada(raiz_repo: Path = RAIZ_REPO) -> str:
    for nombre in (ARCHIVO_INSTALADO, ARCHIVO_VERSION):
        ruta = raiz_repo / nombre
        try:
            if ruta.is_file() and not ruta.is_symlink():
                lineas = ruta.read_text(encoding="utf-8").strip().splitlines()
                if lineas and lineas[0].strip():
                    return lineas[0].strip()
        except (OSError, UnicodeDecodeError):
            continue
    return ""


def _comprobar_ia_en_cache(cache: tuple[Any, bool]) -> tuple[Any, bool]:
    try:
        import configuracion_ia
    except Exception:  # noqa: BLE001
        return cache
    ruta = configuracion_ia.RUTA_ARCHIVO_DEFECTO
    clave = (ruta, _firma_archivo(ruta))
    if clave == cache[0]:
        return cache
    try:
        activa = configuracion_ia.conexion_activa(ruta) is not None
    except Exception:  # noqa: BLE001
        activa = False
    return (clave, activa)


def _host_esperado(puerto: int) -> str:
    return f"{HOST_LOCAL}:{puerto}"


def _origen_esperado(puerto: int) -> str:
    return f"http://{HOST_LOCAL}:{puerto}"


def _cabeceras_seguridad(puerto: int) -> dict[str, str]:
    politica = (
        "default-src 'self' 'unsafe-inline' blob: data:; "
        f"connect-src 'self' ws://{HOST_LOCAL}:{puerto}; "
        "frame-ancestors 'none'"
    )
    return {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": politica,
    }


def _host_valido(host: str | None, puerto: int) -> bool:
    if not host:
        return False
    return host.strip().lower() == _host_esperado(puerto)


def _origen_valido(origen: str | None, puerto: int) -> bool:
    if not origen:
        return False
    return origen.strip().lower() == _origen_esperado(puerto)


def _token_valido(recibido: str | None, esperado: str) -> bool:
    if not recibido:
        return False
    return secrets.compare_digest(recibido, esperado)


def _es_orden_no_permitida(error: Exception) -> bool:
    return type(error).__name__ == "OrdenNoPermitida"


def _detener_base_segura(motor: Any) -> None:
    with suppress(Exception):
        motor.mover_base(0.0, 0.0, 0.0)


def _parar_viaje_seguro(contexto: ContextoServidor, mensaje: str) -> None:
    # Si falla, quien llama aún tiene que liberar la sesión o cerrar el robot.
    with suppress(Exception):
        contexto.parar_viaje(mensaje)


def _cortar_por_tecla(contexto: ContextoServidor, mensaje: str) -> str | None:
    try:
        contexto.parar_viaje(mensaje)
    except Exception:  # noqa: BLE001
        # Sin `suppress`: si tampoco se puede pausar, el fallo cierra la sesión y todo para.
        if contexto.motor.estado().get("fase") == "listo":
            contexto.motor.pausar_seguimiento()
        return BRAZO_SIN_PARAR
    return None


def _pausar_si_listo(motor: Any) -> None:
    with suppress(Exception):
        if motor.estado().get("fase") == "listo":
            motor.pausar_seguimiento()


def _validar_cliente_activo(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse | None:
    cliente = peticion.headers.get(CABECERA_CLIENTE)
    if not contexto.cliente_activo or not cliente:
        return JSONResponse(
            {"error": "No hay una pestaña de control activa"},
            status_code=HTTP_CONFLICTO,
        )
    if not secrets.compare_digest(cliente, contexto.cliente_activo):
        return JSONResponse(
            {"error": "Otra pestaña tiene el control activo"},
            status_code=HTTP_CONFLICTO,
        )
    return None


def _validar_peticion_orden(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse | None:
    puerto = contexto.configuracion.puerto
    if not _host_valido(peticion.headers.get("host"), puerto):
        return JSONResponse(
            {"error": "Cabecera Host no permitida"}, status_code=HTTP_PROHIBIDO
        )
    origen = peticion.headers.get("origin")
    # En mismo origen los navegadores no envían Origin en GET.
    if (
        peticion.scope.get("method") != "GET" or origen is not None
    ) and not _origen_valido(origen, puerto):
        return JSONResponse(
            {"error": "Cabecera Origin no permitida"}, status_code=HTTP_PROHIBIDO
        )
    if not _token_valido(
        peticion.headers.get(CABECERA_TOKEN), contexto.configuracion.token
    ):
        return JSONResponse(
            {"error": "Token de sesión inválido"}, status_code=HTTP_PROHIBIDO
        )
    return _validar_cliente_activo(peticion, contexto)


def _validar_websocket(conexion: WebSocket, contexto: ContextoServidor) -> bool:
    puerto = contexto.configuracion.puerto
    host_ok = _host_valido(conexion.headers.get("host"), puerto)
    origen_ok = _origen_valido(conexion.headers.get("origin"), puerto)
    token_ok = _token_valido(
        conexion.query_params.get(PARAMETRO_TOKEN), contexto.configuracion.token
    )
    return host_ok and origen_ok and token_ok


def _leer_panel_html(token: str) -> str:
    contenido = RUTA_PANEL_HTML.read_text(encoding="utf-8")
    return contenido.replace(MARCADOR_TOKEN, token)


async def _ejecutar_accion_motor(
    peticion: Request,
    contexto: ContextoServidor,
    accion: Callable[[], None],
) -> JSONResponse:
    error_validacion = _validar_peticion_orden(peticion, contexto)
    if error_validacion is not None:
        return error_validacion
    try:
        accion()
    except Exception as error:
        if isinstance(error, ViajeRechazado) or _es_orden_no_permitida(error):
            return JSONResponse({"error": str(error)}, status_code=HTTP_CONFLICTO)
        raise
    return JSONResponse({"aceptada": True}, status_code=HTTP_OK)


def _extraer_numero_acotado(datos: dict[str, Any], clave: str) -> float | None:
    valor = datos.get(clave)
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    numero = float(valor)
    if not math.isfinite(numero) or abs(numero) > LIMITE_VELOCIDAD_BASE:
        return None
    return numero


def _movimiento_caducado(
    datos: dict[str, Any], velocidades: tuple[float, float, float]
) -> bool:
    if velocidades == (0.0, 0.0, 0.0):
        return False
    enviado_ms = datos.get("enviado_ms")
    if isinstance(enviado_ms, bool) or not isinstance(enviado_ms, (int, float)):
        return True
    ahora_ms = time.time() * 1000.0
    retraso_ms = ahora_ms - float(enviado_ms)
    return retraso_ms > MAX_RETRASO_MOVIMIENTO_MS or retraso_ms < -MAX_ADELANTO_RELOJ_MS


def _parsear_ficha_episodio(
    datos: dict[str, Any], clase_ficha: type[Any]
) -> Any | None:
    tamano = datos.get("tamano")
    color = datos.get("color")
    lugar = datos.get("lugar", "")
    if tamano not in TAMANOS or color not in PIEZAS_REALES[tamano]:
        return None
    if not isinstance(lugar, str):
        return None
    return clase_ficha(
        tamano=tamano, color=color, lugar=lugar.strip()[:MAX_LONGITUD_LUGAR]
    )


async def _leer_json_cuerpo(peticion: Request) -> dict[str, Any] | None:
    try:
        cuerpo = await peticion.json()
    except Exception:  # noqa: BLE001
        return None
    return cuerpo if isinstance(cuerpo, dict) else None


async def _servir_panel(
    peticion: Request, contexto: ContextoServidor
) -> HTMLResponse | JSONResponse:
    puerto = contexto.configuracion.puerto
    if not _host_valido(peticion.headers.get("host"), puerto):
        return JSONResponse(
            {"error": "Cabecera Host no permitida"}, status_code=HTTP_PROHIBIDO
        )
    origen = peticion.headers.get("origin")
    if origen is not None and not _origen_valido(origen, puerto):
        return JSONResponse(
            {"error": "Cabecera Origin no permitida"}, status_code=HTTP_PROHIBIDO
        )
    html = _leer_panel_html(contexto.configuracion.token)
    return HTMLResponse(html, headers=_cabeceras_seguridad(puerto))


async def _ruta_empezar(peticion: Request, contexto: ContextoServidor) -> JSONResponse:
    error_validacion = _validar_peticion_orden(peticion, contexto)
    if error_validacion is not None:
        return error_validacion
    datos = await _leer_json_cuerpo(peticion)
    if datos is None:
        return JSONResponse(
            {"error": "Cuerpo JSON inválido"}, status_code=HTTP_PETICION_INVALIDA
        )
    ficha = _parsear_ficha_episodio(datos, contexto.configuracion.clase_ficha)
    if ficha is None:
        return JSONResponse(
            {"error": "Tamaño, color o lugar inválido"},
            status_code=HTTP_PETICION_INVALIDA,
        )
    error_cliente = _validar_cliente_activo(peticion, contexto)
    if error_cliente is not None:
        return error_cliente
    motivo_modelos = contexto.motivo_modelos_ocupado()
    if motivo_modelos is not None:
        return JSONResponse({"error": motivo_modelos}, status_code=HTTP_CONFLICTO)
    if contexto.demos_ocupado:
        return JSONResponse({"error": MOTIVO_DEMOS_OCUPADO}, status_code=HTTP_CONFLICTO)
    try:
        contexto.parar_viaje("Viaje cancelado al iniciar una demo.")
        contexto.motor.empezar_episodio(ficha)
    except Exception as error:
        if _es_orden_no_permitida(error):
            return JSONResponse({"error": str(error)}, status_code=HTTP_CONFLICTO)
        raise
    return JSONResponse({"aceptada": True}, status_code=HTTP_OK)


def _accion_ir(contexto: ContextoServidor, datos: dict[str, Any]) -> Callable:
    if not isinstance(datos.get("casilla"), str):
        raise TypeError("Indica la casilla de destino.")
    return partial(contexto.ir, datos["casilla"], datos.get("version_malla"))


def _accion_plan(contexto: ContextoServidor, datos: dict[str, Any]) -> Callable:
    return partial(contexto.ejecutar, validar_plan(datos.get("pasos")))


def _accion_reposo(contexto: ContextoServidor, _datos: dict[str, Any]) -> Callable:
    return contexto.llevar_a_reposo


def _accion_soltar(contexto: ContextoServidor, _datos: dict[str, Any]) -> Callable:
    return partial(_ordenar_brazo, contexto, "soltar")


def _accion_aprender_hoja(
    contexto: ContextoServidor, _datos: dict[str, Any]
) -> Callable:
    return contexto.aprender_hoja


def _ordenar_brazo(contexto: ContextoServidor, orden: str) -> None:
    if contexto.brazo is None:
        raise ViajeRechazado("El brazo no está disponible.")
    try:
        if orden == "vla_jepa" and not contexto.vla_jepa_disponible():
            raise ViajeRechazado(MENSAJE_SIN_VLA_JEPA)
        if orden in (*MODELOS_AGARRE, "ensenar"):
            contexto.exigir_modelos_libres()
        if orden in MODELOS_AGARRE:
            if contexto.en_marcha():
                raise ViajeRechazado(
                    "Espera a que termine el movimiento o pulsa Parar."
                )
            return contexto.brazo.cambiar_modelo(orden)
        getattr(contexto if orden == "soltar" else contexto.brazo, orden)()
    except ValueError as error:
        raise ViajeRechazado(str(error)) from error


def _agarre_es_local(ruta_agarre: Path) -> bool:
    try:
        direccion = json.loads(ruta_agarre.read_text(encoding="utf-8")).get("direccion")
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(direccion, str) or not direccion.startswith("tcp/"):
        return False
    equipo, _, puerto = direccion.rpartition(":")
    return equipo.removeprefix("tcp/") == HOST_LOCAL and puerto.isdecimal()


def _carpeta_demos(contexto: ContextoServidor) -> Path:
    ruta = contexto.motor.estado().get("carpeta_dataset")
    return Path(ruta).expanduser() if ruta else CARPETA_DATASET_DEFECTO


def _exigir_quieto_para_modelo(contexto: ContextoServidor) -> None:
    if not contexto.agarre_local():
        raise ViajeRechazado(MENSAJE_SOLO_LOCAL)
    if contexto.en_marcha():
        raise ViajeRechazado("Espera a que termine el movimiento o pulsa Parar.")
    if contexto.motor.estado().get("fase") in ("grabando", "guardando"):
        raise ViajeRechazado("Termina la grabación antes de cambiar el modelo.")
    if contexto.tripode and contexto.tripode.estado().get("grabando"):
        raise ViajeRechazado("Para el vídeo YOLO antes de cambiar el modelo.")
    if (contexto.panel_brazo() or {}).get("ensenando"):
        raise ViajeRechazado("Guarda o descarta el gesto antes de cambiar el modelo.")


def _ejecutar_modelo(operacion: Callable[[], Any]) -> None:
    try:
        operacion()
    except modelos_agarre.ErrorModelo as error:
        raise ViajeRechazado(str(error)) from None


def _texto_requerido(datos: dict[str, Any], clave: str, aviso: str) -> str:
    valor = datos.get(clave)
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(aviso)
    return valor.strip()


def _accion_anadir_modelo(
    contexto: ContextoServidor, datos: dict[str, Any]
) -> Callable:
    origen = _texto_requerido(
        datos, "origen", "Indica un modelo de Hugging Face o una carpeta."
    )

    def _anadir() -> None:
        _exigir_quieto_para_modelo(contexto)
        _ejecutar_modelo(partial(contexto.modelos.anadir, origen))

    return _anadir


def _accion_elegir_modelo(
    contexto: ContextoServidor, datos: dict[str, Any]
) -> Callable:
    identificador = _texto_requerido(datos, "id", "Indica el modelo que quieres usar.")

    def _elegir() -> None:
        _exigir_quieto_para_modelo(contexto)
        agarre = (contexto.panel_brazo() or {}).get("agarre")
        if isinstance(agarre, dict) and agarre.get("modelo") != MODELO_AGARRE_USUARIO:
            _ordenar_brazo(contexto, MODELO_AGARRE_USUARIO)
        _ejecutar_modelo(partial(contexto.modelos.cambiar, identificador))

    return _elegir


def _accion_quitar_modelo(
    contexto: ContextoServidor, datos: dict[str, Any]
) -> Callable:
    identificador = _texto_requerido(
        datos, "id", "Indica el modelo que quieres quitar."
    )

    def _quitar() -> None:
        if not contexto.agarre_local():
            raise ViajeRechazado(MENSAJE_SOLO_LOCAL)
        contexto.exigir_modelos_libres()
        _ejecutar_modelo(partial(modelos_agarre.quitar, identificador))

    return _quitar


def _abrir_carpeta_demos(contexto: ContextoServidor) -> None:
    carpeta = _carpeta_demos(contexto)
    if not carpeta.is_dir():
        raise ViajeRechazado(MENSAJE_SIN_DEMOS)
    try:
        subprocess.Popen(
            ["xdg-open", str(carpeta)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        raise ViajeRechazado("No se pudo abrir la carpeta de demos.") from None


def _accion_abrir_demos(contexto: ContextoServidor, _datos: dict[str, Any]) -> Callable:
    return partial(_abrir_carpeta_demos, contexto)


def _leer_estado_demos(carpeta: Path) -> dict[str, Any]:
    return {
        "demos": demos.listar(carpeta),
        "apartados": demos.listar_apartados(carpeta),
        "puede_deshacer": demos.puede_deshacer(carpeta),
    }


async def _ruta_demos_listar(
    _peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    if demos is None:
        return JSONResponse(
            {"error": MENSAJE_DEMOS_NO_DISPONIBLE}, status_code=HTTP_NO_DISPONIBLE
        )
    carpeta = _carpeta_demos(contexto)
    try:
        datos = await asyncio.to_thread(_leer_estado_demos, carpeta)
    except demos.ErrorDemos as error:
        return JSONResponse({"error": str(error)}, status_code=HTTP_CONFLICTO)
    datos["ocupado"] = contexto.demos_ocupado
    return JSONResponse(datos, status_code=HTTP_OK)


def _validar_cambio_demos(
    contexto: ContextoServidor,
) -> tuple[Callable[..., Any] | None, JSONResponse | None]:
    if demos is None:
        return None, JSONResponse(
            {"error": MENSAJE_DEMOS_NO_DISPONIBLE}, status_code=HTTP_NO_DISPONIBLE
        )
    cambiar = getattr(contexto.motor, "cambiar_demos", None)
    if not callable(cambiar):
        return None, JSONResponse(
            {"error": MENSAJE_MOTOR_SIN_DEMOS}, status_code=HTTP_CONFLICTO
        )
    if contexto.demos_ocupado:
        return None, JSONResponse(
            {"error": MOTIVO_DEMOS_OCUPADO}, status_code=HTTP_CONFLICTO
        )
    if contexto.motor.estado().get("fase") in FASES_CON_GRABACION_ACTIVA:
        return None, JSONResponse(
            {"error": "No se pueden modificar las demos mientras se graba."},
            status_code=HTTP_CONFLICTO,
        )
    return cambiar, None


async def _ejecutar_cambio_demos(
    contexto: ContextoServidor, operacion: Callable[[], Any]
) -> JSONResponse:
    cambiar, error_validacion = _validar_cambio_demos(contexto)
    if error_validacion is not None:
        return error_validacion
    contexto.demos_ocupado = True
    resultado: dict[str, Any] = {}

    def _aplicar() -> None:
        resultado["valor"] = operacion()

    try:
        await asyncio.to_thread(cambiar, _aplicar)
    except Exception as error:
        if isinstance(error, demos.ErrorDemos) or _es_orden_no_permitida(error):
            return JSONResponse({"error": str(error)}, status_code=HTTP_CONFLICTO)
        raise
    finally:
        contexto.demos_ocupado = False
    respuesta: dict[str, Any] = {"aceptada": True}
    if resultado.get("valor") is not None:
        respuesta["apartado"] = resultado["valor"]
    return JSONResponse(respuesta, status_code=HTTP_OK)


async def _ejecutar_operacion_demos(
    contexto: ContextoServidor, nombre: str, argumentos: tuple[Any, ...] = ()
) -> JSONResponse:
    if demos is None:
        return JSONResponse(
            {"error": MENSAJE_DEMOS_NO_DISPONIBLE}, status_code=HTTP_NO_DISPONIBLE
        )
    operacion = partial(getattr(demos, nombre), *argumentos, _carpeta_demos(contexto))
    return await _ejecutar_cambio_demos(contexto, operacion)


async def _ruta_demos_borrar(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    datos = await _leer_json_cuerpo(peticion)
    numero = (datos or {}).get("numero")
    if isinstance(numero, bool) or not isinstance(numero, int):
        return JSONResponse(
            {"error": "Indica un número de demo válido."},
            status_code=HTTP_PETICION_INVALIDA,
        )
    return await _ejecutar_operacion_demos(contexto, "borrar", (numero,))


async def _ruta_demos_deshacer(
    _peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    return await _ejecutar_operacion_demos(contexto, "deshacer_borrado")


async def _ruta_demos_nuevo(
    _peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    return await _ejecutar_operacion_demos(contexto, "empezar_nuevo")


async def _ruta_demos_volver(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    datos = await _leer_json_cuerpo(peticion)
    try:
        nombre = _texto_requerido(
            datos or {}, "nombre", "Indica el dataset apartado al que quieres volver."
        )
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=HTTP_PETICION_INVALIDA)
    return await _ejecutar_operacion_demos(contexto, "volver_a", (nombre,))


def _generar_informe(contexto: ContextoServidor) -> str:
    ajustes = informe.ConfiguracionInforme(canal=contexto.configuracion.canal)
    return informe.generar_informe(ajustes)


async def _ruta_informe(peticion: Request, contexto: ContextoServidor) -> JSONResponse:
    error = _validar_peticion_orden(peticion, contexto)
    if error is not None:
        return error
    texto = await asyncio.to_thread(_generar_informe, contexto)
    return JSONResponse({"informe": texto}, status_code=HTTP_OK)


async def _ruta_modelos_estado(
    _peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    local = contexto.agarre_local()
    datos: dict[str, Any] = {
        "disponible": local,
        "carpeta_demos": str(_carpeta_demos(contexto)),
    }
    if local:
        datos.update(contexto.modelos.estado())
    return JSONResponse(datos, status_code=HTTP_OK)


async def _ruta_salida(
    peticion: Request, contexto: ContextoServidor, preparar: Callable
) -> JSONResponse:
    error = _validar_peticion_orden(peticion, contexto)
    if error is not None:
        return error
    datos = await _leer_json_cuerpo(peticion) or {}
    try:
        accion = preparar(contexto, datos)
    except (TypeError, ValueError) as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=HTTP_PETICION_INVALIDA)
    # Cada parada o tecla manual cambia la versión: lo que se envió antes ya no arranca.
    if datos.get("version_base") != contexto.version_base:
        respuesta = JSONResponse({"error": SALIDA_ANULADA}, status_code=HTTP_CONFLICTO)
    else:
        respuesta = await _ejecutar_accion_motor(peticion, contexto, accion)
    if respuesta.status_code == HTTP_CONFLICTO:
        orden = {"ruta": peticion.scope.get("path"), **datos}
        _anotar_rechazo(contexto, orden, respuesta)
    return respuesta


async def _ruta_velocidad(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    error = _validar_peticion_orden(peticion, contexto)
    if error is not None:
        return error
    datos = await _leer_json_cuerpo(peticion)
    if type((datos or {}).get("cm_s")) is not int:
        return JSONResponse(
            {"error": "Indica la velocidad en cm/s."},
            status_code=HTTP_PETICION_INVALIDA,
        )
    return await _ejecutar_accion_motor(
        peticion, contexto, partial(contexto.navegacion.fijar_velocidad, datos["cm_s"])
    )


async def _ruta_yolo(
    peticion: Request, contexto: ContextoServidor, grabar: bool
) -> JSONResponse:
    error = _validar_peticion_orden(peticion, contexto)
    if error is not None:
        return error
    etiquetas = None
    if grabar:
        datos = await _leer_json_cuerpo(peticion)
        if not datos or datos.get("luz") not in LUCES or datos.get("uso") not in USOS:
            return JSONResponse(
                {"error": "Luz o uso inválido."}, status_code=HTTP_PETICION_INVALIDA
            )
        error = _validar_cliente_activo(peticion, contexto)
        if error is not None:
            return error
        motivo_modelos = contexto.motivo_modelos_ocupado()
        if motivo_modelos is not None:
            return JSONResponse({"error": motivo_modelos}, status_code=HTTP_CONFLICTO)
        if contexto.hoja_activa():
            return JSONResponse(
                {"error": MOTIVO_HOJA_ACTIVA}, status_code=HTTP_CONFLICTO
            )
        etiquetas = (datos["luz"], datos["uso"])
    return await _orden_yolo(contexto.tripode, etiquetas)


async def _orden_yolo(
    tripode: Tripode | None, etiquetas: tuple[str, str] | None
) -> JSONResponse:
    if tripode is None:
        if etiquetas:
            return JSONResponse(
                {"error": "Trípode no disponible."}, status_code=HTTP_NO_DISPONIBLE
            )
        return JSONResponse(
            {"error": "No hay ningún vídeo en curso."}, status_code=HTTP_CONFLICTO
        )
    try:
        if etiquetas:
            estado = await asyncio.to_thread(tripode.empezar_video, *etiquetas)
        else:
            estado = await asyncio.to_thread(tripode.parar_video)
    except ConflictoVideo as error:
        return JSONResponse({"error": str(error)}, status_code=HTTP_CONFLICTO)
    except TripodeNoDisponible as error:
        return JSONResponse({"error": str(error)}, status_code=HTTP_NO_DISPONIBLE)
    return JSONResponse({"yolo": estado})


def _aplicar_movimiento_base(
    datos: dict[str, Any],
    sesion: SesionControl,
    contexto: ContextoServidor,
) -> dict[str, Any]:
    secuencia = datos.get("secuencia")
    if (
        isinstance(secuencia, bool)
        or not isinstance(secuencia, int)
        or secuencia <= sesion.ultima_secuencia
    ):
        motivo = "Secuencia fuera de orden"
        return {"tipo": "movimiento", "aceptada": False, "motivo": motivo}
    velocidades = tuple(
        _extraer_numero_acotado(datos, clave) for clave in ("avance", "lateral", "giro")
    )
    if None in velocidades:
        motivo = "Velocidades fuera de rango"
        return {"tipo": "movimiento", "aceptada": False, "motivo": motivo}
    sesion.ultima_secuencia = secuencia
    if _movimiento_caducado(datos, velocidades):
        fallo = _cortar_por_tecla(
            contexto, "Viaje cancelado por una orden manual caducada."
        )
        return _movimiento_rechazado(secuencia, fallo or "Orden caducada")
    return _movimiento_manual(contexto, secuencia, velocidades)


def _movimiento_rechazado(secuencia, motivo):
    return {
        "tipo": "movimiento",
        "secuencia": secuencia,
        "aceptada": False,
        "motivo": motivo,
    }


def _movimiento_manual(contexto, secuencia, velocidades):
    if any(velocidades):
        contexto.version_base += 1
        if contexto.brazo_moviendo():
            fallo = _cortar_por_tecla(contexto, "Viaje cancelado por control manual.")
            if fallo:
                return _movimiento_rechazado(secuencia, fallo)
    try:
        contexto.navegacion.movimiento_manual(velocidades)
    except Exception as error:
        if _es_orden_no_permitida(error):
            return _movimiento_rechazado(secuencia, str(error))
        raise
    return {"tipo": "movimiento", "secuencia": secuencia, "aceptada": True}


def _pixel_robot(contexto: ContextoServidor) -> list[float] | None:
    # Solo sirve para el zoom: un fallo aquí no puede cerrar la sesión de control.
    with suppress(Exception):
        lectura = contexto.tripode.lectura_navegacion() if contexto.tripode else None
        if lectura is not None and lectura.robot is not None:
            pixel = pixel_de_postura(lectura.calculada, lectura.robot)
            return pixel if all(map(math.isfinite, pixel)) else None
    return None


def _velocidad_medida(contexto: ContextoServidor) -> dict[str, float] | None:
    # Como el zoom: es informativo y un fallo no puede cerrar la sesión de control.
    with suppress(Exception):
        if contexto.tripode:
            lectura = contexto.tripode.lectura_navegacion()
            return contexto.velocimetro.medir(lectura, time.monotonic())
    return None


def _estado_navegacion(contexto: ContextoServidor) -> dict[str, Any]:
    return {
        **contexto.navegacion.estado(),
        "robot_pixel": _pixel_robot(contexto),
        "velocidad": _velocidad_medida(contexto),
    }


async def _bucle_envio_estado(conexion: WebSocket, contexto: ContextoServidor) -> None:
    while True:
        await asyncio.sleep(INTERVALO_ESTADO_SEGUNDOS)
        paquete: dict[str, Any] = {
            "tipo": "estado",
            "estado": contexto.motor.estado(),
            "version_base": contexto.version_base,
            "yolo": contexto.tripode.estado() if contexto.tripode else None,
            "navegacion": _estado_navegacion(contexto),
            "brazo": contexto.panel_brazo(),
            "admin": contexto.admin.estado(),
            "puesta_en_marcha": contexto.estado_puesta_en_marcha(),
        }
        motivo_modelos = contexto.motivo_modelos_ocupado()
        if motivo_modelos:
            paquete["modelos_ocupado"] = motivo_modelos
        if contexto.demos_ocupado:
            paquete["demos_ocupado"] = True
        await conexion.send_json(paquete)


async def _vigilar_latido(contexto: ContextoServidor) -> None:
    while True:
        contexto.cambio_plazo.clear()
        restante = contexto.plazo_latido(contexto.en_marcha())
        if restante <= 0:
            raise TimeoutError
        # Al vencer se comprueba de nuevo por si hubo latidos o terminó el viaje.
        with suppress(TimeoutError):
            await asyncio.wait_for(contexto.cambio_plazo.wait(), timeout=restante)


async def _recibir_control(
    conexion: WebSocket,
    sesion: SesionControl,
    contexto: ContextoServidor,
) -> None:
    while True:
        mensaje = await conexion.receive_json()
        if contexto.cliente_activo != sesion.cliente_id or not isinstance(
            mensaje, dict
        ):
            continue
        if mensaje.get("tipo") in ("latido", "mover_base"):
            contexto.ultimo_latido = time.monotonic()
        if mensaje.get("tipo") == "mover_base":
            respuesta = _aplicar_movimiento_base(mensaje, sesion, contexto)
            await conexion.send_json(respuesta)


async def _cancelar_pausa_guardado(contexto: ContextoServidor) -> None:
    tarea = contexto.tarea_pausa_guardado
    contexto.tarea_pausa_guardado = None
    if tarea is not None and not tarea.done():
        tarea.cancel()
        with suppress(asyncio.CancelledError):
            await tarea


async def _esperar_fin_guardado_y_pausar(contexto: ContextoServidor) -> None:
    try:
        while contexto.cliente_activo is None:
            if contexto.motor.estado().get("fase") != "guardando":
                break
            await asyncio.sleep(INTERVALO_ESTADO_SEGUNDOS)
        async with contexto.bloqueo_cliente:
            if contexto.cliente_activo is None:
                _detener_base_segura(contexto.motor)
                _pausar_si_listo(contexto.motor)
    except asyncio.CancelledError:
        return
    finally:
        if contexto.tarea_pausa_guardado is asyncio.current_task():
            contexto.tarea_pausa_guardado = None


async def _adquirir_cliente_control(contexto: ContextoServidor) -> str | None:
    async with contexto.bloqueo_cliente:
        if contexto.cliente_activo is not None:
            return None
        cliente_id = secrets.token_urlsafe(BYTES_CLIENTE)
        contexto.cliente_activo = cliente_id
        contexto.ultimo_latido = time.monotonic()
        if contexto.tarea_pausa_guardado is not None:
            contexto.tarea_pausa_guardado.cancel()
            contexto.tarea_pausa_guardado = None
        return cliente_id


async def _liberar_cliente_control(
    contexto: ContextoServidor, cliente_id: str, motivo: str = PANEL_CERRADO
) -> None:
    liberado = False
    async with contexto.bloqueo_cliente:
        if contexto.cliente_activo == cliente_id:
            contexto.cliente_activo = None
            liberado = True
    if not liberado:
        return
    _parar_viaje_seguro(contexto, f"Viaje cancelado. {motivo}")
    _detener_base_segura(contexto.motor)
    fase = contexto.motor.estado().get("fase")
    if fase == "listo":
        _pausar_si_listo(contexto.motor)
    elif fase == "guardando":
        await _cancelar_pausa_guardado(contexto)
        contexto.tarea_pausa_guardado = asyncio.create_task(
            _esperar_fin_guardado_y_pausar(contexto)
        )


async def _mantener_sesion(conexion, sesion, contexto):
    tareas = {
        asyncio.create_task(_bucle_envio_estado(conexion, contexto)),
        asyncio.create_task(_recibir_control(conexion, sesion, contexto)),
        asyncio.create_task(_vigilar_latido(contexto)),
    }
    try:
        terminadas, _ = await asyncio.wait(tareas, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for tarea in tareas:
            tarea.cancel()
    try:
        for tarea in terminadas:
            tarea.result()
    except TimeoutError:
        await _liberar_cliente_control(contexto, sesion.cliente_id, PANEL_DORMIDO)
        await asyncio.gather(*tareas, return_exceptions=True)
        await conexion.close(
            code=CODIGO_WS_SIN_LATIDO, reason="Sesión expirada sin latido"
        )


async def _websocket_control(conexion: WebSocket, contexto: ContextoServidor) -> None:
    if not _validar_websocket(conexion, contexto):
        await conexion.close(code=CODIGO_WS_NO_AUTORIZADO)
        return
    cliente_id = await _adquirir_cliente_control(contexto)
    if cliente_id is None:
        await conexion.accept()
        await conexion.close(
            code=CODIGO_WS_OTRA_PESTANA, reason="Ya hay otra pestaña conectada"
        )
        return
    try:
        await conexion.accept()
        sesion = SesionControl(cliente_id=cliente_id)
        sesion_inicial: dict[str, Any] = {
            "tipo": "sesion",
            "cliente_id": cliente_id,
            "estado": contexto.motor.estado(),
            "version_base": contexto.version_base,
            "admin": contexto.admin.estado(),
            "puesta_en_marcha": contexto.estado_puesta_en_marcha(),
            "version": contexto.version_instalada,
        }
        motivo_modelos = contexto.motivo_modelos_ocupado()
        if motivo_modelos:
            sesion_inicial["modelos_ocupado"] = motivo_modelos
        if contexto.demos_ocupado:
            sesion_inicial["demos_ocupado"] = True
        await conexion.send_json(sesion_inicial)
        await _mantener_sesion(conexion, sesion, contexto)
    except Exception:  # noqa: BLE001
        return
    finally:
        await _liberar_cliente_control(contexto, cliente_id)


async def _enviar_si_nuevo(
    conexion: WebSocket,
    fotograma: bytes | None,
    ultimo_enviado: bytes | None,
) -> bytes | None:
    if fotograma is None or fotograma is ultimo_enviado:
        return ultimo_enviado
    await conexion.send_bytes(fotograma)
    return fotograma


async def _enviar_geometria(conexion, lectura, anterior):
    version = lectura.version_malla if lectura else None
    if version != anterior:
        casillas = casillas_proyectadas(lectura.calculada) if lectura else None
        await conexion.send_json({"version_malla": version, "casillas": casillas})
    return version


async def _bucle_envio_camara(
    conexion: WebSocket, leer: Callable, con_malla=False
) -> None:
    ultimo_enviado = None
    version = None
    while True:
        if con_malla:
            fotograma, lectura = leer()
            version = await _enviar_geometria(conexion, lectura, version)
        else:
            fotograma = leer()
        ultimo_enviado = await _enviar_si_nuevo(conexion, fotograma, ultimo_enviado)
        await asyncio.sleep(INTERVALO_CAMARA_SEGUNDOS)


async def _esperar_cierre_websocket(conexion: WebSocket) -> None:
    try:
        while True:
            mensaje = await conexion.receive()
            if mensaje.get("type") == "websocket.disconnect":
                return
    except (WebSocketDisconnect, RuntimeError):
        return


async def _websocket_camara(conexion: WebSocket, contexto: ContextoServidor) -> None:
    camara = conexion.path_params.get("camara", "")
    leer = None
    con_malla = False
    if camara in CAMARAS_VALIDAS:
        leer = partial(contexto.motor.fotograma, camara)
    elif camara == "tripode" and contexto.tripode:
        con_malla = conexion.query_params.get("casillas") == "1"
        leer = (
            contexto.tripode.fotograma_con_lectura
            if con_malla
            else contexto.tripode.fotograma
        )
    if leer is None or not _validar_websocket(conexion, contexto):
        await conexion.close(code=CODIGO_WS_NO_AUTORIZADO)
        return
    await conexion.accept()
    tarea_envio = asyncio.create_task(_bucle_envio_camara(conexion, leer, con_malla))
    tarea_cierre = asyncio.create_task(_esperar_cierre_websocket(conexion))
    try:
        _, pendientes = await asyncio.wait(
            {tarea_envio, tarea_cierre},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for tarea in pendientes:
            tarea.cancel()
    finally:
        tarea_envio.cancel()
        tarea_cierre.cancel()


def _abrir_navegador_diferido(puerto: int) -> None:
    def _lanzar() -> None:
        time.sleep(ESPERA_NAVEGADOR_SEGUNDOS)
        webbrowser.open(f"http://{HOST_LOCAL}:{puerto}/")

    threading.Thread(target=_lanzar, daemon=True).start()


async def _cerrar_dispositivos(contexto: ContextoServidor) -> None:
    try:
        if contexto.configuracion.gestionar_motor:
            await asyncio.to_thread(contexto.motor.cerrar)
    finally:
        if contexto.tripode:
            await asyncio.to_thread(contexto.tripode.cerrar)


def _despertar_ia() -> None:
    # La app arranca igual aunque falte o falle la parte de la IA.
    with suppress(Exception):
        from configuracion_ia import despertar_ia_activa

        despertar_ia_activa()


def _construir_ciclo_vida(contexto: ContextoServidor) -> Callable[[Starlette], Any]:
    @asynccontextmanager
    async def _ciclo_vida(_aplicacion: Starlette) -> Any:
        if contexto.configuracion.gestionar_motor:
            _despertar_ia()
            try:
                await asyncio.to_thread(contexto.motor.iniciar)
            except Exception as error:
                contexto.error_inicio = error
                raise
        _notificar_leader(contexto.motor, contexto.admin.activo)
        if not contexto.admin.activo:
            _restaurar_modelo_al_arrancar(contexto)
        if contexto.configuracion.abrir_navegador:
            _abrir_navegador_diferido(contexto.configuracion.puerto)
        try:
            if contexto.tripode:
                await asyncio.to_thread(contexto.tripode.arrancar)
            yield
        finally:
            _parar_viaje_seguro(contexto, "Viaje cancelado al cerrar la aplicación.")
            with suppress(Exception):
                contexto.hoja.parar("Viaje cancelado al cerrar la aplicación.")
            contexto.cliente_activo = None
            await _cancelar_pausa_guardado(contexto)
            await _cerrar_dispositivos(contexto)

    return _ciclo_vida


def _notificar_leader(motor: Any, activo: bool) -> None:
    usar_leader = getattr(motor, "usar_leader", None)
    if callable(usar_leader):
        usar_leader(activo)


def _restaurar_modelo_usuario(contexto: ContextoServidor) -> str | None:
    panel = contexto.panel_brazo()
    agarre = panel.get("agarre") if isinstance(panel, dict) else None
    if not isinstance(agarre, dict) or agarre.get("modelo") == MODELO_AGARRE_USUARIO:
        return None
    try:
        _ordenar_brazo(contexto, MODELO_AGARRE_USUARIO)
    except Exception as error:
        if isinstance(error, (ViajeRechazado, OSError)) or _es_orden_no_permitida(
            error
        ):
            return str(error)
        raise
    return None


def _restaurar_modelo_al_arrancar(contexto: ContextoServidor) -> None:
    try:
        motivo = _restaurar_modelo_usuario(contexto)
    except Exception as error:  # noqa: BLE001
        motivo = str(error)
    if motivo:
        print(
            f"Aviso: no se pudo activar {MODELO_AGARRE_USUARIO} al arrancar: {motivo}",
            file=sys.stderr,
            flush=True,
        )


def _motivo_bloqueo_salida_admin(contexto: ContextoServidor) -> str | None:
    fase = contexto.motor.estado().get("fase")
    if fase in MOTIVOS_BLOQUEO_SALIDA_DEMO:
        return MOTIVOS_BLOQUEO_SALIDA_DEMO[fase]
    if contexto.tripode and contexto.tripode.estado().get("grabando"):
        return MOTIVO_BLOQUEO_SALIDA_YOLO
    if (contexto.panel_brazo() or {}).get("ensenando"):
        return MOTIVO_BLOQUEO_SALIDA_GESTO
    if contexto.demos_ocupado:
        return MOTIVO_BLOQUEO_SALIDA_DEMOS
    return None


async def _ruta_admin_entrar(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    error = _validar_peticion_orden(peticion, contexto)
    if error is not None:
        return error
    datos = await _leer_json_cuerpo(peticion)
    if datos is None:
        return JSONResponse(
            {"error": "Cuerpo JSON inválido"}, status_code=HTTP_PETICION_INVALIDA
        )
    if (
        not contexto.admin.pin_creado
        and "confirmacion" in datos
        and datos.get("confirmacion") != datos.get("pin")
    ):
        return JSONResponse(
            {"error": "Los dos PIN no coinciden."},
            status_code=HTTP_PETICION_INVALIDA,
        )
    try:
        contexto.admin.entrar(datos.get("pin"), datos.get("recordar", False))
    except ErrorModoAdmin as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    _notificar_leader(contexto.motor, True)
    return JSONResponse({"admin": contexto.admin.estado()}, status_code=HTTP_OK)


async def _ruta_admin_salir(
    peticion: Request, contexto: ContextoServidor
) -> JSONResponse:
    error = _validar_peticion_orden(peticion, contexto)
    if error is not None:
        return error
    motivo = _motivo_bloqueo_salida_admin(contexto)
    if motivo is not None:
        return JSONResponse({"error": motivo}, status_code=HTTP_CONFLICTO)
    motivo_modelo = _restaurar_modelo_usuario(contexto)
    if motivo_modelo is not None:
        return JSONResponse({"error": motivo_modelo}, status_code=HTTP_CONFLICTO)
    aviso = contexto.admin.salir()
    _notificar_leader(contexto.motor, False)
    respuesta: dict[str, Any] = {"admin": contexto.admin.estado()}
    if aviso:
        respuesta["aviso"] = aviso
    return JSONResponse(respuesta, status_code=HTTP_OK)


def _solo_admin(
    manejador: Callable[[Request], Any], contexto: ContextoServidor
) -> Callable[[Request], Any]:
    async def _envuelto(peticion: Request) -> JSONResponse:
        error = _validar_peticion_orden(peticion, contexto)
        if error is not None:
            return error
        if not contexto.admin.activo:
            return JSONResponse(
                {"error": MENSAJE_SOLO_ADMIN}, status_code=HTTP_PROHIBIDO
            )
        return await manejador(peticion)

    return _envuelto


def _ruta_accion(
    ruta: str, contexto: ContextoServidor, accion: Callable[[], None]
) -> Route:
    return Route(
        ruta,
        partial(_ejecutar_accion_motor, contexto=contexto, accion=accion),
        methods=["POST"],
    )


def _ruta_accion_admin(
    ruta: str, contexto: ContextoServidor, accion: Callable[[], None]
) -> Route:
    manejador = partial(_ejecutar_accion_motor, contexto=contexto, accion=accion)
    return Route(ruta, _solo_admin(manejador, contexto), methods=["POST"])


async def _servir_script_panel(
    peticion: Request, contexto: ContextoServidor, ruta_script: Path
) -> Response:
    puerto = contexto.configuracion.puerto
    if not _host_valido(peticion.headers.get("host"), puerto):
        return JSONResponse(
            {"error": "Cabecera Host no permitida"}, status_code=HTTP_PROHIBIDO
        )
    origen = peticion.headers.get("origin")
    if origen is not None and not _origen_valido(origen, puerto):
        return JSONResponse(
            {"error": "Cabecera Origin no permitida"}, status_code=HTTP_PROHIBIDO
        )
    if not ruta_script.is_file():
        return JSONResponse(
            {"error": "Módulo de panel no disponible"}, status_code=HTTP_NO_ENCONTRADO
        )
    contenido = ruta_script.read_text(encoding="utf-8")
    return Response(
        contenido,
        media_type="application/javascript; charset=utf-8",
        headers=_cabeceras_seguridad(puerto),
    )


def _anotar_orden(orden: dict[str, Any]) -> None:
    """Sin esto no se puede saber después por qué el robot fue a otro sitio."""
    hora = datetime.now().astimezone().isoformat(timespec="seconds")
    linea = json.dumps({"hora": hora, **orden}, ensure_ascii=False)
    with suppress(OSError):
        RUTA_ORDENES.parent.mkdir(parents=True, exist_ok=True)
        with RUTA_ORDENES.open("a", encoding="utf-8") as archivo:
            archivo.write(f"{linea}\n")


def _anotar_rechazo(
    contexto: ContextoServidor, orden: dict[str, Any], respuesta: JSONResponse
) -> None:
    with suppress(Exception):
        estado = contexto.motor.estado()
        _anotar_orden(
            {
                "rechazada": orden,
                "motivo": json.loads(respuesta.body)["error"],
                "motor": {clave: estado.get(clave) for clave in ("fase", "brazo")},
            }
        )


def _crear_interprete_ia(
    contexto: ContextoServidor,
) -> Callable[[str], dict[str, Any]] | None:
    try:
        from configuracion_ia import ArchivoConfiguracionCorruptoError, conexion_activa
        from interprete_ia import ErrorInterprete, interpretar_con_ia
    except Exception:  # noqa: BLE001
        return None

    def _interpretar(texto: str) -> dict[str, Any]:
        try:
            conexion = conexion_activa()
        except ArchivoConfiguracionCorruptoError as error:
            raise ErrorInterprete(str(error)) from None
        if conexion is None:
            raise ErrorInterprete("No hay ninguna IA activa en Configuración.")
        situacion = describir_situacion(contexto.tripode, contexto.navegacion)
        inicio = time.monotonic()
        try:
            respuesta = interpretar_con_ia(conexion, texto, situacion)
        except ErrorInterprete as error:
            segundos = round(time.monotonic() - inicio, 1)
            _anotar_orden({"texto": texto, "error": str(error), "segundos": segundos})
            raise
        segundos = round(time.monotonic() - inicio, 1)
        tripode = contexto.tripode
        _anotar_orden(
            {
                "texto": texto,
                "situacion": situacion,
                "respuesta": respuesta,
                "segundos": segundos,
                "ruedas": tripode.resumen_ruedas() if tripode else None,
            }
        )
        return respuesta

    return _interpretar


def _construir_rutas_opcionales(contexto: ContextoServidor) -> list[Route]:
    rutas: list[Route] = [
        Route(
            f"/{ruta_script.name}",
            partial(_servir_script_panel, contexto=contexto, ruta_script=ruta_script),
            methods=["GET"],
        )
        for ruta_script in (
            RUTA_CONFIGURACION_JS,
            RUTA_VOZ_JS,
            RUTA_BRAZO_JS,
            RUTA_MODELOS_JS,
            RUTA_PUESTA_EN_MARCHA_JS,
            RUTA_DEMOS_JS,
        )
    ]
    validador = partial(_validar_peticion_orden, contexto=contexto)
    with suppress(Exception):
        from configuracion_ia import construir_rutas_ia

        rutas.extend(construir_rutas_ia(validador))
    with suppress(Exception):
        from voz import construir_rutas_voz

        rutas.extend(
            construir_rutas_voz(
                validador,
                interpretar_con_ia=_crear_interprete_ia(contexto),
                en_movimiento=contexto.en_marcha,
            )
        )
    return rutas


def _construir_rutas(contexto: ContextoServidor) -> list[Route | WebSocketRoute]:
    motor = contexto.motor
    return [
        Route("/", partial(_servir_panel, contexto=contexto), methods=["GET"]),
        *_construir_rutas_opcionales(contexto),
        Route(
            "/api/admin/entrar",
            partial(_ruta_admin_entrar, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/admin/salir",
            partial(_ruta_admin_salir, contexto=contexto),
            methods=["POST"],
        ),
        _ruta_accion("/api/activar", contexto, motor.activar_seguimiento),
        _ruta_accion("/api/pausar", contexto, contexto.pausar),
        _ruta_accion("/api/reconectar", contexto, motor.reconectar),
        Route(
            "/api/base/velocidad",
            partial(_ruta_velocidad, contexto=contexto),
            methods=["POST"],
        ),
        *(
            Route(
                ruta,
                partial(_ruta_salida, contexto=contexto, preparar=preparar),
                methods=["POST"],
            )
            for ruta, preparar in (
                ("/api/base/ir", _accion_ir),
                ("/api/base/plan", _accion_plan),
                ("/api/brazo/reposo", _accion_reposo),
                ("/api/hoja/aprender", _accion_aprender_hoja),
            )
        ),
        Route(
            "/api/configuracion/informe",
            partial(_ruta_informe, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/brazo/soltar",
            _solo_admin(
                partial(_ruta_salida, contexto=contexto, preparar=_accion_soltar),
                contexto,
            ),
            methods=["POST"],
        ),
        _ruta_accion("/api/base/parar", contexto, contexto.parar_viaje),
        _ruta_accion("/api/base/plegar", contexto, contexto.parar_y_plegar),
        *(
            _ruta_accion_admin(
                f"/api/brazo/modelo/{nombre}",
                contexto,
                partial(_ordenar_brazo, contexto, nombre),
            )
            for nombre in MODELOS_AGARRE
        ),
        *(
            _ruta_accion_admin(
                f"/api/brazo/{orden}",
                contexto,
                partial(_ordenar_brazo, contexto, orden),
            )
            for orden in ("ensenar", "guardar", "descartar")
        ),
        Route(
            "/api/modelos",
            _solo_admin(partial(_ruta_modelos_estado, contexto=contexto), contexto),
            methods=["GET"],
        ),
        *(
            Route(
                ruta,
                _solo_admin(
                    partial(_ruta_salida, contexto=contexto, preparar=preparar),
                    contexto,
                ),
                methods=["POST"],
            )
            for ruta, preparar in (
                ("/api/modelos/anadir", _accion_anadir_modelo),
                ("/api/modelos/elegir", _accion_elegir_modelo),
                ("/api/modelos/quitar", _accion_quitar_modelo),
                ("/api/demos/abrir", _accion_abrir_demos),
            )
        ),
        Route(
            "/api/demos",
            _solo_admin(partial(_ruta_demos_listar, contexto=contexto), contexto),
            methods=["GET"],
        ),
        *(
            Route(
                ruta,
                _solo_admin(partial(manejador, contexto=contexto), contexto),
                methods=["POST"],
            )
            for ruta, manejador in (
                ("/api/demos/borrar", _ruta_demos_borrar),
                ("/api/demos/deshacer", _ruta_demos_deshacer),
                ("/api/demos/nuevo", _ruta_demos_nuevo),
                ("/api/demos/volver", _ruta_demos_volver),
            )
        ),
        Route(
            "/api/empezar",
            _solo_admin(partial(_ruta_empezar, contexto=contexto), contexto),
            methods=["POST"],
        ),
        Route(
            "/api/yolo/grabar",
            _solo_admin(partial(_ruta_yolo, contexto=contexto, grabar=True), contexto),
            methods=["POST"],
        ),
        Route(
            "/api/yolo/parar",
            _solo_admin(partial(_ruta_yolo, contexto=contexto, grabar=False), contexto),
            methods=["POST"],
        ),
        _ruta_accion_admin("/api/terminar", contexto, motor.terminar_episodio),
        _ruta_accion_admin("/api/guardar", contexto, motor.guardar_episodio),
        _ruta_accion_admin("/api/descartar", contexto, motor.descartar_episodio),
        WebSocketRoute("/ws/control", partial(_websocket_control, contexto=contexto)),
        WebSocketRoute(
            "/ws/camara/{camara}", partial(_websocket_camara, contexto=contexto)
        ),
    ]


def _verificar_puerto_libre(puerto: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conector:
        conector.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            conector.bind((HOST_LOCAL, puerto))
        except OSError as error:
            raise PuertoOcupadoError(
                f"El puerto {puerto} en {HOST_LOCAL} ya está ocupado."
            ) from error


def _registrar_senal_sighup(servidor: uvicorn.Server) -> Any:
    if not hasattr(signal, "SIGHUP"):
        return None
    anterior = signal.getsignal(signal.SIGHUP)

    def _al_recibir_sighup(_numero: int, _marco: Any) -> None:
        servidor.should_exit = True

    signal.signal(signal.SIGHUP, _al_recibir_sighup)
    return anterior


def _parsear_argumentos(argumentos: list[str] | None) -> argparse.Namespace:
    analizador = argparse.ArgumentParser(
        description="Servidor local de grabación de demos LeKiwi"
    )
    analizador.add_argument("--ip", required=True, help="Dirección IP del robot LeKiwi")
    analizador.add_argument(
        "--carpeta",
        type=Path,
        default=CARPETA_DATASET_DEFECTO,
        help="Carpeta destino del dataset",
    )
    analizador.add_argument(
        "--carpeta-videos",
        type=Path,
        default=CARPETA_VIDEOS,
        help="Carpeta de vídeos YOLO",
    )
    analizador.add_argument(
        "--puerto", type=int, default=PUERTO_DEFECTO, help="Puerto local"
    )
    analizador.add_argument(
        "--sin-navegador",
        action="store_true",
        help="No abrir el navegador automáticamente",
    )
    analizador.add_argument(
        "--canal",
        type=Path,
        help="Carpeta con la que arrancar_teleop.sh relanza el programa del robot",
    )
    return analizador.parse_args(argumentos)


def _crear_motor_real(argumentos: argparse.Namespace) -> tuple[Any, type[Any]]:
    # Importación perezosa: grabacion_motor se desarrolla en paralelo y solo se requiere al ejecutar con robot real.
    from grabacion_motor import ConfigGrabacion, FichaEpisodio, MotorGrabacion

    configuracion_motor = ConfigGrabacion(
        ip=argumentos.ip,
        carpeta_dataset=argumentos.carpeta,
        canal=argumentos.canal,
    )
    return MotorGrabacion(configuracion_motor), FichaEpisodio


def _crear_brazo_real(motor: Any) -> Any:
    # Importación perezosa: arrastra las dependencias del robot, que la demo no tiene.
    from brazo import Brazo

    return Brazo(motor)


# --- API pública ---


def crear_aplicacion(
    motor: Any,
    configuracion: ConfiguracionServidor | None = None,
    tripode: Tripode | None = None,
) -> Starlette:
    ajustes = configuracion or ConfiguracionServidor()
    contexto = ContextoServidor(motor=motor, configuracion=ajustes, tripode=tripode)
    aplicacion = Starlette(
        routes=_construir_rutas(contexto),
        lifespan=_construir_ciclo_vida(contexto),
    )
    aplicacion.state.contexto = contexto
    return aplicacion


def arrancar_servidor(
    motor: Any,
    configuracion: ConfiguracionServidor,
    tripode: Tripode | None = None,
) -> int:
    _verificar_puerto_libre(configuracion.puerto)
    aplicacion = crear_aplicacion(motor, configuracion, tripode)
    ajustes_uvicorn = uvicorn.Config(
        aplicacion,
        host=HOST_LOCAL,
        port=configuracion.puerto,
        log_level="warning",
        timeout_graceful_shutdown=TIMEOUT_CIERRE_SEGUNDOS,
    )
    servidor = uvicorn.Server(ajustes_uvicorn)
    sighup_anterior = _registrar_senal_sighup(servidor)
    try:
        servidor.run()
    except SystemExit:
        error_inicio = aplicacion.state.contexto.error_inicio
        if error_inicio is not None:
            raise error_inicio from None
        raise
    finally:
        if sighup_anterior is not None and hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, sighup_anterior)
        if configuracion.gestionar_motor:
            motor.cerrar()
    return 0


def main(argumentos: list[str] | None = None) -> int:
    opciones = _parsear_argumentos(argumentos)
    try:
        motor, clase_ficha = _crear_motor_real(opciones)
        configuracion = ConfiguracionServidor(
            puerto=opciones.puerto,
            abrir_navegador=not opciones.sin_navegador,
            gestionar_motor=True,
            clase_ficha=clase_ficha,
            crear_brazo=_crear_brazo_real,
            canal=opciones.canal,
        )
        tripode = Tripode(opciones.carpeta_videos, odometria=motor.odometria)
        return arrancar_servidor(motor, configuracion, tripode)
    except KeyboardInterrupt:
        return 0
    except Exception as error:  # noqa: BLE001
        print(f"Error al iniciar el servidor de grabación: {error}", file=sys.stderr)
        return 1


# --- Entrada ---

if __name__ == "__main__":
    raise SystemExit(main())
