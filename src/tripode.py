"""Captura del trípode, vista en directo y vídeos crudos para YOLO."""

import json
import math
import sys
import threading
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic

import cv2

import malla
import malla_vista

# --- Constantes ---

CARPETA_VIDEOS = Path.home() / "lekiwi-datasets" / "yolo_piezas" / "videos"
LUCES = ("encendida", "apagada", "mezcla")
USOS = ("entrenar", "validar")
DURACION_MAXIMA_S = 180
ESPERA_CIERRE_S = 2.0
TAMANO_VIDEO = (malla.ANCHO_IMAGEN, malla.ALTO_IMAGEN)
FORMATO_FECHA = "%Y%m%d-%H%M%S"
CAMPOS_VIDEO = ("luz", "uso", "segundos", "imagenes")


# --- Tipos ---


class TripodeNoDisponible(RuntimeError):
    pass


class ConflictoVideo(RuntimeError):
    pass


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


# --- API pública ---


class Tripode:
    """La fuente abre un contexto con read() de OpenCV. Las órdenes esperan al hilo de captura."""

    def __init__(self, carpeta=CARPETA_VIDEOS, fuente=None):
        self._carpeta = Path(carpeta)
        self._fuente = fuente or malla_vista.abrir_camara
        self._bloqueo = threading.Lock()
        self._bloqueo_video = threading.Lock()
        self._parada = threading.Event()
        self._hilo = None
        self._ordenes = deque()
        self._video = None
        self._videos = []
        self._jpeg = None
        self._estado = self._resumen(False)

    def _resumen(self, vigente, error=None):
        return {
            "disponible": self._jpeg is not None,
            "error": error,
            "malla_vigente": vigente,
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

    def _capturar(self, camara, escena):
        imagen = malla_vista.leer_imagen(camara)
        if self._parada.is_set():
            return
        vista = malla_vista.vista_jpeg(escena, imagen)
        with self._bloqueo_video:
            if not self._parada.is_set():
                self._grabar_y_publicar(imagen, vista)

    def _grabar_y_publicar(self, imagen, vista):
        jpeg, vigente = vista
        respuesta = self._atender_orden()
        try:
            self._grabar(imagen)
        except Exception as error:
            if respuesta:
                respuesta.set_exception(TripodeNoDisponible(str(error)))
            raise
        with self._bloqueo:
            self._jpeg = jpeg
            self._estado = self._resumen(vigente)
        if respuesta:
            respuesta.set_result(self._estado)

    def _bucle(self):
        self._videos = _listar_videos(self._carpeta)
        with self._bloqueo:
            self._estado = self._resumen(False)
        escena = malla_vista.preparar_escena(malla_vista.ALTURA_ROBOT_CM)
        with self._fuente() as camara:
            while not self._parada.is_set():
                siguiente = monotonic() + malla_vista.PERIODO_VISTA_S
                self._capturar(camara, escena)
                self._parada.wait(max(0, siguiente - monotonic()))

    def _ejecutar(self):
        mensaje = None
        try:
            self._bucle()
        except Exception as error:  # noqa: BLE001
            mensaje = f"Trípode no disponible: {error}"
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
            self._estado = self._resumen(False, mensaje)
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

    def arrancar(self):
        if self._hilo and self._hilo.is_alive():
            return
        self._parada.clear()
        self._hilo = threading.Thread(
            target=self._ejecutar, name="tripode", daemon=True
        )
        self._hilo.start()

    def cerrar(self):
        self._parada.set()
        if self._hilo is None:
            return
        self._hilo.join(timeout=ESPERA_CIERRE_S)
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
        with self._bloqueo:
            return self._jpeg

    def estado(self):
        with self._bloqueo:
            return self._estado

    def empezar_video(self, luz, uso):
        if luz not in LUCES or uso not in USOS:
            raise ValueError("Luz o uso inválido.")
        return self._solicitar((luz, uso))

    def parar_video(self):
        return self._solicitar(None)
