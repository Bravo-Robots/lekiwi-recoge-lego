"""Esquema, validación de datos y resumen en español para planes de órdenes."""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

# --- Constantes ---

MIN_PASOS_PLAN = 1
MAX_PASOS_PLAN = 10

DEPOSITO_DESTINO = "Depósito"
GIRO_MINIMO = 5
GIRO_MAXIMO = 180
RUMBO_MINIMO = 0
RUMBO_MAXIMO = 359
RECORRIDO_MINIMO_CM = 5
RECORRIDO_MAXIMO_CM = 100
VELOCIDAD_MINIMA_CM_S = 5
VELOCIDAD_MAXIMA_CM_S = 15
ESPERA_MINIMA_S = 1
ESPERA_MAXIMA_S = 60

EXPRESION_CASILLA_CANONICA = re.compile(r"^[A-Z][1-9][0-9]?$")

ACCIONES_PLAN = frozenset(
    {
        "ir",
        "girar",
        "orientar",
        "mirar",
        "mover",
        "volver",
        "inicio",
        "guardar_inicio",
        "velocidad",
        "esperar",
    }
)
CLAVES_IR = frozenset({"accion", "casilla", "giro", "rumbo"})
CLAVES_GIRAR = frozenset({"accion", "grados"})
CLAVES_ORIENTAR = frozenset({"accion", "rumbo"})
CLAVES_MIRAR = frozenset({"accion", "casilla"})
CLAVES_MOVER = frozenset({"accion", "avance_cm", "lateral_cm"})
CLAVES_VELOCIDAD = frozenset({"accion", "cm_s"})
CLAVES_ESPERAR = frozenset({"accion", "segundos"})


# --- Internas ---


