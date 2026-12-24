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
from pathlib import Path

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
RECONECTADO = "Reconectado. Pon el leader en la misma postura que el robot y pulsa P."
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
NOMBRES_BRAZO = dict(zip(RANGO_BRAZO, MOTORES.values()))
# Extendido y quieto, el peso deja el hombro y el codo esto por debajo de su orden.
CAIDA_BRAZO = {"arm_shoulder_lift.pos": 1, "arm_elbow_flex.pos": 2}
# En unidades por ciclo: 24 por segundo.
VELOCIDAD_BRAZO = 0.8
# shortcut: a la medida del gesto de soltar (0,8 por ciclo), medir otro valor al llegar la política de agarre.
CAMBIO_MAXIMO = 1.0
# En las 119 demos, con la orden a 0,8 por ciclo o menos, el brazo va como mucho 7,2 por detrás.
# A partir de 10 el robot ya recorta la orden (SALTO_MAXIMO_GRADOS en arrancar_teleop.sh).
RETRASO_MAXIMO = 10
SIN_IMAGEN_MAXIMO = 0.1
DURACION_AUTONOMA_MAXIMA = 60
# Unidades por segundo: en las demos nunca pasó de 200. Más rápido es una lectura corrupta.
RAPIDEZ_FISICA = 300
IMAGENES_QUIETAS = 10
VAIVEN_PINZA = 0.5
# Quieto, el brazo queda como mucho a 3,3 de su orden.
RETRASO_LLEGADA = 4
ESPERA_LLEGADA = 2.0
HOLGURA_PINZA = 1.0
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


