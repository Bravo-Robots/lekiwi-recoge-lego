"""Reconocimiento de voz local (Vosk), parada prioritaria, IA-primero y respaldo sin IA."""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from plan_ordenes import (
    DEPOSITO_DESTINO,
    GIRO_MAXIMO,
    GIRO_MINIMO,
    resumen_plan,
    validar_plan,
)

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
MAX_TOKENS_LIBRE_AMBIGUO = 4

NUMERO_CASILLA_MINIMO = 1
NUMERO_CASILLA_MAXIMO = 99
GIRO_DEFECTO = 90
GIRO_MEDIA_VUELTA = 180
VALOR_CIEN = 100

HTTP_OK = 200
HTTP_PETICION_INVALIDA = 400
HTTP_CONFLICTO = 409
HTTP_CARGA_DEMASIADO_GRANDE = 413
HTTP_NO_DISPONIBLE = 503

ORIGEN_REGLAS = "reglas"
ORIGEN_IA = "ia"

AVISO_SIN_IA = "Sin IA: solo entiendo órdenes simples."

PALABRAS_PARADA = frozenset(
    {"para", "parar", "parate", "detente", "stop", "alto", "quieto", "frena"}
)
CORTESIA_PARADA = frozenset({"ya", "ahora", "por", "favor"})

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
    "un": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
}

VERBOS_IR = frozenset({"ve", "ir", "muevete", "muevelo", "llevalo", "mueve", "vete"})
PREFIJOS_DEPOSITO = VERBOS_IR | frozenset({"a", "al", "hacia", "el"})
VERBOS_GIRO = frozenset({"gira", "girar", "girate", "rota", "rotar", "rotate"})
SENTIDOS_GIRO = {"izquierda": 1, "derecha": -1}
PALABRAS_UNIDAD_GRADO = frozenset({"grado", "grados"})
PALABRAS_RELLENO_GIRO = frozenset(
    {"el", "la", "robot", "base", "a", "hacia", "por", "favor", "da", "dar", "dale"}
)

EXPRESION_CASILLA_COMPACTA = re.compile(r"^([a-z])([1-9][0-9]?)$")
EXPRESION_AFIRMACION_SI = re.compile(r"(?:^\s*si\s*,|(?<!\w)sí(?!\w))")
EXPRESION_DECIMAL = re.compile(r"(?:\d+[.,/]\d+|(?<!\w)[.,]\d+|[¼½¾])")
EXPRESION_MENOS = re.compile(r"[-−－–—]\s*\d")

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
        en_movimiento: Callable[[], bool] | None = None,
    ) -> None:
        self.carpeta_modelo = configuracion.carpeta_modelo
        self.reconocedor_externo = configuracion.reconocedor
        self.interpretar_con_ia = interpretar_con_ia
        self.en_movimiento = en_movimiento
        self.modelo_cargado: Any = None
        self.bloqueo = asyncio.Lock()


@dataclass(frozen=True)
class _ContextoVoz:
    validar_peticion: Callable[[Request], JSONResponse | None]
    estado: _EstadoReconocedorVoz


# --- Internas ---


def _normalizar(texto: str) -> str:
    sin_unk = unicodedata.normalize("NFC", texto.replace("[unk]", " ").strip().lower())
    sin_si = EXPRESION_AFIRMACION_SI.sub(" ", sin_unk)
    descompuesto = unicodedata.normalize("NFD", sin_si)
    sin_tildes = "".join(
        caracter for caracter in descompuesto if unicodedata.category(caracter) != "Mn"
    )
    limpio = re.sub(r"[^a-z0-9\s]", " ", sin_tildes)
    return re.sub(r"\s+", " ", limpio).strip()


PALABRAS_FONETICAS_NORMALIZADAS = {
    _normalizar(palabra): letra for palabra, letra in PALABRAS_FONETICAS.items()
}


def _construir_vocabulario_vosk() -> list[str]:
    palabras = set(PALABRAS_BASE_VOSK)
    palabras.update(NOMBRES_LETRA)
    palabras.update(PALABRAS_FONETICAS)
    palabras.update(NUMEROS_SIMPLES)
    palabras.update(DECENAS_PALABRA)
    return [*sorted(palabras), "[unk]"]


