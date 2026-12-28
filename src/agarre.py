"""Piloto de agarre por tandas con inferencia remota de LeRobot."""

import json
import math
from contextlib import suppress
from dataclasses import dataclass
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

import numpy as np
from lerobot.inference import (
    ChunkRequest,
    ExecutionMode,
    FeatureSpec,
    ObservationSnapshot,
    RemoteInferenceConfig,
)
from lerobot.policies.rtc.action_queue import QueueSnapshot
from lerobot.remote_inference.client import RemoteClient, RequestCancelled
from lerobot.remote_inference.protocol import (
    AdmissionDeniedError,
    ErrorCode,
    ProtocolError,
)

from conexion_lekiwi import ALTO_CAMARA, ANCHO_CAMARA
from grabacion_dataset import TAMANOS, TRADUCCION
from grabacion_motor import (
    BASE_QUIETA,
    PERIODO,
    RANGO_BRAZO,
    VELOCIDAD_BRAZO,
    FalloAgarre,
    OrdenNoPermitida,
)

# --- Constantes ---

NOMBRES = (*RANGO_BRAZO, *BASE_QUIETA)
SEMANTICA = "lekiwi-grados-pinza-porcentaje"
ESTADO = "observation.state"
FORMA_RGB = (ALTO_CAMARA, ANCHO_CAMARA, 3)
SEMANTICA_RGB = {"front": "rgb-frontal", "wrist": "rgb-pinza"}
PLAZO_S = 5.0
REINTENTO_S = 2.0
VIGILANCIA_S = 0.1
PLEGADO_S = 1.0
PLEGADO = {
    "arm_shoulder_lift.pos": -102.5,
    "arm_elbow_flex.pos": 95.5,
    "arm_wrist_flex.pos": 72.2,
}
TOLERANCIA_GRADOS = 5
GIRO_MAXIMO_GRADOS = 20
SALIDA_GRADOS = 15
SIN_AGARRE = "Todavía no sé agarrar piezas."
SIN_SERVIDOR = (
    "El servidor de agarre no responde. Comprueba que esté encendido y conectado."
)
INCOMPATIBLE = "El servidor no ofrece el modelo de agarre con los ajustes esperados."
TANDA_INVALIDA = "El modelo ha enviado un movimiento de brazo inválido."

# --- Tipos ---


@dataclass(frozen=True)
class _Modelo:
    camaras: dict[str, str]
    cantidad: int
    ejecutar: int


@dataclass
class _Peticion:
    vista: tuple[float, dict]
    tarea: str
    primera: bool
    anulada: bool = False
    respuesta: list | None = None

    def caducada(self):
        return monotonic() - self.vista[0] > PLAZO_S


# --- Estado ---

MODELOS = {
    "pi05": _Modelo({"wrist": "left_wrist_0_rgb", "front": "base_0_rgb"}, 50, 25),
    "vla_jepa": _Modelo(
        {"front": "exterior_1_left", "wrist": "exterior_2_left"}, 15, 15
    ),
}


# --- Internas ---


def _tarea(etiqueta):
    tamano, _, color = etiqueta.strip().lower().partition(" ")
    if tamano not in TAMANOS:
        raise OrdenNoPermitida("No conozco ese tamaño de pieza.")
    if color not in TRADUCCION:
        raise OrdenNoPermitida("No conozco ese color de pieza.")
    return f"Pick up the {TRADUCCION[color]} {tamano} LEGO brick"


def _vector(nombre):
    return FeatureSpec(
        nombre, (len(NOMBRES),), "float32", names=NOMBRES, semantics=SEMANTICA
    )


def _entradas(modelo):
    camaras = (
        FeatureSpec(
            f"observation.images.{nombre}",
            FORMA_RGB,
            "uint8",
            kind="rgb",
            semantics=SEMANTICA_RGB[camara],
        )
        for camara, nombre in modelo.camaras.items()
    )
    return (_vector(ESTADO), *camaras)


