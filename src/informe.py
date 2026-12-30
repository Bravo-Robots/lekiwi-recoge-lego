"""Informe de diagnóstico para pedir ayuda, con lista cerrada y sin datos privados."""

import getpass
import json
import os
import platform
import re
import shlex
import socket
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from urllib.parse import urlparse

# --- Constantes ---

RAIZ_REPO = Path(__file__).resolve().parents[1]
CARPETA_AJUSTES = Path.home() / ".config" / "lekiwi"
CARPETA_MODELOS = (
    Path.home() / "agarre_lego_gx10" / "outputs" / "pi05_agarre" / "checkpoints"
)
CARPETA_SERVIR = Path.home() / "agarre_lego_gx10" / "servir"

ARCHIVO_INSTALADO = ".instalado"
ARCHIVO_INSTALADOR = Path("instalar") / "app.sh"
ARCHIVO_HOJA_ROBOT = Path("calibracion") / "hoja_robot.json"
ARCHIVO_IA = "ia.json"
ARCHIVO_EQUIPO = "equipo.env"
ARCHIVO_AGARRE = "agarre.json"
ARCHIVO_MODELO = "modelo_agarre"
ARCHIVO_NOMBRE_MODELO = "modelo_lekiwi.txt"
MODELO_FABRICA = "last"

REGISTROS_SERVIR = ("servidor_pi05.log", "servidor_vla_jepa.log")
REGISTROS_CANAL = ("registro.log", "historial.log")
RUTA_OS_RELEASE = Path("/etc/os-release")
RUTA_MEMINFO = Path("/proc/meminfo")

LINEAS_REGISTRO = 40
MAXIMO_BYTES_REGISTRO = 65_536
TIMEOUT_GRAFICA_S = 5
KIB_POR_GIB = 1024 * 1024
LONGITUD_MINIMA_SECRETO = 3
LONGITUD_MAXIMA_VERSION = 64
CANTIDAD_ALTURAS_HOJA = 4
CLAVES_EQUIPO_SENSIBLES = (
    "ROBOT_IP",
    "ROBOT_MAC",
    "ROBOT_CLAVE",
    "LEKIWI_CAMARA",
    "LEKIWI_ENTORNO",
)
VARIABLES_INSTALADOR = ("PYTORCH", "PAQUETES")

REGLAS_TAPADO = (
    (
        "foto_base64",
        re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+", re.IGNORECASE),
        "[foto]",
    ),
    (
        "clave_ssh",
        re.compile(
            r"\bssh-(?:ed25519|rsa|ecdsa[^\s]*)\s+[A-Za-z0-9+/=]{16,}(?:\s+\S+)?"
        ),
        "[clave]",
    ),
    (
        "direccion_url",
        re.compile(
            r"\b(?:https?|wss?|tcp|udp|ftp|file)://[^\s\"'<>)\]]+", re.IGNORECASE
        ),
        "[direccion]",
    ),
    (
        "direccion_zenoh",
        re.compile(r"\b(?:tcp|udp)/[^\s\"'<>)\]]+", re.IGNORECASE),
        "[direccion]",
    ),
    (
        "orden_usuario",
        re.compile(
            r'(?:"(?:orden|texto|transcripcion|voz|prompt|mensaje_usuario|consulta)"'
            r"|\b(?:orden|transcripcion|voz|prompt)\b)"
            r'\s*[:=]\s*(?:"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\n]+)',
            re.IGNORECASE,
        ),
        "[orden]",
    ),
    (
        "clave_valor",
        re.compile(
            r"\b(?:api[_-]?key|secret|token|password|passwd|pwd|clave|robot_clave"
            r"|authorization|x-api-key|x-token-sesion)\b"
            r'\s*[:=]\s*(?:Bearer\s+|Basic\s+)?(?:"[^"]*"|\'[^\']*\'|\S+)',
            re.IGNORECASE,
        ),
        "[clave]",
    ),
    (
        "clave_prefijo",
        re.compile(
            r"\b(?:Bearer\s+[A-Za-z0-9._~+/=-]{8,}|sk-[A-Za-z0-9_-]{8,}"
            r"|hf_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}"
            r"|AIza[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16})\b"
        ),
        "[clave]",
    ),
    (
        "ruta_personal",
        re.compile(
            r"(?:(?:/home|/Users)/[^/\s\"'`,;)}\]]+|/root"
            r"|[A-Za-z]:\\Users\\[^\\\s\"'`,;)}\]]+|~/[^\s\"'`,;)}\]]*)"
            r"(?:[/\\][^\s\"'`,;)}\]]*)?"
        ),
        "[ruta]",
    ),
    (
        "foto_archivo",
        re.compile(r"[^\s\"'<>)\]]+\.(?:jpe?g|png|webp|bmp|gif)\b", re.IGNORECASE),
        "[foto]",
    ),
    (
        "mac",
        re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"),
        "[mac]",
    ),
    (
        "ipv4",
        re.compile(
            r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
            r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?::\d{1,5})?\b"
        ),
        "[ip]",
    ),
    (
        "ipv6",
        re.compile(
            r"(?<![A-Za-z0-9:])(?:\[(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}\]"
            r"(?::\d{1,5})?|(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}(?:%[A-Za-z0-9._-]+)?"
            r"|(?:[0-9A-Fa-f]{1,4}:){1,6}:(?::?[0-9A-Fa-f]{1,4}){0,6}(?:%[A-Za-z0-9._-]+)?"
            r"|::(?:[0-9A-Fa-f]{1,4}:){0,5}[0-9A-Fa-f]{1,4}(?:%[A-Za-z0-9._-]+)?)"
            r"(?![A-Za-z0-9:])"
        ),
        "[ip]",
    ),
    (
        "red",
        re.compile(
            r"\b(?:[A-Za-z0-9_-]*e?ssid|wi-?fi|network|red)\b\s*[:=]\s*"
            r'(?:"[^"]*"|\'[^\']*\'|\S+)',
            re.IGNORECASE,
        ),
        "[red]",
    ),
    (
        "red_conexion",
        re.compile(
            r'\b(?:connected to|associated with|conectado a)\s+(?:"[^"]*"|\'[^\']*\'|\S+)',
            re.IGNORECASE,
        ),
        "[red]",
    ),
    (
        "usuario_arroba",
        re.compile(r"\b[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\b"),
        "[usuario]",
    ),
    (
        "usuario_valor",
        re.compile(
            r'\b(?:user(?:name)?|usuario|login)\b\s*[:=]\s*(?:"[^"]*"|\'[^\']*\'|\S+)',
            re.IGNORECASE,
        ),
        "[usuario]",
    ),
    (
        "equipo_local",
        re.compile(r"\b[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.local\b"),
        "[equipo]",
    ),
    (
        "equipo_valor",
        re.compile(
            r'\b(?:hostname|host|equipo)\b\s*[:=]\s*(?:"[^"]*"|\'[^\']*\'|\S+)',
            re.IGNORECASE,
        ),
        "[equipo]",
    ),
)


