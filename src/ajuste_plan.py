"""Ajusta el plan de la IA a las piezas que se ven y a lo que lleva la pinza."""

from __future__ import annotations

from typing import Any

from plan_ordenes import CUAL_POR_DEFECTO, CUANTAS_POR_DEFECTO, DEPOSITO_DESTINO

# --- Constantes ---

SIN_COGERLA = (
    "«depositar» no tiene qué soltar: «acercarse» no coge la pieza y la pinza va vacía. "
    "Para cogerla y dejarla en la caja basta un «recoger» con depositar true."
)
NO_ES_ESA = (
    "La pieza {} es {}. Busca en piezas la que encaja con la frase (por voz, un número "
    "puede oírse a medias) o pregunta en motivo."
)
CLAVES_IR_SIMPLE = {"accion", "casilla"}
RASGOS = {"color", "tamano"}
CRITERIOS = ("numero", "cual", "respecto", "lado")
LA_MAS_CERCANA = {"cual": CUAL_POR_DEFECTO}


# --- Internas ---


def _criterio(paso: dict[str, Any]) -> dict[str, Any]:
    return {clave: paso[clave] for clave in CRITERIOS if clave in paso}


def _encaja(pieza: dict[str, Any], paso: dict[str, Any]) -> bool:
    tamano, _, color = pieza["pieza"].partition(" ")
    return paso.get("color", color) == color and paso.get("tamano", tamano) == tamano


def _comprobar_numero(paso: dict[str, Any], piezas: list[dict[str, Any]]) -> None:
    for pieza in piezas:
        es_esa = "numero" in paso and pieza.get("numero") == paso["numero"]
        if es_esa and not _encaja(pieza, paso):
            raise ValueError(NO_ES_ESA.format(paso["numero"], pieza["pieza"]))


def _es_la_misma(
    acercarse: dict[str, Any], recoger: dict[str, Any], piezas: list[dict[str, Any]]
) -> bool:
    if _criterio(recoger) not in (LA_MAS_CERCANA, _criterio(acercarse)):
        return False
    if all(acercarse.get(rasgo) == recoger[rasgo] for rasgo in RASGOS & set(recoger)):
        return True
    return "numero" in acercarse and any(
        pieza.get("numero") == acercarse["numero"] and _encaja(pieza, recoger)
        for pieza in piezas
    )


def _unir_acercarse(
    acercarse: dict[str, Any], recoger: dict[str, Any], piezas: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not _es_la_misma(acercarse, recoger, piezas):
        return None
    sin_criterio = {
        clave: valor for clave, valor in recoger.items() if clave not in CRITERIOS
    }
    return acercarse | sin_criterio


def _unir_ir(
    casilla: str, recoger: dict[str, Any], piezas: list[dict[str, Any]]
) -> dict[str, Any] | None:
    en_casilla = [pieza for pieza in piezas if pieza["casilla"] == casilla]
    if "numero" in recoger:
        # Si ahí hay otra pieza, la IA confundió la casilla: manda el número.
        return recoger if en_casilla else None
    numeros = [pieza.get("numero") for pieza in en_casilla if _encaja(pieza, recoger)]
    if _criterio(recoger) != LA_MAS_CERCANA or len(numeros) != 1 or not numeros[0]:
        return None
    unido = recoger | {"numero": numeros[0]}
    del unido["cual"]
    return unido


def _unir(
    previo: dict[str, Any], recoger: dict[str, Any], piezas: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Un «recoger» que ya incluye el paso previo; None si ese paso pide otra cosa."""
    if recoger["cuantas"] != CUANTAS_POR_DEFECTO or "excepto" in recoger:
        return None
    if previo["accion"] == "acercarse":
        return _unir_acercarse(previo, recoger, piezas)
    if set(previo) == CLAVES_IR_SIMPLE and previo["accion"] == "ir":
        return _unir_ir(previo["casilla"], recoger, piezas)
    return None


def _absorber_previos(
    unidos: list[dict[str, Any]], recoger: dict[str, Any], piezas: list[dict[str, Any]]
) -> dict[str, Any]:
    """Saca de `unidos` los pasos que «recoger» ya hace por su cuenta."""
    while unidos and (unido := _unir(unidos[-1], recoger, piezas)):
        unidos.pop()
        recoger = unido
    return recoger


def _unir_recogidas(
    pasos: list[dict[str, Any]], contexto: dict[str, Any]
) -> list[dict[str, Any]]:
    """Ir, acercarse y recoger por separado hace que «la más cercana» acabe siendo otra."""
    piezas = contexto.get("piezas") or []
    caja = (DEPOSITO_DESTINO, contexto.get("deposito"))
    unidos: list[dict[str, Any]] = []
    for paso in pasos:
        _comprobar_numero(paso, piezas)
        previo = unidos[-1] if unidos else {}
        va_a_la_caja = set(paso) == CLAVES_IR_SIMPLE and paso["casilla"] in caja
        if va_a_la_caja and paso["accion"] == "ir" and previo.get("depositar"):
            continue
        if paso["accion"] == "recoger":
            paso = _absorber_previos(unidos, paso, piezas)
        unidos.append(paso)
    return unidos


def _ajustar_a_la_pinza(
    pasos: list[dict[str, Any]], lleva: bool | None
) -> list[dict[str, Any]]:
    """Quita el «depositar» que ya hizo «recoger»; ValueError si no hay nada que soltar."""
    ajustados: list[dict[str, Any]] = []
    entregada = acercado = False
    for paso in pasos:
        accion = paso["accion"]
        if accion == "acercarse":
            entregada, acercado = False, True
        elif accion == "recoger":
            entregada, acercado = paso.get("depositar", True), False
            lleva = not entregada
        elif accion == "depositar":
            if entregada:
                continue
            if acercado and lleva is False:
                raise ValueError(SIN_COGERLA)
            lleva = False
        ajustados.append(paso)
    return ajustados


# --- API pública ---


def ajustar_plan(
    pasos: list[dict[str, Any]], contexto: dict[str, Any]
) -> list[dict[str, Any]]:
    """Recibe pasos ya validados. ValueError, con el texto para la IA, si no cuadran."""
    unidos = _unir_recogidas(pasos, contexto)
    return _ajustar_a_la_pinza(unidos, contexto.get("lleva_pieza"))
