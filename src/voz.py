from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

# --- Constantes ---

CARPETA_MODELO_DEFECTO = Path.home() / ".local" / "share" / "lekiwi" / "voz"
NOMBRE_MODELO_ESPERADO = "vosk-model-small-es-0.42"

FRECUENCIA_MINIMA_HZ = 8000
FRECUENCIA_MAXIMA_HZ = 48000
BYTES_POR_MUESTRA_PCM16 = 2
MAX_DURACION_AUDIO_SEGUNDOS = 9.0
MAX_BYTES_AUDIO = 1_000_000
MAX_ALTERNATIVAS_VOSK = 3
UMBRAL_CONFIANZA_MINIMA = 0.75
MAX_LONGITUD_TEXTO_ORDEN = 300

NUMERO_CASILLA_MINIMO = 1
NUMERO_CASILLA_MAXIMO = 99
DEPOSITO_DESTINO = "Depósito"
GRADOS_GIRO_MINIMO = 5
GRADOS_GIRO_MAXIMO = 180
GRADOS_GIRO_DEFECTO = 90
GRADOS_MEDIA_VUELTA = 180
VALOR_CIEN = 100
VALOR_MIL = 1000

HTTP_OK = 200
HTTP_PETICION_INVALIDA = 400
HTTP_CONFLICTO = 409
HTTP_CARGA_DEMASIADO_GRANDE = 413
HTTP_NO_DISPONIBLE = 503

ORIGEN_REGLAS = "reglas"
ORIGEN_IA = "ia"
ACCIONES_IA_VALIDAS = frozenset({"ir", "deposito", "girar", "parar", "ninguna"})

PALABRAS_FONETICAS = {
    "árbol": "A",
    "bolsa": "B",
    "casa": "C",
    "ducha": "D",
    "elefante": "E",
    "foca": "F",
    "gato": "G",
    "hotel": "H",
    "isla": "I",
    "jamón": "J",
    "kiwi": "K",
    "lámpara": "L",
    "mesa": "M",
    "naranja": "N",
    "oso": "O",
    "puerta": "P",
    "química": "Q",
    "ratón": "R",
    "sol": "S",
    "torre": "T",
    "universo": "U",
    "vaca": "V",
    "web": "W",
    "taxi": "X",
    "yema": "Y",
    "zapato": "Z",
}

PALABRAS_NEGACION = frozenset({"no", "nunca", "jamas", "tampoco", "ni", "sin"})
PALABRAS_NO_INMEDIATAS = frozenset(
    {
        "si",
        "cuando",
        "luego",
        "despues",
        "ayer",
        "manana",
        "antes",
        "mientras",
        "quiza",
        "quizas",
    }
)
SINONIMOS_DEPOSITO = frozenset({"deposito", "caja", "cajon", "cesta", "bandeja"})
INDICADORES_LETRA = frozenset({"columna", "letra", "casilla"})
LETRAS_AMBIGUAS_ESPANOL = frozenset({"a", "de", "e", "o", "u", "y"})
MAX_PALABRAS_LIBRE_PARCIAL = 2
MOTIVO_CONTRADICCION = (
    "Las dos transcripciones no coinciden; no se interpreta automáticamente."
)

NOMBRES_LETRA = {
    "a": "A",
    "b": "B",
    "be": "B",
    "c": "C",
    "ce": "C",
    "d": "D",
    "de": "D",
    "e": "E",
    "f": "F",
    "efe": "F",
    "g": "G",
    "ge": "G",
    "h": "H",
    "hache": "H",
    "i": "I",
    "j": "J",
    "jota": "J",
    "k": "K",
    "ka": "K",
    "l": "L",
    "ele": "L",
    "m": "M",
    "eme": "M",
    "n": "N",
    "ene": "N",
    "o": "O",
    "p": "P",
    "pe": "P",
    "q": "Q",
    "cu": "Q",
    "r": "R",
    "erre": "R",
    "s": "S",
    "ese": "S",
    "t": "T",
    "te": "T",
    "u": "U",
    "v": "V",
    "uve": "V",
    "w": "W",
    "x": "X",
    "equis": "X",
    "y": "Y",
    "ye": "Y",
    "z": "Z",
    "zeta": "Z",
}

NOMBRES_LETRA_COMPUESTOS = {
    ("doble", "uve"): "W",
    ("uve", "doble"): "W",
    ("i", "griega"): "Y",
}

NUMEROS_SIMPLES = {
    "uno": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
    "diez": 10,
    "once": 11,
    "doce": 12,
    "trece": 13,
    "catorce": 14,
    "quince": 15,
    "dieciseis": 16,
    "diecisiete": 17,
    "dieciocho": 18,
    "diecinueve": 19,
    "veinte": 20,
    "veintiuno": 21,
    "veintidos": 22,
    "veintitres": 23,
    "veinticuatro": 24,
    "veinticinco": 25,
    "veintiseis": 26,
    "veintisiete": 27,
    "veintiocho": 28,
    "veintinueve": 29,
}

DECENAS_PALABRA = {
    "treinta": 30,
    "cuarenta": 40,
    "cincuenta": 50,
    "sesenta": 60,
    "setenta": 70,
    "ochenta": 80,
    "noventa": 90,
}

UNIDADES_PALABRA = {
    "uno": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
}

PALABRAS_PARADA = frozenset(
    {"para", "parar", "parate", "detente", "stop", "alto", "quieto", "frena"}
)
CORTESIA_PARADA = frozenset({"ya", "ahora", "por", "favor"})
VERBOS_IR = frozenset({"ve", "ir", "muevete", "muevelo", "llevalo", "mueve", "vete"})
PREFIJOS_DEPOSITO = frozenset(
    {
        "ve",
        "ir",
        "muevete",
        "muevelo",
        "llevalo",
        "mueve",
        "vete",
        "a",
        "al",
        "hacia",
        "el",
    }
)
EXPRESION_CASILLA_COMPACTA = re.compile(r"^([a-z])([1-9][0-9]?)$")
EXPRESION_CASILLA_CANONICA = re.compile(r"^[A-Z][1-9][0-9]?$")
EXPRESION_DECIMAL = re.compile(r"(?:\d+[.,/]\d+|(?<!\w)[.,]\d+|[¼½¾⅓⅔⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞])")
EXPRESION_CARACTERES_MENOS = re.compile(r"[-−－–—]")
EXPRESION_GRADO_SIN_NUMERO = re.compile(r"(?<!\d)[º°]")
EXPRESION_AFIRMACION_SI = re.compile(r"(?:^\s*si\s*,|(?<!\w)sí(?!\w))")

