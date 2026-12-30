"""Control y grabación de demostraciones del LeKiwi."""

import math
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from itertools import chain
from numbers import Real
from pathlib import Path
from typing import Any

import cv2
import zmq

from conexion_lekiwi import (
    cerrar_cliente,
    cerrar_maestro,
    conectar_cliente,
    conectar_maestro,
    ruta_estable,
)
from grabacion_dataset import (
    CAMARAS,
    COLORES,
    FPS,
    PIEZAS_REALES,
    TAMANOS,
    Archivo,
    Escritura,
)
from odometria import Odometria
from reconexion import MOTORES, CanalHost, explicar_fallo

# --- Constantes ---

CARPETA = Path.home() / "lekiwi-datasets" / "agarre_lego"
PERIODO = 1 / FPS
CADUCIDAD_BASE = 0.2
CADUCIDAD_DATOS = 0.5
CORTE_BREVE_S = 3.0
ESPERA_WIFI = "Wifi floja, espero…"
IMAGEN = "imagen del robot"
LEADER = "leader"
ENVIO = "envío al robot"
CORTES_ROBOT = {IMAGEN, ENVIO}
PLAZO_RELANZAR_S = 90
ROBOT_TARDA = (
    "El robot tarda en arrancar y puede coger fuerza en cualquier momento. "
    "Espera y vuelve a pulsar Reconectar."
)
LEADER_CAIDO = "El leader no responde. Revisa su USB y su alimentación."
SUJETAR = "Sujeta el brazo y aparta las manos: al reconectar, los motores cogen fuerza."
RECONECTADO = "Reconectado. Para usar el leader, iguala las posturas y pulsa P."
MAXIMO_SALTOS_LEADER = 5
DIFERENCIA_LIMITE = 30
VELOCIDAD_LINEAL = 0.1
VELOCIDAD_ANGULAR = 30
# Medido el 24-dic-2026: las ruedas de este robot cuentan un tercio más de giro del real.
ESCALA_GIRO = 0.75
ORDEN_BASE_MAXIMA = 1.5
DURACION_MINIMA = 1
MILISEGUNDOS = 1000
BASE_QUIETA = {"x.vel": 0.0, "y.vel": 0.0, "theta.vel": 0.0}
AUTONOMO = "autonomo"
SOSTENIDO = "sostenido"
PINZA = "arm_gripper.pos"
# Topes del SO-101 en grados desde la mitad del recorrido; la pinza, en % de apertura.
RANGO_BRAZO = {
    "arm_shoulder_pan.pos": (-110, 110),
    "arm_shoulder_lift.pos": (-105, 105),
    "arm_elbow_flex.pos": (-100, 100),
    "arm_wrist_flex.pos": (-100, 100),
    "arm_wrist_roll.pos": (-160, 160),
    PINZA: (0, 100),
}
# De 238 extremos de las 119 demos, solo una muñeca se aparta más de 5°.
PLEGADO = {
    "arm_shoulder_lift.pos": -102.5,
    "arm_elbow_flex.pos": 95.5,
    "arm_wrist_flex.pos": 72.2,
}
TOLERANCIA_PLEGADO = 5
GIRO_PLEGADO = 20
# Medianas de las 119 demos con el brazo plegado y la pinza cerrada y vacía.
POSTURA_NATURAL = dict(zip(RANGO_BRAZO, (1.5, -102.5, 95.5, 72.0, 0.0, 1.5)))
LEJOS_DE_NATURAL = 20
GIROS_RECTOS = {"arm_shoulder_pan.pos": 0, "arm_wrist_roll.pos": 0}
DESPLEGADO = "El brazo está desplegado"
AYUDA_PLEGAR_ADMIN = "Pulsa P y pliégalo con el leader."
AYUDA_PLEGAR = "Pulsa «Llevar a reposo»."
NOMBRES_BRAZO = dict(zip(RANGO_BRAZO, MOTORES.values()))
# Extendido y quieto, el peso deja el hombro y el codo esto por debajo de su orden.
CAIDA_BRAZO = {"arm_shoulder_lift.pos": 1, "arm_elbow_flex.pos": 2}
# En unidades por ciclo: 24 por segundo.
VELOCIDAD_BRAZO = 0.8
CAMBIO_MAXIMO = 1.0
# En las 119 demos, con la orden a 0,8 por ciclo o menos, el brazo va como mucho 7,2 por detrás.
# A partir de 10 el robot ya recorta la orden (SALTO_MAXIMO_GRADOS en arrancar_teleop.sh).
RETRASO_MAXIMO = 10
# Cerrada a tope, a la pinza le cuesta arrancar: en las demos hasta 0,2 s, y algún día 0,4.
ESPERA_PINZA_S = 1.0
SIN_IMAGEN_MAXIMO = 0.1
# Lo que el leader puede moverse sin imagen, al enseñar, sin que se pierda parte del gesto.
CAMBIO_SIN_IMAGEN = 10
DURACION_AUTONOMA_MAXIMA = 60
SIN_AVANCE_MAXIMO_S = 12
# Sin contar lo que tarda el servidor. Al ritmo del brazo solo, las 119 demos llegan a 34 s.
MOVIMIENTO_INTENTO_MAXIMO_S = 60
AVANCE_MINIMO = 2.0
# El atasco se detecta al ciclo siguiente de superar el retraso máximo.
MARGEN_RETENCION = RETRASO_MAXIMO + CAMBIO_MAXIMO
ESTABILIDAD_S = 0.25
IMAGENES_ESTABLES = 5
IMAGENES_QUIETAS = 10
VAIVEN_MAXIMO = 0.5
# Quieto, el brazo queda como mucho a 3,3 de su orden.
RETRASO_LLEGADA = 4
# Al andar, el brazo cede con el peso de la pieza y con las vibraciones.
TOLERANCIA_EN_VIAJE = TOLERANCIA_PLEGADO + RETRASO_LLEGADA
ESPERA_LLEGADA = 2.0

# Apagado pero con el USB puesto, cada lectura del leader tarda unos 0,2 s en fallar.
REINTENTO_LEADER = 1.0

# --- Tipos ---


@dataclass(frozen=True)
class ConfigGrabacion:
    ip: str
    carpeta_dataset: Path = CARPETA
    puerto_leader: str = "/dev/ttyACM0"
    robot_id: str = "lekiwi_lego"
    leader_id: str = "lekiwi_leader"
    canal: Path | None = None


@dataclass(frozen=True)
class FichaEpisodio:
    tamano: str
    color: str
    lugar: str


class OrdenNoPermitida(Exception):
    pass


class _FalloRobot(Exception):
    """Su texto ya dice qué hay que revisar."""


class FalloBrazo(Exception):
    """Su texto ya dice por qué se ha parado el brazo; un piloto también puede lanzarla."""


class FalloAgarre(FalloBrazo):
    """Con lecturas y motores sanos, mantener la última orden sin volver al leader."""


@dataclass(frozen=True)
class LecturaBrazo:
    """`fase`: quieto | moviendo | hecho | fallo; `mando`: pausado | leader | autonomo | sostenido.

    La pinza vale None sin lecturas recientes y estables.
    """

    fase: str = "quieto"
    motivo: str = ""
    mando: str = LEADER
    escuchando: bool = False
    pinza: float | None = None
    pinza_ordenada: float | None = None


@dataclass
class _Reconexion:
    robot: bool
    leader: bool
    limite: float
    relanzado: bool = False
    cambio_usb: bool = False


@dataclass
class _Medida:
    inicio: float = 0.0
    fin: float = 0.0
    cantidad: int = 0
    repetidos: int = 0
    saltos_leader: int = 0
    anterior: dict | None = None

    def registrar(self, observacion):
        self.cantidad += 1
        self.repetidos += observacion is self.anterior
        self.anterior = observacion

    def segundos(self):
        return (self.fin or time.monotonic()) - self.inicio if self.inicio else 0.0

    def resumen(self):
        segundos = self.segundos()
        return {
            "segundos": segundos,
            "fps_real": self.cantidad / segundos if segundos else 0.0,
            "fotogramas_repetidos_pct": 100 * self.repetidos / max(self.cantidad, 1),
        }


# --- Internas ---


