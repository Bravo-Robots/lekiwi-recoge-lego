"""Modelos de agarre del usuario. Del suyo solo se usan los pesos: la configuración es siempre la nuestra."""

import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path

from huggingface_hub import HfApi, snapshot_download
from huggingface_hub.errors import (
    HFValidationError,
    HTTPError,
    RepositoryNotFoundError,
)
from safetensors import SafetensorError, safe_open
from safetensors.numpy import save_file

# --- Constantes ---

COPIAS = Path.home() / "agarre_lego_gx10/outputs/pi05_agarre/checkpoints"
ELEGIDO = Path.home() / ".config/lekiwi/modelo_agarre"
SERVIR = Path(__file__).resolve().parents[1] / "gx10/servir_agarre.sh"
SESION = "=servir_agarre_pi05"
PROCESO_SERVIDOR = "lerobot-policy-server.*servidor_pi05"
SERVIDOR_LOCAL = ("127.0.0.1", 7447)
FABRICA = "last"
NOMBRE_FABRICA = "pi0.5 (el nuestro)"
CARPETA_MODELO = "pretrained_model"
# Marca nuestra: sin ella, una carpeta es un entrenamiento del usuario y no se toca.
ARCHIVO_NOMBRE = "modelo_lekiwi.txt"
CONFIGURACION = "config.json"
PESOS = "model.safetensors"
ESTADISTICAS = (
    "policy_preprocessor_step_3_normalizer_processor.safetensors",
    "policy_postprocessor_step_0_unnormalizer_processor.safetensors",
)
DEL_USUARIO = (CONFIGURACION, *ESTADISTICAS, PESOS)
# Los JSON de otro modelo pueden pedir que se ejecute código: se usan los de fábrica.
DE_FABRICA = (
    CONFIGURACION,
    "policy_preprocessor.json",
    "policy_postprocessor.json",
    "tokenizer",
)
# Si alguno cambia, los mismos pesos significan otra cosa.
CAMPOS_IGUALES = (
    "type",
    "n_obs_steps",
    "output_features",
    "chunk_size",
    "use_relative_actions",
    "relative_exclude_joints",
    "min_period",
    "max_period",
    "use_visual_memory",
    "use_proprioceptive_memory",
    "action_feature_names",
    "normalization_mapping",
    "image_resolution",
    "empty_cameras",
    "max_state_dim",
    "max_action_dim",
    "tokenizer_max_length",
    "paligemma_variant",
    "action_expert_variant",
)
PREFIJO_IMAGEN = "observation.images."
PREFIJOS_ESTADISTICAS = ("action.", "observation.state.")
MARGEN_DISCO = 2 * 1024**3
BYTES_POR_BLOQUE = 512
MAXIMO_CONFIGURACION = 1024**2
ESPERA_CIERRE_S = 30
PREFIJO_TEMPORAL = ".modelo-lekiwi-"
CONSEJO = "Entrénalo con LeRobot 0.7.0 partiendo de nuestro modelo, como dice la guía."


# --- Tipos ---


class ErrorModelo(Exception):
    """El mensaje se enseña tal cual al usuario."""


# --- Internas ---


def _fabrica():
    return COPIAS / FABRICA / CARPETA_MODELO