VERBOS_GIRO = frozenset({"gira", "girar", "girate", "rota", "rotar", "rotate"})
VERBOS_GIRO_NEGACION = frozenset({"gires", "giras", "gire", "rotes", "rotas", "rote"})
SENTIDOS_GIRO = {"izquierda": 1, "derecha": -1}
PALABRAS_UNIDAD_GRADO = frozenset({"grado", "grados"})
PALABRAS_DECIMALES = frozenset({"coma", "punto", "medio"})
PALABRAS_RELLENO_GIRO = frozenset(
    {
        "el",
        "la",
        "robot",
        "base",
        "a",
        "hacia",
        "por",
        "favor",
        "da",
        "dar",
        "dale",
        "haz",
    }
)
CENTENAS_PALABRA = {
    "doscientos": 200,
    "trescientos": 300,
    "cuatrocientos": 400,
    "quinientos": 500,
    "seiscientos": 600,
    "setecientos": 700,
    "ochocientos": 800,
    "novecientos": 900,
}
NUMEROS_GIRO_SIMPLES = {**NUMEROS_SIMPLES, "cero": 0, "un": 1, "veintiun": 21}
UNIDADES_GIRO_PALABRA = {**UNIDADES_PALABRA, "un": 1}
PALABRAS_BASE_VOSK = frozenset(
    {
        "ve",
        "ir",
        "muévete",
        "muévelo",
        "llévalo",
        "mueve",
        "a",
        "al",
        "hacia",
        "de",
        "la",
        "el",
        "casilla",
        "depósito",
        "deposito",
        "para",
        "parar",
        "pará",
        "parate",
        "párate",
        "detente",
        "stop",
        "alto",
        "quieto",
        "frena",
        "y",
        "doble",
        "griega",
        "dieciséis",
        "veintidós",
        "veintitrés",
        "veintiséis",
        "gira",
        "girar",
        "rota",
        "rotar",
        "robot",
        "base",
        "grado",
        "grados",
        "derecha",
        "izquierda",
        "media",
        "vuelta",
        "date",
        "cien",
        "ciento",
    }
)


# --- Tipos ---


@dataclass(frozen=True)
class OrdenVoz:
    accion: str
    destino: str = ""
    grados: int | None = None

    def __post_init__(self) -> None:
        if self.accion == "girar" and not self.destino and self.grados:
            object.__setattr__(self, "destino", _nombre_giro(self.grados))


@dataclass
class _DatosGiro:
    sentidos: set[str] = field(default_factory=set)
    cantidades: list[int] = field(default_factory=list)
    tiene_vuelta: bool = False
    tiene_unidad_grado: bool = False
    tiene_decimal: bool = False
    tiene_negativo: bool = False
    es_cantidad_imprecisa: bool = False
    tokens_desconocidos: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _ResultadoCasillas:
    casillas: list[str]
    motivo: str = ""
    rechazada: bool = False


@dataclass(frozen=True)
class ResultadoInterpretacion:
    texto: str
    orden: OrdenVoz | None = None
    motivo: str = ""
    rechazada: bool = False


@dataclass(frozen=True)
class ResultadoReconocimiento:
    texto: str
    texto_libre: str = ""
    alternativas: tuple[str, ...] = ()
    confianza: float | None = None
    cerrada_incompleta: bool = False


@dataclass(frozen=True)
class ConfiguracionVoz:
    carpeta_modelo: Path = CARPETA_MODELO_DEFECTO
    reconocedor: Callable[[bytes, int], ResultadoReconocimiento] | None = None


class ErrorVoz(Exception):
    def __init__(self, mensaje: str, codigo_http: int = HTTP_PETICION_INVALIDA) -> None:
        super().__init__(mensaje)
        self.codigo_http = codigo_http


class _EstadoReconocedorVoz:
    def __init__(
        self,
        configuracion: ConfiguracionVoz,
        interpretar_con_ia: Callable[[str], dict[str, Any]] | None,
    ) -> None:
        self.carpeta_modelo = configuracion.carpeta_modelo
        self.reconocedor_externo = configuracion.reconocedor
        self.interpretar_con_ia = interpretar_con_ia
        self.modelo_cargado: Any = None
        self.bloqueo = asyncio.Lock()


@dataclass(frozen=True)
class _ContextoVoz:
    validar_peticion: Callable[[Request], JSONResponse | None]
    estado: _EstadoReconocedorVoz


# --- Internas ---


def _construir_vocabulario_vosk() -> list[str]:
    palabras = set(PALABRAS_BASE_VOSK)
    palabras.update(NOMBRES_LETRA)
    palabras.update(PALABRAS_FONETICAS)
    palabras.update(NUMEROS_SIMPLES)
    palabras.update(DECENAS_PALABRA)
    return [*sorted(palabras), "[unk]"]


VOCABULARIO_VOSK = _construir_vocabulario_vosk()


def _nombre_giro(grados: int) -> str:
    sentido = "izquierda" if grados > 0 else "derecha"
    return f"Girar {abs(grados)}° a la {sentido}"


def _es_grados_giro_valido(grados: Any) -> bool:
    if not isinstance(grados, int) or isinstance(grados, bool):
        return False
    return GRADOS_GIRO_MINIMO <= abs(grados) <= GRADOS_GIRO_MAXIMO


def _normalizar_texto(texto: str) -> str:
    sin_unk = unicodedata.normalize("NFC", texto.replace("[unk]", " ").strip().lower())
    sin_afirmacion = EXPRESION_AFIRMACION_SI.sub(" ", sin_unk)
    descompuesto = unicodedata.normalize("NFD", sin_afirmacion)
    sin_tildes = "".join(
        caracter for caracter in descompuesto if unicodedata.category(caracter) != "Mn"
    )
    limpio = re.sub(r"[^a-z0-9\s]", " ", sin_tildes)
    return re.sub(r"\s+", " ", limpio).strip()


PALABRAS_FONETICAS_NORMALIZADAS = {
    _normalizar_texto(palabra): letra for palabra, letra in PALABRAS_FONETICAS.items()
}


def _es_orden_parada_pura(tokens: list[str]) -> bool:
    tiene_parada = any(token in PALABRAS_PARADA for token in tokens)
    todos_validos = all(
        token in PALABRAS_PARADA or token in CORTESIA_PARADA for token in tokens
    )
    return tiene_parada and todos_validos


def _contiene_palabra_parada(texto: str) -> bool:
    return any(token in PALABRAS_PARADA for token in _normalizar_texto(texto).split())


def _es_orden_deposito(tokens: list[str]) -> bool:
    if "deposito" not in tokens:
        return False
    return all(token == "deposito" or token in PREFIJOS_DEPOSITO for token in tokens)


def _consumir_vuelta(tokens: list[str], indice: int) -> int:
    if indice + 1 < len(tokens) and tokens[indice : indice + 2] == ["media", "vuelta"]:
        return 2
    if (
        indice + 2 < len(tokens)
        and tokens[indice] in ("date", "da", "des")
        and tokens[indice + 1 : indice + 3] == ["la", "vuelta"]
    ):
        return 3
    return 0


def _contiene_vuelta(tokens: list[str]) -> bool:
    return any(_consumir_vuelta(tokens, indice) > 0 for indice in range(len(tokens)))


def _menciona_giro(tokens: list[str]) -> bool:
    if _contiene_vuelta(tokens):
        return True
    palabras_giro = (
        VERBOS_GIRO
        | VERBOS_GIRO_NEGACION
        | PALABRAS_UNIDAD_GRADO
        | frozenset(SENTIDOS_GIRO)
    )
    return any(token in palabras_giro for token in tokens)