VOCABULARIO_VOSK = _construir_vocabulario_vosk()


def _contiene_parada(texto: str) -> bool:
    return any(token in PALABRAS_PARADA for token in _normalizar(texto).split())


def _es_parada_pura(tokens: list[str]) -> bool:
    return any(token in PALABRAS_PARADA for token in tokens) and all(
        token in PALABRAS_PARADA or token in CORTESIA_PARADA for token in tokens
    )


def _respuesta(
    texto: str, orden: dict[str, Any] | None, detalle: dict[str, Any] | None = None
) -> dict[str, Any]:
    extra = detalle or {}
    return {
        "texto": texto,
        "orden": orden,
        "opciones": extra.get("opciones", []),
        "motivo": extra.get("motivo", ""),
        "origen": extra.get("origen", ORIGEN_REGLAS),
    }


def _orden_plan(pasos: list[dict[str, Any]]) -> dict[str, Any]:
    return {"accion": "plan", "pasos": pasos, "resumen": resumen_plan(pasos)}


def _leer_numero_respaldo(tokens: list[str], indice: int) -> tuple[int | None, int]:
    token = tokens[indice]
    if token.isdigit():
        return int(token), indice + 1
    if token == "cien":
        return VALOR_CIEN, indice + 1
    if token == "ciento" and indice + 1 < len(tokens):
        resto, siguiente = _leer_numero_respaldo(tokens, indice + 1)
        return (VALOR_CIEN + resto, siguiente) if resto else (None, indice)
    simples = {**NUMEROS_SIMPLES, "un": 1, "veintiun": 21}
    if token in simples:
        return simples[token], indice + 1
    if token not in DECENAS_PALABRA:
        return None, indice
    decena = DECENAS_PALABRA[token]
    if (
        indice + 2 < len(tokens)
        and tokens[indice + 1] == "y"
        and tokens[indice + 2] in UNIDADES_PALABRA
    ):
        return decena + UNIDADES_PALABRA[tokens[indice + 2]], indice + 3
    return decena, indice + 1


def _leer_letra_respaldo(tokens: list[str], indice: int) -> tuple[str | None, int]:
    if indice + 1 < len(tokens):
        par = (tokens[indice], tokens[indice + 1])
        if par in NOMBRES_LETRA_COMPUESTOS:
            return NOMBRES_LETRA_COMPUESTOS[par], indice + 2
    token = tokens[indice]
    if token in PALABRAS_FONETICAS_NORMALIZADAS:
        return PALABRAS_FONETICAS_NORMALIZADAS[token], indice + 1
    letra = NOMBRES_LETRA.get(token)
    if letra is None:
        return None, indice
    if (
        indice + 2 < len(tokens)
        and tokens[indice + 1] == "de"
        and PALABRAS_FONETICAS_NORMALIZADAS.get(tokens[indice + 2]) == letra
    ):
        return letra, indice + 3
    return letra, indice + 1


def _consumir_prefijo_ir(tokens: list[str]) -> list[str]:
    indice = 0
    tiene_verbo = indice < len(tokens) and tokens[indice] in VERBOS_IR
    if tiene_verbo:
        indice += 1
    if indice < len(tokens) and tokens[indice] in ("a", "hacia"):
        siguiente = tokens[indice + 1] if indice + 1 < len(tokens) else ""
        es_numero = (
            siguiente.isdigit()
            or siguiente in NUMEROS_SIMPLES
            or siguiente in DECENAS_PALABRA
        )
        if tiene_verbo or tokens[indice] == "hacia" or not es_numero:
            indice += 1
    if tokens[indice : indice + 2] == ["la", "casilla"]:
        indice += 2
    elif indice < len(tokens) and tokens[indice] == "casilla":
        indice += 1
    return tokens[indice:]


