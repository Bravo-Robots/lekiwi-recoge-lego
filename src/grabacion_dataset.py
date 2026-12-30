"""Publicación local de un episodio LeRobot completo por transacción (Linux)."""

import ctypes
import fcntl
import json
import os
import shutil
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event

import av
from lerobot.configs.video import RGBEncoderConfig
from lerobot.datasets.io_utils import load_info, load_stats, load_tasks
from lerobot.datasets.lerobot_dataset import LeRobotDataset
from lerobot.datasets.utils import (
    DEFAULT_DATA_PATH,
    DEFAULT_EPISODES_PATH,
    DEFAULT_VIDEO_PATH,
)
from lerobot.utils.constants import DEFAULT_FEATURES
from lerobot.utils.feature_utils import hw_to_dataset_features
from pyarrow import parquet

# --- Constantes ---

FPS = 30
CAMARAS = ("front", "wrist")
REPOSITORIO = "local/agarre_lego"
ROBOT = "lekiwi_client"
FICHAS = "fichas.jsonl"
MINIMO_LIBRE = 5_000_000_000
HILOS_POR_VIDEO = 2
CAPACIDAD_COLA = FPS * 3
AT_FDCWD = -100
RENAME_EXCHANGE = 2
PIEZAS_REALES = {
    "2x2": ("azul", "amarillo", "morado"),
    "2x4": ("verde", "morado", "blanco"),
    "2x6": ("azul", "amarillo", "naranja"),
}
TAMANOS = tuple(PIEZAS_REALES)
TRADUCCION = {
    "azul": "blue",
    "amarillo": "yellow",
    "naranja": "orange",
    "verde": "green",
    "morado": "purple",
    "blanco": "white",
}
COLORES = tuple(TRADUCCION)

# --- Tipos ---


class Escritura:
    def __init__(self, ficha):
        self.tarea = _tarea(ficha)
        self._cola = Queue(CAPACIDAD_COLA + 1)
        self.cancelada = Event()
        self.resumen = None

    def agregar(self, observacion, accion):
        # Un productor y un hueco reservado para terminar incluso bajo carga.
        if self._cola.qsize() >= CAPACIDAD_COLA:
            raise RuntimeError("La cola de vídeo está llena.")
        self._cola.put_nowait((observacion, accion))

    def consumir(self, dataset):
        while not self.cancelada.is_set():
            muestra = self._cola.get()
            if muestra is None:
                break
            observacion, accion = muestra
            dataset.add_frame(
                {
                    "observation.state": observacion["observation.state"],
                    "action": accion["action"],
                    "task": self.tarea,
                    **{
                        f"observation.images.{nombre}": observacion[nombre]
                        for nombre in CAMARAS
                    },
                }
            )

    def terminar(self, resumen=None):
        self.resumen = resumen
        if resumen is None:
            self.cancelada.set()
        self._cola.put_nowait(None)


# --- Internas ---


def _tarea(ficha):
    return f"Pick up the {TRADUCCION[ficha['color']]} {ficha['tamano']} LEGO brick"


def _exigir(condicion, motivo):
    if not condicion:
        raise ValueError(motivo)


def _validar_esquema(carpeta, esquema):
    datos = load_info(carpeta)
    _exigir(datos.storage_format in (None, "parquet"), "Formato de datos incompatible")
    _exigir(
        datos.robot_type == ROBOT and datos.fps == FPS, "Robot o frecuencia diferentes"
    )
    _exigir(datos.codebase_version == "v3.0", "Se necesita LeRobot v3")
    _exigir(
        datos.data_path == DEFAULT_DATA_PATH and datos.video_path == DEFAULT_VIDEO_PATH,
        "Rutas incompatibles",
    )
    _exigir(
        datos.features.keys() == (esquema | DEFAULT_FEATURES).keys(),
        "Campos incompatibles",
    )
    for nombre, esperado in (esquema | DEFAULT_FEATURES).items():
        actual = datos.features[nombre]
        for clave in ("dtype", "shape", "names"):
            _exigir(
                actual[clave] == esperado[clave],
                f"Campo incompatible {nombre} ({clave})",
            )
    _exigir(load_stats(carpeta), "Faltan las estadísticas")
    return datos


def _ruta(plantilla, indice, camara=None):
    return plantilla.format(
        chunk_index=indice[0], file_index=indice[1], video_key=camara
    )


def _validar_archivos(carpeta, indice, cantidad):
    ruta = carpeta / _ruta(DEFAULT_DATA_PATH, indice)
    _exigir(
        parquet.read_metadata(ruta).num_rows == cantidad, f"Parquet incompleto {ruta}"
    )
    for nombre in CAMARAS:
        video = carpeta / _ruta(
            DEFAULT_VIDEO_PATH, indice, f"observation.images.{nombre}"
        )
        with av.open(str(video)) as archivo:
            pista = archivo.streams.video[0]
            _exigir(
                pista.frames == cantidad and pista.average_rate == FPS,
                f"Vídeo incompleto {video}",
            )


def _validar_episodio(carpeta, datos, ficha):
    indice = ficha["indice"]
    _exigir(ficha["tamano"] in TAMANOS, "Ficha incorrecta")
    _exigir(
        isinstance(ficha["lugar"], str) and ficha["segundos"] >= 1, "Ficha incompleta"
    )
    _exigir(
        ficha["fps_real"] > 0 and 0 <= ficha["fotogramas_repetidos_pct"] <= 100,
        "Métricas incorrectas",
    )
    ubicacion = divmod(indice, datos.chunks_size)
    ruta = carpeta / _ruta(DEFAULT_EPISODES_PATH, ubicacion)
    (episodio,) = parquet.read_table(
        ruta, columns=["episode_index", "length", "tasks"]
    ).to_pylist()
    _exigir(
        episodio["episode_index"] == indice and episodio["tasks"] == [_tarea(ficha)],
        f"La ficha {indice} no corresponde al episodio",
    )
    _validar_archivos(carpeta, ubicacion, episodio["length"])
    return episodio["length"]