def _menciona_casilla_o_deposito(tokens: list[str]) -> bool:
    indice = 0
    while indice < len(tokens):
        token = tokens[indice]
        if (
            token in ("casilla", "deposito")
            or token in VERBOS_IR
            or token in PALABRAS_FONETICAS_NORMALIZADAS
            or EXPRESION_CASILLA_COMPACTA.match(token)
        ):
            return True
        valor, siguiente = _leer_numero_giro(tokens, indice)
        if valor is not None:
            indice = siguiente
            continue
        if (
            token in NOMBRES_LETRA
            and indice + 1 < len(tokens)
            and _leer_numero(tokens, indice + 1)[0] is not None
        ):
            return True
        indice += 1
    return False


def _es_intento_giro(tokens: list[str]) -> bool:
    if any(token in VERBOS_GIRO for token in tokens):
        return True
    if _contiene_vuelta(tokens):
        return True
    tiene_negacion = any(token in PALABRAS_NEGACION for token in tokens)
    return tiene_negacion and any(token in VERBOS_GIRO_NEGACION for token in tokens)


def _leer_numero_basico(
    tokens: list[str], indice: int, permitir_apocope: bool = False
) -> tuple[int | None, int]:
    simples = NUMEROS_GIRO_SIMPLES if permitir_apocope else NUMEROS_SIMPLES
    unidades = UNIDADES_GIRO_PALABRA if permitir_apocope else UNIDADES_PALABRA
    token = tokens[indice]
    if token in simples:
        return simples[token], indice + 1
    if token not in DECENAS_PALABRA:
        return None, indice
    decena = DECENAS_PALABRA[token]
    if (
        indice + 2 < len(tokens)
        and tokens[indice + 1] == "y"
        and tokens[indice + 2] in unidades
    ):
        return decena + unidades[tokens[indice + 2]], indice + 3
    return decena, indice + 1


def _leer_centena(tokens: list[str], indice: int, base: int) -> tuple[int | None, int]:
    if indice + 1 >= len(tokens):
        return base, indice + 1
    resto, siguiente = _leer_numero_basico(tokens, indice + 1, permitir_apocope=True)
    if resto is not None and resto > 0:
        return base + resto, siguiente
    return base, indice + 1


def _leer_numero_giro(tokens: list[str], indice: int) -> tuple[int | None, int]:
    token = tokens[indice]
    if token.isdigit():
        return int(token), indice + 1
    if token == "cien":
        return VALOR_CIEN, indice + 1
    if token == "mil":
        return VALOR_MIL, indice + 1
    if token == "ciento":
        valor, siguiente = _leer_centena(tokens, indice, VALOR_CIEN)
        return (valor, siguiente) if valor != VALOR_CIEN else (None, indice)
    if token in CENTENAS_PALABRA:
        return _leer_centena(tokens, indice, CENTENAS_PALABRA[token])
    return _leer_numero_basico(tokens, indice, permitir_apocope=True)


def _es_letra_con_numero(tokens: list[str], indice: int) -> bool:
    if tokens[indice] != "a" or indice + 1 >= len(tokens):
        return False
    valor, _ = _leer_numero_giro(tokens, indice + 1)
    return valor is not None


def _contiene_cantidad_negativa(texto: str) -> bool:
    descompuesto = unicodedata.normalize("NFD", texto.lower())
    sin_tildes = "".join(
        caracter for caracter in descompuesto if unicodedata.category(caracter) != "Mn"
    )
    con_menos = EXPRESION_CARACTERES_MENOS.sub(" menos ", sin_tildes)
    tokens = re.sub(r"[^a-z0-9\s]", " ", con_menos).split()
    for indice, token in enumerate(tokens[:-1]):
        if token == "menos" and _leer_numero_giro(tokens, indice + 1)[0] is not None:
            return True
    return False


def _cantidades_fuera_de_rango(tokens: list[str]) -> bool:
    cantidades = _extraer_datos_giro(tokens).cantidades
    es_giro = _menciona_giro(tokens)
    for valor in cantidades:
        if valor == 0 or valor > GRADOS_GIRO_MAXIMO:
            return True
        if es_giro and valor < GRADOS_GIRO_MINIMO:
            return True
    return False


def _motivo_bloqueo_seguridad(texto: str) -> str:
    if not texto.strip():
        return ""
    tokens = _normalizar_texto(texto).split()
    if any(token in PALABRAS_NEGACION for token in tokens):
        return "La orden contiene una negación; no se ejecuta ningún movimiento."
    if any(token in PALABRAS_NO_INMEDIATAS for token in tokens):
        return "La orden es condicional o no es inmediata; no se ejecuta."
    if "?" in texto or "¿" in texto:
        return "Parece una pregunta, no una orden directa."
    if len({token for token in tokens if token in SENTIDOS_GIRO}) > 1:
        return "La orden indica ambos sentidos; di solo izquierda o derecha."
    if _contiene_cantidad_negativa(texto) or _cantidades_fuera_de_rango(tokens):
        return "Los grados del giro deben estar entre 5 y 180."
    if _menciona_giro(tokens) and _menciona_casilla_o_deposito(tokens):
        return "La orden mezcla un giro y una casilla; indica solo una acción."
    return ""


def _procesar_token_giro(tokens: list[str], indice: int, datos: _DatosGiro) -> int:
    salto_vuelta = _consumir_vuelta(tokens, indice)
    if salto_vuelta > 0:
        datos.tiene_vuelta = True
        datos.cantidades.append(GRADOS_MEDIA_VUELTA)
        return indice + salto_vuelta
    if tokens[indice : indice + 2] == ["un", "poco"]:
        datos.es_cantidad_imprecisa = True
        return indice + 2
    token = tokens[indice]
    if token in ("poco", "algo"):
        datos.es_cantidad_imprecisa = True
        return indice + 1
    if token in SENTIDOS_GIRO:
        datos.sentidos.add(token)
        return indice + 1
    if token in PALABRAS_DECIMALES or token == "media":
        datos.tiene_decimal = True
        return indice + 1
    if token == "menos":
        datos.tiene_negativo = True
        return indice + 1
    valor, siguiente = _leer_numero_giro(tokens, indice)
    if valor is not None:
        datos.cantidades.append(valor)
        return siguiente
    if token in PALABRAS_UNIDAD_GRADO:
        datos.tiene_unidad_grado = True
        return indice + 1
    if (
        token in VERBOS_GIRO or token in PALABRAS_RELLENO_GIRO
    ) and not _es_letra_con_numero(tokens, indice):
        return indice + 1
    datos.tokens_desconocidos.append(token)
    return indice + 1


def _extraer_datos_giro(tokens: list[str]) -> _DatosGiro:
    datos = _DatosGiro()
    indice = 0
    while indice < len(tokens):
        indice = _procesar_token_giro(tokens, indice, datos)
    return datos