def _paso_ir_simple(tokens: list[str]) -> dict[str, Any] | None:
    if "deposito" in tokens and all(
        token == "deposito" or token in PREFIJOS_DEPOSITO for token in tokens
    ):
        return {"accion": "ir", "casilla": DEPOSITO_DESTINO}
    restantes = _consumir_prefijo_ir(tokens)
    if not restantes:
        return None
    compacta = EXPRESION_CASILLA_COMPACTA.match(restantes[0])
    if compacta and len(restantes) == 1:
        return {
            "accion": "ir",
            "casilla": f"{compacta.group(1).upper()}{int(compacta.group(2))}",
        }
    letra, siguiente = _leer_letra_respaldo(restantes, 0)
    if letra is None or siguiente >= len(restantes):
        return None
    numero, despues = _leer_numero_respaldo(restantes, siguiente)
    if (
        numero is None
        or despues != len(restantes)
        or not NUMERO_CASILLA_MINIMO <= numero <= NUMERO_CASILLA_MAXIMO
    ):
        return None
    return {"accion": "ir", "casilla": f"{letra}{numero}"}


def _consumir_vuelta(tokens: list[str], indice: int) -> int:
    if tokens[indice : indice + 2] == ["media", "vuelta"]:
        return 2
    if tokens[indice : indice + 3] in (
        ["date", "la", "vuelta"],
        ["da", "la", "vuelta"],
    ):
        return 3
    return 0


def _paso_girar_simple(texto: str, tokens: list[str]) -> dict[str, Any] | None:
    if EXPRESION_DECIMAL.search(texto) or EXPRESION_MENOS.search(texto):
        return None
    sentidos: set[str] = set()
    cantidades: list[int] = []
    tiene_verbo = False
    tiene_vuelta = False
    indice = 0
    while indice < len(tokens):
        salto = _consumir_vuelta(tokens, indice)
        if salto:
            tiene_vuelta = True
            cantidades.append(GIRO_MEDIA_VUELTA)
            indice += salto
            continue
        token = tokens[indice]
        if token in VERBOS_GIRO:
            tiene_verbo = True
            indice += 1
            continue
        if token in SENTIDOS_GIRO:
            sentidos.add(token)
            indice += 1
            continue
        if token in PALABRAS_UNIDAD_GRADO or token in PALABRAS_RELLENO_GIRO:
            indice += 1
            continue
        valor, siguiente = _leer_numero_respaldo(tokens, indice)
        if valor is None:
            return None
        cantidades.append(valor)
        indice = siguiente
    if not (tiene_verbo or tiene_vuelta) or len(sentidos) > 1 or len(cantidades) > 1:
        return None
    if not tiene_vuelta and not sentidos:
        return None
    magnitud = cantidades[0] if cantidades else GIRO_DEFECTO
    if not GIRO_MINIMO <= magnitud <= GIRO_MAXIMO:
        return None
    sentido = next(iter(sentidos)) if sentidos else "izquierda"
    return {"accion": "girar", "grados": SENTIDOS_GIRO[sentido] * magnitud}


def _paso_simple(texto: str) -> dict[str, Any] | None:
    limpio = _normalizar(texto)
    if not limpio:
        return None
    tokens = limpio.split()
    paso = _paso_ir_simple(tokens)
    return paso if paso is not None else _paso_girar_simple(texto, tokens)


def _destinos_en_alternativas(reconocimiento: ResultadoReconocimiento) -> list[str]:
    destinos: list[str] = []
    for candidato in (reconocimiento.texto, *reconocimiento.alternativas):
        paso = _paso_simple(candidato)
        if paso and paso["accion"] == "ir" and paso["casilla"] not in destinos:
            destinos.append(paso["casilla"])
    return destinos


def _libre_confirma_numero(texto_libre: str, numero_esperado: int) -> bool:
    tokens = _normalizar(texto_libre).split()
    if not tokens or len(tokens) > 2:
        return False
    valor, siguiente = _leer_numero_respaldo(tokens, 0)
    return valor == numero_esperado and siguiente == len(tokens)


def _usa_fonetica(texto: str) -> bool:
    return any(
        token in PALABRAS_FONETICAS_NORMALIZADAS for token in _normalizar(texto).split()
    )


def _esta_en_movimiento(en_movimiento: Callable[[], bool] | None) -> bool:
    if en_movimiento is None:
        return True
    try:
        return bool(en_movimiento())
    except Exception:  # noqa: BLE001
        return True


def _es_parada_en_reposo(texto: str) -> bool:
    tokens = _normalizar(texto).split()
    if not tokens:
        return False
    return _es_parada_pura(tokens) or tokens[0] in PALABRAS_PARADA


