"""Captura del trípode, vista en directo y vídeos crudos para YOLO."""

import json
import math
import os
import shutil
import sys
import tempfile
import threading
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any

import cv2

import malla
import malla_vista
from detector_piezas import DetectorPiezas
from odometria import Odometria, Seguimiento
from piezas_malla import MEMORIA_S, MemoriaPiezas, PiezaSituada

# --- Constantes ---

CARPETA_VIDEOS = Path.home() / "lekiwi-datasets" / "yolo_piezas" / "videos"
RUTA_MODELO = CARPETA_VIDEOS.parent / "pesos" / "piezas.torchscript"
VIGENCIA_VISTA_S = 1.0
AVISO_DETECTOR = "YOLO no disponible"
LUCES = ("encendida", "apagada", "mezcla")
USOS = ("entrenar", "validar")
DURACION_MAXIMA_S = 180
ESPERA_CIERRE_S = 2.0
TAMANO_VIDEO = (malla.ANCHO_IMAGEN, malla.ALTO_IMAGEN)
FORMATO_FECHA = "%Y%m%d-%H%M%S"
CAMPOS_VIDEO = ("luz", "uso", "segundos", "imagenes")
FOTOGRAMAS_CONFIRMACION_MALLA = 5
ESPERA_REINTENTO_CALIBRACION_S = 5.0
NOMBRE_RESPALDO_MALLA = "malla.anterior.json"
TOTAL_ARUCOS_SUELO = len(malla.IDS_SUELO)
ESTADOS_MALLA_VIGENTE = ("vigente", "recolocada")
MEMORIA_CAJA_S = 0.4
LECTURAS_ALERTA_CAJA = 3
DESPLAZAMIENTO_CAJA_MAXIMO_CM = 5
# El brazo también oculta la hoja en la vista oblicua del trípode.
ALCANCE_OCULTACION_CM = 45
# Con ruido de 1 px en esquina lejana (p99.9 = 11.45°), 12° y 5 lecturas evitan falsos avisos.
UMBRAL_DEFORMACION_ROBOT_GRADOS = 12.0
# Con ruido de 1 px (máx. 1,46 px en toda la malla) y roce del brazo (p95 = 1,49 px a 4 px), 2 px y 5 lecturas evitan falsos avisos.
UMBRAL_ENCAJE_ROBOT_PX = 2.0
LECTURAS_DEFORMACION_ROBOT = 5


# --- Tipos ---


class TripodeNoDisponible(RuntimeError):
    pass


class ConflictoVideo(RuntimeError):
    pass


@dataclass(frozen=True)
class LecturaNavegacion:
    instante: float
    calculada: malla.Malla
    robot: malla.Postura | None
    caja: malla.Postura | None = None
    caja_dudosa: bool = False
    caja_recordada: bool = False
    version_malla: str | None = None
    piezas_nuevas: tuple[PiezaSituada, ...] | None = None
    seguimiento: Seguimiento = field(default_factory=Seguimiento)
    piezas_fuera: tuple[PiezaSituada, ...] | None = None
    esquinas_robot: Any = field(default=None, compare=False)


@dataclass
class _Video:
    ruta: Path
    escritor: cv2.VideoWriter
    inicio: datetime
    marca: float
    luz: str
    uso: str
    imagenes: int = 0

    def resumen(self):
        return {
            "nombre": self.ruta.name,
            "luz": self.luz,
            "uso": self.uso,
            "segundos": monotonic() - self.marca,
            "imagenes": self.imagenes,
        }

    def finalizar(self):
        resumen = self.resumen()
        self.escritor.release()
        datos = {campo: resumen[campo] for campo in CAMPOS_VIDEO}
        datos.update(
            inicio=self.inicio.isoformat(),
            ancho=malla.ANCHO_IMAGEN,
            alto=malla.ALTO_IMAGEN,
        )
        self.ruta.with_suffix(".json").write_text(json.dumps(datos), encoding="utf-8")
        return resumen


# --- Internas ---