def _validar_datos_giro(texto: str, tokens: list[str], datos: _DatosGiro) -> str:
    if any(token in PALABRAS_NEGACION for token in tokens):
        return "La orden contiene una negación; no se ejecuta ningún giro."
    if EXPRESION_DECIMAL.search(texto) or datos.tiene_decimal:
        return "Los grados del giro deben ser un número entero, sin decimales."
    if _contiene_cantidad_negativa(texto) or datos.tiene_negativo:
        return "Los grados del giro deben estar entre 5 y 180."
    if len(datos.sentidos) > 1:
        return "La orden indica ambos sentidos; di solo izquierda o derecha."
    if len(datos.cantidades) > 1:
        return "Se han detectado varias cantidades de grados; indica solo una."
    if datos.es_cantidad_imprecisa:
        return "Falta indicar cuántos grados girar (entre 5 y 180)."
    if datos.cantidades and not (
        GRADOS_GIRO_MINIMO <= datos.cantidades[0] <= GRADOS_GIRO_MAXIMO
    ):
        return "Los grados del giro deben estar entre 5 y 180."
    if datos.tokens_desconocidos:
        return "No se ha reconocido una orden de giro válida."
    if not datos.tiene_vuelta and not datos.sentidos:
        return "Falta indicar el sentido del giro (izquierda o derecha)."
    if (
        datos.tiene_unidad_grado or EXPRESION_GRADO_SIN_NUMERO.search(texto)
    ) and not datos.cantidades:
        return "Falta indicar cuántos grados girar."
    return ""


def _grados_desde_datos_giro(datos: _DatosGiro) -> int:
    sentido = next(iter(datos.sentidos)) if datos.sentidos else "izquierda"
    magnitud = datos.cantidades[0] if datos.cantidades else GRADOS_GIRO_DEFECTO
    return SENTIDOS_GIRO[sentido] * magnitud


def _interpretar_giro(texto: str, tokens: list[str]) -> ResultadoInterpretacion:
    datos = _extraer_datos_giro(tokens)
    motivo = _validar_datos_giro(texto, tokens, datos)
    if motivo:
        return ResultadoInterpretacion(
            texto=texto.strip(), motivo=motivo, rechazada=True
        )
    return ResultadoInterpretacion(
        texto=texto.strip(),
        orden=OrdenVoz(accion="girar", grados=_grados_desde_datos_giro(datos)),
    )


def _consumir_prefijo_movimiento(tokens: list[str]) -> list[str]:
    indice = 0
    tiene_verbo = indice < len(tokens) and tokens[indice] in VERBOS_IR
    if tiene_verbo:
        indice += 1
    if indice < len(tokens) and tokens[indice] in ("a", "hacia"):
        siguiente = tokens[indice + 1] if indice + 1 < len(tokens) else ""
        if tiene_verbo or tokens[indice] == "hacia" or not _es_inicio_numero(siguiente):
            indice += 1
    if (
        indice + 1 < len(tokens)
        and tokens[indice] == "la"
        and tokens[indice + 1] == "casilla"
    ):
        indice += 2
    elif indice < len(tokens) and tokens[indice] == "casilla":
        indice += 1
    return tokens[indice:]


def _es_inicio_numero(token: str) -> bool:
    return token.isdigit() or token in NUMEROS_SIMPLES or token in DECENAS_PALABRA


def _leer_aclaracion_fonetica(
    tokens: list[str], indice: int, letra: str
) -> tuple[str | None, int, str]:
    if indice + 2 >= len(tokens) or tokens[indice + 1] != "de":
        return letra, indice + 1, ""
    palabra = tokens[indice + 2]
    if palabra not in PALABRAS_FONETICAS_NORMALIZADAS:
        return letra, indice + 1, ""
    if PALABRAS_FONETICAS_NORMALIZADAS[palabra] != letra:
        return None, indice, "La letra y la palabra de aclaración no coinciden."
    return letra, indice + 3, ""


def _leer_letra(tokens: list[str], indice: int) -> tuple[str | None, int, str]:
    if indice + 1 < len(tokens):
        par = (tokens[indice], tokens[indice + 1])
        if par in NOMBRES_LETRA_COMPUESTOS:
            return NOMBRES_LETRA_COMPUESTOS[par], indice + 2, ""
    if tokens[indice] in PALABRAS_FONETICAS_NORMALIZADAS:
        return PALABRAS_FONETICAS_NORMALIZADAS[tokens[indice]], indice + 1, ""
    letra = NOMBRES_LETRA.get(tokens[indice])
    if letra is None:
        return None, indice, ""
    return _leer_aclaracion_fonetica(tokens, indice, letra)


def _leer_numero(tokens: list[str], indice: int) -> tuple[int | None, int]:
    token = tokens[indice]
    if token.isdigit():
        valor = int(token)
        if NUMERO_CASILLA_MINIMO <= valor <= NUMERO_CASILLA_MAXIMO:
            return valor, indice + 1
        return None, indice
    return _leer_numero_basico(tokens, indice)


def _extraer_casillas(tokens: list[str]) -> _ResultadoCasillas:
    casillas: list[str] = []
    indice = 0
    while indice < len(tokens):
        coincidencia = EXPRESION_CASILLA_COMPACTA.match(tokens[indice])
        if coincidencia:
            casillas.append(
                f"{coincidencia.group(1).upper()}{int(coincidencia.group(2))}"
            )
            indice += 1
            continue
        letra, siguiente, error_letra = _leer_letra(tokens, indice)
        if error_letra:
            return _ResultadoCasillas([], error_letra, rechazada=True)
        if letra is None:
            return _ResultadoCasillas(
                [],
                "No se ha reconocido una casilla válida.",
                rechazada=bool(casillas),
            )
        if siguiente >= len(tokens):
            return _ResultadoCasillas(
                [], "Falta el número de la casilla.", rechazada=True
            )
        numero, despues = _leer_numero(tokens, siguiente)
        if numero is None:
            return _ResultadoCasillas(
                [], "Falta un número de casilla válido.", rechazada=True
            )
        casillas.append(f"{letra}{numero}")
        indice = despues
    return _ResultadoCasillas(casillas)


def _resolver_carpeta_modelo(carpeta_base: Path) -> Path | None:
    if not carpeta_base.is_dir():
        return None
    subcarpeta = carpeta_base / NOMBRE_MODELO_ESPERADO
    if subcarpeta.is_dir():
        return subcarpeta
    if (carpeta_base / "conf").is_dir() or (carpeta_base / "am").is_dir():
        return carpeta_base
    return None


def _estado_disponibilidad(estado: _EstadoReconocedorVoz) -> tuple[bool, str]:
    if estado.reconocedor_externo is not None:
        return True, ""
    try:
        import vosk  # noqa: F401
    except ImportError:
        return False, "Falta instalar vosk en el entorno Python."
    if _resolver_carpeta_modelo(estado.carpeta_modelo) is None:
        return (
            False,
            f"Falta el modelo {NOMBRE_MODELO_ESPERADO} en {estado.carpeta_modelo}.",
        )
    return True, ""