def _imagenes(observacion):
    resultado = {}
    for nombre in CAMARAS:
        imagen = cv2.cvtColor(observacion[nombre], cv2.COLOR_RGB2BGR)
        correcto, datos = cv2.imencode(".jpg", imagen)
        if not correcto:
            raise RuntimeError(f"No se pudo codificar la cámara {nombre}")
        resultado[nombre] = datos.tobytes()
    return resultado


def _diferencia(observacion, brazo):
    diferencias = {
        clave: abs(float(valor) - observacion[clave]) for clave, valor in brazo.items()
    }
    if not all(map(math.isfinite, diferencias.values())):
        raise RuntimeError("Lectura de articulación inválida")
    clave = max(diferencias, key=diferencias.get)
    return diferencias[clave], clave.removeprefix("arm_").removesuffix(".pos")


def _cambio(postura, anterior):
    return max(abs(valor - anterior[clave]) for clave, valor in postura.items())


def _en_rango(postura):
    return postura.keys() == RANGO_BRAZO.keys() and all(
        isinstance(valor, Real)
        and not isinstance(valor, bool)
        and RANGO_BRAZO[clave][0] <= valor <= RANGO_BRAZO[clave][1]
        for clave, valor in postura.items()
    )


def esta_plegado(postura, tolerancia=TOLERANCIA_PLEGADO):
    return (
        _cambio(PLEGADO, postura) <= tolerancia
        and abs(postura["arm_shoulder_pan.pos"]) <= GIRO_PLEGADO
        and abs(postura["arm_wrist_roll.pos"]) <= GIRO_PLEGADO
    )


def _motivo_desplegado(postura, tolerancia=TOLERANCIA_PLEGADO):
    if esta_plegado(postura, tolerancia):
        return ""
    lejos, cual = _diferencia(postura, PLEGADO)
    if lejos <= tolerancia:
        lejos, cual = _diferencia(postura, GIROS_RECTOS)
    nombre = NOMBRES_BRAZO[f"arm_{cual}.pos"]
    return f"{DESPLEGADO} ({nombre} a {lejos:.1f}°)."


def _ayuda_plegado(motivo, con_leader):
    return f"{motivo} {AYUDA_PLEGAR_ADMIN if con_leader else AYUDA_PLEGAR}"


def _exigir_brazo_plegado(postura, con_leader, tolerancia=TOLERANCIA_PLEGADO):
    if motivo := _motivo_desplegado(postura, tolerancia):
        raise OrdenNoPermitida(_ayuda_plegado(motivo, con_leader))


def _sin_peso(postura):
    """La orden que deja el brazo quieto en `postura`."""
    return {
        clave: max(valor - CAIDA_BRAZO.get(clave, 0), RANGO_BRAZO[clave][0])
        for clave, valor in postura.items()
    }


def _acercar(anterior, destino, paso=VELOCIDAD_BRAZO):
    return {
        clave: anterior[clave] + max(-paso, min(paso, valor - anterior[clave]))
        for clave, valor in destino.items()
    }


def _exigir_orden_segura(orden, anterior):
    if orden.keys() != anterior.keys():
        raise FalloBrazo("El movimiento del brazo está incompleto.")
    for clave, valor in orden.items():
        minimo, maximo = RANGO_BRAZO[clave]
        if not minimo <= valor <= maximo:
            raise FalloBrazo(
                f"El movimiento se sale del recorrido: {NOMBRES_BRAZO[clave]}."
            )
        if not abs(valor - anterior[clave]) <= CAMBIO_MAXIMO:
            raise FalloBrazo(
                f"El movimiento da un salto brusco: {NOMBRES_BRAZO[clave]}."
            )


# --- API pública ---