@dataclass(frozen=True)
class LecturaBrazo:
    """`fase`: quieto | moviendo | hecho | fallo; `mando`: leader | autonomo | sostenido.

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
    return all(
        RANGO_BRAZO[clave][0] <= valor <= RANGO_BRAZO[clave][1]
        for clave, valor in postura.items()
    )


def _sin_peso(postura):
    """La orden que deja el brazo quieto en `postura`."""
    return {
        clave: max(valor - CAIDA_BRAZO.get(clave, 0), RANGO_BRAZO[clave][0])
        for clave, valor in postura.items()
    }


def _acercar(anterior, destino):
    return {
        clave: anterior[clave]
        + max(-VELOCIDAD_BRAZO, min(VELOCIDAD_BRAZO, valor - anterior[clave]))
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
        self._mensaje = ""
        self._iniciar_lecturas()
        self._iniciar_brazo()
        self._medida = _Medida()
        self._escritura = None
        self._conteo = {tamano: dict.fromkeys(COLORES, 0) for tamano in TAMANOS}
        self.odometria = Odometria(ESCALA_GIRO)
        self._ultimo = None
        self._guardados = 0

    def _iniciar_lecturas(self):
        self._observacion = None
        self._ultima_lectura = {IMAGEN: 0.0, LEADER: 0.0}
        self._cortes = {}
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

    def _iniciar_brazo(self):
        self._mando = LEADER
        self._orden = None
        self._postura = None
        self._postura_nueva = False
        self._instante_postura = 0.0
        self._ventana = deque(maxlen=IMAGENES_QUIETAS)
        self._pinza_quieta = None
        self._agarre = None
        self._alcanzando = False
        self._piloto = None
        self._agotado = None
        self._limite_piloto = 0.0
        self._reintento_leader = 0.0
        self._movimiento = LecturaBrazo()
        self._oyente = None

    def _exigir(self, *fases):
        if self._parar.is_set() or self._hilo is None or self._fase not in fases:
            raise OrdenNoPermitida(f"Orden no disponible en fase {self._fase}.")
        if self._pausa_pendiente:
            raise OrdenNoPermitida("Pausa en curso.")

    def _contar(self, ficha):
        self._conteo[ficha["tamano"]][ficha["color"]] += 1
        self._ultimo = ficha
        self._guardados += 1

    def _cancelar(self):
        if self._escritura and self._fase in ("grabando", "revision"):
            self._escritura.terminar()
            self._escritura = None
            self._medida = _Medida()

    def _error(self, error):
        with self._cerrojo:
            self._parar.set()
            self._cancelar()
            self._cortar_movimiento("fallo", f"Control detenido. {error}")
            self._fase = "error"
            self._mensaje = f"Control detenido. {error}"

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

    def _aviso_distancia(self):
        return f"Acerca {self._articulacion}. Diferencia de {self._distancia:.2f} unidades."

    def _avisar_corte(self):
        aviso = "Datos recuperados."
        if self._ultimo_corte == ENVIO:
            aviso = "Datos recuperados tras el fallo de envío al robot."
        if self._cortes:
            aviso = f"Corte de {' y '.join(sorted(self._cortes))}."
        if self._motivo_descarte:
            aviso += f" Se ha descartado la demo por {self._motivo_descarte}."
        if self._fase in ("revision", "guardando"):
            aviso += " Demo conservada. Seguimiento en pausa."
        instruccion = (
            "Al recuperar los datos, pulsa P para seguir."
            if self._cortes
            else "Pulsa P para seguir."
        )
        if self._reconectado and not self._cortes:
            aviso, instruccion = RECONECTADO, ""
        self._mensaje = (
            f"{aviso} {instruccion}".rstrip() if self._fase == "pausado" else aviso
        )

    def _cortar_movimiento(self, fase, motivo=""):
        self._oyente = None
        if self._movimiento.fase == "moviendo":
            self._movimiento = LecturaBrazo(fase, motivo)

    def _interrumpir(self):
        self._cortar_movimiento("fallo", "Se ha cortado la conexión con el robot.")
        self._mando = LEADER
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
        self._registrar_corte(fuente, "Inicio", ahora - inicio)
        self._reconectado = False
        if not self._cortes:
            self._fallo_reconexion = ""
        self._cortes[fuente] = inicio
        self._ultimo_corte = fuente
        if fuente != ENVIO:
            self._retener_brazo(ahora)
        self._interrumpir()
        if fuente != LEADER:
            self._olvidar_postura()
        self._avisar_corte()

    def _detectar_cortes(self, ahora):
        for fuente, anterior in self._ultima_lectura.items():
            if fuente == LEADER and self._mando != LEADER:
                continue
            if ahora - anterior > CADUCIDAD_DATOS and fuente not in self._cortes:
                self._iniciar_corte(fuente, anterior, ahora)

    def _cerrar_corte(self, fuente, instante):
        if fuente in self._cortes:
            inicio = self._cortes.pop(fuente)
            self._registrar_corte(fuente, "Fin", instante - inicio)
            self._avisar_corte()

    def _recibir(self, fuente, instante):
        self._ultima_lectura[fuente] = instante
        self._cerrar_corte(fuente, instante)
        if fuente == IMAGEN:
            self._cerrar_corte(ENVIO, instante)

    def _saltar_lectura(self, ahora):
        if self._fase != "grabando":
            return
        self._medida.saltos_leader += 1
        if self._medida.saltos_leader > MAXIMO_SALTOS_LEADER:
            self._iniciar_corte(LEADER, self._ultima_lectura[LEADER], ahora)

    def _leer_brazo(self):
        ahora = time.monotonic()
        if self._mando != LEADER and ahora < self._reintento_leader:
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
        robot, leader = self._robot_reconectable(), LEADER in self._cortes
        if self._fase != "pausado" or not (self._reconexion or robot or leader):
            return {"disponible": False, "en_curso": False, "mensaje": ""}
        if self._reconexion:
            return {"disponible": False, "en_curso": True, "mensaje": "Reconectando…"}
        motivo = self._fallo_reconexion or self._motivo_corte(robot)
        mensaje = f"{motivo} {SUJETAR}" if robot else motivo
        return {"disponible": True, "en_curso": False, "mensaje": mensaje}

    def _reabrir_maestro(self):
        cerrar_maestro(self._maestro)
        with ExitStack() as intento:
            self._maestro = conectar_maestro(self._config, intento, calibrar=False)
            self._pila.push(intento.pop_all())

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

    def _avanzar_reconexion(self):
        pedida = self._reconexion
        try:
            if pedida.leader:
                self._reabrir_maestro()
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
            self._fallo_reconexion = self._explicar(error) if error else ""
            self._reconectado = error is None
            self._reconexion = None

    def _explicar(self, error):
        if self._reconexion.leader:
            print(f"Leader: {error}", file=sys.stderr, flush=True)
            return LEADER_CAIDO
        print(f"Robot: {error}", file=sys.stderr, flush=True)
        if isinstance(error, _FalloRobot):
            return str(error)
        return explicar_fallo(f"timed out {error}")

    def _paso(self):
        if self._reconexion:
            self._avanzar_reconexion()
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
            self._distancia, self._articulacion = _diferencia(self._postura, brazo)
        if self._fase == "pausado" or self._seguimiento_interrumpido:
            return
        if self._mando != LEADER:
            self._llevar_brazo(ahora)
        elif brazo is not None:
            self._seguir_leader(brazo, ahora)

    def _olvidar_postura(self):
        self._postura = None
        self._pinza_quieta = None
        self._ventana.clear()

    def _anotar_postura(self, instante):
        """Una lectura imposible no sirve ni para seguir ni para retener el brazo."""
        postura = {clave: self._observacion[clave] for clave in self._articulaciones}
        if not _en_rango(postura):
            self._oyente = None
            self._pinza_quieta = None
            self._ventana.clear()
            return
        if self._mando != LEADER and self._postura:
            tiempo = instante - self._instante_postura + PERIODO
            if _cambio(postura, self._postura) > RAPIDEZ_FISICA * tiempo:
                return
        self._postura, self._instante_postura = postura, instante
        self._postura_nueva = True
        if self._orden is not None:
            self._ventana.append((postura, self._orden))
            self._anotar_pinza()

    def _anotar_pinza(self):
        vistas, ordenadas = zip(*((p[PINZA], o[PINZA]) for p, o in self._ventana))
        vaiven = max(max(vistas) - min(vistas), max(ordenadas) - min(ordenadas))
        quieta = len(self._ventana) == IMAGENES_QUIETAS and vaiven <= VAIVEN_PINZA
        self._pinza_quieta = (vistas[-1], ordenadas[-1]) if quieta else None
        return quieta

    def _retraso(self, postura, orden):
        # Cerrada sobre una pieza, la pinza nunca llega a su orden: solo cuenta si no abre.
        return _diferencia(postura, orden | {PINZA: max(orden[PINZA], postura[PINZA])})

    def _exigir_brazo_en_su_sitio(self):
        retraso, cual = self._retraso(self._postura, self._orden)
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

    def _siguiente_orden(self, ahora):
        self._exigir_lectura(ahora)
        self._exigir_brazo_en_su_sitio()
        if self._mando == SOSTENIDO:
            return self._orden
        if ahora > self._limite_piloto:
            raise FalloBrazo("El movimiento del brazo dura demasiado.")
        if ahora - self._instante_postura > SIN_IMAGEN_MAXIMO:
            return self._orden
        orden = next(self._piloto, None)
        if orden is None:
            if self._ha_llegado(ahora):
                self._piloto = None
            return self._orden
        orden = dict(orden)
        _exigir_orden_segura(orden, self._orden)
        return orden

    def _fallar_brazo(self, error):
        motivo = str(error)
        if not isinstance(error, FalloBrazo):
            motivo = f"El movimiento del brazo ha fallado. {error}"
        self._movimiento = LecturaBrazo("fallo", motivo)
        self._mensaje = f"{motivo} Pulsa P para seguir."
        self._vence = 0.0
        self._pausa_pendiente = True

    def _pinza_retenida(self):
        """Aprieta como antes de moverse si aún no se ha abierto; nunca abre más."""
        if self._postura is None:
            return min(self._orden[PINZA], self._agarre[1])
        vista = self._postura[PINZA]
        if vista <= self._agarre[0] + HOLGURA_PINZA:
            return min(self._orden[PINZA], self._agarre[1], vista)
        return min(self._orden[PINZA], vista)

    def _retencion(self, ahora):
        """La orden que deja el brazo donde está."""
        pinza = {PINZA: self._pinza_retenida()}
        reciente = ahora - self._instante_postura <= SIN_IMAGEN_MAXIMO
        if self._postura is None or not reciente:
            return self._orden | pinza
        sin_pinza = self._orden | {PINZA: self._postura[PINZA]}
        ha_chocado = _diferencia(self._postura, sin_pinza)[0] > RETRASO_MAXIMO
        if self._mando == SOSTENIDO and not ha_chocado:
            return self._orden | pinza
        # En un choque, compensar el peso sería seguir empujando.
        return (self._postura if ha_chocado else _sin_peso(self._postura)) | pinza

    def _retener_brazo(self, ahora):
        """Última orden al dejar el brazo; solo desde el hilo del motor.

        Si el enlace está caído, el brazo se queda en su última orden, a un paso de aquí.
        """
        if self._mando != LEADER:
            with suppress(Exception):
                self._cliente.send_action(self._retencion(ahora) | BASE_QUIETA)

    def _llevar_brazo(self, ahora):
        orden = None
        if not self._pausa_pendiente:
            try:
                orden = self._siguiente_orden(ahora)
            except Exception as error:  # noqa: BLE001
                self._fallar_brazo(error)
        enviada = self._mandar(orden or self._retencion(ahora), ahora)
        if enviada and self._mando == AUTONOMO and self._piloto is None:
            self._mando = SOSTENIDO
            self._movimiento = LecturaBrazo("hecho")

    def _seguir_leader(self, brazo, ahora):
        if self._primer_envio and self._distancia > DIFERENCIA_LIMITE:
            self._cancelar()
            self._vence = 0.0
            self._pausa_pendiente = False
            self._fase = "pausado"
            self._mensaje = self._aviso_distancia()
            return
        self._primer_envio = False
        if self._pausa_pendiente and self._orden is not None:
            self._mandar(self._orden, ahora)
            return
        if self._alcanzando:
            self._alcanzando = _cambio(brazo, self._orden) > VELOCIDAD_BRAZO
            brazo = _acercar(self._orden, brazo)
        enviada = self._mandar(brazo, ahora)
        if ahora - self._instante_postura > SIN_IMAGEN_MAXIMO:
            self._oyente = None
        if enviada and self._oyente and self._postura_nueva:
            self._oyente(self._postura, brazo)

    def _mandar(self, brazo, ahora):
        base = (
            self._base if self._fase == "listo" and ahora < self._vence else BASE_QUIETA
        )
        try:
            enviada = self._cliente.send_action(brazo | base)
        except zmq.Again:
            self._iniciar_corte(ENVIO, ahora, time.monotonic())
            return False
        if (
            self._pinza_quieta
            and abs(brazo[PINZA] - self._pinza_quieta[1]) > VAIVEN_PINZA
        ):
            self._pinza_quieta = None
        self._orden = brazo
        if self._pausa_pendiente:
            self._pausa_pendiente = False
            self._mando = LEADER
            self._fase = "pausado"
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
        self._config = replace(
            self._config, puerto_leader=ruta_estable(self._config.puerto_leader)
        )
        self._cliente = conectar_cliente(self._config, self._pila)
        self._archivo = Archivo(self._carpeta, self._cliente)
        for ficha in self._archivo.iniciar(self._pila):
            self._contar(ficha)
        self._maestro = conectar_maestro(self._config, self._pila)
        self._articulaciones = [
            clave for clave in self._cliente.action_features if clave.startswith("arm_")
        ]
        self._escritor = self._pila.enter_context(ThreadPoolExecutor(max_workers=1))
        self._ultima_lectura = dict.fromkeys((IMAGEN, LEADER), time.monotonic())
        self._hilo = threading.Thread(target=self._control, name="control-grabacion")
        self._hilo.start()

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

    def cerrar(self) -> None:
        with self._cerrojo:
            self._parar.set()
            self._cancelar()
            self._cortar_movimiento("fallo", "La app se ha cerrado.")
        if self._hilo and self._hilo.ident is not None:
            self._hilo.join()
        self._pila.close()

    def estado(self) -> dict:
        with self._cerrojo:
            medida = self._medida.resumen()
            instante = self._ultima_lectura[IMAGEN]
            edad = time.monotonic() - instante if instante else 0
            return {
                "fase": self._fase,
                "brazo": self._mando,
                "ficha_activa": self._ficha.copy()
                if self._fase in ("grabando", "revision", "guardando")
                else None,
                "mensaje": self._mensaje,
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

    def activar_seguimiento(self) -> None:
        """Desde sostenido, si falta el leader, queda en pausa para poder reconectarlo."""
        with self._cerrojo:
            self._exigir("listo" if self._mando == SOSTENIDO else "pausado")
            if self._reconexion:
                raise OrdenNoPermitida("Reconexión en curso.")
            ahora = time.monotonic()
            sin_leader = ahora - self._ultima_lectura[LEADER] > CADUCIDAD_DATOS
            if self._mando == SOSTENIDO and sin_leader:
                self.pausar_seguimiento()
                return
            edad = ahora - min(self._instante_postura, *self._ultima_lectura.values())
            if not self._articulacion or self._cortes or edad > CADUCIDAD_DATOS:
                raise OrdenNoPermitida("Faltan datos recientes del robot o del leader.")
            if self._distancia > DIFERENCIA_LIMITE:
                raise OrdenNoPermitida(self._aviso_distancia())
            self._seguimiento_interrumpido = False
            self._motivo_descarte = ""
            self._alcanzando = self._mando == SOSTENIDO
            self._mando = LEADER
            self._movimiento = LecturaBrazo()
            self._primer_envio = True
            self._mensaje = ""
            self._fase = "listo"

    def reconectar(self) -> None:
        """Solo a petición: al volver, los motores del robot cogen fuerza."""
        with self._cerrojo:
            self._exigir("pausado")
            robot, leader = self._robot_reconectable(), LEADER in self._cortes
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
            self._oyente = None
            if self._movimiento.fase == "moviendo":
                self._movimiento = LecturaBrazo(
                    "quieto", "Movimiento parado. Pulsa P para seguir."
                )

    def conducir(self, planificar: Callable[[dict, Callable], Iterable[dict]]) -> None:
        """El brazo deja al leader y sigue, una por ciclo, las posturas de `planificar`.

        `planificar(orden, ver)` recibe la última orden enviada y cómo ver la postura real,
        un dict nuevo por imagen. Cuando el brazo llega a la última postura, queda
        sostenido en ella. Corre dentro del ciclo del motor: no puede esperar.
        """
        with self._cerrojo:
            self._exigir("listo")
            if self._mando == AUTONOMO:
                raise OrdenNoPermitida("El brazo ya se está moviendo.")
            if self._primer_envio or self._postura is None:
                raise OrdenNoPermitida("El brazo se está activando. Repítelo.")
            if time.monotonic() - self._instante_postura > SIN_IMAGEN_MAXIMO:
                raise OrdenNoPermitida("Faltan datos recientes del brazo.")
            try:
                self._exigir_brazo_en_su_sitio()
            except FalloBrazo as error:
                raise OrdenNoPermitida(
                    "El brazo aún se está moviendo. Espera a que se quede quieto."
                ) from error
            self._piloto = iter(planificar(dict(self._orden), lambda: self._postura))
            self._agotado = None
            self._agarre = self._postura[PINZA], self._orden[PINZA]
            self._limite_piloto = time.monotonic() + DURACION_AUTONOMA_MAXIMA
            self._vence = 0.0
            self._mando = AUTONOMO
            self._movimiento = LecturaBrazo("moviendo")
            self._mensaje = ""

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
                mando=self._mando,
                escuchando=self._oyente is not None,
                pinza=pinza,
                pinza_ordenada=ordenada,
            )

    def escuchar_brazo(self, oyente: Callable[[dict, dict], None]) -> None:
        """`oyente(postura, orden)` recibe cada imagen nueva, hasta que haya una pausa."""
        with self._cerrojo:
            if self._fase == "pausado" or self._mando != LEADER:
                raise OrdenNoPermitida("Pulsa P para mover el brazo con el leader.")
            self._exigir("listo")
            self._oyente = oyente

    def dejar_de_escuchar(self) -> bool:
        """False si una pausa o un corte ya lo había quitado."""
        with self._cerrojo:
            escuchando = self._oyente is not None
            self._oyente = None
            return escuchando

    def empezar_episodio(self, ficha: FichaEpisodio) -> None:
        with self._cerrojo:
            self._exigir("listo")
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
                raise OrdenNoPermitida(self._mensaje)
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

    def mover_base(self, avance: float, lateral: float, giro: float) -> None:
        with self._cerrojo:
            parada = (avance, lateral, giro) == (0, 0, 0)
            quieta = self._fase == "pausado" or self._pausa_pendiente
            if parada and quieta and not self._parar.is_set():
                return
            self._exigir("listo")
            if self._mando == AUTONOMO and not parada:
                raise OrdenNoPermitida("La base espera a que el brazo termine.")
            if not all(
                abs(valor) <= ORDEN_BASE_MAXIMA for valor in (avance, lateral, giro)
            ):
                raise OrdenNoPermitida(
                    f"La base admite valores entre ±{ORDEN_BASE_MAXIMA}."
                )
            rapidez = math.hypot(avance, lateral)
            escala = VELOCIDAD_LINEAL / max(1.0, rapidez / ORDEN_BASE_MAXIMA)
            self._base = {
                "x.vel": avance * escala,
                "y.vel": lateral * escala,
                "theta.vel": giro * VELOCIDAD_ANGULAR,
            }
            self._vence = time.monotonic() + CADUCIDAD_BASE