def _extraer_resultado_vosk(
    datos_cerrado: dict[str, Any], texto_libre: str
) -> ResultadoReconocimiento:
    alternativas_crudas = datos_cerrado.get("alternatives")
    if isinstance(alternativas_crudas, list) and alternativas_crudas:
        crudas = tuple(
            str(item.get("text", "")).strip()
            for item in alternativas_crudas
            if isinstance(item, dict)
        )
        incompleta = bool(crudas) and "[unk]" in crudas[0]
        textos = tuple(texto.replace("[unk]", "").strip() for texto in crudas)
        return ResultadoReconocimiento(
            texto=textos[0] if textos else "",
            texto_libre=texto_libre,
            alternativas=tuple(texto for texto in textos if texto),
            confianza=None,
            cerrada_incompleta=incompleta,
        )
    crudo = str(datos_cerrado.get("text", "")).strip()
    palabras = datos_cerrado.get("result")
    confianzas = (
        [
            float(item["conf"])
            for item in palabras
            if isinstance(item, dict) and isinstance(item.get("conf"), (int, float))
        ]
        if isinstance(palabras, list)
        else []
    )
    return ResultadoReconocimiento(
        texto=crudo.replace("[unk]", "").strip(),
        texto_libre=texto_libre,
        alternativas=(),
        confianza=min(confianzas) if confianzas else None,
        cerrada_incompleta="[unk]" in crudo,
    )


def _reconocer_con_vosk(
    estado: _EstadoReconocedorVoz, pcm: bytes, frecuencia: int
) -> ResultadoReconocimiento:
    if estado.reconocedor_externo is not None:
        return estado.reconocedor_externo(pcm, frecuencia)
    disponible, motivo = _estado_disponibilidad(estado)
    if not disponible:
        raise ErrorVoz(motivo, HTTP_NO_DISPONIBLE)
    import vosk

    if estado.modelo_cargado is None:
        vosk.SetLogLevel(-1)
        ruta_modelo = _resolver_carpeta_modelo(estado.carpeta_modelo)
        estado.modelo_cargado = vosk.Model(str(ruta_modelo))
    gramatica = json.dumps(VOCABULARIO_VOSK, ensure_ascii=False)
    cerrado = vosk.KaldiRecognizer(estado.modelo_cargado, frecuencia, gramatica)
    cerrado.SetMaxAlternatives(MAX_ALTERNATIVAS_VOSK)
    cerrado.SetWords(True)
    cerrado.AcceptWaveform(pcm)

    libre = vosk.KaldiRecognizer(estado.modelo_cargado, frecuencia)
    libre.AcceptWaveform(pcm)
    texto_libre = str(json.loads(libre.FinalResult()).get("text", "")).strip()
    return _extraer_resultado_vosk(json.loads(cerrado.FinalResult()), texto_libre)


def _analizar_alternativas(
    reconocimiento: ResultadoReconocimiento,
) -> tuple[list[str], list[int]]:
    destinos: list[str] = []
    giros: list[int] = []
    for candidato in (reconocimiento.texto, *reconocimiento.alternativas):
        orden = interpretar(candidato).orden
        if orden is None:
            continue
        if orden.accion == "ir" and orden.destino and orden.destino not in destinos:
            destinos.append(orden.destino)
        if (
            orden.accion == "girar"
            and orden.grados is not None
            and orden.grados not in giros
        ):
            giros.append(orden.grados)
    return destinos, giros


def _serializar_orden(orden: OrdenVoz | None) -> dict[str, Any] | None:
    if orden is None:
        return None
    if orden.accion == "girar" and orden.grados is not None:
        destino = orden.destino or _nombre_giro(orden.grados)
        return {
            "accion": orden.accion,
            "destino": destino,
            "grados": orden.grados,
        }
    return {"accion": orden.accion, "destino": orden.destino}


def _respuesta_orden(
    texto: str, orden: OrdenVoz | None, detalle: dict[str, Any]
) -> dict[str, Any]:
    return {
        "texto": texto,
        "orden": _serializar_orden(orden),
        "origen": detalle.get("origen", ORIGEN_REGLAS),
        "opciones": detalle.get("opciones", []),
        "motivo": detalle.get("motivo", ""),
    }


def _orden_desde_ia(accion: str, datos: dict[str, Any]) -> tuple[OrdenVoz | None, str]:
    if accion == "girar":
        grados = datos.get("grados")
        if datos.get("casilla") is None and _es_grados_giro_valido(grados):
            return OrdenVoz("girar", grados=grados), ""
        return None, "La IA no devolvió unos grados de giro válidos."
    if datos.get("grados") is not None:
        return None, "La IA devolvió campos incompatibles."
    if accion == "deposito":
        return OrdenVoz("ir", DEPOSITO_DESTINO), ""
    if accion == "parar":
        return OrdenVoz("parar"), ""
    if accion == "ir":
        casilla = str(datos.get("casilla") or "").strip().upper()
        if EXPRESION_CASILLA_CANONICA.match(casilla):
            return OrdenVoz("ir", casilla), ""
        return None, "La IA no devolvió una casilla válida."
    return None, "La IA no encontró una orden clara."


def _casillas_explicitas_en_tokens(tokens: list[str]) -> set[str]:
    encontradas: set[str] = set()
    indice = 0
    while indice < len(tokens):
        coincidencia = EXPRESION_CASILLA_COMPACTA.match(tokens[indice])
        if coincidencia:
            encontradas.add(
                f"{coincidencia.group(1).upper()}{int(coincidencia.group(2))}"
            )
            indice += 1
            continue
        letra, siguiente, error = _leer_letra(tokens, indice)
        if not error and letra is not None and siguiente < len(tokens):
            numero, despues = _leer_numero(tokens, siguiente)
            if numero is not None:
                encontradas.add(f"{letra}{numero}")
                indice = despues
                continue
        indice += 1
    return encontradas


def _letra_en_tokens_frase(tokens: list[str], letra_objetivo: str) -> bool:
    indice = 0
    while indice < len(tokens):
        coincidencia = EXPRESION_CASILLA_COMPACTA.match(tokens[indice])
        if coincidencia and coincidencia.group(1).upper() == letra_objetivo:
            return True
        letra, siguiente = _extraer_letra_en_posicion(tokens, indice)
        if letra == letra_objetivo:
            return True
        token = tokens[indice]
        if (
            token in LETRAS_AMBIGUAS_ESPANOL
            and NOMBRES_LETRA.get(token) == letra_objetivo
            and indice > 0
            and tokens[indice - 1] in INDICADORES_LETRA
        ):
            return True
        indice = siguiente
    return False


def _ir_respaldada_en_texto(texto: str, destino: str) -> bool:
    tokens = _normalizar_texto(texto).split()
    if destino == DEPOSITO_DESTINO:
        return any(token in SINONIMOS_DEPOSITO for token in tokens)
    casillas = _casillas_explicitas_en_tokens(tokens)
    if any(casilla != destino for casilla in casillas):
        return False
    if destino in casillas:
        return True
    letra_objetivo, numero_objetivo = destino[0], int(destino[1:])
    return _letra_en_tokens_frase(
        tokens, letra_objetivo
    ) and numero_objetivo in _numeros_en_texto(texto)


def _giro_respaldado_en_texto(texto: str, grados: int) -> bool:
    tokens = _normalizar_texto(texto).split()
    datos = _extraer_datos_giro(tokens)
    if (
        datos.tiene_decimal
        or datos.tiene_negativo
        or datos.es_cantidad_imprecisa
        or EXPRESION_DECIMAL.search(texto)
        or _contiene_cantidad_negativa(texto)
        or len(datos.sentidos) > 1
        or len(datos.cantidades) > 1
    ):
        return False
    sentido_esperado = "izquierda" if grados > 0 else "derecha"
    magnitud = abs(grados)
    if datos.tiene_vuelta and magnitud == GRADOS_MEDIA_VUELTA:
        return (not datos.sentidos and grados == GRADOS_MEDIA_VUELTA) or (
            sentido_esperado in datos.sentidos
        )
    if sentido_esperado not in datos.sentidos:
        return False
    return datos.cantidades == [magnitud] or (
        not datos.cantidades and magnitud == GRADOS_GIRO_DEFECTO
    )