# --- Tipos ---


@dataclass(frozen=True)
class ConfiguracionInforme:
    raiz_repo: Path = RAIZ_REPO
    carpeta_ajustes: Path = CARPETA_AJUSTES
    carpeta_modelos: Path = CARPETA_MODELOS
    carpeta_servir: Path = CARPETA_SERVIR
    canal: Path | None = None
    lineas_registro: int = LINEAS_REGISTRO


# --- Internas ---


def _leer_texto(ruta: Path) -> str:
    try:
        return ruta.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _leer_json(ruta: Path) -> dict:
    try:
        datos = json.loads(_leer_texto(ruta))
    except json.JSONDecodeError:
        return {}
    return datos if isinstance(datos, dict) else {}


def _leer_env(ruta: Path) -> dict[str, str]:
    valores = {}
    for linea in _leer_texto(ruta).splitlines():
        limpia = linea.strip()
        if not limpia or limpia.startswith("#") or "=" not in limpia:
            continue
        clave, _, valor = limpia.partition("=")
        try:
            partes = shlex.split(valor)
            valores[clave.strip()] = partes[0] if partes else ""
        except ValueError:
            valores[clave.strip()] = valor.strip().strip("'\"")
    return valores


def _version_app(raiz_repo: Path) -> str:
    contenido = _leer_texto(raiz_repo / ARCHIVO_INSTALADO).strip()
    if not contenido:
        return "sin .instalado"
    primera = contenido.splitlines()[0].strip()[:LONGITUD_MAXIMA_VERSION]
    return primera if re.fullmatch(r"[0-9A-Za-z._+-]+", primera) else "desconocida"


def _sistema_operativo() -> str:
    distribucion = platform.system() or "desconocido"
    for linea in _leer_texto(RUTA_OS_RELEASE).splitlines():
        if linea.startswith("PRETTY_NAME="):
            distribucion = linea.partition("=")[2].strip().strip('"')
            break
    return f"{distribucion} ({platform.system()} {platform.release()}, {platform.machine()})"


def _grafica() -> str:
    try:
        hecho = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_GRAFICA_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "no disponible"
    if hecho.returncode != 0 or not hecho.stdout.strip():
        return "no disponible"
    return " | ".join(
        linea.strip() for linea in hecho.stdout.splitlines() if linea.strip()
    )