def _sin_tildes(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", texto.lower())
    return "".join(
        caracter for caracter in descompuesto if unicodedata.category(caracter) != "Mn"
    )


def _es_entero_estricto(valor: Any) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


def _exigir_claves(paso: dict[str, Any], permitidas: frozenset[str]) -> None:
    sobrantes = set(paso) - permitidas
    if sobrantes:
        lista = ", ".join(sorted(sobrantes))
        raise ValueError(f"Claves no permitidas en el paso: {lista}.")


def _normalizar_casilla(valor: Any) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError("Falta una casilla válida.")
    limpia = valor.strip()
    if _sin_tildes(limpia) == "deposito":
        return DEPOSITO_DESTINO
    canonica = limpia.upper()
    if not EXPRESION_CASILLA_CANONICA.fullmatch(canonica):
        raise ValueError(f"Casilla no válida: {limpia}.")
    return canonica


def _validar_giro_relativo(valor: Any, nombre_campo: str) -> int:
    if not _es_entero_estricto(valor):
        raise ValueError(f"El campo {nombre_campo} debe ser un entero.")
    if not GIRO_MINIMO <= abs(valor) <= GIRO_MAXIMO:
        raise ValueError(
            f"El campo {nombre_campo} debe estar entre {GIRO_MINIMO} y {GIRO_MAXIMO} grados."
        )
    return valor


def _validar_rumbo(valor: Any) -> int:
    if not _es_entero_estricto(valor):
        raise ValueError("El rumbo debe ser un entero.")
    if not RUMBO_MINIMO <= valor <= RUMBO_MAXIMO:
        raise ValueError(
            f"El rumbo debe estar entre {RUMBO_MINIMO} y {RUMBO_MAXIMO} grados."
        )
    return valor


def _validar_paso_ir(paso: dict[str, Any]) -> dict[str, Any]:
    _exigir_claves(paso, CLAVES_IR)
    casilla = _normalizar_casilla(paso.get("casilla"))
    tiene_giro = "giro" in paso
    tiene_rumbo = "rumbo" in paso
    if tiene_giro and tiene_rumbo:
        raise ValueError("Un paso «ir» no puede llevar giro y rumbo a la vez.")
    if casilla == DEPOSITO_DESTINO and (tiene_giro or tiene_rumbo):
        raise ValueError("Depósito no admite giro ni rumbo.")
    resultado: dict[str, Any] = {"accion": "ir", "casilla": casilla}
    if tiene_giro:
        resultado["giro"] = _validar_giro_relativo(paso["giro"], "giro")
    if tiene_rumbo:
        resultado["rumbo"] = _validar_rumbo(paso["rumbo"])
    return resultado


def _validar_paso_mover(paso: dict[str, Any]) -> dict[str, Any]:
    _exigir_claves(paso, CLAVES_MOVER)
    if "avance_cm" not in paso or "lateral_cm" not in paso:
        raise ValueError("El paso «mover» exige avance_cm y lateral_cm.")
    avance = paso["avance_cm"]
    lateral = paso["lateral_cm"]
    if not _es_entero_estricto(avance) or not _es_entero_estricto(lateral):
        raise ValueError("avance_cm y lateral_cm deben ser enteros.")
    recorrido = math.hypot(avance, lateral)
    if not RECORRIDO_MINIMO_CM <= recorrido <= RECORRIDO_MAXIMO_CM:
        raise ValueError(
            f"El recorrido de «mover» debe estar entre {RECORRIDO_MINIMO_CM} y {RECORRIDO_MAXIMO_CM} cm."
        )
    return {"accion": "mover", "avance_cm": avance, "lateral_cm": lateral}


def _validar_entero_rango(valor: Any, limites: tuple[int, int], mensaje: str) -> int:
    minimo, maximo = limites
    if not _es_entero_estricto(valor) or not minimo <= valor <= maximo:
        raise ValueError(mensaje)
    return valor


def _validar_paso(paso: Any) -> dict[str, Any]:
    if not isinstance(paso, dict):
        raise ValueError("Cada paso del plan debe ser un objeto JSON.")  # noqa: TRY004
    accion = paso.get("accion")
    if accion == "parar":
        raise ValueError("«parar» no es un paso del plan; es una orden inmediata.")
    if accion not in ACCIONES_PLAN:
        raise ValueError(f"Acción no reconocida en el plan: {accion!r}.")
    if accion == "ir":
        return _validar_paso_ir(paso)
    if accion == "girar":
        _exigir_claves(paso, CLAVES_GIRAR)
        return {
            "accion": "girar",
            "grados": _validar_giro_relativo(paso.get("grados"), "grados"),
        }
    if accion == "orientar":
        _exigir_claves(paso, CLAVES_ORIENTAR)
        return {"accion": "orientar", "rumbo": _validar_rumbo(paso.get("rumbo"))}
    if accion == "mirar":
        _exigir_claves(paso, CLAVES_MIRAR)
        return {"accion": "mirar", "casilla": _normalizar_casilla(paso.get("casilla"))}
    if accion == "mover":
        return _validar_paso_mover(paso)
    if accion == "velocidad":
        _exigir_claves(paso, CLAVES_VELOCIDAD)
        cm_s = _validar_entero_rango(
            paso.get("cm_s"),
            (VELOCIDAD_MINIMA_CM_S, VELOCIDAD_MAXIMA_CM_S),
            f"La velocidad debe ser un entero entre {VELOCIDAD_MINIMA_CM_S} y {VELOCIDAD_MAXIMA_CM_S} cm/s.",
        )
        return {"accion": "velocidad", "cm_s": cm_s}
    if accion == "esperar":
        _exigir_claves(paso, CLAVES_ESPERAR)
        segundos = _validar_entero_rango(
            paso.get("segundos"),
            (ESPERA_MINIMA_S, ESPERA_MAXIMA_S),
            f"La espera debe ser un entero entre {ESPERA_MINIMA_S} y {ESPERA_MAXIMA_S} segundos.",
        )
        return {"accion": "esperar", "segundos": segundos}
    _exigir_claves(paso, frozenset({"accion"}))
    return {"accion": accion}


def _sentido_texto(grados: int) -> str:
    return "izquierda" if grados > 0 else "derecha"


def _resumen_mover(avance: int, lateral: int) -> str:
    partes: list[str] = []
    if avance > 0:
        partes.append(f"Avanzar {avance} cm")
    elif avance < 0:
        partes.append(f"Retroceder {abs(avance)} cm")
    if lateral != 0:
        lado = "izquierda" if lateral > 0 else "derecha"
        if partes:
            partes.append(f"{abs(lateral)} cm a la {lado}")
        else:
            partes.append(f"Mover {abs(lateral)} cm a la {lado}")
    return " y ".join(partes)


def _resumen_paso(paso: dict[str, Any]) -> str:
    accion = paso["accion"]
    if accion == "ir":
        base = paso["casilla"]
        if "giro" in paso:
            grados = paso["giro"]
            return f"{base} girando {abs(grados)}° a la {_sentido_texto(grados)}"
        if "rumbo" in paso:
            return f"{base} rumbo {paso['rumbo']}°"
        return base
    if accion == "girar":
        grados = paso["grados"]
        return f"Girar {abs(grados)}° a la {_sentido_texto(grados)}"
    if accion == "orientar":
        return f"Orientar a {paso['rumbo']}°"
    if accion == "mirar":
        destino = (
            "al Depósito"
            if paso["casilla"] == DEPOSITO_DESTINO
            else f"a {paso['casilla']}"
        )
        return f"Mirar {destino}"
    if accion == "mover":
        return _resumen_mover(paso["avance_cm"], paso["lateral_cm"])
    if accion == "volver":
        return "Volver"
    if accion == "inicio":
        return "Ir al inicio"
    if accion == "guardar_inicio":
        return "Guardar inicio"
    if accion == "velocidad":
        return f"Velocidad {paso['cm_s']} cm/s"
    if accion == "esperar":
        return f"Esperar {paso['segundos']} s"
    return str(accion)


# --- API pública ---


def validar_plan(pasos: Any) -> list[dict[str, Any]]:
    """Valida el esquema estricto de un plan de 1 a 10 pasos y devuelve su forma canónica."""
    if not isinstance(pasos, list):
        raise ValueError("El plan debe ser una lista de pasos.")  # noqa: TRY004
    if not MIN_PASOS_PLAN <= len(pasos) <= MAX_PASOS_PLAN:
        raise ValueError(
            f"El plan debe tener entre {MIN_PASOS_PLAN} y {MAX_PASOS_PLAN} pasos."
        )
    return [_validar_paso(paso) for paso in pasos]


def resumen_plan(pasos: list[dict[str, Any]]) -> str:
    """Devuelve un resumen corto en español de los pasos del plan."""
    if not pasos:
        return ""
    return " → ".join(_resumen_paso(paso) for paso in pasos)