def _orden_ia_respaldada(texto: str, orden: OrdenVoz) -> bool:
    if orden.accion == "parar":
        return True
    if orden.accion == "ir":
        return _ir_respaldada_en_texto(texto, orden.destino)
    if orden.accion == "girar" and orden.grados is not None:
        return _giro_respaldado_en_texto(texto, orden.grados)
    return False


def _normalizar_respuesta_ia(texto: str, datos: Any) -> dict[str, Any]:
    if not isinstance(datos, dict):
        return _respuesta_orden(
            texto, None, {"origen": ORIGEN_IA, "motivo": "Respuesta de IA no válida."}
        )
    accion = datos.get("accion")
    motivo = str(datos.get("motivo") or "").strip()
    if accion not in ACCIONES_IA_VALIDAS:
        return _respuesta_orden(
            texto, None, {"origen": ORIGEN_IA, "motivo": "Acción de IA no reconocida."}
        )
    orden, motivo_defecto = _orden_desde_ia(accion, datos)
    if orden is not None and not _orden_ia_respaldada(texto, orden):
        propuesta = f"ir a {orden.destino}" if orden.accion == "ir" else orden.destino
        motivo_respaldo = f"La IA propuso {propuesta} pero no lo has dicho."
        return _respuesta_orden(
            texto, None, {"origen": ORIGEN_IA, "motivo": motivo_respaldo}
        )
    return _respuesta_orden(
        texto,
        orden,
        {"origen": ORIGEN_IA, "motivo": motivo or motivo_defecto},
    )


async def _consultar_ia(
    interpretar_con_ia: Callable[[str], dict[str, Any]], texto: str
) -> dict[str, Any]:
    try:
        resultado = await asyncio.to_thread(interpretar_con_ia, texto)
    except Exception as error:  # noqa: BLE001
        motivo = (
            str(error)
            if type(error).__name__ == "ErrorInterprete" and str(error)
            else "No se pudo interpretar la orden con la IA local."
        )
        return _respuesta_orden(
            texto,
            None,
            {"origen": ORIGEN_IA, "motivo": motivo},
        )
    return _normalizar_respuesta_ia(texto, resultado)


def _contiene_negacion(texto: str) -> bool:
    return any(token in PALABRAS_NEGACION for token in _normalizar_texto(texto).split())


def _usa_palabra_fonetica(texto: str) -> bool:
    return any(
        token in PALABRAS_FONETICAS_NORMALIZADAS
        for token in _normalizar_texto(texto).split()
    )


def _numeros_en_texto(texto: str) -> list[int]:
    tokens = _normalizar_texto(texto).split()
    numeros: list[int] = []
    indice = 0
    while indice < len(tokens):
        valor, siguiente = _leer_numero(tokens, indice)
        if valor is not None:
            numeros.append(valor)
            indice = siguiente
        else:
            indice += 1
    return numeros


def _extraer_letra_en_posicion(
    tokens: list[str], indice: int
) -> tuple[str | None, int]:
    if indice + 1 < len(tokens):
        par = (tokens[indice], tokens[indice + 1])
        if par in NOMBRES_LETRA_COMPUESTOS:
            return NOMBRES_LETRA_COMPUESTOS[par], indice + 2
    token = tokens[indice]
    if token in PALABRAS_FONETICAS_NORMALIZADAS:
        return PALABRAS_FONETICAS_NORMALIZADAS[token], indice + 1
    if token in NOMBRES_LETRA and token not in LETRAS_AMBIGUAS_ESPANOL:
        return NOMBRES_LETRA[token], indice + 1
    return None, indice + 1


def _letras_en_texto_libre(texto_libre: str) -> set[str]:
    tokens = _normalizar_texto(texto_libre).split()
    letras: set[str] = set()
    indice = 0
    while indice < len(tokens):
        letra, indice = _extraer_letra_en_posicion(tokens, indice)
        if letra is not None:
            letras.add(letra)
    return letras


def _respuesta_opcion_casilla(texto_mostrar: str, destino: str) -> dict[str, Any]:
    motivo = f"¿Querías decir {destino}? Elige la opción o repite."
    return _respuesta_orden(
        texto_mostrar, None, {"opciones": [destino], "motivo": motivo}
    )


def _evaluar_casilla_fonetica_con_libre(
    texto_mostrar: str, texto_libre: str, orden_cerrada: OrdenVoz
) -> dict[str, Any]:
    destino = orden_cerrada.destino
    letra_esperada, numero_esperado = destino[0], int(destino[1:])
    if not texto_libre:
        return _respuesta_opcion_casilla(texto_mostrar, destino)
    tokens_libre = _normalizar_texto(texto_libre).split()
    if (
        _contiene_negacion(texto_libre)
        or _menciona_giro(tokens_libre)
        or interpretar(texto_libre).orden is not None
    ):
        return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})
    letras = _letras_en_texto_libre(texto_libre)
    numeros = _numeros_en_texto(texto_libre)
    if any(letra != letra_esperada for letra in letras) or any(
        numero != numero_esperado for numero in numeros
    ):
        return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})
    if numero_esperado in numeros:
        return _respuesta_orden(texto_mostrar, orden_cerrada, {})
    if letra_esperada in letras or len(tokens_libre) <= MAX_PALABRAS_LIBRE_PARCIAL:
        return _respuesta_opcion_casilla(texto_mostrar, destino)
    return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})


def _evaluar_giro_con_libre(
    reconocimiento: ResultadoReconocimiento, texto_mostrar: str, orden_cerrada: OrdenVoz
) -> dict[str, Any]:
    libre = reconocimiento.texto_libre.strip()
    incompleta = reconocimiento.cerrada_incompleta or "[unk]" in reconocimiento.texto
    if not libre:
        if incompleta:
            return _respuesta_orden(
                texto_mostrar,
                None,
                {"motivo": "No se ha entendido la orden de giro completa; repite."},
            )
        return _respuesta_orden(texto_mostrar, orden_cerrada, {})
    tokens_cerrada = _normalizar_texto(reconocimiento.texto).split()
    tokens_libre = _normalizar_texto(libre).split()
    if incompleta or len(tokens_libre) > len(tokens_cerrada):
        if interpretar(libre).orden == orden_cerrada:
            return _respuesta_orden(texto_mostrar, orden_cerrada, {})
        return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})
    datos = _extraer_datos_giro(tokens_libre)
    if _validar_datos_giro(libre, tokens_libre, datos):
        return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})
    if _grados_desde_datos_giro(datos) == orden_cerrada.grados:
        return _respuesta_orden(texto_mostrar, orden_cerrada, {})
    return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})