def _memoria() -> str:
    campos = {}
    for linea in _leer_texto(RUTA_MEMINFO).splitlines():
        clave, _, resto = linea.partition(":")
        partes = resto.split()
        if clave in ("MemTotal", "MemAvailable") and partes and partes[0].isdigit():
            campos[clave] = int(partes[0]) / KIB_POR_GIB
    if "MemTotal" not in campos:
        return "no disponible"
    if "MemAvailable" in campos:
        return f"{campos['MemTotal']:.1f} GiB total, {campos['MemAvailable']:.1f} GiB disponible"
    return f"{campos['MemTotal']:.1f} GiB total"


def _nombres_bloque(texto: str) -> list[str]:
    return [
        re.split(r"(?:\[.*\])?==", elemento, maxsplit=1)[0].strip()
        for elemento in re.findall(r'"([^"]+)"', texto)
    ]


def _paquetes_fijados(ruta_instalador: Path) -> list[str]:
    contenido = _leer_texto(ruta_instalador)
    nombres = []
    for variable in VARIABLES_INSTALADOR:
        bloque = re.search(rf"{variable}=\((.*?)\)", contenido, re.DOTALL)
        if not bloque:
            continue
        nombres.extend(nombre for nombre in _nombres_bloque(bloque.group(1)) if nombre)
    return list(dict.fromkeys(nombres))


def _versiones_paquetes(ruta_instalador: Path) -> list[str]:
    lineas = []
    for nombre in _paquetes_fijados(ruta_instalador):
        try:
            instalada = metadata.version(nombre)
        except metadata.PackageNotFoundError:
            instalada = "no instalado"
        lineas.append(f"- {nombre}: {instalada}")
    return lineas or ["- sin datos de instalar/app.sh"]


def _ia_configurada(carpeta_ajustes: Path) -> bool:
    datos = _leer_json(carpeta_ajustes / ARCHIVO_IA)
    activa = datos.get("activa")
    conexiones = datos.get("conexiones")
    if not isinstance(activa, str) or not isinstance(conexiones, list):
        return False
    return any(
        isinstance(item, dict)
        and item.get("id") == activa
        and bool(str(item.get("direccion", "")).strip())
        for item in conexiones
    )


def _camara_configurada(carpeta_ajustes: Path) -> bool:
    if os.environ.get("LEKIWI_CAMARA", "").strip():
        return True
    valores = _leer_env(carpeta_ajustes / ARCHIVO_EQUIPO)
    return bool(valores.get("LEKIWI_CAMARA", "").strip())


def _modelo_elegido(carpeta_ajustes: Path, carpeta_modelos: Path) -> str:
    identificador = _leer_texto(carpeta_ajustes / ARCHIVO_MODELO).strip()
    es_propio = (
        bool(re.fullmatch(r"[0-9]+", identificador))
        and (carpeta_modelos / identificador / ARCHIVO_NOMBRE_MODELO).is_file()
    )
    if es_propio:
        return f"propio ({identificador})"
    return f"fábrica ({MODELO_FABRICA})"


def _hoja_configurada(raiz_repo: Path) -> bool:
    datos = _leer_json(raiz_repo / ARCHIVO_HOJA_ROBOT)
    alturas = datos.get("alturas")
    return isinstance(alturas, list) and len(alturas) == CANTIDAD_ALTURAS_HOJA


def _secretos_conexion(conexion: dict) -> list[str]:
    secretos = [
        str(conexion.get(clave, "")).strip()
        for clave in ("direccion", "clave", "nombre")
        if str(conexion.get(clave, "")).strip()
    ]
    host = urlparse(str(conexion.get("direccion", "")).strip()).hostname
    if host:
        secretos.append(host)
    return secretos


def _secretos_ia(carpeta_ajustes: Path) -> list[str]:
    datos = _leer_json(carpeta_ajustes / ARCHIVO_IA)
    conexiones = datos.get("conexiones")
    if not isinstance(conexiones, list):
        return []
    secretos = []
    for conexion in conexiones:
        if isinstance(conexion, dict):
            secretos.extend(_secretos_conexion(conexion))
    return secretos


def _secretos_locales(
    configuracion: ConfiguracionInforme,
) -> tuple[list[str], list[str]]:
    exactos = [str(Path.home())]
    valores_equipo = _leer_env(configuracion.carpeta_ajustes / ARCHIVO_EQUIPO)
    exactos.extend(
        valores_equipo[clave]
        for clave in CLAVES_EQUIPO_SENSIBLES
        if valores_equipo.get(clave)
    )
    exactos.extend(_secretos_ia(configuracion.carpeta_ajustes))
    direccion_agarre = str(
        _leer_json(configuracion.carpeta_ajustes / ARCHIVO_AGARRE).get("direccion", "")
    ).strip()
    if direccion_agarre:
        exactos.append(direccion_agarre)
    identidades = _identidades_equipo()
    return exactos, identidades