class _VigilanteDeformacion:
    def __init__(self):
        self.activo = False
        self._racha = 0

    def actualizar(self, deformado: bool | None) -> bool:
        if deformado is None:
            return self.activo
        if deformado == self.activo:
            self._racha = 0
            return self.activo
        self._racha += 1
        if self._racha >= LECTURAS_DEFORMACION_ROBOT:
            self.activo = deformado
            self._racha = 0
        return self.activo

    def reiniciar(self) -> None:
        self.activo = False
        self._racha = 0


def _altura_robot(escena):
    for nombre, _, (_, altura), _ in escena.marcadores:
        if nombre == "robot":
            return altura
    return malla_vista.ALTURA_ROBOT_CM


def _es_robot_deformado(escena, vistos, lectura):
    if escena is None or lectura is None:
        return False
    if lectura.seguimiento.estimado:
        return None
    esquinas = vistos.get(malla.ID_ROBOT)
    if lectura.robot is None or esquinas is None:
        return False
    grados = malla.deformacion(escena.calculada, esquinas, _altura_robot(escena))
    return grados > UMBRAL_DEFORMACION_ROBOT_GRADOS


def _copiar_esquinas(esquinas):
    if esquinas is None:
        return None
    return esquinas.copy() if hasattr(esquinas, "copy") else esquinas


def _es_encaje_malo(escena, lectura):
    if escena is None or lectura is None:
        return False
    if lectura.seguimiento.estimado:
        return None
    if escena.ultimo_error_robot is None:
        return False
    return escena.ultimo_error_robot > UMBRAL_ENCAJE_ROBOT_PX


class _MemoriaCaja:
    def __init__(self):
        self._calculada = None
        self._caja = None
        self._instante = None
        self._desplazadas = 0

    def _recordar(self, lectura):
        caja = lectura.caja
        distancia = 0.0
        if self._caja is not None:
            distancia = math.hypot(caja.x - self._caja.x, caja.y - self._caja.y)
        if distancia > DESPLAZAMIENTO_CAJA_MAXIMO_CM:
            self._desplazadas += 1
            if self._desplazadas < LECTURAS_ALERTA_CAJA:
                return
        self._desplazadas = 0
        self._caja = caja
        self._instante = lectura.instante

    def actualizar(self, lectura):
        if lectura is None:
            return None
        if lectura.calculada is not self._calculada:
            self._calculada = lectura.calculada
            self._caja = None
        if lectura.caja is not None and not lectura.caja_dudosa:
            self._recordar(lectura)
            return lectura
        self._desplazadas = 0
        if self._caja is None or lectura.robot is None:
            return lectura
        robot = lectura.robot
        distancia = math.hypot(robot.x - self._caja.x, robot.y - self._caja.y)
        if distancia <= ALCANCE_OCULTACION_CM and not lectura.caja_dudosa:
            self._instante = lectura.instante
            return replace(lectura, caja=self._caja)
        if 0 <= lectura.instante - self._instante <= MEMORIA_CAJA_S:
            return replace(lectura, caja=self._caja, caja_recordada=True)
        self._caja = None
        return lectura


def _leer_resumen(ruta):
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if datos["luz"] not in LUCES or datos["uso"] not in USOS:
        raise ValueError("Etiquetas inválidas")
    if not math.isfinite(datos["segundos"]) or not isinstance(datos["imagenes"], int):
        raise ValueError("Duración o número de imágenes inválido")
    inicio = datetime.fromisoformat(datos["inicio"]).timestamp()
    resumen = {campo: datos[campo] for campo in CAMPOS_VIDEO}
    return inicio, {"nombre": ruta.with_suffix(".avi").name, **resumen}


def _listar_videos(carpeta):
    videos = []
    for ruta in carpeta.glob("*.json"):
        try:
            videos.append(_leer_resumen(ruta))
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            continue
    videos.sort(key=lambda entrada: entrada[0], reverse=True)
    return [resumen for _, resumen in videos]


def _abrir_video(carpeta, luz, uso):
    carpeta.mkdir(parents=True, exist_ok=True)
    inicio = datetime.now().astimezone()
    nombre = f"{inicio:{FORMATO_FECHA}}_{luz}_{uso}"
    ruta = carpeta / f"{nombre}.avi"
    if ruta.exists() or ruta.with_suffix(".json").exists():
        ruta = carpeta / f"{nombre}_{inicio.microsecond:06d}.avi"
    escritor = cv2.VideoWriter(
        str(ruta),
        cv2.VideoWriter_fourcc(*"MJPG"),
        malla_vista.IMAGENES_POR_SEGUNDO_VISTA,
        TAMANO_VIDEO,
    )
    if not escritor.isOpened():
        raise TripodeNoDisponible("No se pudo abrir el AVI para grabar.")
    return _Video(ruta, escritor, inicio, monotonic(), luz, uso)