def _evaluar_orden_principal(
    reconocimiento: ResultadoReconocimiento, texto_mostrar: str, orden_cerrada: OrdenVoz
) -> dict[str, Any]:
    libre = reconocimiento.texto_libre.strip()
    if orden_cerrada.accion == "girar":
        return _evaluar_giro_con_libre(reconocimiento, texto_mostrar, orden_cerrada)
    if libre and interpretar(libre).orden == orden_cerrada:
        return _respuesta_orden(texto_mostrar, orden_cerrada, {})
    es_casilla = (
        orden_cerrada.accion == "ir"
        and orden_cerrada.destino != DEPOSITO_DESTINO
        and EXPRESION_CASILLA_CANONICA.match(orden_cerrada.destino) is not None
    )
    if es_casilla and _usa_palabra_fonetica(reconocimiento.texto):
        return _evaluar_casilla_fonetica_con_libre(texto_mostrar, libre, orden_cerrada)
    if _hay_contradiccion(reconocimiento, orden_cerrada):
        return _respuesta_orden(texto_mostrar, None, {"motivo": MOTIVO_CONTRADICCION})
    return _respuesta_orden(texto_mostrar, orden_cerrada, {})


def _evaluar_ambiguedad_reconocimiento(
    reconocimiento: ResultadoReconocimiento, texto_mostrar: str
) -> dict[str, Any] | None:
    destinos, giros = _analizar_alternativas(reconocimiento)
    libre = reconocimiento.texto_libre.strip()
    orden_libre = interpretar(libre).orden if libre else None
    tiene_destino = bool(destinos) or (
        orden_libre is not None and orden_libre.accion == "ir"
    )
    tiene_giro = bool(giros) or (
        orden_libre is not None and orden_libre.accion == "girar"
    )
    if tiene_destino and tiene_giro:
        motivo = "Las alternativas mezclan un giro y un destino; repite la orden."
        return _respuesta_orden(texto_mostrar, None, {"motivo": motivo})
    if len(destinos) > 1:
        motivo = (
            "Se han oído letras parecidas. Elige una opción o repite (ej. «G de gato»)."
        )
        return _respuesta_orden(
            texto_mostrar, None, {"opciones": destinos, "motivo": motivo}
        )
    if len(giros) > 1:
        motivo = "Se han oído giros distintos; repite indicando sentido y grados."
        return _respuesta_orden(texto_mostrar, None, {"motivo": motivo})
    confianza_baja = (
        reconocimiento.confianza is not None
        and reconocimiento.confianza < UMBRAL_CONFIANZA_MINIMA
    )
    if confianza_baja and destinos:
        motivo = "Confianza baja al reconocer la orden. Elige la opción o repite."
        return _respuesta_orden(
            texto_mostrar, None, {"opciones": destinos, "motivo": motivo}
        )
    if confianza_baja and giros:
        motivo = "Confianza baja al reconocer el giro; repite la orden."
        return _respuesta_orden(texto_mostrar, None, {"motivo": motivo})
    return None


def _interpretar_casilla(texto: str, tokens: list[str]) -> ResultadoInterpretacion:
    restantes = _consumir_prefijo_movimiento(tokens)
    if not restantes:
        return ResultadoInterpretacion(
            texto=texto.strip(), motivo="Falta la casilla de destino.", rechazada=True
        )
    resultado = _extraer_casillas(restantes)
    if resultado.motivo:
        return ResultadoInterpretacion(
            texto=texto.strip(),
            motivo=resultado.motivo,
            rechazada=resultado.rechazada,
        )
    if len(resultado.casillas) != 1:
        return ResultadoInterpretacion(
            texto=texto.strip(),
            motivo="Se han detectado varias casillas; di solo una.",
            rechazada=True,
        )
    return ResultadoInterpretacion(
        texto=texto.strip(), orden=OrdenVoz(accion="ir", destino=resultado.casillas[0])
    )


def _hay_contradiccion(
    reconocimiento: ResultadoReconocimiento, orden_cerrada: OrdenVoz
) -> bool:
    libre = reconocimiento.texto_libre.strip()
    if not libre:
        return False
    if _contiene_negacion(libre):
        return True
    return interpretar(libre).orden != orden_cerrada


def _bloqueo_en_candidatos(reconocimiento: ResultadoReconocimiento) -> str:
    candidatos = (
        reconocimiento.texto,
        reconocimiento.texto_libre,
        *reconocimiento.alternativas,
    )
    for candidato in candidatos:
        motivo = _motivo_bloqueo_seguridad(candidato)
        if motivo:
            return motivo
    for alternativa in reconocimiento.alternativas:
        interpretada = interpretar(alternativa)
        if interpretada.rechazada:
            return interpretada.motivo or MOTIVO_CONTRADICCION
    return ""


def _puede_consultar_ia_sin_orden(
    reconocimiento: ResultadoReconocimiento, principal: ResultadoInterpretacion
) -> bool:
    confianza_baja = (
        reconocimiento.confianza is not None
        and reconocimiento.confianza < UMBRAL_CONFIANZA_MINIMA
    )
    libre = reconocimiento.texto_libre.strip()
    libre_rechazada = bool(libre) and interpretar(libre).rechazada
    destinos, giros = _analizar_alternativas(reconocimiento)
    if destinos or giros:
        return False
    return not principal.rechazada and not libre_rechazada and not confianza_baja


def _evaluar_reconocimiento_interno(
    reconocimiento: ResultadoReconocimiento,
) -> tuple[dict[str, Any], bool]:
    texto_mostrar = reconocimiento.texto_libre.strip() or reconocimiento.texto.strip()
    candidatos = (
        reconocimiento.texto,
        reconocimiento.texto_libre,
        *reconocimiento.alternativas,
    )
    if any(_contiene_palabra_parada(candidato) for candidato in candidatos):
        interpretado = interpretar(texto_mostrar)
        respuesta = _respuesta_orden(
            texto_mostrar, OrdenVoz("parar"), {"motivo": interpretado.motivo}
        )
        return respuesta, False
    bloqueo = _bloqueo_en_candidatos(reconocimiento)
    if bloqueo:
        return _respuesta_orden(texto_mostrar, None, {"motivo": bloqueo}), False
    ambiguo = _evaluar_ambiguedad_reconocimiento(reconocimiento, texto_mostrar)
    if ambiguo is not None:
        return ambiguo, False
    principal = interpretar(reconocimiento.texto)
    if principal.orden is None:
        respuesta = _respuesta_orden(texto_mostrar, None, {"motivo": principal.motivo})
        return respuesta, _puede_consultar_ia_sin_orden(reconocimiento, principal)
    return (
        _evaluar_orden_principal(reconocimiento, texto_mostrar, principal.orden),
        False,
    )


async def _resolver_con_ia_o_reglas(
    reconocimiento: ResultadoReconocimiento,
    interpretar_con_ia: Callable[[str], dict[str, Any]] | None,
) -> dict[str, Any]:
    texto_mostrar = reconocimiento.texto_libre.strip() or reconocimiento.texto.strip()
    resultado_reglas, puede_consultar_ia = _evaluar_reconocimiento_interno(
        reconocimiento
    )
    if not puede_consultar_ia or interpretar_con_ia is None or not texto_mostrar:
        return resultado_reglas
    return await _consultar_ia(interpretar_con_ia, texto_mostrar)