class MotorGrabacion:
    def __init__(self, config: ConfigGrabacion) -> None:
        self._config = config
        self._canal = CanalHost(config.canal, config.ip) if config.canal else None
        self._reconexion = None
        self._fallo_reconexion = ""
        self._reconectado = False
        self._carpeta = config.carpeta_dataset.expanduser().absolute()
        self._pila = ExitStack()
        self._cerrojo = threading.RLock()
        self._parar = threading.Event()
        self._hilo = None
        self._fase = "pausado"
        self._iniciar_lecturas()
        self._iniciar_brazo()
        self._avisar("")
        self._medida = _Medida()
        self._escritura = None
        self._demos_prestadas = False
        self._recontar([])
        self.odometria = Odometria(ESCALA_GIRO)

    def _iniciar_lecturas(self):
        self._observacion = None
        self._ultima_lectura = {IMAGEN: 0.0, LEADER: 0.0}
        self._cortes = {}
        self._viajando = False
        self._espera_wifi = None
        self._wifi_recuperada = None
        self._ultimo_corte = ""
        self._seguimiento_interrumpido = False
        self._motivo_descarte = ""
        self._imagenes = {}
        self._distancia = 0.0
        self._articulacion = ""
        self._primer_envio = False
        self._pausa_pendiente = False
        self._vence = 0.0
        self._base = BASE_QUIETA
        self._base_enviada = BASE_QUIETA

    def _iniciar_leader(self):
        self._leader = None
        self._reintento_leader = 0.0
        self._maestro = None
        self._pila.callback(self._cerrar_maestro)
        self.leader_pedido = False
        self._leader_habilitado = False

    def _iniciar_brazo(self):
        self._iniciar_leader()
        self._mando = LEADER
        self._orden = None
        self._partida = None
        self._postura = None
        self._postura_nueva = False
        self._instante_postura = 0.0
        self._ventana = deque(maxlen=IMAGENES_QUIETAS)
        self._pinza_quieta = None
        self._pinza_al_dia = 0.0
        self._agarre = None
        self._estable_desde = 0.0
        self._estables = 0
        self._referencia = None
        self._alcanzando = False
        self._piloto = None
        self._planificar_agarre = None
        self._comprobar_agarre = None
        self._referencia_avance = None
        self._agotado = None
        self._limite_piloto = 0.0
        self._ciclos_intento = 0
        self._plan_reposo = None
        self._movimiento = LecturaBrazo()
        self._oyente = None
        self._escuchada = None

    def _exigir(self, *fases):
        if self._parar.is_set() or self._hilo is None or self._fase not in fases:
            raise OrdenNoPermitida(f"Orden no disponible en fase {self._fase}.")
        if self._pausa_pendiente:
            raise OrdenNoPermitida("Pausa en curso.")

    def _recontar(self, fichas):
        self._conteo = {tamano: dict.fromkeys(COLORES, 0) for tamano in TAMANOS}
        self._ultimo = None
        self._guardados = 0
        for ficha in fichas:
            self._contar(ficha)

    def _contar(self, ficha):
        self._conteo[ficha["tamano"]][ficha["color"]] += 1
        self._ultimo = ficha
        self._guardados += 1

    def _cancelar(self):
        if self._escritura and self._fase in ("grabando", "revision"):
            self._escritura.terminar()
            self._escritura = None
            self._medida = _Medida()

    def _avisar(self, mensaje, admin=""):
        self._mensaje = mensaje
        self._mensaje_admin = admin if self.leader_pedido else ""

    def _error(self, error):
        with self._cerrojo:
            self._parar.set()
            self._cancelar()
            self._cortar_movimiento("fallo", f"Control detenido. {error}")
            self._espera_wifi = None
            self._fase = "error"
            self._avisar(f"Control detenido. {error}")

    def _escribir(self, escritura):
        try:
            self._archivo.escribir(escritura)
        except Exception as error:  # noqa: BLE001
            if not escritura.cancelada.is_set():
                self._error(f"No se pudo guardar el episodio. {error}")
            return
        with self._cerrojo:
            if escritura.resumen is None:
                return
            self._contar(escritura.resumen)
            self._escritura = None
            self._medida = _Medida()
            if self._fase != "error":
                self._finalizar_episodio()

    def _finalizar_episodio(self):
        if not self._parar.is_set():
            self._detectar_cortes(time.monotonic())
        self._fase = "pausado" if self._seguimiento_interrumpido else "listo"
        if self._seguimiento_interrumpido:
            self._avisar_corte()

    def _avisar_corte(self):
        aviso = "Datos recuperados."
        if self._ultimo_corte == ENVIO:
            aviso = "Datos recuperados tras el fallo de envío al robot."
        if self._cortes:
            aviso = f"Corte de {' y '.join(sorted(self._cortes))}."
        neutro = aviso
        if LEADER in self._cortes:
            robot = sorted(CORTES_ROBOT.intersection(self._cortes))
            neutro = f"Corte de {' y '.join(robot)}." if robot else ""
        if self._motivo_descarte:
            aviso += f" Se ha descartado la demo por {self._motivo_descarte}."
        if self._fase in ("revision", "guardando"):
            aviso += " Demo conservada. Seguimiento en pausa."
        if self._reconectado and not self._cortes:
            neutro, aviso = "Reconectado.", RECONECTADO
        self._avisar(neutro, aviso)

    def _cortar_movimiento(self, fase, motivo=""):
        self._oyente = None
        self._cancelar_piloto()
        if self._movimiento.fase == "moviendo":
            self._movimiento = LecturaBrazo(fase, motivo)

    def _cancelar_piloto(self):
        self._plan_reposo = None
        if self._comprobar_agarre and self._piloto is not None:
            self._piloto.close()
        self._piloto = None

    def _interrumpir(self):
        self._espera_wifi = self._partida = None
        self._cortar_movimiento("fallo", "Se ha cortado la conexión con el robot.")
        self._mando = LEADER
        self._alcanzando = False
        self._seguimiento_interrumpido = True
        self._base = BASE_QUIETA
        self._vence = 0.0
        self._pausa_pendiente = False
        self._primer_envio = False
        if self._fase == "grabando":
            self._motivo_descarte = "el corte"
            if self._medida.saltos_leader > MAXIMO_SALTOS_LEADER:
                self._motivo_descarte = (
                    f"{self._medida.saltos_leader} ciclos sin lectura del leader"
                )
            self._cancelar()
        if self._fase in ("grabando", "listo"):
            self._fase = "pausado"

    def _registrar_corte(self, fuente, evento, duracion):
        hora = time.strftime("%H:%M:%S")
        print(
            f"{hora} {evento} de corte de {fuente}, fase {self._fase}, duración {duracion:.3f} s",
            file=sys.stderr,
            flush=True,
        )

    def _iniciar_corte(self, fuente, inicio, ahora):
        if fuente in self._cortes:
            if self._pausa_pendiente:
                self._parar_por_corte(fuente, ahora)
            return
        self._registrar_corte(fuente, "Inicio", ahora - inicio)
        self._reconectado = False
        if not self._cortes:
            self._fallo_reconexion = ""
        self._cortes[fuente] = inicio
        self._ultimo_corte = fuente
        if fuente not in CORTES_ROBOT or not self._puede_esperar_wifi():
            self._parar_por_corte(fuente, ahora)
            return
        if self._espera_wifi is not None:
            self._espera_wifi = min(self._espera_wifi, inicio)
            return
        self._espera_wifi = inicio
        self._base = BASE_QUIETA
        self._vence = 0.0
        if self._comprobar_agarre and self._agotado is None:
            self._cancelar_piloto()

    def _puede_esperar_wifi(self):
        return (
            self._fase == "listo"
            and not self._pausa_pendiente
            and self._partida is None
            and self._mando != LEADER
            and self._plan_reposo is None
            and (self._mando == AUTONOMO or self._viajando)
        )

    def _parar_por_corte(self, fuente, ahora):
        if fuente != ENVIO:
            self._retener_brazo(ahora)
        elif self._mando != LEADER and self._partida is None:
            self._preparar_retencion(ahora)
        self._interrumpir()
        if fuente != LEADER:
            self._olvidar_postura()
        self._avisar_corte()

    def _detectar_cortes(self, ahora):
        for fuente, anterior in self._ultima_lectura.items():
            if fuente == LEADER and (
                not self._leader_habilitado
                or not self.leader_pedido
                or self._mando != LEADER
            ):
                continue
            if ahora - anterior > CADUCIDAD_DATOS and fuente not in self._cortes:
                self._iniciar_corte(fuente, anterior, ahora)
        if self._espera_wifi is not None and ahora - self._espera_wifi > CORTE_BREVE_S:
            self._parar_por_corte(ENVIO if ENVIO in self._cortes else IMAGEN, ahora)

    def _esperar_wifi(self, ahora):
        try:
            self._cliente.send_action(self._orden | BASE_QUIETA)
        except zmq.Again:
            self._iniciar_corte(ENVIO, ahora, time.monotonic())
            return
        if (
            not self._postura_nueva
            or ahora - self._instante_postura > SIN_IMAGEN_MAXIMO
        ):
            return
        self._cerrar_corte(ENVIO, ahora)
        duracion = ahora - self._espera_wifi
        self._espera_wifi = None
        self._wifi_recuperada = ahora
        self._limite_piloto += duracion
        if self._agotado is not None:
            self._agotado += duracion
        elif self._mando == AUTONOMO and self._comprobar_agarre:
            self._piloto = iter(
                self._planificar_agarre(dict(self._orden), self._vista_agarre)
            )

    def _cerrar_corte(self, fuente, instante):
        if fuente in self._cortes:
            inicio = self._cortes.pop(fuente)
            self._registrar_corte(fuente, "Fin", instante - inicio)
            if self._espera_wifi is None and self._mando == LEADER:
                self._avisar_corte()

    def _recibir(self, fuente, instante):
        self._ultima_lectura[fuente] = instante
        self._cerrar_corte(fuente, instante)
        if fuente == IMAGEN and self._espera_wifi is None:
            self._cerrar_corte(ENVIO, instante)

    def _saltar_lectura(self, ahora):
        if self._fase != "grabando":
            return
        self._medida.saltos_leader += 1
        if self._medida.saltos_leader > MAXIMO_SALTOS_LEADER:
            self._iniciar_corte(LEADER, self._ultima_lectura[LEADER], ahora)

    def _leer_brazo(self):
        ahora = time.monotonic()
        if (
            self._maestro is None
            or not self.leader_pedido
            or not self._leader_habilitado
        ):
            return None
        siguiendo = self._mando == LEADER and self._fase != "pausado"
        if not siguiendo and ahora < self._reintento_leader:
            return None
        try:
            maestro = self._maestro.get_action()
        except Exception:  # noqa: BLE001
            self._reintento_leader = ahora + REINTENTO_LEADER
            return None
        return {
            clave: maestro[clave.removeprefix("arm_")] for clave in self._articulaciones
        }

    def _robot_reconectable(self):
        cortado = bool(CORTES_ROBOT & self._cortes.keys())
        caido = self._canal is None or self._canal.caido()
        return cortado and (caido or self._cliente is None)

    def _motivo_corte(self, robot):
        if not robot:
            return LEADER_CAIDO
        return self._canal.causa() if self._canal else explicar_fallo("timed out")

    def _estado_reconexion(self):
        robot, leader = (
            self._robot_reconectable(),
            self.leader_pedido and LEADER in self._cortes,
        )
        pendiente = self._reconexion and (self._reconexion.robot or self.leader_pedido)
        if self._fase != "pausado" or not (pendiente or robot or leader):
            return {"disponible": False, "en_curso": False, "mensaje": ""}
        if self._reconexion:
            return {"disponible": False, "en_curso": True, "mensaje": "Reconectando…"}
        fallo = self._fallo_reconexion
        if not self.leader_pedido and fallo == LEADER_CAIDO:
            fallo = ""
        motivo = fallo or self._motivo_corte(robot)
        mensaje = f"{motivo} {SUJETAR}" if robot else motivo
        return {"disponible": True, "en_curso": False, "mensaje": mensaje}

    def _cerrar_maestro(self):
        maestro, self._maestro = self._maestro, None
        if maestro is not None:
            cerrar_maestro(maestro, avisar_leader=self.leader_pedido)

    def _reabrir_maestro(self):
        self._cerrar_maestro()
        self._config = replace(
            self._config, puerto_leader=ruta_estable(self._config.puerto_leader)
        )
        self._reintento_leader = 0.0
        with ExitStack() as intento:
            self._maestro = conectar_maestro(self._config, intento, calibrar=False)
            # La pila del motor ya cierra el maestro vigente.
            intento.pop_all()

    def _relanzar_robot(self):
        # Cerrar antes: si no, el robot recibiría al volver las órdenes que quedaron en cola.
        if self._cliente:
            cerrar_cliente(self._cliente)
            self._cliente = None
        if self._canal and self._canal.caido():
            self._canal.relanzar()

    def _reabrir_cliente(self):
        with ExitStack() as intento:
            self._cliente = conectar_cliente(self._config, intento)
            self._pila.push(intento.pop_all())
        # El robot vuelve con fuerza donde lo hayan dejado, no en la última orden.
        self._orden = None
        self._olvidar_postura()

    def _robot_listo(self):
        if self._canal is None:
            return True
        if time.monotonic() > self._reconexion.limite:
            raise _FalloRobot(ROBOT_TARDA)
        if self._canal.relanzando():
            return False
        if self._canal.caido():
            raise _FalloRobot(self._canal.causa())
        return self._canal.escucha()

    def _reconectar_leader(self):
        if self.leader_pedido:
            self._leader_habilitado = True
            self._reabrir_maestro()
            return
        with self._cerrojo:
            if self._leader_habilitado:
                self._desactivar_leader()
        self._cerrar_maestro()

    def _avanzar_reconexion(self):
        pedida = self._reconexion
        try:
            if pedida.leader:
                self._reconectar_leader()
                pedida.leader = False
            if pedida.robot:
                if not pedida.relanzado:
                    self._relanzar_robot()
                    pedida.relanzado = True
                if not self._robot_listo():
                    return
                self._reabrir_cliente()
        except Exception as error:  # noqa: BLE001
            self._terminar_reconexion(error)
            return
        self._terminar_reconexion()

    def _terminar_reconexion(self, error=None):
        ahora = time.monotonic()
        with self._cerrojo:
            # Abrir una conexión detiene el bucle: lo que no estaba cortado sigue vigente.
            for fuente in self._ultima_lectura.keys() - self._cortes.keys():
                self._ultima_lectura[fuente] = ahora
            if self._reconexion.cambio_usb:
                # El cambio de modo no resuelve ni sustituye un aviso del robot.
                if error:
                    self._explicar(error)
            else:
                self._fallo_reconexion = self._explicar(error) if error else ""
                self._reconectado = error is None
            self._reconexion = None

    def _explicar(self, error):
        if self._reconexion.leader:
            if not self.leader_pedido:
                return ""
            print(f"Leader: {error}", file=sys.stderr, flush=True)
            return LEADER_CAIDO
        print(f"Robot: {error}", file=sys.stderr, flush=True)
        if isinstance(error, _FalloRobot):
            return str(error)
        return explicar_fallo(f"timed out {error}")

    def _pausar_leader(self):
        if self._fase == "grabando":
            self._interrumpir()
        if self._fase != "listo" or self._mando != LEADER:
            return
        # Entre P y el primer envío solo existe la postura de activación.
        consigna = self._orden or self._postura
        if (
            self._viajando
            and not self._pausa_pendiente
            and self._plegado_para_base(consigna)
        ):
            self._orden = consigna
            self._mando = SOSTENIDO
            self._agarre = self._orden[PINZA]
            self._alcanzando = self._primer_envio = False
            self._oyente = None
            return
        if not self._pausa_pendiente:
            self.pausar_seguimiento()
        if self._orden is not None:
            self._mandar(self._orden, time.monotonic())
        self._detener_leader()

    def _desactivar_leader(self):
        self._pausar_leader()
        self._leader_habilitado = False
        self._leader = None
        self._articulacion = ""
        self._distancia = 0.0
        if self._fallo_reconexion == LEADER_CAIDO:
            self._fallo_reconexion = ""
        corte_leader = self._cortes.pop(LEADER, None)
        if corte_leader is not None and self._cortes:
            self._avisar_corte()
        self._mensaje_admin = ""

    def _puede_cambiar_usb(self):
        # Cerrar el bus también puede bloquear mientras reintenta soltar los motores.
        return (
            not self._viajando
            and self._mando != AUTONOMO
            and self._partida is None
            and not self._pausa_pendiente
            and self._fase in ("listo", "pausado")
            and (self._fase == "pausado" or self._base_enviada == BASE_QUIETA)
            and (self._base == BASE_QUIETA or time.monotonic() >= self._vence)
        )

    def _atender_leader(self):
        with self._cerrojo:
            if self._reconexion or self._parar.is_set():
                return
            pedido = self.leader_pedido
            if not pedido and self._leader_habilitado:
                self._desactivar_leader()
            if self._leader_habilitado or (not pedido and self._maestro is None):
                return
            if self._puede_cambiar_usb():
                self._reconexion = _Reconexion(False, True, 0, cambio_usb=True)

    def _atender_conexiones(self):
        self._atender_leader()
        if self._reconexion:
            self._avanzar_reconexion()
            self._atender_leader()

    def _paso(self):
        self._atender_conexiones()
        observacion = self._observacion
        self._postura_nueva = False
        if self._cliente:
            observacion = self._cliente.get_observation()
        instante = time.monotonic()
        nueva = observacion is not self._observacion and all(
            c in observacion for c in CAMARAS
        )
        imagenes = _imagenes(observacion) if nueva else None
        brazo = self._leer_brazo()
        with self._cerrojo:
            if self._parar.is_set():
                return
            if not self.leader_pedido:
                brazo = None
            ahora = time.monotonic()
            self._detectar_cortes(ahora)
            if nueva and ahora - instante <= CADUCIDAD_DATOS:
                self._observacion, self._imagenes = observacion, imagenes
                self._recibir(IMAGEN, instante)
                self._anotar_postura(instante)
                self.odometria.anotar(observacion, instante)
            if brazo is None:
                self._saltar_lectura(ahora)
            else:
                self._recibir(LEADER, ahora)
            if self._observacion is not None:
                self._dirigir(brazo, ahora)

    def _dirigir(self, brazo, ahora):
        if brazo is not None and self._postura is not None:
            self._leader = brazo
            self._distancia, self._articulacion = _diferencia(self._postura, brazo)
        if self._fase == "pausado" or self._seguimiento_interrumpido:
            return
        if self._espera_wifi is not None:
            self._esperar_wifi(ahora)
        elif self._partida is not None:
            self._enviar_partida(ahora)
        elif self._mando != LEADER:
            self._llevar_brazo(ahora)
        elif brazo is not None:
            self._seguir_leader(brazo, ahora)

    def _olvidar_postura(self):
        self._postura = None
        self._instante_postura = 0.0
        self._articulacion = ""
        self._pinza_quieta = None
        self._ventana.clear()
        self._referencia = None

    def _anotar_estabilidad(self, postura, instante):
        seguida = instante - self._instante_postura <= CADUCIDAD_DATOS
        if (
            self._referencia is None
            or not seguida
            or _cambio(postura, self._referencia) > VAIVEN_MAXIMO
        ):
            self._estable_desde, self._referencia = instante, postura
            self._estables = 0
        self._estables += 1

    def _anotar_postura(self, instante):
        postura = {
            clave: self._observacion.get(clave, math.nan)
            for clave in self._articulaciones
        }
        if not _en_rango(postura):
            self._oyente = None
            self._olvidar_postura()
            return
        self._anotar_estabilidad(postura, instante)
        if self._orden is not None:
            self._ventana.append((postura, self._orden))
            self._anotar_pinza()
        self._postura, self._instante_postura = postura, instante
        self._postura_nueva = True

    def _anotar_pinza(self):
        vistas, ordenadas = zip(*((p[PINZA], o[PINZA]) for p, o in self._ventana))
        vaiven = max(max(vistas) - min(vistas), max(ordenadas) - min(ordenadas))
        quieta = len(self._ventana) == IMAGENES_QUIETAS and vaiven <= VAIVEN_MAXIMO
        self._pinza_quieta = (vistas[-1], ordenadas[-1]) if quieta else None
        return quieta

    def _retraso(self, postura, orden):
        # Cerrada sobre una pieza, la pinza nunca llega a su orden: solo cuenta si no abre.
        return _diferencia(postura, orden | {PINZA: max(orden[PINZA], postura[PINZA])})

    def _espera_a_la_pinza(self, ahora):
        """Aún puede abrirse: mientras, no se le pide más ni se da por atascada."""
        if self._orden[PINZA] - self._postura[PINZA] <= RETRASO_MAXIMO:
            self._pinza_al_dia = ahora
            return False
        return ahora - self._pinza_al_dia <= ESPERA_PINZA_S

    def _exigir_brazo_en_su_sitio(self, orden=None):
        retraso, cual = self._retraso(self._postura, orden or self._orden)
        if retraso > RETRASO_MAXIMO:
            raise FalloBrazo(
                f"El brazo no llega a donde tiene que ir ({cual}). "
                "Mira si ha chocado con algo."
            )

    def _exigir_lectura(self, ahora):
        if self._postura is None or ahora - self._instante_postura > CADUCIDAD_DATOS:
            raise FalloBrazo("No sé dónde está el brazo: sus lecturas no son fiables.")

    def _ha_llegado(self, ahora):
        """El brazo está quieto en la última orden, visto en varias imágenes seguidas."""
        if self._agotado is None:
            self._agotado = ahora
            self._ventana.clear()
        if len(self._ventana) == IMAGENES_QUIETAS and self._anotar_pinza():
            retrasos = [self._retraso(*vista)[0] for vista in self._ventana]
            if max(retrasos) <= RETRASO_LLEGADA:
                return True
        if ahora - self._agotado > ESPERA_LLEGADA:
            raise FalloBrazo(
                "El brazo no ha llegado al final del movimiento. Mira si algo lo frena."
            )
        return False

    def _vigilar_avance(self, ahora):
        if ahora > self._limite_piloto:
            if not self._comprobar_agarre:
                raise FalloBrazo("El movimiento del brazo dura demasiado.")
            raise FalloAgarre("El brazo lleva demasiado tiempo sin avanzar.")
        if not self._comprobar_agarre:
            return
        if self._ciclos_intento > MOVIMIENTO_INTENTO_MAXIMO_S * FPS:
            raise FalloAgarre("Llevo demasiado tiempo intentando coger la pieza.")
        if not self._postura_nueva:
            return
        if _cambio(self._postura, self._referencia_avance) >= AVANCE_MINIMO:
            self._referencia_avance = self._postura
            self._limite_piloto = ahora + SIN_AVANCE_MAXIMO_S

    def _siguiente_orden(self, ahora):
        self._exigir_lectura(ahora)
        if self._espera_a_la_pinza(ahora):
            sin_pinza = self._orden | {PINZA: self._postura[PINZA]}
            self._exigir_brazo_en_su_sitio(sin_pinza)
            return self._orden
        self._exigir_brazo_en_su_sitio()
        if self._mando == SOSTENIDO:
            return self._orden
        if ahora - self._instante_postura > SIN_IMAGEN_MAXIMO:
            return self._orden
        self._vigilar_avance(ahora)
        if self._piloto is None:
            return self._orden
        orden = next(self._piloto, None)
        if orden is None:
            if self._ha_llegado(ahora):
                if self._comprobar_agarre:
                    self._comprobar_agarre(self.lectura_brazo())
                self._piloto = None
            return self._orden
        orden = dict(orden)
        _exigir_orden_segura(orden, self._orden)
        self._ciclos_intento += orden != self._orden
        return orden

    def _fallar_brazo(self, error):
        self._cancelar_piloto()
        motivo = str(error)
        if not isinstance(error, FalloBrazo):
            motivo = f"El movimiento del brazo ha fallado. {error}"
        self._movimiento = LecturaBrazo("fallo", motivo)
        self._avisar(motivo, f"{motivo} Pulsa P para usar el leader.")
        self._vence = 0.0
        self._pausa_pendiente = True

    def _retencion(self, ahora):
        """Solo se alivia la última orden dentro del margen de atasco."""
        orden = self._orden
        if (
            self._postura is not None
            and ahora - self._instante_postura <= SIN_IMAGEN_MAXIMO
        ):
            sin_pinza = orden | {PINZA: self._postura[PINZA]}
            choque = _cambio(self._postura, sin_pinza) > RETRASO_MAXIMO
            if choque or self._mando != SOSTENIDO:
                destino = self._postura if choque else _sin_peso(self._postura)
                orden = _acercar(orden, destino, MARGEN_RETENCION)
        return orden | {PINZA: self._agarre}

    def _enviar_brazo(self, brazo, base):
        enviada = self._cliente.send_action(brazo | base)
        self._base_enviada = base
        if (
            self._pinza_quieta
            and abs(brazo[PINZA] - self._pinza_quieta[1]) > VAIVEN_MAXIMO
        ):
            self._pinza_quieta = None
        if self._mando == AUTONOMO and self._comprobar_agarre:
            self._agarre = brazo[PINZA]
        elif self._mando == AUTONOMO:
            self._agarre = min(self._agarre, brazo[PINZA])
        self._orden = brazo
        return enviada

    def _preparar_retencion(self, ahora):
        """Aunque el envío falle, después de P no se vuelve a mandar la pinza abierta."""
        destino = self._retencion(ahora)
        self._orden = self._orden | {PINZA: destino[PINZA]}
        return destino

    def _enviar_retencion(self, ahora):
        self._enviar_brazo(self._preparar_retencion(ahora), BASE_QUIETA)

    def _retener_brazo(self, ahora):
        """Si falla el enlace, solo el host puede detener el brazo."""
        if self._mando != LEADER and self._partida is None:
            with suppress(Exception):
                self._enviar_retencion(ahora)

    def _preparar_reposo(self, partida):
        self._partida = partida
        self._agarre = partida[PINZA]
        self._piloto = iter(self._plan_reposo(dict(partida), lambda: self._postura))

    def _enviar_partida(self, ahora):
        try:
            self._exigir_postura(ahora)
            if ahora - self._instante_postura > SIN_IMAGEN_MAXIMO:
                return
            if not self._plan_reposo and (motivo := _motivo_desplegado(self._postura)):
                raise OrdenNoPermitida(motivo)
            self._exigir_quieto()
            partida = self._partida_en_pausa()
            if _cambio(partida, self._partida) > CAMBIO_MAXIMO:
                raise OrdenNoPermitida("El brazo ha cambiado de postura.")
            if self._plan_reposo:
                self._preparar_reposo(partida)
        except OrdenNoPermitida as error:
            self._avisar(str(error))
            self._cortar_movimiento("fallo", self._mensaje)
            self._detener_leader()
            return
        try:
            self._enviar_brazo(self._partida, BASE_QUIETA)
            self._partida = None
        except zmq.Again:
            self._iniciar_corte(ENVIO, ahora, time.monotonic())

    def _llevar_brazo(self, ahora):
        orden = None
        if not self._pausa_pendiente:
            try:
                orden = self._siguiente_orden(ahora)
            except FalloAgarre as error:
                self._cortar_movimiento("fallo", str(error))
                self._mando = SOSTENIDO
                self._avisar(str(error))
                orden = self._orden
            except Exception as error:  # noqa: BLE001
                self._fallar_brazo(error)
        if orden is None:
            try:
                self._enviar_retencion(ahora)
            except zmq.Again:
                self._iniciar_corte(ENVIO, ahora, time.monotonic())
                return
            self._detener_leader()
            return
        enviada = self._mandar(orden, ahora)
        if not enviada and self._piloto is not None and not self._comprobar_agarre:
            # El gesto ya consumió un paso que aún no ha recibido el robot.
            self._piloto = chain((orden,), self._piloto)
        if enviada and self._mando == AUTONOMO and self._piloto is None:
            self._mando = SOSTENIDO
            self._plan_reposo = None
            self._movimiento = LecturaBrazo("hecho")

    def _detener_leader(self):
        self._plan_reposo = None
        self._partida = None
        self._pausa_pendiente = False
        self._primer_envio = False
        self._alcanzando = False
        self._mando = LEADER
        self._fase = "pausado"

    def _impedimento_para_seguir(self):
        if self._postura is None or self._leader is None:
            return "Faltan datos recientes del robot o del leader."
        quieto = self._instante_postura - self._estable_desde >= ESTABILIDAD_S
        if self._orden is None and not (quieto and self._estables >= IMAGENES_ESTABLES):
            return "Espera a que el brazo se quede quieto antes de pulsar P."
        distancia, cual = _diferencia(self._orden or self._postura, self._leader)
        if distancia > DIFERENCIA_LIMITE:
            return f"Acerca {cual}. Diferencia de {distancia:.2f} unidades."
        return ""

    def _seguir_leader(self, brazo, ahora):
        if self._pausa_pendiente:
            if self._orden is not None:
                self._mandar(self._orden, ahora)
                return
            self._detener_leader()
            return
        if self._primer_envio and (motivo := self._impedimento_para_seguir()):
            self._cancelar()
            self._vence = 0.0
            self._detener_leader()
            self._avisar("", motivo)
            return
        self._primer_envio = False
        if self._alcanzando:
            partida = self._orden or self._postura
            self._alcanzando = _cambio(brazo, partida) > VELOCIDAD_BRAZO
            brazo = _acercar(partida, brazo)
        enviada = self._mandar(brazo, ahora)
        if self._oyente and self._gesto_perdido(brazo, ahora):
            self._oyente = None
        if enviada and self._oyente and self._postura_nueva:
            self._oyente(self._postura, brazo)
            self._escuchada = brazo

    def _gesto_perdido(self, brazo, ahora):
        return (
            ahora - self._instante_postura > SIN_IMAGEN_MAXIMO
            and _cambio(brazo, self._escuchada) > CAMBIO_SIN_IMAGEN
        )

    def _plegado_para_base(self, orden):
        return (
            self._postura is not None
            and esta_plegado(self._postura, TOLERANCIA_EN_VIAJE)
            and orden is not None
            and esta_plegado(orden, TOLERANCIA_EN_VIAJE)
        )

    def _base_para_envio(self, brazo, ahora):
        if self._fase != "listo" or ahora >= self._vence:
            return BASE_QUIETA
        if not self.leader_pedido and not self._plegado_para_base(brazo):
            self._vence = 0.0
            return BASE_QUIETA
        return self._base

    def _mandar(self, brazo, ahora):
        base = self._base_para_envio(brazo, ahora)
        try:
            enviada = self._enviar_brazo(brazo, base)
        except zmq.Again:
            self._iniciar_corte(ENVIO, ahora, time.monotonic())
            return False
        if self._pausa_pendiente:
            self._detener_leader()
        if self._fase == "grabando":
            self._escritura.agregar(self._observacion, enviada)
            self._medida.registrar(self._observacion)
        return True

    def _control(self):
        siguiente = time.monotonic()
        try:
            while not self._parar.is_set():
                self._paso()
                siguiente = max(siguiente + PERIODO, time.monotonic())
                self._parar.wait(siguiente - time.monotonic())
        except Exception as error:  # noqa: BLE001
            self._error(error)
        with self._cerrojo:
            self._retener_brazo(time.monotonic())
            self._mando = LEADER

    def _iniciar_control(self):
        self._cliente = conectar_cliente(self._config, self._pila)
        self._archivo = Archivo(self._carpeta, self._cliente)
        self._recontar(self._archivo.iniciar(self._pila))
        self._articulaciones = [
            clave for clave in self._cliente.action_features if clave.startswith("arm_")
        ]
        self._escritor = self._pila.enter_context(ThreadPoolExecutor(max_workers=1))
        self._ultima_lectura = dict.fromkeys((IMAGEN, LEADER), time.monotonic())
        self._hilo = threading.Thread(target=self._control, name="control-grabacion")
        self._hilo.start()

    def usar_leader(self, activo: bool) -> None:
        """El hilo de control consume la última petición, también durante una apertura."""
        self.leader_pedido = activo

    def iniciar(self) -> None:
        with self._cerrojo:
            if self._hilo or self._parar.is_set():
                raise OrdenNoPermitida("El motor ya se inició o está cerrado.")
            try:
                self._iniciar_control()
            except Exception as error:
                self._error(error)
                self._pila.close()
                raise

    def al_cerrar(self, cerrar: Callable[[], None]) -> None:
        self._pila.callback(cerrar)

    def cerrar(self) -> None:
        with self._cerrojo:
            self._parar.set()
            self._cancelar()
            self._cortar_movimiento("fallo", "La app se ha cerrado.")
        if self._hilo and self._hilo.ident is not None:
            self._hilo.join()
        self._pila.close()

    def _mando_visible(self):
        if self._mando == LEADER and not self.leader_pedido:
            return "pausado"
        return self._mando

    def _aviso_actual(self):
        if self._espera_wifi is not None:
            return ESPERA_WIFI
        if self.leader_pedido and self._mensaje_admin:
            return self._mensaje_admin
        return self._mensaje_visible(self._mensaje)

    def _mensaje_visible(self, motivo):
        if motivo.startswith(DESPLEGADO):
            return _ayuda_plegado(motivo, self.leader_pedido)
        return motivo

    def estado(self) -> dict:
        with self._cerrojo:
            medida = self._medida.resumen()
            instante = self._ultima_lectura[IMAGEN]
            edad = time.monotonic() - instante if instante else 0
            return {
                "fase": self._fase,
                "brazo": self._mando_visible(),
                "necesita_reposo": self._necesita_reposo(),
                "ficha_activa": self._ficha.copy()
                if self._fase in ("grabando", "revision", "guardando")
                else None,
                "mensaje": self._aviso_actual(),
                "espera_wifi": self._espera_wifi,
                "wifi_recuperada": self._wifi_recuperada,
                "segundos_episodio": medida["segundos"],
                "fotogramas_episodio": self._medida.cantidad,
                "fps_real": medida["fps_real"],
                "fotogramas_repetidos_pct": medida["fotogramas_repetidos_pct"],
                "antiguedad_imagen_ms": int(edad * MILISEGUNDOS),
                "diferencia_maxima_grados": self._distancia,
                "articulacion_mas_lejana": self._articulacion,
                "episodios_guardados": self._guardados,
                "conteo": deepcopy(self._conteo),
                "ultimo_episodio": deepcopy(self._ultimo),
                "carpeta_dataset": str(self._carpeta),
                "reconexion": self._estado_reconexion(),
            }

    def fotograma(self, camara: str) -> bytes | None:
        with self._cerrojo:
            return self._imagenes.get(camara)

    def vista_frontal(self) -> tuple[float, Any] | None:
        """Instante e imagen RGB, solo si es tan reciente como para mover la base."""
        with self._cerrojo:
            edad = time.monotonic() - self._instante_postura
            if self._postura is None or edad > CADUCIDAD_BASE:
                return None
            return self._instante_postura, self._observacion["front"]

    def _exigir_conexion(self):
        if self._reconexion:
            raise OrdenNoPermitida("Reconexión en curso.")
        if self._espera_wifi is not None or CORTES_ROBOT.intersection(self._cortes):
            raise OrdenNoPermitida("Se ha cortado la conexión con el robot.")
        if self._oyente:
            raise OrdenNoPermitida("Guarda o descarta antes el gesto que enseñas.")

    def _exigir_salida(self):
        self._exigir("pausado", "listo")
        self._exigir_conexion()
        if self._mando == AUTONOMO:
            raise OrdenNoPermitida("El brazo ya se está moviendo.")
        if self._fase == "listo" and self._mando == LEADER and not self.leader_pedido:
            raise OrdenNoPermitida("Pausa en curso.")
        self._exigir_postura(time.monotonic())
        if self._fase == "pausado":
            self._exigir_plegado()
        elif self._mando == SOSTENIDO:
            self._exigir_plegado_para_base()

    def _exigir_plegado_para_base(self):
        _exigir_brazo_plegado(self._postura, self.leader_pedido, TOLERANCIA_EN_VIAJE)
        if self._mando == SOSTENIDO and not self.leader_pedido:
            consigna = self._partida or self._orden
            _exigir_brazo_plegado(consigna, False, TOLERANCIA_EN_VIAJE)

    def _exigir_postura(self, ahora, vigencia=CADUCIDAD_DATOS):
        # La wifi pasa a menudo de SIN_IMAGEN_MAXIMO: ahí el piloto espera, no se rechaza.
        if self._postura is None or ahora - self._instante_postura > vigencia:
            raise OrdenNoPermitida("Faltan datos recientes del brazo.")

    def _exigir_plegado(self):
        _exigir_brazo_plegado(self._postura, self.leader_pedido)
        self._exigir_quieto()

    def _exigir_quieto(self):
        quieto = self._instante_postura - self._estable_desde >= ESTABILIDAD_S
        # Sin saber cuánto apretaba la pinza, tomar el mando soltaría la pieza.
        apretando = (
            self._orden is not None
            and self._pinza_quieta is None
            and self._postura[PINZA] - self._orden[PINZA] > VAIVEN_MAXIMO
        )
        if not quieto or self._estables < IMAGENES_ESTABLES or apretando:
            raise OrdenNoPermitida("Espera a que el brazo se quede quieto.")

    def _partida_en_pausa(self):
        # Cerrar sobre una pieza no alcanza la consigna. Igualarla a la lectura
        # aflojaría la pinza y se perdería la detección de pieza durante el viaje.
        if self._pinza_quieta is not None:
            apertura, orden = self._pinza_quieta
            if 0 < apertura - orden <= RETRASO_MAXIMO:
                return self._postura | {PINZA: orden}
        return self._postura

    def _tomar_mando(self, partida):
        self._partida = partida
        self._agarre = partida[PINZA]
        self._mando = SOSTENIDO
        self._fase = "listo"
        self._seguimiento_interrumpido = False
        self._motivo_descarte = ""
        self._avisar("")
        self._movimiento = LecturaBrazo()
        self._vence = 0.0
        self._base = BASE_QUIETA

    def _fuera_de_reposo(self):
        if not esta_plegado(self._postura):
            return True
        # Desde sostenido, el gesto de soltar parte de la orden, no de la medida.
        partida = self._orden if self._mando == SOSTENIDO else self._postura
        if not self.leader_pedido and not esta_plegado(partida):
            return True
        return any(
            abs(partida[clave] - valor) > LEJOS_DE_NATURAL
            for clave, valor in POSTURA_NATURAL.items()
            if clave != PINZA
        )

    def _necesita_reposo(self):
        return (
            (
                self._fase == "pausado"
                or (self._fase == "listo" and self._mando == SOSTENIDO)
            )
            and not self._viajando
            and not self._pausa_pendiente
            and self._partida is None
            and self._postura is not None
            and self._fuera_de_reposo()
        )

    def llevar_a_reposo(self, planificar) -> None:
        with self._cerrojo:
            self._exigir("pausado", "listo")
            self._exigir_conexion()
            self._exigir_postura(time.monotonic(), SIN_IMAGEN_MAXIMO)
            if not self._necesita_reposo():
                raise OrdenNoPermitida("No hace falta plegar el brazo o está ocupado.")
            self._exigir_quieto()
            self._tomar_mando(self._partida_en_pausa())
            self._plan_reposo = planificar
            self._planificar_agarre = None
            self._empezar_piloto(None, None)

    def iniciar_viaje(self) -> None:
        """Solo al ejecutar una salida validada, nunca al continuar un plan."""
        with self._cerrojo:
            self._exigir_salida()
            if self._fase == "pausado":
                self._tomar_mando(self._partida_en_pausa())
            self._viajando = True

    def terminar_viaje(self) -> None:
        with self._cerrojo:
            self._viajando = False
            self._vence = 0.0
            if self._partida is not None:
                self._detener_leader()
            elif self._mando == SOSTENIDO and self._espera_wifi is not None:
                self.pausar_seguimiento()

    def _alternar_base(self):
        if self._mando == SOSTENIDO:
            self.pausar_seguimiento()
            return
        self._exigir_salida()
        self._tomar_mando(self._partida_en_pausa())

    def activar_seguimiento(self) -> None:
        """Desde sostenido, si falta el leader, queda en pausa para poder reconectarlo."""
        with self._cerrojo:
            self._exigir("listo" if self._mando == SOSTENIDO else "pausado")
            if self._viajando:
                raise OrdenNoPermitida("Espera a que termine el viaje.")
            if self._reconexion:
                raise OrdenNoPermitida("Reconexión en curso.")
            ahora = time.monotonic()
            if not self.leader_pedido:
                return self._alternar_base()
            sin_leader = ahora - self._ultima_lectura[LEADER] > CADUCIDAD_DATOS
            if self._mando == SOSTENIDO and sin_leader:
                self.pausar_seguimiento()
                return
            edad = ahora - min(self._instante_postura, *self._ultima_lectura.values())
            if not self._articulacion or self._cortes or edad > CADUCIDAD_DATOS:
                raise OrdenNoPermitida("Faltan datos recientes del robot o del leader.")
            if motivo := self._impedimento_para_seguir():
                raise OrdenNoPermitida(motivo)
            self._seguimiento_interrumpido = False
            self._motivo_descarte = ""
            self._alcanzando = True
            self._mando = LEADER
            self._movimiento = LecturaBrazo()
            self._primer_envio = True
            self._avisar("")
            self._fase = "listo"

    def reconectar(self) -> None:
        """Solo a petición: al volver, los motores del robot cogen fuerza."""
        with self._cerrojo:
            self._exigir("pausado")
            robot, leader = (
                self._robot_reconectable(),
                self.leader_pedido and LEADER in self._cortes,
            )
            if self._reconexion or not (robot or leader):
                raise OrdenNoPermitida("Ahora no hay nada que reconectar.")
            self._fallo_reconexion = ""
            limite = time.monotonic() + PLAZO_RELANZAR_S
            self._reconexion = _Reconexion(robot, leader, limite)

    def pausar_seguimiento(self) -> None:
        with self._cerrojo:
            self._exigir("listo")
            self._vence = 0.0
            self._pausa_pendiente = True
            self._cortar_movimiento("quieto", "Movimiento parado.")
            self._espera_wifi = None
            if self._partida is not None:
                self._detener_leader()

    def _vista_agarre(self):
        return self._instante_postura, self._observacion

    def _exigir_inicio_movimiento(self):
        self._exigir("listo")
        if self._reconexion:
            raise OrdenNoPermitida("Reconexión en curso.")
        if self._mando == AUTONOMO:
            raise OrdenNoPermitida("El brazo ya se está moviendo.")
        if self._espera_wifi is not None:
            raise OrdenNoPermitida(ESPERA_WIFI)
        if self._primer_envio or self._partida is not None or self._postura is None:
            raise OrdenNoPermitida("El brazo se está activando. Repítelo.")
        self._exigir_postura(time.monotonic())
        try:
            self._exigir_brazo_en_su_sitio()
        except FalloBrazo as error:
            raise OrdenNoPermitida(
                "El brazo aún se está moviendo. Espera a que se quede quieto."
            ) from error

    def conducir(
        self,
        planificar: Callable[[dict, Callable], Iterable[dict]],
        *,
        comprobar_agarre: Callable[[LecturaBrazo], None] | None = None,
        probar: bool = False,
    ) -> None:
        """El brazo deja al leader y sigue, una por ciclo, las posturas de `planificar`.

        `planificar(orden, ver)` recibe la última orden enviada y cómo ver la postura real,
        un dict nuevo por imagen. Para el agarre, ver() devuelve (instante, observación)
        con ambas cámaras y se comprueba la pinza al llegar. El piloto no puede esperar.
        """
        with self._cerrojo:
            if probar:
                self._exigir_salida()
            en_pausa = probar and self._fase == "pausado"
            if not en_pausa:
                self._exigir_inicio_movimiento()
            partida = self._partida_en_pausa() if en_pausa else self._orden
            ver = self._vista_agarre if comprobar_agarre else lambda: self._postura
            piloto = iter(planificar(dict(partida), ver))
            if en_pausa:
                self._tomar_mando(partida)
            self._planificar_agarre = planificar if comprobar_agarre else None
            self._agarre = partida[PINZA]
            self._empezar_piloto(piloto, comprobar_agarre)

    def desviar(self, planificar: Callable[[dict, Callable], Iterable[dict]]) -> bool:
        """Cambia de movimiento, también desde la pausa. False si no hay nada que desviar."""
        with self._cerrojo:
            if not self._puede_desviarse():
                return False
            piloto = iter(planificar(dict(self._orden), lambda: self._postura))
            self._cancelar_piloto()
            self._planificar_agarre = None
            self._agarre = self._orden[PINZA]
            self._fase = "listo"
            self._seguimiento_interrumpido = False
            self._empezar_piloto(piloto, None)
            return True

    def _puede_desviarse(self):
        esperando = self._partida is not None or self._espera_wifi is not None
        if self._pausa_pendiente or esperando or self._reconexion:
            return False
        if self._fase == "pausado":
            return self._puede_seguir_sin_leader()
        if self._fase != "listo":
            return False
        if self._mando == SOSTENIDO:
            return self._postura is not None and not (
                esta_plegado(self._postura) and self._plegado_para_base(self._orden)
            )
        return self._mando == AUTONOMO

    def _puede_seguir_sin_leader(self):
        """Se paró a medias moviéndose solo, sigue conectado y está donde se le ordenó."""
        # Al pasar al leader se olvida: donde lo deje el operador, ahí se queda.
        if self._movimiento == LecturaBrazo():
            return False
        if self._orden is None or self._postura is None:
            return False
        reciente = time.monotonic() - self._instante_postura <= CADUCIDAD_DATOS
        if not reciente or CORTES_ROBOT.intersection(self._cortes):
            return False
        retraso, _ = self._retraso(self._postura, self._orden)
        return retraso <= RETRASO_MAXIMO and not esta_plegado(self._postura)

    def _empezar_piloto(self, piloto, comprobar_agarre):
        self._piloto = piloto
        self._comprobar_agarre = comprobar_agarre
        self._referencia_avance = self._postura
        self._agotado = None
        plazo = SIN_AVANCE_MAXIMO_S if comprobar_agarre else DURACION_AUTONOMA_MAXIMA
        self._limite_piloto = time.monotonic() + plazo
        self._ciclos_intento = 0
        self._vence = 0.0
        self._mando = AUTONOMO
        self._movimiento = LecturaBrazo("moviendo")
        self._avisar("")

    def parar_movimiento(self) -> None:
        """Si el brazo se mueve solo, lo deja donde está y en pausa; si no, no hace nada."""
        with self._cerrojo:
            if self._movimiento.fase == "moviendo":
                self.pausar_seguimiento()

    def lectura_brazo(self) -> LecturaBrazo:
        with self._cerrojo:
            reciente = time.monotonic() - self._instante_postura <= CADUCIDAD_DATOS
            estable = self._pinza_quieta if reciente else None
            pinza, ordenada = estable or (None, None)
            return replace(
                self._movimiento,
                motivo=self._mensaje_visible(self._movimiento.motivo),
                mando=self._mando_visible(),
                escuchando=self._oyente is not None,
                pinza=pinza,
                pinza_ordenada=ordenada,
            )

    def escuchar_brazo(self, oyente: Callable[[dict, dict], None]) -> None:
        """`oyente(postura, orden)` recibe cada imagen nueva, hasta que haya una pausa."""
        with self._cerrojo:
            if not self.leader_pedido:
                raise OrdenNoPermitida("Entra en modo admin para enseñar el gesto.")
            if self._fase == "pausado" or self._mando != LEADER:
                raise OrdenNoPermitida("Pulsa P para mover el brazo con el leader.")
            self._exigir("listo")
            if self._alcanzando:
                raise OrdenNoPermitida("Espera a que el brazo alcance al leader.")
            self._oyente = oyente
            self._escuchada = self._orden or self._postura

    def dejar_de_escuchar(self) -> bool:
        """False si una pausa o un corte ya lo había quitado."""
        with self._cerrojo:
            escuchando = self._oyente is not None
            self._oyente = None
            return escuchando

    def _exigir_demos(self):
        if self._demos_prestadas:
            raise OrdenNoPermitida(
                "Se están cambiando las demos guardadas. Si no acaba, cierra LeKiwi y ábrelo."
            )

    def cambiar_demos(self, cambiar: Callable[[], None]) -> None:
        """Tarda segundos y no para el control. Mientras tanto no deja grabar."""
        with self._cerrojo:
            self._exigir("listo", "pausado")
            self._exigir_demos()
            self._demos_prestadas = True
        # En la cola de guardar: espera a lo que se esté escribiendo, y al cerrar se la espera a ella.
        self._escritor.submit(self._prestar_demos, cambiar).result()

    def _prestar_demos(self, cambiar):
        try:
            self._archivo.soltar()
            cambiar()
        finally:
            # Si no se pueden releer, siguen prestadas: grabar encima las estropearía.
            fichas = self._archivo.recuperar()
            with self._cerrojo:
                self._recontar(fichas)
                self._demos_prestadas = False

    def empezar_episodio(self, ficha: FichaEpisodio) -> None:
        with self._cerrojo:
            self._exigir("listo")
            self._exigir_demos()
            if not self.leader_pedido:
                raise OrdenNoPermitida("Entra en modo admin para grabar.")
            if self._mando != LEADER:
                raise OrdenNoPermitida("Pulsa P para grabar con el leader.")
            if self._oyente:
                raise OrdenNoPermitida("Guarda o descarta antes el gesto que enseñas.")
            if self._alcanzando:
                raise OrdenNoPermitida("Espera a que el brazo alcance al leader.")
            if (
                ficha.tamano not in TAMANOS
                or ficha.color not in PIEZAS_REALES[ficha.tamano]
                or not isinstance(ficha.lugar, str)
            ):
                raise OrdenNoPermitida("Ficha de episodio inválida.")
            self._vence = 0.0
            self._ficha = asdict(ficha)
            self._escritura = Escritura(self._ficha)
            self._escritor.submit(self._escribir, self._escritura)
            self._medida = _Medida(time.monotonic())
            self._fase = "grabando"

    def terminar_episodio(self) -> None:
        with self._cerrojo:
            self._exigir("grabando")
            if self._medida.segundos() < DURACION_MINIMA:
                raise OrdenNoPermitida("La demo debe durar al menos un segundo.")
            ahora = time.monotonic()
            self._detectar_cortes(ahora)
            if self._fase != "grabando":
                raise OrdenNoPermitida(self._aviso_actual())
            self._medida.fin = ahora
            self._fase = "revision"

    def guardar_episodio(self) -> None:
        with self._cerrojo:
            self._exigir("revision")
            resumen = dict(
                indice=self._guardados, **self._ficha, **self._medida.resumen()
            )
            self._escritura.terminar(resumen)
            self._fase = "guardando"

    def descartar_episodio(self) -> None:
        with self._cerrojo:
            self._exigir("grabando", "revision")
            self._cancelar()
            self._finalizar_episodio()

    def _exigir_orden_base(self, velocidades, parada):
        self._exigir("listo")
        if self._reconexion and not parada:
            raise OrdenNoPermitida("Reconexión en curso.")
        if self._mando == AUTONOMO and not parada:
            raise OrdenNoPermitida("La base espera a que el brazo termine.")
        if not parada and not self.leader_pedido and self._espera_wifi is None:
            self._exigir_postura(time.monotonic())
            self._exigir_plegado_para_base()
        if not all(abs(valor) <= ORDEN_BASE_MAXIMA for valor in velocidades):
            raise OrdenNoPermitida(
                f"La base admite valores entre ±{ORDEN_BASE_MAXIMA}."
            )

    def mover_base(
        self, avance: float, lateral: float, giro: float, *, instante=None
    ) -> None:
        with self._cerrojo:
            parada = (avance, lateral, giro) == (0, 0, 0)
            quieta = self._fase == "pausado" or self._pausa_pendiente
            if parada and quieta and not self._parar.is_set():
                return
            self._exigir_orden_base((avance, lateral, giro), parada)
            if self._espera_wifi is not None or (
                instante is not None
                and self._wifi_recuperada is not None
                and instante <= self._wifi_recuperada
            ):
                self._vence = 0.0
                return
            rapidez = math.hypot(avance, lateral)
            escala = VELOCIDAD_LINEAL / max(1.0, rapidez / ORDEN_BASE_MAXIMA)
            self._base = {
                "x.vel": avance * escala,
                "y.vel": lateral * escala,
                "theta.vel": giro * VELOCIDAD_ANGULAR,
            }
            self._vence = time.monotonic() + CADUCIDAD_BASE