def _estado_malla(estado, referencias=0, mensaje=None):
    return {"estado": estado, "referencias": referencias, "mensaje": mensaje}


def _contar_referencias(vistos):
    return sum(identificador in vistos for identificador in malla.IDS_SUELO)


def _preparar_temporal(destino, escribir):
    destino.parent.mkdir(parents=True, exist_ok=True)
    descriptor, nombre_temporal = tempfile.mkstemp(
        prefix=f".{destino.name}.", suffix=".tmp", dir=destino.parent
    )
    ruta_temporal = Path(nombre_temporal)
    try:
        os.close(descriptor)
        escribir(ruta_temporal)
    except BaseException:
        ruta_temporal.unlink(missing_ok=True)
        raise
    return ruta_temporal


def _escribir_atomico(destino, escribir):
    ruta_temporal = _preparar_temporal(destino, escribir)
    try:
        os.replace(ruta_temporal, destino)
    except BaseException:
        ruta_temporal.unlink(missing_ok=True)
        raise


def _lanzar_trabajo(operacion):
    futuro = Future()

    def _ejecutar():
        try:
            futuro.set_result(operacion())
        except Exception as error:  # noqa: BLE001
            futuro.set_exception(error)

    hilo = threading.Thread(target=_ejecutar, name="malla-tripode", daemon=True)
    hilo.start()
    return futuro, hilo


def _cargar_escena_inicial():
    try:
        return malla_vista.preparar_escena(malla_vista.ALTURA_ROBOT_CM)
    except FileNotFoundError:
        return None


@dataclass
class _SesionDetector:
    escena: malla_vista.Escena | None


class _DetectorEnVivo:
    def __init__(self, parada):
        self._parada = parada
        self._cambio = threading.Condition()
        self._hasta = 0.0
        self._pendiente = None
        self._sesion = None
        self._piezas = None
        self._aviso = None
        self.hilo = threading.Thread(
            target=self._ejecutar, name="yolo-tripode", daemon=True
        )

    def _activo(self):
        return not self._parada.is_set() and monotonic() < self._hasta

    def _esperar_imagen(self, cargado):
        with self._cambio:
            self._cambio.wait_for(
                lambda: self._pendiente is not None or self._parada.is_set()
            )
            if not self._activo():
                self._pendiente = None
                return None, None
            imagen = self._pendiente
            if cargado:
                self._pendiente = None
            return imagen, self._sesion

    def _detectar(self):
        detector = None
        while not self._parada.is_set():
            imagen, sesion = self._esperar_imagen(detector is not None)
            if imagen is None:
                continue
            if detector is None:
                detector = DetectorPiezas(RUTA_MODELO)
                # Volver a tomar la última imagen tras cargar los pesos.
                continue
            zona = malla_vista.zona_piezas(sesion.escena, imagen)
            piezas = detector.detectar(imagen, zona)
            with self._cambio:
                if self._activo() and sesion is self._sesion:
                    self._piezas = piezas

    def _ejecutar(self):
        try:
            self._detectar()
        except Exception as error:  # noqa: BLE001
            with self._cambio:
                self._aviso = AVISO_DETECTOR
                self._vaciar()
            print(f"{AVISO_DETECTOR}: {error}", file=sys.stderr)

    def _vaciar(self):
        self._sesion = None
        self._pendiente = None
        self._piezas = None

    def mirar(self):
        with self._cambio:
            if not self._activo():
                self._vaciar()
            self._hasta = monotonic() + VIGENCIA_VISTA_S

    def actualizar(self, imagen, escena):
        """Piezas, el aviso de avería, o None si aún no ha mirado esta escena."""
        with self._cambio:
            if not self._activo():
                self._vaciar()
                return None
            if self._aviso:
                return self._aviso
            if self._sesion is None or escena is not self._sesion.escena:
                self._sesion = _SesionDetector(escena)
                self._piezas = None
            self._pendiente = imagen
            self._cambio.notify()
            return self._piezas

    def detener(self):
        with self._cambio:
            self._vaciar()
            self._cambio.notify()


