from __future__ import annotations

import asyncio
import json
import os
import secrets
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import cv2
import numpy
import requests
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from interprete_ia import despertar_ia

# --- Constantes ---

RUTA_ARCHIVO_DEFECTO = Path.home() / ".config" / "lekiwi" / "ia.json"
VERSION_ESQUEMA = 1

PERMISOS_CARPETA = 0o700
PERMISOS_ARCHIVO = 0o600
BYTES_ID_CONEXION = 8
BYTES_SUFIJO_TEMPORAL = 8

TIMEOUT_CONEXION_SEGUNDOS = 5.0
TIMEOUT_AUTODETECCION_SEGUNDOS = 10.0
RUTAS_AUTODETECCION = ("/v1", "/api", "/api/v1", "")
MAX_BYTES_RESPUESTA_MODELOS = 1_048_576
TAMANO_TROZO_HTTP = 8192

MAX_BYTES_IMAGEN_QR = 5 * 1024 * 1024
MARGEN_MULTIPART_BYTES = 65_536
MAX_PIXELES_IMAGEN_QR = 25_000_000
MAX_DIMENSION_IMAGEN_QR = 10_000

MAX_LONGITUD_NOMBRE = 80
MAX_LONGITUD_DIRECCION = 512
MAX_LONGITUD_MODELO = 200
MAX_LONGITUD_CLAVE = 512

PUERTO_HTTP_DEFECTO = 80
PUERTO_HTTPS_DEFECTO = 443
ESQUEMAS_PERMITIDOS = ("http", "https")
HOSTS_LOCALES = frozenset({"127.0.0.1", "localhost", "::1"})

HTTP_OK = 200
HTTP_REDIRECCION_MIN = 300
HTTP_REDIRECCION_MAX = 400
HTTP_PETICION_INVALIDA = 400
HTTP_NO_AUTORIZADO = 401
HTTP_PROHIBIDO = 403
HTTP_NO_ENCONTRADO = 404
HTTP_CONFLICTO = 409
HTTP_CARGA_DEMASIADO_GRANDE = 413
HTTP_PUERTA_ENLACE_INVALIDA = 502
HTTP_TIEMPO_AGOTADO = 504

TIPOS_PROVEEDOR = (
    {"id": "ollama", "etiqueta": "Ollama", "direccion": "http://127.0.0.1:11434/v1"},
    {
        "id": "lmstudio",
        "etiqueta": "LM Studio",
        "direccion": "http://127.0.0.1:1234/v1",
    },
    {
        "id": "llamacpp",
        "etiqueta": "llama.cpp",
        "direccion": "http://127.0.0.1:8080/v1",
    },
    {"id": "vllm", "etiqueta": "vLLM", "direccion": "http://127.0.0.1:8000/v1"},
    {"id": "otra", "etiqueta": "Otra", "direccion": ""},
)
IDS_TIPOS_VALIDOS = frozenset(item["id"] for item in TIPOS_PROVEEDOR)
CLAVES_QR_PERMITIDAS = frozenset({"nombre", "url", "clave", "modelo"})

FIRMA_PNG = b"\x89PNG\r\n\x1a\n"
FIRMA_JPEG = b"\xff\xd8"
FIRMA_BMP = b"BM"
FIRMAS_GIF = (b"GIF87a", b"GIF89a")
MARCADORES_JPEG_SOF = frozenset(
    {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }
)
MARCADORES_JPEG_SIN_LONGITUD = frozenset(
    {0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9}
)
MIN_BYTES_PNG = 24
MIN_BYTES_GIF = 10
MIN_BYTES_BMP = 26
MIN_BYTES_WEBP = 30


# --- Tipos ---


class ErrorConfiguracionIA(Exception):
    def __init__(self, mensaje: str, codigo_http: int = HTTP_PETICION_INVALIDA) -> None:
        super().__init__(mensaje)
        self.codigo_http = codigo_http


class ArchivoConfiguracionCorruptoError(ErrorConfiguracionIA):
    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje, codigo_http=HTTP_CONFLICTO)


@dataclass(frozen=True)
class ContextoConfiguracionIA:
    validar_peticion: Callable[[Request], JSONResponse | None]
    ruta_archivo: Path
    timeout_segundos: float


@dataclass(frozen=True)
class ResultadoPruebaIA:
    modelos: list[str]
    direccion: str
    aviso: str


# --- Internas ---


def _estado_vacio() -> dict[str, Any]:
    return {"version": VERSION_ESQUEMA, "activa": None, "conexiones": []}