def _detectar_parada(
    reconocimiento: ResultadoReconocimiento, moviendo: bool = True
) -> dict[str, Any] | None:
    texto_mostrar = reconocimiento.texto_libre.strip() or reconocimiento.texto.strip()
    if moviendo:
        candidatos = (
            reconocimiento.texto,
            reconocimiento.texto_libre,
            *reconocimiento.alternativas,
        )
        if any(_contiene_parada(candidato) for candidato in candidatos):
            return _respuesta(texto_mostrar, {"accion": "parar"})
        return None
    if _es_parada_en_reposo(texto_mostrar):
        return _respuesta(texto_mostrar, {"accion": "parar"})
    return None


def _aviso_sin_ia(detalle_ia: str = "") -> str:
    limpio = detalle_ia.strip()
    if not limpio or limpio == AVISO_SIN_IA:
        return AVISO_SIN_IA
    return f"{AVISO_SIN_IA} ({limpio})"


def _evaluar_respaldo_sin_ia(
    reconocimiento: ResultadoReconocimiento,
    detalle_ia: str = "",
    moviendo: bool = True,
) -> dict[str, Any]:
    texto_mostrar = reconocimiento.texto_libre.strip() or reconocimiento.texto.strip()
    if not texto_mostrar:
        return _respuesta("", None, {"motivo": "No se ha reconocido ninguna orden."})
    parada = _detectar_parada(reconocimiento, moviendo)
    if parada is not None:
        return parada
    aviso = _aviso_sin_ia(detalle_ia)

    libre = reconocimiento.texto_libre.strip()
    destinos = _destinos_en_alternativas(reconocimiento)
    libre_corta = (
        not libre
        or _paso_simple(libre) is not None
        or len(_normalizar(libre).split()) <= MAX_TOKENS_LIBRE_AMBIGUO
    )
    if len(destinos) > 1 and libre_corta:
        return _respuesta(
            texto_mostrar,
            None,
            {
                "opciones": destinos,
                "motivo": f"{aviso} Se han oído letras parecidas; elige una opción.",
            },
        )
    confianza_baja = (
        reconocimiento.confianza is not None
        and reconocimiento.confianza < UMBRAL_CONFIANZA_MINIMA
    )
    if confianza_baja and destinos and libre_corta:
        return _respuesta(
            texto_mostrar,
            None,
            {
                "opciones": destinos,
                "motivo": f"{aviso} Confianza baja; elige la opción o repite.",
            },
        )
    if libre:
        paso_libre = _paso_simple(libre)
        if paso_libre is not None:
            return _respuesta(
                texto_mostrar, _orden_plan([paso_libre]), {"motivo": aviso}
            )
    cerrada_ok = (
        not reconocimiento.cerrada_incompleta and "[unk]" not in reconocimiento.texto
    )
    paso_cerrado = _paso_simple(reconocimiento.texto) if cerrada_ok else None
    if paso_cerrado is not None:
        if not libre:
            if paso_cerrado["accion"] == "ir" and _usa_fonetica(reconocimiento.texto):
                casilla = paso_cerrado["casilla"]
                return _respuesta(
                    texto_mostrar,
                    None,
                    {
                        "opciones": [casilla],
                        "motivo": f"{aviso} ¿Querías decir {casilla}?",
                    },
                )
            return _respuesta(
                texto_mostrar, _orden_plan([paso_cerrado]), {"motivo": aviso}
            )
        if (
            paso_cerrado["accion"] == "ir"
            and paso_cerrado["casilla"] != DEPOSITO_DESTINO
            and _usa_fonetica(reconocimiento.texto)
            and _libre_confirma_numero(libre, int(paso_cerrado["casilla"][1:]))
        ):
            return _respuesta(
                texto_mostrar, _orden_plan([paso_cerrado]), {"motivo": aviso}
            )
    return _respuesta(texto_mostrar, None, {"motivo": aviso})


def _construir_consulta_ia(
    reconocimiento: ResultadoReconocimiento, es_voz: bool
) -> str:
    libre = reconocimiento.texto_libre.strip()
    cerrada = reconocimiento.texto.strip()
    principal = libre or cerrada
    if not es_voz:
        return principal
    pistas: list[str] = []
    if cerrada and cerrada != principal:
        pistas.append(f"Vosk cerrada: {cerrada}")
    alternativas_distintas = [
        alt.strip()
        for alt in reconocimiento.alternativas
        if alt.strip() and alt.strip() not in (principal, cerrada)
    ]
    if alternativas_distintas:
        pistas.append(f"alternativas: {'; '.join(alternativas_distintas)}")
    if not pistas:
        return principal
    return f"{principal}\n[{' | '.join(pistas)}]"


