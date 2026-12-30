"""Gestión local de demostraciones y datasets LeRobot sin perder datos."""

import fcntl
import json
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pyarrow
from lerobot.datasets.dataset_tools import delete_episodes
from lerobot.datasets.io_utils import load_info, load_stats, load_tasks
from lerobot.datasets.lerobot_dataset import LeRobotDataset
from lerobot.datasets.utils import (
    DEFAULT_DATA_PATH,
    DEFAULT_EPISODES_PATH,
    DEFAULT_VIDEO_PATH,
)
from pyarrow import parquet

import grabacion_dataset
from grabacion_dataset import CAMARAS, FICHAS, FPS, REPOSITORIO, ROBOT

# --- Constantes ---

CARPETA = Path.home() / "lekiwi-datasets" / "agarre_lego"
FORMATO_FECHA = "%Y%m%d-%H%M%S"
SUFIJO_ANTERIOR = ".anterior"
SUFIJO_CERROJO = ".lock"
SUFIJO_EDICION = "-edicion-"
VERSION_LEROBOT = "v3.0"
PRIMER_SUFIJO_REPETIDO = 2


# --- Tipos ---


class ErrorDemos(Exception):
    """El mensaje se enseña tal cual al usuario."""


# --- Internas ---


def _exigir(condicion: bool, motivo: str) -> None:
    if not condicion:
        raise ErrorDemos(motivo)


def _resolver_carpeta(carpeta: Path) -> Path:
    ruta = Path(carpeta).expanduser().absolute()
    _exigir(
        not ruta.is_symlink(),
        "La carpeta del dataset es un enlace simbólico y no se puede modificar.",
    )
    return ruta


def _ruta_anterior(carpeta: Path) -> Path:
    return carpeta.parent / f".{carpeta.name}{SUFIJO_ANTERIOR}"


def _patron_apartado(nombre_base: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(nombre_base)}_\d{{8}}-\d{{6}}(?:_\d+)?$")


def _tiene_contenido(carpeta: Path) -> bool:
    return carpeta.exists() and any(carpeta.iterdir())


def _limpiar_temporales(carpeta: Path) -> None:
    for resto in carpeta.parent.glob(f".{carpeta.name}{SUFIJO_EDICION}*"):
        if not resto.is_symlink():
            shutil.rmtree(resto, ignore_errors=True)