def _contiene_caracteres_control(texto: str) -> bool:
    return any(ord(caracter) < 32 or ord(caracter) == 127 for caracter in texto)


def _validar_direccion_base(direccion: Any) -> str:
    if not isinstance(direccion, str):
        raise ErrorConfiguracionIA("La dirección base debe ser texto.")
    limpia = direccion.strip().rstrip("/")
    if not limpia or len(limpia) > MAX_LONGITUD_DIRECCION:
        raise ErrorConfiguracionIA("Indica una dirección base válida.")
    if _contiene_caracteres_control(limpia) or any(
        caracter.isspace() for caracter in limpia
    ):
        raise ErrorConfiguracionIA("La dirección base contiene caracteres no válidos.")
    analizada = urlparse(limpia)
    if analizada.scheme.lower() not in ESQUEMAS_PERMITIDOS:
        raise ErrorConfiguracionIA("La dirección debe empezar por http:// o https://.")
    if analizada.username is not None or analizada.password is not None:
        raise ErrorConfiguracionIA("La dirección no puede incluir usuario ni clave.")
    if not analizada.hostname:
        raise ErrorConfiguracionIA("La dirección debe indicar un equipo o IP válido.")
    try:
        _ = analizada.port
    except ValueError as error:
        raise ErrorConfiguracionIA("El puerto de la dirección no es válido.") from error
    return limpia


def _origen_direccion(direccion: str) -> tuple[str, str, int]:
    analizada = urlparse(direccion)
    esquema = analizada.scheme.lower()
    host = (analizada.hostname or "").lower()
    puerto_defecto = PUERTO_HTTPS_DEFECTO if esquema == "https" else PUERTO_HTTP_DEFECTO
    puerto = analizada.port if analizada.port is not None else puerto_defecto
    return (esquema, host, puerto)


def _aviso_clave_insegura(direccion: str, tiene_clave: bool) -> str:
    if not tiene_clave:
        return ""
    esquema, host, _ = _origen_direccion(direccion)
    if esquema == "http" and host not in HOSTS_LOCALES:
        return "Aviso: se enviará una clave por HTTP sin cifrar a otro equipo."
    return ""


def _validar_texto_campo(valor: Any, nombre_campo: str, maximo: int) -> str:
    if valor is None:
        return ""
    if not isinstance(valor, str):
        raise ErrorConfiguracionIA(f"El campo {nombre_campo} debe ser texto.")
    limpio = valor.strip()
    if len(limpio) > maximo or _contiene_caracteres_control(limpio):
        raise ErrorConfiguracionIA(f"El campo {nombre_campo} no es válido.")
    return limpio


def _validar_entrada_guardada(entrada: Any) -> dict[str, str]:
    if not isinstance(entrada, dict):
        raise ArchivoConfiguracionCorruptoError(
            "El archivo de configuración de IA está corrupto y no se sobrescribirá."
        )
    claves_texto = ("id", "nombre", "tipo", "direccion", "clave", "modelo")
    if any(not isinstance(entrada.get(clave), str) for clave in claves_texto):
        raise ArchivoConfiguracionCorruptoError(
            "El archivo de configuración de IA está corrupto y no se sobrescribirá."
        )
    if not entrada["id"] or entrada["tipo"] not in IDS_TIPOS_VALIDOS:
        raise ArchivoConfiguracionCorruptoError(
            "El archivo de configuración de IA está corrupto y no se sobrescribirá."
        )
    return {clave: entrada[clave] for clave in claves_texto}


def _validar_datos_archivo(datos: Any) -> dict[str, Any]:
    if not isinstance(datos, dict) or not isinstance(datos.get("conexiones"), list):
        raise ArchivoConfiguracionCorruptoError(
            "El archivo de configuración de IA está corrupto y no se sobrescribirá."
        )
    activa = datos.get("activa")
    if activa is not None and not isinstance(activa, str):
        raise ArchivoConfiguracionCorruptoError(
            "El archivo de configuración de IA está corrupto y no se sobrescribirá."
        )
    conexiones = [_validar_entrada_guardada(item) for item in datos["conexiones"]]
    return {"version": VERSION_ESQUEMA, "activa": activa, "conexiones": conexiones}


def _leer_estado_archivo(ruta_archivo: Path) -> dict[str, Any]:
    if not ruta_archivo.exists():
        return _estado_vacio()
    try:
        contenido = ruta_archivo.read_text(encoding="utf-8")
        datos = json.loads(contenido)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ArchivoConfiguracionCorruptoError(
            "El archivo de configuración de IA está corrupto y no se sobrescribirá."
        ) from error
    return _validar_datos_archivo(datos)