def _validar_inventario(carpeta, cantidad):
    for ruta in carpeta.rglob("*"):
        _exigir(not ruta.is_symlink(), f"Enlace inesperado {ruta}")
    for directorio in ("data", "meta/episodes"):
        archivos = list((carpeta / directorio).rglob("*.parquet"))
        _exigir(
            len(archivos) == cantidad, f"Parquet sobrantes o ausentes en {directorio}"
        )
    videos = list((carpeta / "videos").rglob("*.mp4"))
    _exigir(len(videos) == cantidad * len(CAMARAS), "Vídeos sobrantes o ausentes")


def _copiar(origen, destino):
    # resume() crea archivos nuevos para datos y vídeos. Los metadatos sí cambian.
    if Path(origen).suffix == ".mp4" or Path(origen).parent.parent.name == "data":
        return os.link(origen, destino)
    return shutil.copy2(origen, destino)


def _abrir(carpeta, temporal, esquema):
    opciones = {
        "repo_id": REPOSITORIO,
        "root": temporal,
        "streaming_encoding": True,
        "rgb_encoder": RGBEncoderConfig(vcodec="h264", preset="veryfast"),
        "encoder_threads": HILOS_POR_VIDEO,
    }
    if carpeta.exists() and any(carpeta.iterdir()):
        shutil.copytree(carpeta, temporal, copy_function=_copiar)
        _validar_esquema(temporal, esquema)
        return LeRobotDataset.resume(**opciones)
    return LeRobotDataset.create(
        **opciones, fps=FPS, features=esquema, robot_type=ROBOT
    )


def _grabar(dataset, escritura):
    try:
        escritura.consumir(dataset)
        if not escritura.cancelada.is_set():
            dataset.save_episode()
    finally:
        if dataset.has_pending_frames():
            dataset.clear_episode_buffer()
        dataset.finalize()


def _publicar(temporal, carpeta):
    if not carpeta.exists():
        temporal.rename(carpeta)
        return
    intercambio = ctypes.CDLL(None, use_errno=True).renameat2
    if intercambio(
        AT_FDCWD, os.fsencode(temporal), AT_FDCWD, os.fsencode(carpeta), RENAME_EXCHANGE
    ):
        numero = ctypes.get_errno()
        raise OSError(numero, os.strerror(numero))


# --- API pública ---


class Archivo:
    def __init__(self, carpeta: Path, cliente):
        self.carpeta = carpeta
        self.esquema = hw_to_dataset_features(
            cliente.observation_features, "observation"
        )
        self.esquema.update(hw_to_dataset_features(cliente.action_features, "action"))

    def _leer(self):
        carpeta = self.carpeta
        datos = _validar_esquema(carpeta, self.esquema)
        with (carpeta / FICHAS).open(encoding="utf-8") as entrada:
            fichas = [json.loads(linea) for linea in entrada]
        _exigir(len(fichas) == datos.total_episodes > 0, "Número de fichas incorrecto")
        _validar_inventario(carpeta, len(fichas))
        tareas = set(load_tasks(carpeta).index)
        _exigir(
            len(tareas) == datos.total_tasks
            and tareas == {_tarea(ficha) for ficha in fichas},
            "Tareas distintas",
        )
        total = 0
        for indice, ficha in enumerate(fichas):
            _exigir(ficha["indice"] == indice, "Índices de episodios incoherentes")
            total += _validar_episodio(carpeta, datos, ficha)
        _exigir(total == datos.total_frames, "Número de fotogramas incorrecto")
        return fichas

    def iniciar(self, pila):
        carpeta = self.carpeta
        carpeta.parent.mkdir(parents=True, exist_ok=True)
        self._bloqueo = pila.enter_context(
            (carpeta.parent / f".{carpeta.name}.lock").open("a")
        )
        _exigir(
            shutil.disk_usage(carpeta.parent).free >= MINIMO_LIBRE,
            "Se necesitan 5 GB libres",
        )
        return self.recuperar()

    def soltar(self):
        """Deja que otro toque las demos guardadas hasta `recuperar`."""
        fcntl.flock(self._bloqueo, fcntl.LOCK_UN)

    def recuperar(self):
        """Vuelve a reservar las demos y devuelve sus fichas."""
        fcntl.flock(self._bloqueo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        carpeta = self.carpeta
        try:
            _exigir(not carpeta.is_symlink(), "La carpeta es un enlace")
            if not carpeta.exists() or not any(carpeta.iterdir()):
                return []
            return self._leer()
        except Exception as error:
            raise ValueError(
                f"Dataset incompleto o incompatible en {carpeta}. {error}"
            ) from error

    def escribir(self, escritura):
        if escritura.cancelada.is_set():
            return
        with TemporaryDirectory(
            dir=self.carpeta.parent, prefix=".grabacion-"
        ) as directorio:
            temporal = Path(directorio) / "dataset"
            dataset = _abrir(self.carpeta, temporal, self.esquema)
            _grabar(dataset, escritura)
            if escritura.cancelada.is_set():
                return
            ficha = escritura.resumen
            datos = _validar_esquema(temporal, self.esquema)
            _exigir(
                datos.total_episodes == ficha["indice"] + 1,
                "Índice inesperado al guardar",
            )
            _validar_episodio(temporal, datos, ficha)
            with (temporal / FICHAS).open("a", encoding="utf-8") as salida:
                print(json.dumps(ficha, allow_nan=False), file=salida)
            _publicar(temporal, self.carpeta)