def _identidades_equipo() -> list[str]:
    candidatos = [os.environ.get("USER", ""), os.environ.get("LOGNAME", "")]
    try:
        candidatos.append(getpass.getuser())
    except OSError:
        pass
    for nombre in (socket.gethostname(), platform.node()):
        if nombre:
            candidatos.append(nombre)
            candidatos.append(nombre.split(".")[0])
    return [valor for valor in dict.fromkeys(candidatos) if valor]


def _tapar_literales(
    texto: str, exactos: Iterable[str], identidades: Iterable[str]
) -> str:
    resultado = texto
    ordenados = sorted(
        {valor for valor in exactos if len(valor) >= LONGITUD_MINIMA_SECRETO},
        key=len,
        reverse=True,
    )
    for valor in ordenados:
        resultado = resultado.replace(valor, "[oculto]")
    for nombre in sorted(
        {valor for valor in identidades if len(valor) >= LONGITUD_MINIMA_SECRETO},
        key=len,
        reverse=True,
    ):
        patron = re.compile(
            rf"(?<![A-Za-z0-9]){re.escape(nombre)}(?![A-Za-z0-9])", re.IGNORECASE
        )
        resultado = patron.sub("[oculto]", resultado)
    return resultado


def _ultimas_lineas(ruta: Path, limite: int) -> list[str]:
    if not ruta.is_file() or ruta.is_symlink():
        return []
    try:
        with ruta.open("rb") as archivo:
            tamano = archivo.seek(0, os.SEEK_END)
            archivo.seek(max(0, tamano - MAXIMO_BYTES_REGISTRO))
            crudo = archivo.read()
    except OSError:
        return []
    lineas = crudo.decode("utf-8", errors="replace").splitlines()
    return lineas[-limite:] if limite > 0 else []


def _rutas_registros(configuracion: ConfiguracionInforme) -> list[Path]:
    rutas = [configuracion.carpeta_servir / nombre for nombre in REGISTROS_SERVIR]
    if configuracion.canal is not None:
        rutas.extend(configuracion.canal / nombre for nombre in REGISTROS_CANAL)
    return rutas


def _seccion_registros(configuracion: ConfiguracionInforme) -> list[str]:
    exactos, identidades = _secretos_locales(configuracion)
    lineas = [f"Registros (últimas {configuracion.lineas_registro} líneas)"]
    encontrados = False
    for ruta in _rutas_registros(configuracion):
        ultimas = _ultimas_lineas(ruta, configuracion.lineas_registro)
        if not ultimas:
            continue
        encontrados = True
        lineas.append(f"--- {ruta.name} ---")
        lineas.extend(tapar_texto(linea, exactos, identidades) for linea in ultimas)
    if not encontrados:
        lineas.append("- sin registros disponibles")
    return lineas


def _si_no(activo: bool) -> str:
    return "sí" if activo else "no"


# --- API pública ---


def tapar_texto(
    texto: str,
    extras: Iterable[str] = (),
    identidades: Iterable[str] = (),
) -> str:
    """Tapa cualquier dato privado o sensible dentro de un texto de registro."""
    saneado = _tapar_literales(texto, extras, ())
    for _nombre, patron, reemplazo in REGLAS_TAPADO:
        saneado = patron.sub(reemplazo, saneado)
    return _tapar_literales(saneado, (), identidades)


def generar_informe(configuracion: ConfiguracionInforme | None = None) -> str:
    """Genera un informe en texto plano para pedir ayuda, listo para revisar y copiar."""
    ajustes = configuracion or ConfiguracionInforme()
    bloques = [
        "Informe de ayuda de LeKiwi",
        "==========================",
        "",
        "Aplicación",
        f"- Versión (.instalado): {_version_app(ajustes.raiz_repo)}",
        "",
        "Equipo",
        f"- Sistema: {_sistema_operativo()}",
        f"- Python: {platform.python_version()}",
        f"- Gráfica: {_grafica()}",
        f"- Memoria: {_memoria()}",
        "",
        "Paquetes",
        *_versiones_paquetes(ajustes.raiz_repo / ARCHIVO_INSTALADOR),
        "",
        "Configuración",
        f"- IA: {_si_no(_ia_configurada(ajustes.carpeta_ajustes))}",
        f"- Cámara: {_si_no(_camara_configurada(ajustes.carpeta_ajustes))}",
        f"- Modelo elegido: {_modelo_elegido(ajustes.carpeta_ajustes, ajustes.carpeta_modelos)}",
        f"- Hoja del robot: {_si_no(_hoja_configurada(ajustes.raiz_repo))}",
        "",
        *_seccion_registros(ajustes),
    ]
    return "\n".join(bloques) + "\n"