def _validar_frecuencia_peticion(peticion: Request) -> int:
    bruto = peticion.query_params.get("hz", "")
    if not bruto.isdigit():
        raise ErrorVoz("Indica una frecuencia de audio válida en hz.")
    frecuencia = int(bruto)
    if not FRECUENCIA_MINIMA_HZ <= frecuencia <= FRECUENCIA_MAXIMA_HZ:
        raise ErrorVoz("Frecuencia de audio fuera de rango permitido.")
    return frecuencia


async def _leer_audio_acotado(peticion: Request, frecuencia: int) -> bytes:
    longitud = peticion.headers.get("content-length")
    if longitud and longitud.isdigit() and int(longitud) > MAX_BYTES_AUDIO:
        raise ErrorVoz(
            "El audio supera el tamaño máximo permitido.",
            HTTP_CARGA_DEMASIADO_GRANDE,
        )
    acumulado = bytearray()
    async for trozo in peticion.stream():
        acumulado.extend(trozo)
        if len(acumulado) > MAX_BYTES_AUDIO:
            raise ErrorVoz(
                "El audio supera el tamaño máximo permitido.",
                HTTP_CARGA_DEMASIADO_GRANDE,
            )
    if not acumulado:
        raise ErrorVoz("No se recibió audio.")
    if len(acumulado) % BYTES_POR_MUESTRA_PCM16 != 0:
        raise ErrorVoz("El audio PCM de 16 bits está incompleto.")
    maximo_duracion = int(
        frecuencia * BYTES_POR_MUESTRA_PCM16 * MAX_DURACION_AUDIO_SEGUNDOS
    )
    if len(acumulado) > maximo_duracion:
        raise ErrorVoz(
            "El audio supera la duración máxima permitida.",
            HTTP_CARGA_DEMASIADO_GRANDE,
        )
    return bytes(acumulado)


async def _leer_texto_escrito(peticion: Request) -> str:
    try:
        datos = await peticion.json()
    except Exception as error:
        raise ErrorVoz("Cuerpo JSON inválido.") from error
    if not isinstance(datos, dict) or not isinstance(datos.get("texto"), str):
        raise ErrorVoz("Indica el campo texto.")
    texto = datos["texto"].strip()
    if len(texto) > MAX_LONGITUD_TEXTO_ORDEN:
        raise ErrorVoz("El texto de la orden es demasiado largo.")
    return texto


async def _ruta_estado(peticion: Request, contexto: _ContextoVoz) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    disponible, motivo = _estado_disponibilidad(contexto.estado)
    return JSONResponse(
        {
            "disponible": disponible,
            "motivo": motivo,
            "ia_activa": contexto.estado.interpretar_con_ia is not None,
            "palabras_foneticas": [
                {"letra": letra, "palabra": palabra}
                for palabra, letra in sorted(
                    PALABRAS_FONETICAS.items(), key=lambda par: par[1]
                )
            ],
        },
        status_code=HTTP_OK,
    )


async def _ruta_reconocer(peticion: Request, contexto: _ContextoVoz) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    if contexto.estado.bloqueo.locked():
        return JSONResponse(
            {"error": "Ya hay un reconocimiento de voz en curso."},
            status_code=HTTP_CONFLICTO,
        )
    async with contexto.estado.bloqueo:
        try:
            frecuencia = _validar_frecuencia_peticion(peticion)
            pcm = await _leer_audio_acotado(peticion, frecuencia)
            reconocimiento = await asyncio.to_thread(
                _reconocer_con_vosk, contexto.estado, pcm, frecuencia
            )
        except ErrorVoz as fallo:
            return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    respuesta = await _resolver_con_ia_o_reglas(
        reconocimiento, contexto.estado.interpretar_con_ia
    )
    return JSONResponse(respuesta, status_code=HTTP_OK)


async def _ruta_interpretar_texto(
    peticion: Request, contexto: _ContextoVoz
) -> JSONResponse:
    error = contexto.validar_peticion(peticion)
    if error is not None:
        return error
    try:
        texto = await _leer_texto_escrito(peticion)
    except ErrorVoz as fallo:
        return JSONResponse({"error": str(fallo)}, status_code=fallo.codigo_http)
    reconocimiento = ResultadoReconocimiento(texto=texto, texto_libre=texto)
    respuesta = await _resolver_con_ia_o_reglas(
        reconocimiento, contexto.estado.interpretar_con_ia
    )
    return JSONResponse(respuesta, status_code=HTTP_OK)


# --- API pública ---


def interpretar(texto: str) -> ResultadoInterpretacion:
    """Interpreta una transcripción en una orden de voz o devuelve un motivo."""
    normalizado = _normalizar_texto(texto)
    if not normalizado:
        return ResultadoInterpretacion(
            texto=texto.strip(), motivo="No se ha reconocido ninguna orden."
        )
    tokens = normalizado.split()
    if any(token in PALABRAS_PARADA for token in tokens):
        motivo = (
            ""
            if _es_orden_parada_pura(tokens)
            else "Se ha interpretado como parada por seguridad. Para ir a una casilla escribe «ve a G11»."
        )
        return ResultadoInterpretacion(
            texto=texto.strip(), orden=OrdenVoz(accion="parar"), motivo=motivo
        )
    bloqueo = _motivo_bloqueo_seguridad(texto)
    if bloqueo:
        return ResultadoInterpretacion(
            texto=texto.strip(), motivo=bloqueo, rechazada=True
        )
    if _es_orden_deposito(tokens):
        return ResultadoInterpretacion(
            texto=texto.strip(), orden=OrdenVoz(accion="ir", destino=DEPOSITO_DESTINO)
        )
    if "deposito" in tokens:
        return ResultadoInterpretacion(
            texto=texto.strip(),
            motivo="La orden menciona más de un destino o es ambigua.",
            rechazada=True,
        )
    if _es_intento_giro(tokens):
        return _interpretar_giro(texto, tokens)
    return _interpretar_casilla(texto, tokens)


def evaluar_reconocimiento(reconocimiento: ResultadoReconocimiento) -> dict[str, Any]:
    """Evalúa las transcripciones cerrada y libre según reglas locales sin llamar a la IA."""
    return _evaluar_reconocimiento_interno(reconocimiento)[0]


def construir_rutas_voz(
    validar_peticion: Callable[[Request], JSONResponse | None],
    interpretar_con_ia: Callable[[str], dict[str, Any]] | None = None,
    configuracion: ConfiguracionVoz | None = None,
) -> list[Route]:
    """Devuelve las rutas Starlette para reconocimiento de voz local y texto."""
    estado = _EstadoReconocedorVoz(
        configuracion or ConfiguracionVoz(),
        interpretar_con_ia,
    )
    contexto = _ContextoVoz(validar_peticion=validar_peticion, estado=estado)
    return [
        Route(
            "/api/voz/estado",
            partial(_ruta_estado, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/voz/reconocer",
            partial(_ruta_reconocer, contexto=contexto),
            methods=["POST"],
        ),
        Route(
            "/api/voz/interpretar",
            partial(_ruta_interpretar_texto, contexto=contexto),
            methods=["POST"],
        ),
    ]