def _solicitud(modelo, peticion, generacion):
    instante, vista = peticion.vista
    postura = [vista[clave] for clave in RANGO_BRAZO]
    datos = {ESTADO: np.array([*postura, *BASE_QUIETA.values()], dtype=np.float32)}
    # El host codifica RGB directamente con OpenCV. Al decodificar se recupera RGB.
    for camara, nombre in modelo.camaras.items():
        imagen = vista[camara]
        if imagen.shape != FORMA_RGB or imagen.dtype != np.uint8:
            raise FalloAgarre("La imagen del robot no tiene el formato esperado.")
        datos[f"observation.images.{nombre}"] = imagen
    muestra = ObservationSnapshot(
        datos, instante, peticion.tarea, observation_id=uuid4().hex
    )
    return ChunkRequest(
        muestra,
        QueueSnapshot(generacion, 0, 0, None, None, ()),
        uuid4().hex,
        generacion,
        ExecutionMode.CHUNK,
        0,
        monotonic(),
    )


def _acciones(modelo, tanda):
    valores = np.asarray(tanda.canonical_actions)
    if (
        valores.shape != (modelo.cantidad, len(NOMBRES))
        or valores.dtype != np.float32
        or not np.isfinite(valores).all()
    ):
        raise FalloAgarre(TANDA_INVALIDA)
    brazo = valores[: modelo.ejecutar, : len(RANGO_BRAZO)]
    minimos, maximos = zip(*RANGO_BRAZO.values())
    return np.clip(brazo, minimos, maximos).tolist()


def _pasos(orden, acciones):
    for accion in acciones:
        destino = dict(zip(RANGO_BRAZO, accion, strict=True))
        diferencia = {clave: valor - orden[clave] for clave, valor in destino.items()}
        distancia = max(map(abs, diferencia.values()))
        ciclos = max(1, math.ceil(distancia / VELOCIDAD_BRAZO))
        for ciclo in range(1, ciclos):
            yield {
                clave: orden[clave] + salto * ciclo / ciclos
                for clave, salto in diferencia.items()
            }
        yield destino
        orden = destino


def _motivo(error):
    if isinstance(error, FalloAgarre):
        return str(error)
    if isinstance(error, AdmissionDeniedError):
        return "El servidor de agarre está ocupado. Espera a que quede libre."
    if isinstance(error, ProtocolError):
        if error.code == ErrorCode.TIMEOUT:
            return SIN_SERVIDOR
        if error.code == ErrorCode.MALFORMED:
            return TANDA_INVALIDA
        return INCOMPATIBLE
    return SIN_SERVIDOR


class _Intento:
    def __init__(self, sesion, tarea):
        self._sesion = sesion
        self._tarea = tarea
        self._pasos = iter(())
        self._anterior = None
        self._pendiente = None
        self._salio = False
        self._desde = None

    def cancelar(self):
        if self._pendiente:
            self._pendiente.anulada = True

    def avanzar(self, orden, vista):
        if self._pendiente and self._pendiente.caducada():
            raise FalloAgarre(SIN_SERVIDOR)
        if self._pendiente and self._pendiente.respuesta is not None:
            self._pasos = _pasos(orden, self._pendiente.respuesta)
            self._pendiente = None
        siguiente = next(self._pasos, None)
        if siguiente is not None:
            self._anterior = vista[0]
            return siguiente
        if self._pendiente is None and vista[0] != self._anterior:
            self._pendiente = _Peticion(vista, self._tarea, self._anterior is None)
            self._sesion.put(self._pendiente)
        return orden

    def plegado(self, instante, postura):
        lejos = max(abs(postura[clave] - valor) for clave, valor in PLEGADO.items())
        if lejos >= SALIDA_GRADOS:
            self._salio = True
        giro = abs(postura["arm_shoulder_pan.pos"])
        if not self._salio or lejos > TOLERANCIA_GRADOS or giro > GIRO_MAXIMO_GRADOS:
            self._desde = None
            return False
        if self._desde is None:
            self._desde = instante
        return instante - self._desde >= PLEGADO_S