def _escribir_estado_atomico(ruta_archivo: Path, estado: dict[str, Any]) -> None:
    carpeta = ruta_archivo.parent
    carpeta.mkdir(parents=True, exist_ok=True, mode=PERMISOS_CARPETA)
    os.chmod(carpeta, PERMISOS_CARPETA)
    sufijo = secrets.token_hex(BYTES_SUFIJO_TEMPORAL)
    ruta_temporal = carpeta / f".{ruta_archivo.name}.{sufijo}.temporal"
    contenido = json.dumps(estado, ensure_ascii=False, indent=2) + "\n"
    descriptor = os.open(
        ruta_temporal,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        PERMISOS_ARCHIVO,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            archivo.write(contenido)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.chmod(ruta_temporal, PERMISOS_ARCHIVO)
        os.replace(ruta_temporal, ruta_archivo)
    except Exception:
        if ruta_temporal.exists():
            ruta_temporal.unlink(missing_ok=True)
        raise


def _serializar_conexion_publica(conexion: dict[str, str]) -> dict[str, Any]:
    return {
        "id": conexion["id"],
        "nombre": conexion["nombre"],
        "tipo": conexion["tipo"],
        "direccion": conexion["direccion"],
        "modelo": conexion["modelo"],
        "tiene_clave": bool(conexion["clave"]),
    }


def _serializar_estado_publico(estado: dict[str, Any]) -> dict[str, Any]:
    return {
        "activa": estado["activa"],
        "conexiones": [
            _serializar_conexion_publica(item) for item in estado["conexiones"]
        ],
        "tipos": list(TIPOS_PROVEEDOR),
    }


def _buscar_conexion(estado: dict[str, Any], conexion_id: str) -> dict[str, str] | None:
    for conexion in estado["conexiones"]:
        if conexion["id"] == conexion_id:
            return conexion
    return None


def _resolver_clave_guardado(
    clave_nueva: str,
    anterior: dict[str, str] | None,
    direccion_nueva: str,
) -> tuple[str, str]:
    if clave_nueva:
        return clave_nueva, ""
    if anterior is None or not anterior["clave"]:
        return "", ""
    if _origen_direccion(anterior["direccion"]) == _origen_direccion(direccion_nueva):
        return anterior["clave"], ""
    return (
        "",
        "La dirección cambió de esquema, equipo o puerto: la clave guardada no se reutilizó.",
    )


def _construir_conexion_desde_datos(
    datos: dict[str, Any], anterior: dict[str, str] | None
) -> tuple[dict[str, str], str]:
    nombre = _validar_texto_campo(datos.get("nombre"), "nombre", MAX_LONGITUD_NOMBRE)
    if not nombre:
        raise ErrorConfiguracionIA("Indica un nombre para la conexión.")
    tipo = _validar_texto_campo(datos.get("tipo", "otra"), "tipo", MAX_LONGITUD_NOMBRE)
    if tipo not in IDS_TIPOS_VALIDOS:
        raise ErrorConfiguracionIA("El tipo de proveedor no es válido.")
    direccion = _validar_direccion_base(datos.get("direccion"))
    modelo = _validar_texto_campo(
        datos.get("modelo", ""), "modelo", MAX_LONGITUD_MODELO
    )
    clave_nueva = _validar_texto_campo(
        datos.get("clave", ""), "clave", MAX_LONGITUD_CLAVE
    )
    clave_final, aviso_cambio = _resolver_clave_guardado(
        clave_nueva, anterior, direccion
    )
    aviso_http = _aviso_clave_insegura(direccion, bool(clave_final))
    aviso = " ".join(parte for parte in (aviso_cambio, aviso_http) if parte)
    conexion_id = (
        anterior["id"] if anterior is not None else secrets.token_hex(BYTES_ID_CONEXION)
    )
    conexion = {
        "id": conexion_id,
        "nombre": nombre,
        "tipo": tipo,
        "direccion": direccion,
        "clave": clave_final,
        "modelo": modelo,
    }
    return conexion, aviso


def _guardar_conexion(ruta_archivo: Path, datos: dict[str, Any]) -> dict[str, Any]:
    estado = _leer_estado_archivo(ruta_archivo)
    conexion_id = datos.get("id")
    anterior = None
    if conexion_id:
        if not isinstance(conexion_id, str):
            raise ErrorConfiguracionIA("Identificador de conexión inválido.")
        anterior = _buscar_conexion(estado, conexion_id)
        if anterior is None:
            raise ErrorConfiguracionIA(
                "La conexión indicada no existe.", HTTP_NO_ENCONTRADO
            )
    conexion, aviso = _construir_conexion_desde_datos(datos, anterior)
    if anterior is None:
        estado["conexiones"].append(conexion)
    else:
        indice = estado["conexiones"].index(anterior)
        estado["conexiones"][indice] = conexion
    if estado["activa"] is None or datos.get("activar") is True:
        estado["activa"] = conexion["id"]
    _escribir_estado_atomico(ruta_archivo, estado)
    resultado = _serializar_estado_publico(estado)
    resultado["conexion"] = _serializar_conexion_publica(conexion)
    resultado["aviso"] = aviso
    return resultado


def _activar_conexion(ruta_archivo: Path, conexion_id: Any) -> dict[str, Any]:
    estado = _leer_estado_archivo(ruta_archivo)
    if conexion_id is None or conexion_id == "":
        estado["activa"] = None
        _escribir_estado_atomico(ruta_archivo, estado)
        return _serializar_estado_publico(estado)
    if (
        not isinstance(conexion_id, str)
        or _buscar_conexion(estado, conexion_id) is None
    ):
        raise ErrorConfiguracionIA(
            "La conexión indicada no existe.", HTTP_NO_ENCONTRADO
        )
    estado["activa"] = conexion_id
    _escribir_estado_atomico(ruta_archivo, estado)
    return _serializar_estado_publico(estado)


def _borrar_conexion(ruta_archivo: Path, conexion_id: Any) -> dict[str, Any]:
    estado = _leer_estado_archivo(ruta_archivo)
    if not isinstance(conexion_id, str):
        raise ErrorConfiguracionIA("Identificador de conexión inválido.")
    objetivo = _buscar_conexion(estado, conexion_id)
    if objetivo is None:
        raise ErrorConfiguracionIA(
            "La conexión indicada no existe.", HTTP_NO_ENCONTRADO
        )
    estado["conexiones"].remove(objetivo)
    if estado["activa"] == conexion_id:
        estado["activa"] = (
            estado["conexiones"][0]["id"] if estado["conexiones"] else None
        )
    _escribir_estado_atomico(ruta_archivo, estado)
    return _serializar_estado_publico(estado)


def _leer_cuerpo_acotado(respuesta: requests.Response, limite_tiempo: float) -> bytes:
    longitud_declarada = respuesta.headers.get("Content-Length")
    if (
        longitud_declarada
        and longitud_declarada.isdigit()
        and int(longitud_declarada) > MAX_BYTES_RESPUESTA_MODELOS
    ):
        raise ErrorConfiguracionIA(
            "La respuesta del servidor supera el tamaño máximo permitido.",
            HTTP_PUERTA_ENLACE_INVALIDA,
        )
    acumulado = bytearray()
    for trozo in respuesta.iter_content(chunk_size=TAMANO_TROZO_HTTP):
        if time.monotonic() > limite_tiempo:
            raise ErrorConfiguracionIA(
                "Tiempo de espera agotado: el servidor no respondió a tiempo.",
                HTTP_TIEMPO_AGOTADO,
            )
        acumulado.extend(trozo)
        if len(acumulado) > MAX_BYTES_RESPUESTA_MODELOS:
            raise ErrorConfiguracionIA(
                "La respuesta del servidor supera el tamaño máximo permitido.",
                HTTP_PUERTA_ENLACE_INVALIDA,
            )
    return bytes(acumulado)


def _extraer_modelos_openai(cuerpo: bytes) -> list[str]:
    try:
        datos = json.loads(cuerpo.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ErrorConfiguracionIA(
            "La dirección no corresponde a una IA compatible con OpenAI.",
            HTTP_PUERTA_ENLACE_INVALIDA,
        ) from error
    lista = datos.get("data") if isinstance(datos, dict) else None
    if not isinstance(lista, list):
        raise ErrorConfiguracionIA(
            "La dirección no corresponde a una IA compatible con OpenAI.",
            HTTP_PUERTA_ENLACE_INVALIDA,
        )
    modelos: list[str] = []
    vistos: set[str] = set()
    for elemento in lista:
        identificador = elemento.get("id") if isinstance(elemento, dict) else None
        if (
            isinstance(identificador, str)
            and identificador
            and identificador not in vistos
        ):
            vistos.add(identificador)
            modelos.append(identificador)
    return modelos


def _validar_estado_http_modelos(codigo: int) -> None:
    if HTTP_REDIRECCION_MIN <= codigo < HTTP_REDIRECCION_MAX:
        raise ErrorConfiguracionIA(
            "El servidor devolvió una redirección; no se siguen redirecciones por seguridad.",
            HTTP_PUERTA_ENLACE_INVALIDA,
        )
    if codigo in (HTTP_NO_AUTORIZADO, HTTP_PROHIBIDO):
        raise ErrorConfiguracionIA(
            "Clave rechazada por el servidor.", HTTP_NO_AUTORIZADO
        )
    if codigo != HTTP_OK:
        raise ErrorConfiguracionIA(
            f"La dirección no corresponde a una IA compatible (HTTP {codigo}).",
            HTTP_PUERTA_ENLACE_INVALIDA,
        )


def _consultar_modelos_remotos(
    direccion: str, clave: str, timeout_segundos: float
) -> list[str]:
    cabeceras = {"Accept": "application/json"}
    if clave:
        cabeceras["Authorization"] = f"Bearer {clave}"
    limite_tiempo = time.monotonic() + timeout_segundos
    try:
        with requests.get(
            f"{direccion}/models",
            headers=cabeceras,
            timeout=(timeout_segundos, timeout_segundos),
            allow_redirects=False,
            stream=True,
        ) as respuesta:
            _validar_estado_http_modelos(respuesta.status_code)
            cuerpo = _leer_cuerpo_acotado(respuesta, limite_tiempo)
    except ErrorConfiguracionIA:
        raise
    except requests.Timeout as error:
        raise ErrorConfiguracionIA(
            "Tiempo de espera agotado: el servidor no respondió a tiempo.",
            HTTP_TIEMPO_AGOTADO,
        ) from error
    except requests.RequestException as error:
        raise ErrorConfiguracionIA(
            "El servidor no responde en esa dirección.",
            HTTP_PUERTA_ENLACE_INVALIDA,
        ) from error
    return _extraer_modelos_openai(cuerpo)


def _es_respuesta_json(respuesta: requests.Response, cuerpo: bytes) -> bool:
    tipo_contenido = respuesta.headers.get("Content-Type", "").lower()
    if "json" in tipo_contenido:
        return True
    try:
        datos = json.loads(cuerpo.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(datos, (dict, list))


def _interpretar_respuesta_candidata(
    respuesta: requests.Response, direccion: str, limite_tiempo: float
) -> list[str] | None:
    codigo = respuesta.status_code
    if HTTP_REDIRECCION_MIN <= codigo < HTTP_REDIRECCION_MAX:
        return None
    cuerpo = _leer_cuerpo_acotado(respuesta, limite_tiempo)
    if codigo in (HTTP_NO_AUTORIZADO, HTTP_PROHIBIDO):
        if _es_respuesta_json(respuesta, cuerpo):
            raise ErrorConfiguracionIA(
                f"Clave rechazada por el servidor en {direccion}.",
                HTTP_NO_AUTORIZADO,
            )
        return None
    if codigo != HTTP_OK:
        return None
    try:
        return _extraer_modelos_openai(cuerpo)
    except ErrorConfiguracionIA:
        return None


def _consultar_una_ruta_modelos(
    direccion: str, clave: str, limite_tiempo: float
) -> list[str] | None:
    restante = limite_tiempo - time.monotonic()
    if restante <= 0:
        raise ErrorConfiguracionIA(
            "Tiempo de espera agotado: el servidor no respondió a tiempo.",
            HTTP_TIEMPO_AGOTADO,
        )
    cabeceras = {"Accept": "application/json"}
    if clave:
        cabeceras["Authorization"] = f"Bearer {clave}"
    try:
        with requests.get(
            f"{direccion}/models",
            headers=cabeceras,
            timeout=(restante, restante),
            allow_redirects=False,
            stream=True,
        ) as respuesta:
            return _interpretar_respuesta_candidata(respuesta, direccion, limite_tiempo)
    except ErrorConfiguracionIA:
        raise
    except requests.Timeout as error:
        raise ErrorConfiguracionIA(
            "Tiempo de espera agotado: el servidor no respondió a tiempo.",
            HTTP_TIEMPO_AGOTADO,
        ) from error
    except requests.RequestException as error:
        raise ErrorConfiguracionIA(
            "El servidor no responde en esa dirección.",
            HTTP_PUERTA_ENLACE_INVALIDA,
        ) from error


def _consultar_modelos_con_autodeteccion(
    direccion: str, clave: str, timeout_segundos: float
) -> tuple[list[str], str]:
    analizada = urlparse(direccion)
    if analizada.path:
        modelos = _consultar_modelos_remotos(direccion, clave, timeout_segundos)
        return modelos, direccion
    plazo_total = (
        TIMEOUT_AUTODETECCION_SEGUNDOS
        if timeout_segundos == TIMEOUT_CONEXION_SEGUNDOS
        else timeout_segundos * 2
    )
    limite_tiempo = time.monotonic() + plazo_total
    for sufijo in RUTAS_AUTODETECCION:
        candidata = f"{direccion}{sufijo}"
        modelos = _consultar_una_ruta_modelos(candidata, clave, limite_tiempo)
        if modelos is not None:
            return modelos, candidata
    raise ErrorConfiguracionIA(
        "No se encontró una API compatible con OpenAI en /v1, /api, /api/v1 ni en la raíz.",
        HTTP_PUERTA_ENLACE_INVALIDA,
    )


def _probar_conexion(
    contexto: ContextoConfiguracionIA, datos: dict[str, Any]
) -> ResultadoPruebaIA:
    direccion = _validar_direccion_base(datos.get("direccion"))
    clave_nueva = _validar_texto_campo(
        datos.get("clave", ""), "clave", MAX_LONGITUD_CLAVE
    )
    conexion_id = datos.get("id")
    anterior = None
    if conexion_id:
        if not isinstance(conexion_id, str):
            raise ErrorConfiguracionIA("Identificador de conexión inválido.")
        estado = _leer_estado_archivo(contexto.ruta_archivo)
        anterior = _buscar_conexion(estado, conexion_id)
    clave_final, aviso_cambio = _resolver_clave_guardado(
        clave_nueva, anterior, direccion
    )
    aviso_http = _aviso_clave_insegura(direccion, bool(clave_final))
    aviso = " ".join(parte for parte in (aviso_cambio, aviso_http) if parte)
    modelos, direccion_resuelta = _consultar_modelos_con_autodeteccion(
        direccion, clave_final, contexto.timeout_segundos
    )
    return ResultadoPruebaIA(modelos=modelos, direccion=direccion_resuelta, aviso=aviso)


def _dimensiones_jpeg(datos: bytes) -> tuple[int, int] | None:
    indice = 2
    total = len(datos)
    while indice + 1 < total:
        if datos[indice] != 0xFF:
            return None
        while indice < total and datos[indice] == 0xFF:
            indice += 1
        if indice >= total:
            return None
        marcador = datos[indice]
        indice += 1
        if marcador in MARCADORES_JPEG_SIN_LONGITUD:
            continue
        if indice + 2 > total:
            return None
        longitud = struct.unpack(">H", datos[indice : indice + 2])[0]
        if marcador in MARCADORES_JPEG_SOF and indice + 7 <= total:
            alto, ancho = struct.unpack(">HH", datos[indice + 3 : indice + 7])
            return (ancho, alto)
        if longitud < 2:
            return None
        indice += longitud
    return None


def _dimensiones_webp(datos: bytes) -> tuple[int, int] | None:
    if len(datos) < MIN_BYTES_WEBP or datos[0:4] != b"RIFF" or datos[8:12] != b"WEBP":
        return None
    tipo = datos[12:16]
    if tipo == b"VP8X":
        ancho = 1 + int.from_bytes(datos[24:27], "little")
        alto = 1 + int.from_bytes(datos[27:30], "little")
        return (ancho, alto)
    if tipo == b"VP8 " and datos[23:26] == b"\x9d\x01\x2a":
        ancho, alto = struct.unpack("<HH", datos[26:30])
        return (ancho & 0x3FFF, alto & 0x3FFF)
    if tipo == b"VP8L" and datos[20] == 0x2F:
        empaquetado = struct.unpack("<I", datos[21:25])[0]
        return ((empaquetado & 0x3FFF) + 1, ((empaquetado >> 14) & 0x3FFF) + 1)
    return None


def _leer_dimensiones_cabecera(datos: bytes) -> tuple[int, int] | None:
    if len(datos) >= MIN_BYTES_PNG and datos.startswith(FIRMA_PNG):
        return struct.unpack(">II", datos[16:24])
    if datos.startswith(FIRMA_JPEG):
        return _dimensiones_jpeg(datos)
    if len(datos) >= MIN_BYTES_GIF and datos[:6] in FIRMAS_GIF:
        return struct.unpack("<HH", datos[6:10])
    if len(datos) >= MIN_BYTES_BMP and datos.startswith(FIRMA_BMP):
        ancho, alto = struct.unpack("<ii", datos[18:26])
        return (abs(ancho), abs(alto))
    return _dimensiones_webp(datos)


def _validar_dimensiones_imagen(datos: bytes) -> None:
    dimensiones = _leer_dimensiones_cabecera(datos)
    if dimensiones is None:
        raise ErrorConfiguracionIA("Formato de imagen no soportado o dañado.")
    ancho, alto = dimensiones
    excede_dimension = ancho > MAX_DIMENSION_IMAGEN_QR or alto > MAX_DIMENSION_IMAGEN_QR
    if ancho <= 0 or alto <= 0 or excede_dimension:
        raise ErrorConfiguracionIA(
            "La imagen supera el límite de píxeles permitido.",
            HTTP_CARGA_DEMASIADO_GRANDE,
        )
    if ancho * alto > MAX_PIXELES_IMAGEN_QR:
        raise ErrorConfiguracionIA(
            "La imagen supera el límite de píxeles permitido.",
            HTTP_CARGA_DEMASIADO_GRANDE,
        )


def _parsear_contenido_qr(texto: str) -> dict[str, str]:
    limpio = texto.strip()
    if not limpio:
        raise ErrorConfiguracionIA("El código QR está vacío.")
    if limpio.startswith("{"):
        return _parsear_qr_json(limpio)
    direccion = _validar_direccion_base(limpio)
    return {"nombre": "", "direccion": direccion, "clave": "", "modelo": ""}


def _parsear_qr_json(texto: str) -> dict[str, str]:
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as error:
        raise ErrorConfiguracionIA("El código QR no tiene un JSON válido.") from error
    if not isinstance(datos, dict):
        raise ErrorConfiguracionIA(
            "El código QR debe contener un objeto JSON o una URL."
        )
    claves_extra = set(datos) - CLAVES_QR_PERMITIDAS
    if claves_extra:
        raise ErrorConfiguracionIA("El código QR contiene campos no permitidos.")
    direccion = _validar_direccion_base(datos.get("url"))
    nombre = _validar_texto_campo(
        datos.get("nombre", ""), "nombre", MAX_LONGITUD_NOMBRE
    )
    clave = _validar_texto_campo(datos.get("clave", ""), "clave", MAX_LONGITUD_CLAVE)
    modelo = _validar_texto_campo(
        datos.get("modelo", ""), "modelo", MAX_LONGITUD_MODELO
    )
    return {"nombre": nombre, "direccion": direccion, "clave": clave, "modelo": modelo}


def _decodificar_qr_imagen(datos: bytes) -> dict[str, Any]:
    _validar_dimensiones_imagen(datos)
    vector = numpy.frombuffer(datos, dtype=numpy.uint8)
    imagen = cv2.imdecode(vector, cv2.IMREAD_COLOR)
    if imagen is None:
        raise ErrorConfiguracionIA("No se pudo decodificar la imagen.")
    detector = cv2.QRCodeDetector()
    texto, _, _ = detector.detectAndDecode(imagen)
    if not texto:
        gris = cv2.cvtColor(imagen, cv2.COLOR_BGR2GRAY)
        texto, _, _ = detector.detectAndDecode(gris)
    if not texto:
        raise ErrorConfiguracionIA(
            "No se encontró ningún código QR legible en la imagen."
        )
    campos = _parsear_contenido_qr(texto)
    aviso = _aviso_clave_insegura(campos["direccion"], bool(campos["clave"]))
    return {"campos": campos, "aviso": aviso}


async def _leer_json_peticion(peticion: Request) -> dict[str, Any]:
    try:
        cuerpo = await peticion.json()
    except Exception as error:
        raise ErrorConfiguracionIA("Cuerpo JSON inválido.") from error
    if not isinstance(cuerpo, dict):
        raise ErrorConfiguracionIA("Cuerpo JSON inválido.")
    return cuerpo


async def _ruta_listar(
    peticion: Request, contexto: ContextoConfiguracionIA
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        estado = _leer_estado_archivo(contexto.ruta_archivo)
    except ErrorConfiguracionIA as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    return JSONResponse(_serializar_estado_publico(estado), status_code=HTTP_OK)


async def _ruta_guardar(
    peticion: Request, contexto: ContextoConfiguracionIA
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        datos = await _leer_json_peticion(peticion)
        resultado = _guardar_conexion(contexto.ruta_archivo, datos)
    except ErrorConfiguracionIA as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    despertar_ia_activa(contexto.ruta_archivo)
    return JSONResponse(resultado, status_code=HTTP_OK)


async def _ruta_activar(
    peticion: Request, contexto: ContextoConfiguracionIA
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        datos = await _leer_json_peticion(peticion)
        resultado = _activar_conexion(contexto.ruta_archivo, datos.get("id"))
    except ErrorConfiguracionIA as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    despertar_ia_activa(contexto.ruta_archivo)
    return JSONResponse(resultado, status_code=HTTP_OK)


async def _ruta_borrar(
    peticion: Request, contexto: ContextoConfiguracionIA
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        datos = await _leer_json_peticion(peticion)
        resultado = _borrar_conexion(contexto.ruta_archivo, datos.get("id"))
    except ErrorConfiguracionIA as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    return JSONResponse(resultado, status_code=HTTP_OK)


async def _ruta_probar(
    peticion: Request, contexto: ContextoConfiguracionIA
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        datos = await _leer_json_peticion(peticion)
        resultado = await asyncio.to_thread(_probar_conexion, contexto, datos)
    except ErrorConfiguracionIA as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    return JSONResponse(
        {
            "ok": True,
            "modelos": resultado.modelos,
            "direccion": resultado.direccion,
            "aviso": resultado.aviso,
        },
        status_code=HTTP_OK,
    )


async def _leer_bytes_imagen_peticion(peticion: Request) -> bytes:
    longitud = peticion.headers.get("content-length")
    if (
        longitud
        and longitud.isdigit()
        and int(longitud) > MAX_BYTES_IMAGEN_QR + MARGEN_MULTIPART_BYTES
    ):
        raise ErrorConfiguracionIA(
            "La imagen supera el límite de 5 MB.",
            HTTP_CARGA_DEMASIADO_GRANDE,
        )
    try:
        formulario = await peticion.form()
    except Exception as error:
        raise ErrorConfiguracionIA(
            "Envía una imagen válida en el campo imagen."
        ) from error
    try:
        archivo = formulario.get("imagen")
        if archivo is None or not hasattr(archivo, "read"):
            raise ErrorConfiguracionIA("Falta la imagen del código QR.")
        datos = await archivo.read(MAX_BYTES_IMAGEN_QR + 1)
    finally:
        await formulario.close()
    if len(datos) > MAX_BYTES_IMAGEN_QR:
        raise ErrorConfiguracionIA(
            "La imagen supera el límite de 5 MB.",
            HTTP_CARGA_DEMASIADO_GRANDE,
        )
    return bytes(datos)


async def _ruta_qr(
    peticion: Request, contexto: ContextoConfiguracionIA
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        datos = await _leer_bytes_imagen_peticion(peticion)
        resultado = await asyncio.to_thread(_decodificar_qr_imagen, datos)
    except ErrorConfiguracionIA as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    return JSONResponse(resultado, status_code=HTTP_OK)


# --- API pública ---


def conexion_activa(ruta_archivo: Path = RUTA_ARCHIVO_DEFECTO) -> dict[str, str] | None:
    """Devuelve direccion, clave y modelo de la conexión activa solo para uso interno."""
    estado = _leer_estado_archivo(ruta_archivo)
    activa_id = estado["activa"]
    if not activa_id:
        return None
    conexion = _buscar_conexion(estado, activa_id)
    if conexion is None:
        return None
    return {
        "direccion": conexion["direccion"],
        "clave": conexion["clave"],
        "modelo": conexion["modelo"],
    }


def despertar_ia_activa(ruta_archivo: Path = RUTA_ARCHIVO_DEFECTO) -> None:
    """Prepara en segundo plano la IA activa, para que la primera orden no espere."""
    try:
        conexion = conexion_activa(ruta_archivo)
    except ErrorConfiguracionIA:
        return
    if conexion is not None:
        threading.Thread(target=despertar_ia, args=(conexion,), daemon=True).start()


def construir_rutas_ia(
    validar_peticion: Callable[[Request], JSONResponse | None],
    ruta_archivo: Path = RUTA_ARCHIVO_DEFECTO,
    timeout_segundos: float = TIMEOUT_CONEXION_SEGUNDOS,
) -> list[Route]:
    """Devuelve las rutas Starlette de configuración de IA local."""
    contexto = ContextoConfiguracionIA(
        validar_peticion=validar_peticion,
        ruta_archivo=ruta_archivo,
        timeout_segundos=timeout_segundos,
    )
    return [
        Route(
            "/api/configuracion/ia/listar",
            partial(_ruta_listar, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/configuracion/ia/guardar",
            partial(_ruta_guardar, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/configuracion/ia/activar",
            partial(_ruta_activar, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/configuracion/ia/borrar",
            partial(_ruta_borrar, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/configuracion/ia/probar",
            partial(_ruta_probar, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/configuracion/ia/qr",
            partial(_ruta_qr, contexto=contexto),
            methods=["POST"],
        ),
    ]