class _GestorMalla:
    def __init__(self, escena, parada, bloqueo_malla):
        self.escena = escena
        self.parada = parada
        self._bloqueo_malla = bloqueo_malla
        self._racha_recolocada = 0
        self._racha_movidos = 0
        self._vistas_calibracion = None
        self._trabajo = None
        self._hilo_trabajo = None
        self._siguiente_reintento = 0.0
        self._ultimo_error = None

    def _reemplazar_atomico(self, ruta, temporales):
        temporal_malla, temporal_respaldo = temporales
        with self._bloqueo_malla:
            if self.parada.is_set():
                return False
            if temporal_respaldo is not None:
                os.replace(temporal_respaldo, ruta.with_name(NOMBRE_RESPALDO_MALLA))
                if self.parada.is_set():
                    return False
            os.replace(temporal_malla, ruta)
            return True

    def _guardar_y_construir(self, calculada, respaldar):
        if self.parada.is_set():
            return None
        forma = (
            self.escena.forma_robot
            if self.escena is not None
            else malla_vista.cargar_forma_robot()
        )
        escena = malla_vista.construir_escena(
            calculada, malla_vista.ALTURA_ROBOT_CM, forma
        )
        ruta = malla_vista.RUTA_MALLA
        temporal_respaldo = None
        temporal_malla = _preparar_temporal(
            ruta, lambda temporal: malla.guardar(calculada, temporal)
        )
        try:
            if respaldar and ruta.exists():
                destino = ruta.with_name(NOMBRE_RESPALDO_MALLA)
                temporal_respaldo = _preparar_temporal(
                    destino, lambda temporal: shutil.copyfile(ruta, temporal)
                )
            if not self._reemplazar_atomico(ruta, (temporal_malla, temporal_respaldo)):
                return None
            return escena
        finally:
            temporal_malla.unlink(missing_ok=True)
            if temporal_respaldo is not None:
                temporal_respaldo.unlink(missing_ok=True)

    def _iniciar_adopcion(self, calculada):
        self._racha_recolocada = 0
        self._racha_movidos = 0
        self._ultimo_error = None
        futuro, hilo = _lanzar_trabajo(
            lambda: self._guardar_y_construir(calculada, respaldar=False)
        )
        self._trabajo = (futuro, True)
        self._hilo_trabajo = hilo

    def _iniciar_calibracion(self, vistas):
        def _calibrar_y_guardar():
            calculada = malla.calibrar(vistas)
            return self._guardar_y_construir(calculada, respaldar=True)

        futuro, hilo = _lanzar_trabajo(_calibrar_y_guardar)
        self._trabajo = (futuro, False)
        self._hilo_trabajo = hilo

    def trabajo_activo(self):
        return self._hilo_trabajo is not None and self._hilo_trabajo.is_alive()

    def esperar_trabajo(self, limite):
        hilo = self._hilo_trabajo
        if hilo is not None and hilo.is_alive():
            hilo.join(timeout=max(0.0, limite - monotonic()))

    def _iniciar_recogida(self, vistos, referencias):
        self._racha_recolocada = 0
        self._racha_movidos = 0
        self._ultimo_error = None
        self._vistas_calibracion = []
        return self._recoger_vista(vistos, referencias)

    def _recoger_vista(self, vistos, referencias):
        if referencias < TOTAL_ARUCOS_SUELO:
            self._vistas_calibracion = None
            return self._evaluar_imagen(vistos, referencias)
        self._vistas_calibracion.append(vistos)
        if len(self._vistas_calibracion) >= malla_vista.FOTOGRAMAS_CALIBRACION:
            vistas = self._vistas_calibracion
            self._vistas_calibracion = None
            self._iniciar_calibracion(vistas)
        return _estado_malla("recalibrando", referencias)

    def _completar_trabajo(self, vistos, referencias):
        futuro, es_recolocacion = self._trabajo
        self._trabajo = None
        try:
            nueva_escena = futuro.result()
        except Exception as error:  # noqa: BLE001
            self._ultimo_error = str(error)
            self._siguiente_reintento = monotonic() + ESPERA_REINTENTO_CALIBRACION_S
            estado = "sin_malla" if self.escena is None else "arucos_movidos"
            return _estado_malla(estado, referencias, self._ultimo_error)
        if nueva_escena is not None:
            self.escena = nueva_escena
            self._racha_recolocada = 0
            self._racha_movidos = 0
            self._ultimo_error = None
            self._siguiente_reintento = 0.0
        actual = self._evaluar_imagen(vistos, referencias)
        if (
            es_recolocacion
            and nueva_escena is not None
            and actual["estado"] == "vigente"
        ):
            return _estado_malla("recolocada", actual["referencias"])
        return actual

    def _actualizar_sin_malla(self, vistos, referencias):
        puede_reintentar = monotonic() >= self._siguiente_reintento
        if referencias == TOTAL_ARUCOS_SUELO and puede_reintentar:
            return self._iniciar_recogida(vistos, referencias)
        return _estado_malla("sin_malla", referencias, self._ultimo_error)

    def _manejar_recolocada(self, situacion):
        self._racha_movidos = 0
        if monotonic() < self._siguiente_reintento:
            self._racha_recolocada = 0
            return _estado_malla(
                "arucos_movidos", situacion.referencias, self._ultimo_error
            )
        self._racha_recolocada += 1
        if self._racha_recolocada >= FOTOGRAMAS_CONFIRMACION_MALLA:
            self._iniciar_adopcion(situacion.malla)
        return _estado_malla("recalibrando", situacion.referencias)

    def _manejar_movidos(self, vistos, situacion):
        self._racha_recolocada = 0
        puede_reintentar = monotonic() >= self._siguiente_reintento
        if situacion.referencias < TOTAL_ARUCOS_SUELO or not puede_reintentar:
            self._racha_movidos = 0
            return _estado_malla(
                "arucos_movidos", situacion.referencias, self._ultimo_error
            )
        self._racha_movidos += 1
        if self._racha_movidos >= FOTOGRAMAS_CONFIRMACION_MALLA:
            return self._iniciar_recogida(vistos, situacion.referencias)
        return _estado_malla(
            "arucos_movidos", situacion.referencias, self._ultimo_error
        )

    def _evaluar_imagen(self, vistos, referencias):
        if self.escena is None:
            return self._actualizar_sin_malla(vistos, referencias)
        situacion = malla.situar(self.escena.calculada, vistos)
        if situacion.estado == "vigente":
            self._racha_recolocada = 0
            self._racha_movidos = 0
            self._ultimo_error = None
            return _estado_malla("vigente", situacion.referencias)
        if situacion.estado == "recolocada":
            return self._manejar_recolocada(situacion)
        if situacion.estado == "arucos_movidos":
            return self._manejar_movidos(vistos, situacion)
        self._racha_recolocada = 0
        self._racha_movidos = 0
        return _estado_malla("faltan_arucos", situacion.referencias, self._ultimo_error)

    def actualizar(self, vistos):
        referencias = _contar_referencias(vistos)
        if self._trabajo is not None:
            if not self._trabajo[0].done():
                return _estado_malla("recalibrando", referencias)
            return self._completar_trabajo(vistos, referencias)
        if self._vistas_calibracion is not None:
            return self._recoger_vista(vistos, referencias)
        return self._evaluar_imagen(vistos, referencias)