@contextmanager
def _en_exclusiva():
    COPIAS.mkdir(parents=True, exist_ok=True)
    with (COPIAS / ".cerrojo").open("a") as cerrojo:
        try:
            fcntl.flock(cerrojo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ErrorModelo("Ya se está añadiendo o quitando un modelo.") from None
        yield


def _es_propio(identificador):
    # Los nombres numéricos son los que admite servir_agarre.sh en PASO.
    return (
        bool(re.fullmatch(r"[0-9]+", identificador))
        and (COPIAS / identificador / ARCHIVO_NOMBRE).is_file()
    )


def _leer_configuracion(ruta):
    try:
        if ruta.stat().st_size > MAXIMO_CONFIGURACION:
            raise ValueError
        datos = json.loads(ruta.read_text())
        campos = {campo: datos.get(campo) for campo in CAMPOS_IGUALES}
        entradas = datos["input_features"]
        # El orden de las cámaras también cuenta: es el orden en que las ve el modelo.
        campos["cámaras"] = [n for n in entradas if n.startswith(PREFIJO_IMAGEN)]
        campos["estado"] = entradas["observation.state"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ErrorModelo(f"Su config.json no se entiende. {CONSEJO}") from None
    return campos


def _formas(ruta, prefijos=("",)):
    try:
        with safe_open(ruta, "np") as archivo:
            return {
                nombre: archivo.get_slice(nombre).get_shape()
                for nombre in archivo.keys()  # noqa: SIM118
                if nombre.startswith(prefijos)
            }
    except (OSError, SafetensorError):
        raise ErrorModelo(
            f"El archivo {ruta.name} falta o está incompleto. {CONSEJO}"
        ) from None


def _validar_ajustes(carpeta):
    suya, nuestra = (
        _leer_configuracion(c / CONFIGURACION) for c in (carpeta, _fabrica())
    )
    distintos = [campo for campo in nuestra if suya[campo] != nuestra[campo]]
    if distintos:
        raise ErrorModelo(
            f"No sirve para este robot: cambia {', '.join(distintos)}. {CONSEJO}"
        )
    for nombre in ESTADISTICAS:
        suyas, nuestras = (
            _formas(c / nombre, PREFIJOS_ESTADISTICAS) for c in (carpeta, _fabrica())
        )
        if suyas != nuestras:
            raise ErrorModelo(
                f"Sus datos de entrenamiento son de otro robot. {CONSEJO}"
            )


def _validar_pesos(carpeta):
    # LeRobot sigue adelante con pesos que no encajan: hay que pararlo aquí.
    if _formas(carpeta / PESOS) != _formas(_fabrica() / PESOS):
        raise ErrorModelo(f"Sus pesos no son de un pi0.5 como el nuestro. {CONSEJO}")


def _exigir_disco(bytes_necesarios):
    if shutil.disk_usage(COPIAS).free < bytes_necesarios + MARGEN_DISCO:
        raise ErrorModelo(
            f"Hacen falta {(bytes_necesarios + MARGEN_DISCO) / 1e9:.0f} GB libres."
        )


def _consultar(repositorio):
    try:
        informacion = HfApi().model_info(repositorio, files_metadata=True)
    except HFValidationError:
        raise ErrorModelo("Escríbelo así: usuario/nombre-del-modelo.") from None
    except RepositoryNotFoundError:
        raise ErrorModelo(
            "No lo encuentro en Hugging Face. Revisa el nombre; si es privado, "
            "hazlo público o entra antes con «hf auth login»."
        ) from None
    except (OSError, HTTPError):
        raise ErrorModelo("Hugging Face no responde. Repítelo en un rato.") from None
    tamanos = {a.rfilename: a.size or 0 for a in informacion.siblings}
    faltan = [nombre for nombre in DEL_USUARIO if nombre not in tamanos]
    if faltan:
        raise ErrorModelo(f"A ese modelo le falta {faltan[0]}. {CONSEJO}")
    return informacion.sha, sum(tamanos[nombre] for nombre in DEL_USUARIO)


def _guardar_estadisticas(origen, destino):
    # Solo lo validado: una clave de más impide cargar el modelo.
    with safe_open(origen, "np") as archivo:
        validas = {
            nombre: archivo.get_tensor(nombre)
            for nombre in archivo.keys()  # noqa: SIM118
            if nombre.startswith(PREFIJOS_ESTADISTICAS)
        }
    save_file(validas, destino)


def _montar(origen, temporal, nombre):
    """Junta sus pesos con nuestra configuración y lo pone en la lista de un solo paso."""
    montaje = temporal / CARPETA_MODELO
    montaje.mkdir()
    for archivo in DE_FABRICA:
        ruta = _fabrica() / archivo
        copiar = shutil.copytree if ruta.is_dir() else shutil.copyfile
        copiar(ruta, montaje / archivo)
    for archivo in ESTADISTICAS:
        _guardar_estadisticas(origen / archivo, montaje / archivo)
    # Lo descargado se mueve; lo del usuario se copia, para que no cambie si sigue entrenando.
    colocar = os.replace if temporal in origen.parents else shutil.copyfile
    colocar(origen / PESOS, montaje / PESOS)
    # Otra vez, ya en la copia: el original puede cambiar si sigue entrenando.
    _validar_ajustes(montaje)
    _validar_pesos(montaje)
    (temporal / ARCHIVO_NOMBRE).write_text(nombre)
    shutil.rmtree(temporal / "descarga", ignore_errors=True)
    identificador = time.strftime("%Y%m%d%H%M%S")
    # Un apagón después dejaría pesos a medias, y LeRobot los carga sin quejarse.
    os.sync()
    temporal.rename(COPIAS / identificador)
    return identificador


@contextmanager
def _temporal():
    # Con el cerrojo puesto, cualquier otro temporal es de una descarga que se cortó.
    for resto in COPIAS.glob(f"{PREFIJO_TEMPORAL}*"):
        if not resto.is_symlink():
            shutil.rmtree(resto, ignore_errors=True)
    carpeta = Path(tempfile.mkdtemp(prefix=PREFIJO_TEMPORAL, dir=COPIAS))
    try:
        yield carpeta
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


def _anadir_carpeta(carpeta):
    if (carpeta / CARPETA_MODELO).is_dir():
        carpeta = carpeta / CARPETA_MODELO
    _validar_ajustes(carpeta)
    _validar_pesos(carpeta)
    _exigir_disco((carpeta / PESOS).stat().st_size)
    with _temporal() as temporal:
        return _montar(carpeta, temporal, str(carpeta))


def _anadir_descarga(repositorio, al_empezar):
    version, total = _consultar(repositorio)
    with _temporal() as temporal:
        _exigir_disco(total)
        descarga = temporal / "descarga"
        al_empezar(descarga, total)
        try:
            for archivos, validar in (
                ((CONFIGURACION, *ESTADISTICAS), _validar_ajustes),
                ((PESOS,), _validar_pesos),
            ):
                snapshot_download(
                    repositorio,
                    revision=version,
                    local_dir=descarga,
                    allow_patterns=list(archivos),
                )
                validar(descarga)
        except (OSError, HTTPError):
            raise ErrorModelo("Se ha cortado la descarga. Repítela.") from None
        return _montar(descarga, temporal, repositorio)


def _servidor_vivo():
    # El puerto se cierra antes de que el proceso suelte la memoria de la gráfica.
    buscar = ["pgrep", "-u", str(os.getuid()), "-f", PROCESO_SERVIDOR]
    return not subprocess.run(buscar, capture_output=True).returncode  # noqa: PLW1510


def _parar_servidor():
    subprocess.run(["tmux", "kill-session", "-t", SESION], capture_output=True)  # noqa: PLW1510
    limite = time.monotonic() + ESPERA_CIERRE_S
    while _escuchando() or _servidor_vivo():
        if time.monotonic() > limite:
            raise ErrorModelo(
                "El modelo anterior no se cierra. Cierra LeKiwi y ábrelo."
            )
        time.sleep(0.5)


def _volver_a(anterior):
    try:
        elegir(anterior)
        servir()
    except (ErrorModelo, OSError):
        raise ErrorModelo(
            "El agarre se ha quedado parado. Cierra LeKiwi y ábrelo."
        ) from None


def _escuchando():
    with socket.socket() as prueba:
        prueba.settimeout(1)
        return prueba.connect_ex(SERVIDOR_LOCAL) == 0


# --- API pública ---


def ocupado(carpeta):
    # Bloques y no tamaño: la descarga reserva el archivo entero antes de llenarlo.
    total = 0
    for ruta in carpeta.rglob("*"):
        with suppress(FileNotFoundError):
            total += ruta.stat().st_blocks * BYTES_POR_BLOQUE
    return total


def listar():
    propios = [
        {"id": c.name, "nombre": (c / ARCHIVO_NOMBRE).read_text()}
        for c in sorted(COPIAS.glob("[0-9]*"))
        if _es_propio(c.name)
    ]
    return [{"id": FABRICA, "nombre": NOMBRE_FABRICA}, *propios]


def elegido():
    try:
        identificador = ELEGIDO.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return FABRICA
    return identificador if _es_propio(identificador) else FABRICA


def elegir(identificador):
    if identificador != FABRICA and not _es_propio(identificador):
        raise ErrorModelo("Ese modelo ya no está en la lista.")
    ELEGIDO.parent.mkdir(parents=True, exist_ok=True)
    nuevo = ELEGIDO.with_suffix(".nuevo")
    nuevo.write_text(identificador)
    nuevo.replace(ELEGIDO)


def anadir(origen, al_empezar=lambda descarga, total: None):
    """`origen`: carpeta de este ordenador o `usuario/modelo` de Hugging Face."""
    carpeta = Path(origen).expanduser()
    with _en_exclusiva():
        if carpeta.is_dir():
            return _anadir_carpeta(carpeta.resolve())
        if carpeta.is_absolute():
            raise ErrorModelo("Esa carpeta no existe.")
        return _anadir_descarga(origen, al_empezar)


def quitar(identificador):
    with _en_exclusiva():
        if not _es_propio(identificador):
            raise ErrorModelo("Ese modelo ya no está en la lista.")
        if identificador == elegido():
            raise ErrorModelo("Es el que está en uso. Elige otro antes de quitarlo.")
        shutil.rmtree(COPIAS / identificador)


def servir():
    """Reinicia el agarre con el modelo elegido. Tarda minutos; con el robot quieto."""
    _parar_servidor()
    entorno = {"PASO": elegido(), "DIRECCION_SERVIR": SERVIDOR_LOCAL[0]}
    hecho = subprocess.run(  # noqa: PLW1510
        ["bash", str(SERVIR), "pi05"],
        env={**os.environ, **entorno},
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    if hecho.returncode or not _escuchando():
        raise ErrorModelo("Ese modelo no ha arrancado en esta gráfica.")


class GestorModelos:
    """Una tarea a la vez en segundo plano; el panel pregunta `estado()`."""

    def __init__(self):
        self._cerrojo = threading.Lock()
        self._tarea = None
        self._aviso = ""
        self._descarga = None

    def estado(self):
        with self._cerrojo:
            tarea, aviso, descarga = self._tarea, self._aviso, self._descarga
        hecho, total = (ocupado(descarga[0]), descarga[1]) if descarga else (0, 0)
        return {
            "elegido": elegido(),
            "modelos": listar(),
            "tarea": tarea,
            "hecho": min(hecho, total),
            "total": total,
            "aviso": aviso,
        }

    def ocupado(self):
        return self._tarea is not None

    def anadir(self, origen):
        self._lanzar("añadiendo", lambda: self._anadir(origen))

    def cambiar(self, identificador):
        self._lanzar("cambiando", lambda: self._cambiar(identificador))

    def _lanzar(self, tarea, trabajo):
        with self._cerrojo:
            if self._tarea:
                raise ErrorModelo("Espera a que termine lo que está haciendo.")
            self._tarea, self._aviso = tarea, ""
        try:
            hilo = threading.Thread(target=self._trabajar, args=(trabajo,), daemon=True)
            hilo.start()
        except RuntimeError:
            self._trabajar(self._sin_hilo)

    @staticmethod
    def _sin_hilo():
        raise ErrorModelo("Este ordenador está saturado. Repítelo en un rato.")

    def _trabajar(self, trabajo):
        aviso = "Algo ha fallado. Repítelo."
        try:
            aviso = trabajo()
        except ErrorModelo as error:
            aviso = str(error)
        finally:
            with self._cerrojo:
                self._tarea, self._descarga, self._aviso = None, None, aviso

    def _apuntar_descarga(self, carpeta, total):
        with self._cerrojo:
            self._descarga = (carpeta, total)

    def _anadir(self, origen):
        anadir(origen, self._apuntar_descarga)
        return "Añadido. Elígelo en la lista para usarlo."

    def _cambiar(self, identificador):
        with _en_exclusiva():
            anterior = elegido()
            elegir(identificador)
            try:
                servir()
            except (ErrorModelo, OSError) as error:
                _volver_a(anterior)
                raise ErrorModelo(f"{error} Sigue el que tenías.") from None
        return "Listo, ya se usa ese modelo."