# --- API pública ---


class Agarre:
    def __init__(self, ruta):
        self._parar = Event()
        self._hilo = None
        self._estado: str | SimpleQueue[_Peticion] = SIN_AGARRE
        self.configurado = True
        try:
            ajustes = json.loads(ruta.read_text(encoding="utf-8"))
            nombre, direccion = ajustes["modelo"], ajustes["direccion"]
            self._modelo = MODELOS[nombre]
            if not isinstance(direccion, str) or not direccion.startswith("tcp/"):
                raise ValueError
            self._config = RemoteInferenceConfig(
                deployment=f"lekiwi_{nombre}",
                endpoint=direccion,
                semantics=SEMANTICA,
                mode="chunk",
                chunk_merge="append",
                encoding="jpeg",
                handshake_timeout_s=PLAZO_S,
                action_timeout_s=PLAZO_S,
            )
        except FileNotFoundError:
            self.configurado = False
            return
        except (OSError, KeyError, TypeError, ValueError):
            self._estado = "Revisa la dirección y el modelo en agarre.json."
            return
        self._estado = "Estoy conectando con el servidor de agarre."
        self._hilo = Thread(target=self._conectar, name="agarre", daemon=True)
        self._hilo.start()

    def _conectar(self):
        while not self._parar.is_set():
            cliente = None
            try:
                cliente = RemoteClient.connect(self._config)
                self._sesion(cliente)
            except Exception as error:  # noqa: BLE001
                self._estado = _motivo(error)
            if cliente is not None:
                with suppress(Exception):
                    cliente.close()
            self._parar.wait(REINTENTO_S)

    def _sesion(self, cliente):
        if cliente.capabilities.execution_steps != self._modelo.cantidad:
            raise FalloAgarre(INCOMPATIBLE)
        cliente.admit(
            features=_entradas(self._modelo),
            action_feature=_vector("action"),
            semantics=SEMANTICA,
            action_interval=PERIODO,
            mode="chunk",
        )
        # La identidad de la cola invalida también las tandas en curso al reconectar.
        peticiones = SimpleQueue()
        self._estado = peticiones
        while not self._parar.is_set():
            if not cliente.present:
                raise ConnectionError
            try:
                peticion = peticiones.get(timeout=VIGILANCIA_S)
            except Empty:
                continue
            with suppress(RequestCancelled):
                self._inferir(cliente, peticion)
            if peticion.caducada():
                raise TimeoutError

    def _inferir(self, cliente, peticion):
        def cancelada():
            return (
                peticion.anulada
                or self._parar.is_set()
                or peticion.caducada()
                or not cliente.present
            )

        if cancelada():
            return
        if peticion.primera:
            cliente.control("reset", cliente.generation + 1, cancelled=cancelada)
        solicitud = _solicitud(self._modelo, peticion, cliente.generation)
        tanda = cliente.infer(solicitud, cancelled=cancelada)
        if not cancelada():
            peticion.respuesta = _acciones(self._modelo, tanda)

    def disponible(self) -> str | None:
        estado = self._estado
        return estado if isinstance(estado, str) else None

    def piloto(self, etiqueta: str):
        """Genera órdenes sin esperar al servidor. Cerrar el generador anula la petición."""
        sesion = self._estado
        if isinstance(sesion, str):
            raise OrdenNoPermitida(sesion)
        tarea = _tarea(etiqueta)

        def planificar(orden, ver):
            intento = _Intento(sesion, tarea)
            try:
                while self._estado is sesion:
                    vista = ver()
                    if intento.plegado(*vista):
                        return
                    orden = intento.avanzar(orden, vista)
                    yield orden
                raise FalloAgarre(self.disponible() or SIN_SERVIDOR)
            finally:
                intento.cancelar()

        return planificar

    def cerrar(self):
        self._parar.set()
        if self._hilo:
            self._hilo.join()
        self._estado = SIN_AGARRE