# --- API pública ---


class Tripode:
    """La fuente abre un contexto con read() de OpenCV. Las órdenes esperan al hilo de captura."""

    def __init__(self, carpeta=CARPETA_VIDEOS, fuente=None, odometria=None):
        self._carpeta = Path(carpeta)
        self._odometria = odometria or Odometria()
        self._fuente = fuente or malla_vista.abrir_camara
        self._bloqueo = threading.Lock()
        self._bloqueo_video = threading.Lock()
        self._bloqueo_malla = threading.Lock()
        self._parada = threading.Event()
        self._detector = None
        self._hilo = None
        self._gestor = None
        self._ordenes = deque()
        self._video = None
        self._videos = []
        self._jpeg = None
        self._lectura = None
        self._memoria_caja = _MemoriaCaja()
        self._deformacion_robot = _VigilanteDeformacion()
        self._encaje_robot = _VigilanteDeformacion()
        self._memoria_piezas = MemoriaPiezas()
        self._ultima_deteccion = None
        self._cajas = {}
        self._fuera = []
        self._confirmadas = None
        self._publicadas = None
        self._vigencia_piezas = 0.0
        self._estado = self._resumen(_estado_malla("sin_malla"))

    def _resumen(self, estado_malla, error=None):
        return {
            "disponible": self._jpeg is not None,
            "error": error,
            "malla": estado_malla,
            "malla_vigente": estado_malla["estado"] in ESTADOS_MALLA_VIGENTE,
            "aruco_robot_deformado": self._deformacion_robot.activo,
            "aruco_robot_movido": self._encaje_robot.activo,
            "grabando": self._video is not None,
            "actual": self._video.resumen() if self._video else None,
            "videos": self._videos,
        }

    def _finalizar(self):
        video, self._video = self._video, None
        self._videos = [video.finalizar(), *self._videos]

    def _aplicar(self, etiquetas):
        if etiquetas is None:
            if self._video is None:
                raise ConflictoVideo("No hay ningún vídeo en curso.")
            self._finalizar()
        elif self._video:
            raise ConflictoVideo("Ya se está grabando un vídeo.")
        else:
            self._video = _abrir_video(self._carpeta, *etiquetas)

    def _grabar(self, imagen):
        if self._video is None:
            return
        if monotonic() - self._video.marca >= DURACION_MAXIMA_S:
            self._finalizar()
            return
        self._video.escritor.write(imagen)
        self._video.imagenes += 1

    def _atender_orden(self):
        with self._bloqueo:
            if not self._ordenes:
                return None
            etiquetas, respuesta = self._ordenes.popleft()
        try:
            self._aplicar(etiquetas)
        except ConflictoVideo as error:
            respuesta.set_exception(error)
            return None
        except Exception as error:
            respuesta.set_exception(TripodeNoDisponible(str(error)))
            raise
        return respuesta

    def _situar_nuevas(self, escena, robot, piezas):
        if piezas is self._ultima_deteccion:
            return None
        self._ultima_deteccion = piezas
        self._fuera = []
        if piezas is None or isinstance(piezas, str):
            return None
        dentro = []
        for pieza, caja in malla_vista.situar_visibles(escena, robot, piezas):
            if pieza.casilla == malla_vista.FUERA:
                self._fuera.append(malla_vista.PiezaRotulada(pieza, caja))
            else:
                dentro.append((pieza, caja))
        return dentro

    def _numerar(self, escena, lectura, piezas):
        nuevas = self._situar_nuevas(escena, lectura.robot, piezas)
        if nuevas is not None:
            lectura = replace(
                lectura,
                piezas_nuevas=tuple(pieza for pieza, _ in nuevas),
                piezas_fuera=tuple(vista.pieza for vista in self._fuera),
            )
        numeros = self._memoria_piezas.anotar(
            lectura, lambda pieza: malla_vista.tapada_por_robot(escena, pieza)
        )
        if nuevas is not None:
            self._cajas.update(
                (numero, caja)
                for numero, (_, caja) in zip(numeros, nuevas, strict=True)
                if numero is not None
            )
        self._confirmadas = self._memoria_piezas.confirmadas(lectura.instante)
        if piezas is None or isinstance(piezas, str):
            return lectura, piezas
        rotuladas = [
            malla_vista.PiezaRotulada(pieza, self._cajas[pieza.numero])
            for pieza in self._confirmadas or ()
        ]
        return lectura, rotuladas + self._fuera

    def resumen_ruedas(self):
        return self._odometria.resumen()

    def _estimar_robot(self, escena, instante):
        if escena is not None:
            escena.robot_estimado = self._odometria.estimar(instante, escena.calculada)

    def _leer_robot(self, escena, posturas, instante):
        vista = posturas.get(malla.ID_ROBOT)
        if vista is escena.robot_estimado:
            vista = None
        robot, seguimiento = self._odometria.elegir(vista, instante, escena.calculada)
        return {"robot": robot, "seguimiento": seguimiento}

    def _actualizar_deformacion(self, escena, vistos, lectura):
        if escena is not None and escena.forma_robot is not None:
            self._deformacion_robot.reiniciar()
            self._encaje_robot.actualizar(_es_encaje_malo(escena, lectura))
            return
        self._encaje_robot.reiniciar()
        self._deformacion_robot.actualizar(_es_robot_deformado(escena, vistos, lectura))

    def _capturar(self, camara, gestor):
        imagen = malla_vista.leer_imagen(camara)
        instante = monotonic()
        if gestor.parada.is_set():
            return
        vistos = malla.detectar(imagen)
        if gestor.parada.is_set():
            return
        estado_malla = gestor.actualizar(vistos)
        piezas = self._detector.actualizar(imagen, gestor.escena)
        self._estimar_robot(gestor.escena, instante)
        preparada = malla_vista.preparar_vista(gestor.escena, imagen, vistos)
        posturas = preparada[1]
        lectura = None
        if posturas is not None and estado_malla["estado"] in ESTADOS_MALLA_VIGENTE:
            lectura = LecturaNavegacion(
                instante,
                gestor.escena.calculada,
                caja=posturas.get(malla.ID_CAJA),
                version_malla=gestor.escena.version,
                caja_dudosa=malla.ID_CAJA in vistos and malla.ID_CAJA not in posturas,
                esquinas_robot=_copiar_esquinas(vistos.get(malla.ID_ROBOT)),
                **self._leer_robot(gestor.escena, posturas, instante),
            )
            lectura, piezas = self._numerar(gestor.escena, lectura, piezas)
        jpeg = malla_vista.terminar_vista(gestor.escena, preparada, piezas)
        with self._bloqueo_video:
            if not gestor.parada.is_set():
                self._actualizar_deformacion(gestor.escena, vistos, lectura)
                self._grabar_y_publicar(imagen, (jpeg, estado_malla, lectura))

    def _grabar_y_publicar(self, imagen, vista):
        jpeg, estado_malla, lectura = vista
        respuesta = self._atender_orden()
        try:
            self._grabar(imagen)
        except Exception as error:
            if respuesta:
                respuesta.set_exception(TripodeNoDisponible(str(error)))
            raise
        with self._bloqueo:
            self._jpeg = jpeg
            self._lectura = self._memoria_caja.actualizar(lectura)
            if lectura is not None:
                self._publicadas = self._confirmadas
                if lectura.piezas_nuevas is not None:
                    self._vigencia_piezas = lectura.instante + MEMORIA_S
            self._estado = self._resumen(estado_malla)
        if respuesta:
            respuesta.set_result(self._estado)

    def _bucle(self, parada):
        self._memoria_piezas.vaciar()
        self._deformacion_robot.reiniciar()
        self._encaje_robot.reiniciar()
        self._ultima_deteccion = None
        self._cajas.clear()
        self._videos = _listar_videos(self._carpeta)
        with self._bloqueo:
            self._estado = self._resumen(_estado_malla("sin_malla"))
        gestor = _GestorMalla(_cargar_escena_inicial(), parada, self._bloqueo_malla)
        self._gestor = gestor
        with self._fuente() as camara:
            while not parada.is_set():
                siguiente = monotonic() + malla_vista.PERIODO_VISTA_S
                self._capturar(camara, gestor)
                parada.wait(max(0, siguiente - monotonic()))

    def _ejecutar(self, parada):
        mensaje = None
        try:
            self._bucle(parada)
        except Exception as error:  # noqa: BLE001
            mensaje = f"Trípode no disponible: {error}"
        finally:
            parada.set()
            self._detector.detener()
        with self._bloqueo_video:
            self._cerrar_captura(mensaje)

    def _cerrar_captura(self, mensaje):
        try:
            if self._video:
                self._finalizar()
        except Exception as error:  # noqa: BLE001
            mensaje = f"No se pudo cerrar el vídeo: {error}"
            print(mensaje, file=sys.stderr)
        with self._bloqueo:
            self._jpeg = None
            self._lectura = None
            self._memoria_caja = _MemoriaCaja()
            self._deformacion_robot.reiniciar()
            self._encaje_robot.reiniciar()
            self._publicadas = None
            self._estado = self._resumen(_estado_malla("sin_malla"), mensaje)
            while self._ordenes:
                _, respuesta = self._ordenes.popleft()
                respuesta.set_exception(
                    TripodeNoDisponible(mensaje or "Trípode cerrado.")
                )

    def _validar_disponibilidad(self, etiquetas):
        if self._estado["disponible"] and not self._parada.is_set():
            return
        if etiquetas is None:
            raise ConflictoVideo("No hay ningún vídeo en curso.")
        raise TripodeNoDisponible(self._estado["error"] or "Trípode no disponible.")

    def _solicitar(self, etiquetas):
        respuesta = Future()
        with self._bloqueo:
            self._validar_disponibilidad(etiquetas)
            self._ordenes.append((etiquetas, respuesta))
        return respuesta.result()

    def _impedimento_arranque(self):
        if self._gestor is not None and self._gestor.trabajo_activo():
            return (
                "No se puede arrancar: el guardado de la malla anterior sigue en curso."
            )
        if self._detector is not None and self._detector.hilo.is_alive():
            return "No se puede arrancar: el detector YOLO anterior sigue activo."
        return None

    def arrancar(self):
        with self._bloqueo:
            if self._hilo and self._hilo.is_alive():
                return
            if mensaje := self._impedimento_arranque():
                self._estado = self._resumen(_estado_malla("sin_malla"), mensaje)
                return
            self._parada = threading.Event()
            self._detector = _DetectorEnVivo(self._parada)
            self._detector.hilo.start()
            self._gestor = None
            self._hilo = threading.Thread(
                target=self._ejecutar, args=(self._parada,), name="tripode", daemon=True
            )
            self._hilo.start()

    def _esperar_cierre_malla(self, limite):
        gestor = self._gestor
        if gestor is not None:
            gestor.esperar_trabajo(limite)
        restante = max(0.0, limite - monotonic())
        if self._bloqueo_malla.acquire(timeout=restante):
            self._bloqueo_malla.release()
        if gestor is not None and gestor.trabajo_activo():
            print(
                f"El guardado de la malla no terminó en {ESPERA_CIERRE_S} s.",
                file=sys.stderr,
            )

    def cerrar(self):
        self._parada.set()
        if self._hilo is None:
            return
        limite = monotonic() + ESPERA_CIERRE_S
        self._detector.detener()
        self._hilo.join(timeout=max(0.0, limite - monotonic()))
        self._esperar_cierre_malla(limite)
        self._detector.hilo.join(timeout=max(0.0, limite - monotonic()))
        if self._detector.hilo.is_alive():
            print(f"YOLO no terminó en {ESPERA_CIERRE_S} s.", file=sys.stderr)
        if not self._hilo.is_alive():
            return
        mensaje = f"El hilo del trípode no terminó en {ESPERA_CIERRE_S} s."
        print(mensaje, file=sys.stderr)
        # Si V4L2 sigue en read(), el escritor está libre. Nunca interrumpir write().
        if not self._bloqueo_video.acquire(blocking=False):
            return
        try:
            self._cerrar_captura(mensaje)
        finally:
            self._bloqueo_video.release()

    def fotograma(self):
        return self.fotograma_con_lectura()[0]

    def fotograma_con_lectura(self):
        with self._bloqueo:
            if self._detector is not None:
                self._detector.mirar()
            return self._jpeg, self._lectura

    def lectura_navegacion(self) -> LecturaNavegacion | None:
        """Malla vigente y robot actuales, con la última caja si la tapa la base."""
        with self._bloqueo:
            return None if self._parada.is_set() else self._lectura

    def piezas(self) -> tuple[PiezaSituada, ...] | None:
        """Piezas vistas de forma estable, o None si la cámara no da datos recientes."""
        with self._bloqueo:
            if self._parada.is_set():
                return None
            return self._publicadas if monotonic() <= self._vigencia_piezas else None

    def postura_robot(self) -> tuple[malla.Postura, float] | None:
        lectura = self.lectura_navegacion()
        if lectura is None or lectura.robot is None:
            return None
        return lectura.robot, lectura.instante

    def estado(self):
        with self._bloqueo:
            return self._estado

    def empezar_video(self, luz, uso):
        if luz not in LUCES or uso not in USOS:
            raise ValueError("Luz o uso inválido.")
        return self._solicitar((luz, uso))

    def parar_video(self):
        return self._solicitar(None)