@contextmanager
def _en_exclusiva(carpeta: Path):
    carpeta.parent.mkdir(parents=True, exist_ok=True)
    ruta_cerrojo = carpeta.parent / f".{carpeta.name}{SUFIJO_CERROJO}"
    with ruta_cerrojo.open("a", encoding="utf-8") as cerrojo:
        try:
            fcntl.flock(cerrojo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ErrorDemos(
                "El dataset está abierto o grabando. Cierra la grabación y repite."
            ) from None
        _limpiar_temporales(carpeta)
        yield


def _retirar_carpeta(ruta: Path, prefijo: str) -> None:
    if not ruta.exists() and not ruta.is_symlink():
        return
    if ruta.is_symlink():
        ruta.unlink()
        return
    # Mover antes de borrar evita dejar una copia medio eliminada tras un corte.
    with TemporaryDirectory(dir=ruta.parent, prefix=prefijo) as directorio:
        ruta.rename(Path(directorio) / "descartado")


def _leer_fichas(carpeta: Path) -> list[dict[str, Any]]:
    ruta = carpeta / FICHAS
    _exigir(
        ruta.is_file() and not ruta.is_symlink(),
        "Faltan las fichas del dataset. Comprueba que la carpeta no esté dañada.",
    )
    try:
        lineas = ruta.read_text(encoding="utf-8").splitlines()
        return [json.loads(linea) for linea in lineas if linea.strip()]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ErrorDemos(
            "Las fichas del dataset están dañadas. Revisa la carpeta antes de cambiar nada."
        ) from error


def _escribir_fichas(carpeta: Path, fichas: list[dict[str, Any]]) -> None:
    contenido = "".join(f"{json.dumps(ficha, allow_nan=False)}\n" for ficha in fichas)
    (carpeta / FICHAS).write_text(contenido, encoding="utf-8")


def _validar_cabecera(carpeta: Path, cantidad: int) -> Any:
    datos = load_info(carpeta)
    _exigir(datos.storage_format in (None, "parquet"), "Formato incompatible.")
    _exigir(datos.robot_type == ROBOT and datos.fps == FPS, "Robot o FPS distintos.")
    _exigir(datos.codebase_version == VERSION_LEROBOT, "Se necesita LeRobot v3.0.")
    _exigir(
        datos.data_path == DEFAULT_DATA_PATH and datos.video_path == DEFAULT_VIDEO_PATH,
        "Rutas de archivos incompatibles.",
    )
    _exigir(bool(load_stats(carpeta)), "Faltan las estadísticas del dataset.")
    _exigir(cantidad == datos.total_episodes > 0, "Número de demos incoherente.")
    return datos


def _validar_dataset(carpeta: Path, fichas: list[dict[str, Any]]) -> None:
    try:
        datos = _validar_cabecera(carpeta, len(fichas))
        grabacion_dataset._validar_inventario(carpeta, len(fichas))
        tareas = set(load_tasks(carpeta).index)
        _exigir(
            len(tareas) == datos.total_tasks
            and tareas == {grabacion_dataset._tarea(ficha) for ficha in fichas},
            "Las tareas del dataset no coinciden con las fichas.",
        )
        total = sum(
            _validar_ficha_y_episodio(carpeta, datos, (indice, ficha))
            for indice, ficha in enumerate(fichas)
        )
        _exigir(total == datos.total_frames, "Número total de fotogramas incorrecto.")
    except ErrorDemos:
        raise
    except Exception as error:
        raise ErrorDemos(f"El dataset está incompleto o dañado. {error}") from error


def _validar_ficha_y_episodio(
    carpeta: Path, datos: Any, entrada: tuple[int, dict[str, Any]]
) -> int:
    indice, ficha = entrada
    _exigir(ficha.get("indice") == indice, "Índices de demos incoherentes.")
    return int(grabacion_dataset._validar_episodio(carpeta, datos, ficha))


def _mover_archivo(carpeta: Path, ruta_origen: str, ruta_destino: str) -> None:
    if ruta_origen == ruta_destino:
        return
    origen, destino = carpeta / ruta_origen, carpeta / ruta_destino
    _exigir(origen.is_file(), f"Falta el archivo {ruta_origen} al reordenar.")
    _exigir(not destino.exists(), f"Conflicto al reordenar {ruta_destino}.")
    destino.parent.mkdir(parents=True, exist_ok=True)
    origen.rename(destino)


def _compactar_fila(
    carpeta: Path, fila: dict[str, Any], chunks_size: int
) -> dict[str, Any]:
    destino = divmod(int(fila["episode_index"]), chunks_size)
    origen_datos = (int(fila["data/chunk_index"]), int(fila["data/file_index"]))
    _mover_archivo(
        carpeta,
        grabacion_dataset._ruta(DEFAULT_DATA_PATH, origen_datos),
        grabacion_dataset._ruta(DEFAULT_DATA_PATH, destino),
    )
    fila["data/chunk_index"], fila["data/file_index"] = destino
    for camara in CAMARAS:
        clave = f"observation.images.{camara}"
        origen_video = (
            int(fila[f"videos/{clave}/chunk_index"]),
            int(fila[f"videos/{clave}/file_index"]),
        )
        _mover_archivo(
            carpeta,
            grabacion_dataset._ruta(DEFAULT_VIDEO_PATH, origen_video, clave),
            grabacion_dataset._ruta(DEFAULT_VIDEO_PATH, destino, clave),
        )
        fila[f"videos/{clave}/chunk_index"], fila[f"videos/{clave}/file_index"] = (
            destino
        )
    fila["meta/episodes/chunk_index"], fila["meta/episodes/file_index"] = destino
    return fila


def _limpiar_chunks_vacios(carpeta: Path) -> None:
    vacias = [
        ruta
        for raiz in (carpeta / "data", carpeta / "videos")
        for ruta in sorted(raiz.rglob("chunk-*"), reverse=True)
        if ruta.is_dir() and not any(ruta.iterdir())
    ]
    for subcarpeta in vacias:
        subcarpeta.rmdir()


def _compactar_archivos(carpeta: Path) -> None:
    # delete_episodes agrupa meta/episodes y deja huecos en file_index; la app exige uno por demo.
    datos = load_info(carpeta)
    archivos_meta = sorted((carpeta / "meta" / "episodes").rglob("*.parquet"))
    tabla = pyarrow.concat_tables(
        [parquet.read_table(archivo) for archivo in archivos_meta]
    )
    filas = sorted(tabla.to_pylist(), key=lambda fila: fila["episode_index"])
    shutil.rmtree(carpeta / "meta" / "episodes")
    for fila in filas:
        compactada = _compactar_fila(carpeta, fila, datos.chunks_size)
        ubicacion = (
            compactada["meta/episodes/chunk_index"],
            compactada["meta/episodes/file_index"],
        )
        ruta_meta = carpeta / grabacion_dataset._ruta(DEFAULT_EPISODES_PATH, ubicacion)
        ruta_meta.parent.mkdir(parents=True, exist_ok=True)
        parquet.write_table(
            pyarrow.Table.from_pylist([compactada], schema=tabla.schema), ruta_meta
        )
    _limpiar_chunks_vacios(carpeta)


def _construir_sin_episodio(carpeta: Path, destino: Path, numero: int) -> None:
    fichas = _leer_fichas(carpeta)
    _exigir(
        load_info(carpeta).total_episodes == len(fichas),
        "Las fichas no coinciden con las demos guardadas. Revisa el dataset.",
    )
    _exigir(
        0 <= numero < len(fichas),
        "Esa demo no existe en el dataset actual. Actualiza la lista y repite.",
    )
    restantes = [
        {**ficha, "indice": nuevo_indice}
        for nuevo_indice, ficha in enumerate(
            ficha for ficha in fichas if ficha["indice"] != numero
        )
    ]
    if not restantes:
        destino.mkdir()
        return
    origen = LeRobotDataset(REPOSITORIO, root=carpeta)
    delete_episodes(origen, [numero], output_dir=destino, repo_id=REPOSITORIO)
    _compactar_archivos(destino)
    _escribir_fichas(destino, restantes)
    _validar_dataset(destino, restantes)


def _sustituir_con_respaldo(nuevo: Path, carpeta: Path, anterior: Path) -> None:
    grabacion_dataset._publicar(nuevo, carpeta)
    if anterior.is_symlink():
        anterior.unlink()
    if anterior.exists():
        grabacion_dataset._publicar(nuevo, anterior)
        return
    nuevo.rename(anterior)


def _ejecutar_borrado(ruta: Path, numero: int) -> None:
    prefijo = f".{ruta.name}{SUFIJO_EDICION}"
    with TemporaryDirectory(dir=ruta.parent, prefix=prefijo) as directorio:
        nuevo = Path(directorio) / "nuevo"
        try:
            _construir_sin_episodio(ruta, nuevo, numero)
            _sustituir_con_respaldo(nuevo, ruta, _ruta_anterior(ruta))
        except ErrorDemos:
            raise
        except Exception as error:
            raise ErrorDemos(
                "No se pudo borrar la demo; el dataset sigue igual que antes. "
                "Revisa el espacio en disco y repite."
            ) from error


def _nombre_apartado_libre(carpeta: Path) -> Path:
    base = f"{carpeta.name}_{datetime.now().strftime(FORMATO_FECHA)}"
    candidato = carpeta.parent / base
    sufijo = PRIMER_SUFIJO_REPETIDO
    while candidato.exists() or candidato.is_symlink():
        candidato = carpeta.parent / f"{base}_{sufijo}"
        sufijo += 1
    return candidato


def _resumen_demo(ficha: dict[str, Any]) -> dict[str, Any]:
    try:
        return {
            "numero": int(ficha["indice"]),
            "pieza": str(ficha["tamano"]),
            "color": str(ficha["color"]),
            "lugar": str(ficha["lugar"]),
            "segundos": float(ficha["segundos"]),
        }
    except (KeyError, TypeError, ValueError) as error:
        raise ErrorDemos(
            "Las fichas del dataset están incompletas. Revisa la carpeta del dataset."
        ) from error


def _contar_demos_apartado(ruta: Path) -> int:
    try:
        return len(_leer_fichas(ruta))
    except ErrorDemos:
        return 0


# --- API pública ---


def listar(carpeta: Path = CARPETA) -> list[dict[str, Any]]:
    ruta = _resolver_carpeta(carpeta)
    if not _tiene_contenido(ruta):
        return []
    return [_resumen_demo(ficha) for ficha in _leer_fichas(ruta)]


def puede_deshacer(carpeta: Path = CARPETA) -> bool:
    ruta = _resolver_carpeta(carpeta)
    anterior = _ruta_anterior(ruta)
    if not anterior.is_dir() or anterior.is_symlink():
        return False
    # Deshacer cambia el dataset entero: con demos grabadas después del borrado, se perderían.
    return _contar_demos_apartado(anterior) == len(listar(ruta)) + 1


def borrar(numero: int, carpeta: Path = CARPETA) -> None:
    """Borra una demo en copia comprobada y guarda la versión anterior para deshacer."""
    ruta = _resolver_carpeta(carpeta)
    _exigir(
        isinstance(numero, int) and not isinstance(numero, bool),
        "Indica un número de demo válido.",
    )
    with _en_exclusiva(ruta):
        _exigir(_tiene_contenido(ruta), "No hay ninguna demo guardada que borrar.")
        _ejecutar_borrado(ruta, numero)


def deshacer_borrado(carpeta: Path = CARPETA) -> None:
    """Recupera la versión guardada antes del último borrado."""
    ruta = _resolver_carpeta(carpeta)
    with _en_exclusiva(ruta):
        anterior = _ruta_anterior(ruta)
        _exigir(
            anterior.is_dir() and not anterior.is_symlink(),
            "No hay ningún borrado que deshacer.",
        )
        _validar_dataset(anterior, _leer_fichas(anterior))
        _exigir(
            puede_deshacer(ruta),
            "Has grabado demos después de ese borrado y deshacerlo las quitaría.",
        )
        if ruta.exists():
            grabacion_dataset._publicar(anterior, ruta)
            _retirar_carpeta(anterior, f".{ruta.name}{SUFIJO_EDICION}")
            return
        anterior.rename(ruta)


def empezar_nuevo(carpeta: Path = CARPETA) -> str:
    """Aparta el dataset actual con fecha sin borrar nada y deja listo uno nuevo vacío."""
    ruta = _resolver_carpeta(carpeta)
    with _en_exclusiva(ruta):
        _exigir(
            _tiene_contenido(ruta),
            "El dataset actual ya está vacío. Puedes empezar a grabar directamente.",
        )
        destino = _nombre_apartado_libre(ruta)
        ruta.rename(destino)
        ruta.mkdir()
        _retirar_carpeta(_ruta_anterior(ruta), f".{ruta.name}{SUFIJO_EDICION}")
        return destino.name


def listar_apartados(carpeta: Path = CARPETA) -> list[dict[str, Any]]:
    ruta = _resolver_carpeta(carpeta)
    if not ruta.parent.is_dir():
        return []
    patron = _patron_apartado(ruta.name)
    encontrados = sorted(
        (
            entrada
            for entrada in ruta.parent.iterdir()
            if entrada.is_dir()
            and not entrada.is_symlink()
            and patron.fullmatch(entrada.name)
        ),
        key=lambda entrada: entrada.name,
        reverse=True,
    )
    return [
        {"nombre": entrada.name, "demos": _contar_demos_apartado(entrada)}
        for entrada in encontrados
    ]


def volver_a(nombre: str, carpeta: Path = CARPETA) -> str | None:
    """Vuelve a un dataset apartado; si el actual tiene demos, lo aparta con fecha antes."""
    ruta = _resolver_carpeta(carpeta)
    with _en_exclusiva(ruta):
        valido = isinstance(nombre, str) and bool(
            _patron_apartado(ruta.name).fullmatch(nombre)
        )
        origen = ruta.parent / nombre if valido else ruta
        _exigir(
            valido and origen.is_dir() and not origen.is_symlink(),
            "Ese dataset apartado no existe. Revisa la lista de apartados.",
        )
        _validar_dataset(origen, _leer_fichas(origen))
        prefijo = f".{ruta.name}{SUFIJO_EDICION}"
        if _tiene_contenido(ruta):
            respaldo = _nombre_apartado_libre(ruta)
            grabacion_dataset._publicar(origen, ruta)
            origen.rename(respaldo)
            _retirar_carpeta(_ruta_anterior(ruta), prefijo)
            return respaldo.name
        if ruta.exists():
            grabacion_dataset._publicar(origen, ruta)
            origen.rmdir()
        else:
            origen.rename(ruta)
        _retirar_carpeta(_ruta_anterior(ruta), prefijo)
        return None