def _normalizar_respuesta_ia(texto_mostrar: str, datos: Any) -> dict[str, Any]:
    if not isinstance(datos, dict):
        return _respuesta(
            texto_mostrar,
            None,
            {"origen": ORIGEN_IA, "motivo": "Respuesta de IA no válida."},
        )
    accion = datos.get("accion")
    motivo = str(datos.get("motivo") or "").strip()
    if accion == "parar":
        return _respuesta(texto_mostrar, {"accion": "parar"}, {"origen": ORIGEN_IA})
    if accion == "ninguna":
        return _respuesta(
            texto_mostrar,
            None,
            {
                "origen": ORIGEN_IA,
                "motivo": motivo or "La IA no ha encontrado una orden clara.",
            },
        )
    pasos_crudos = datos.get("pasos")
    if not isinstance(pasos_crudos, list):
        return _respuesta(
            texto_mostrar,
            None,
            {"origen": ORIGEN_IA, "motivo": motivo or "Respuesta de IA no válida."},
        )
    try:
        pasos = validar_plan(pasos_crudos)
    except ValueError as error:
        return _respuesta(
            texto_mostrar, None, {"origen": ORIGEN_IA, "motivo": str(error)}
        )
    return _respuesta(texto_mostrar, _orden_plan(pasos), {"origen": ORIGEN_IA})


async def _resolver_orden(
    reconocimiento: ResultadoReconocimiento,
    interpretar_con_ia: Callable[[str], dict[str, Any]] | None,
    es_voz: bool,
    en_movimiento: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    texto_mostrar = reconocimiento.texto_libre.strip() or reconocimiento.texto.strip()
    if not texto_mostrar:
        return _respuesta("", None, {"motivo": "No se ha reconocido ninguna orden."})
    moviendo = _esta_en_movimiento(en_movimiento)
    parada = _detectar_parada(reconocimiento, moviendo)
    if parada is not None:
        return parada
    if interpretar_con_ia is None:
        return _evaluar_respaldo_sin_ia(reconocimiento, moviendo=moviendo)
    consulta = _construir_consulta_ia(reconocimiento, es_voz)
    try:
        resultado = await asyncio.to_thread(interpretar_con_ia, consulta)
    except Exception as error:  # noqa: BLE001
        detalle = (
            str(error).strip() if type(error).__name__ == "ErrorInterprete" else ""
        )
        return _evaluar_respaldo_sin_ia(
            reconocimiento, detalle_ia=detalle, moviendo=moviendo
        )
    return _normalizar_respuesta_ia(texto_mostrar, resultado)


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
    respuesta = await _resolver_orden(
        reconocimiento,
        contexto.estado.interpretar_con_ia,
        es_voz=True,
        en_movimiento=contexto.estado.en_movimiento,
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
    respuesta = await _resolver_orden(
        reconocimiento,
        contexto.estado.interpretar_con_ia,
        es_voz=False,
        en_movimiento=contexto.estado.en_movimiento,
    )
    return JSONResponse(respuesta, status_code=HTTP_OK)


# --- API pública ---


def evaluar_reconocimiento(reconocimiento: ResultadoReconocimiento) -> dict[str, Any]:
    """Evalúa un reconocimiento con las reglas simples de respaldo (sin IA)."""
    return _evaluar_respaldo_sin_ia(reconocimiento)


def construir_rutas_voz(
    validar_peticion: Callable[[Request], JSONResponse | None],
    interpretar_con_ia: Callable[[str], dict[str, Any]] | None = None,
    configuracion: ConfiguracionVoz | None = None,
    en_movimiento: Callable[[], bool] | None = None,
) -> list[Route]:
    """Devuelve las rutas Starlette para reconocimiento de voz local y texto."""
    estado = _EstadoReconocedorVoz(
        configuracion or ConfiguracionVoz(),
        interpretar_con_ia,
        en_movimiento=en_movimiento,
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
