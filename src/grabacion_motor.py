"""Control y grabación de demostraciones del LeKiwi."""

import math
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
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
from reconexion import CanalHost, explicar_fallo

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
ORDEN_BASE_MAXIMA = 1.5
DURACION_MINIMA = 1
MILISEGUNDOS = 1000
BASE_QUIETA = {"x.vel": 0.0, "y.vel": 0.0, "theta.vel": 0.0}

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
        self._medida = _Medida()
        self._escritura = None
        self._conteo = {tamano: dict.fromkeys(COLORES, 0) for tamano in TAMANOS}
        self.odometria = Odometria()
        self._ultimo = None
        self._guardados = 0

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

    def _interrumpir(self):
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
        self._interrumpir()
        self._avisar_corte()

    def _detectar_cortes(self, ahora):
        for fuente, anterior in self._ultima_lectura.items():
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
        try:
            maestro = self._maestro.get_action()
        except Exception:  # noqa: BLE001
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
                self.odometria.anotar(observacion, instante)
            if brazo is None:
                self._saltar_lectura(ahora)
                return
            self._recibir(LEADER, ahora)
            if self._observacion is not None:
                self._enviar(brazo, ahora)

    def _enviar(self, brazo, ahora):
        self._distancia, self._articulacion = _diferencia(self._observacion, brazo)
        if self._fase == "pausado" or self._seguimiento_interrumpido:
            return
        if self._primer_envio and self._distancia > DIFERENCIA_LIMITE:
            self._cancelar()
            self._vence = 0.0
            self._pausa_pendiente = False
            self._fase = "pausado"
            self._mensaje = self._aviso_distancia()
            return
        self._primer_envio = False
        base = (
            self._base if self._fase == "listo" and ahora < self._vence else BASE_QUIETA
        )
        try:
            enviada = self._cliente.send_action(brazo | base)
        except zmq.Again:
            self._iniciar_corte(ENVIO, ahora, time.monotonic())
            return
        if self._pausa_pendiente:
            self._pausa_pendiente = False
            self._fase = "pausado"
        if self._fase == "grabando":
            self._escritura.agregar(self._observacion, enviada)
            self._medida.registrar(self._observacion)

    def _control(self):
        siguiente = time.monotonic()
        try:
            while not self._parar.is_set():
                self._paso()
                siguiente = max(siguiente + PERIODO, time.monotonic())
                self._parar.wait(siguiente - time.monotonic())
        except Exception as error:  # noqa: BLE001
            self._error(error)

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
        with self._cerrojo:
            self._exigir("pausado")
            if self._reconexion:
                raise OrdenNoPermitida("Reconexión en curso.")
            edad = time.monotonic() - min(self._ultima_lectura.values())
            if not self._articulacion or self._cortes or edad > CADUCIDAD_DATOS:
                raise OrdenNoPermitida("Faltan datos recientes del robot o del leader.")
            if self._distancia > DIFERENCIA_LIMITE:
                raise OrdenNoPermitida(self._aviso_distancia())
            self._seguimiento_interrumpido = False
            self._motivo_descarte = ""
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

    def empezar_episodio(self, ficha: FichaEpisodio) -> None:
        with self._cerrojo:
            self._exigir("listo")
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
            self._exigir("listo")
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
