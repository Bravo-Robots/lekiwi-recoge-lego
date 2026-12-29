"""Esquema, validación de datos y resumen en español para planes de órdenes."""

from __future__ import annotations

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

PIEZAS_EXISTENTES = {
    "2x2": ("azul", "amarillo", "morado"),
    "2x4": ("verde", "morado", "blanco"),
    "2x6": ("azul", "amarillo", "naranja"),
}
TAMANOS_PIEZA = tuple(PIEZAS_EXISTENTES)
COLORES_PIEZA = ("azul", "amarillo", "naranja", "verde", "morado", "blanco")
CUAL_POR_DEFECTO = "cercana"
CUALES_PIEZA = (CUAL_POR_DEFECTO, "lejana")
NUMERO_PIEZA_MINIMO = 1
CUANTAS_MINIMO = 1
CUANTAS_MAXIMO = 20
CUANTAS_TODAS = "todas"
CUANTAS_POR_DEFECTO = 1
DEPOSITAR_POR_DEFECTO = True

# Grados en sentido antihorario desde la derecha de la pantalla o desde el frente del robot.
LADOS_PANTALLA = {
    "derecha": 0,
    "arriba derecha": 45,
    "arriba": 90,
    "arriba izquierda": 135,
    "izquierda": 180,
    "abajo izquierda": 225,
    "abajo": 270,
    "abajo derecha": 315,
}
# Rumbos fijos de la malla: este hacia la letra M (0°), norte hacia la fila 13 (90°).
PUNTOS_CARDINALES = {
    "este": 0,
    "noreste": 45,
    "norte": 90,
    "noroeste": 135,
    "oeste": 180,
    "suroeste": 225,
    "sur": 270,
    "sureste": 315,
}
LADOS_ROBOT = {"delante": 0, "tu izquierda": 90, "atras": 180, "tu derecha": 270}
DIRECCIONES_ABSOLUTAS = (*LADOS_PANTALLA, *PUNTOS_CARDINALES)
DIRECCIONES_MOVER = (*DIRECCIONES_ABSOLUTAS, *LADOS_ROBOT)
TEXTOS_LADO_ROBOT = {
    "delante": "Avanzar {} cm",
    "tu izquierda": "Mover {} cm a la izquierda del robot",
    "atras": "Retroceder {} cm",
    "tu derecha": "Mover {} cm a la derecha del robot",
}

ACCIONES_PLAN = frozenset(
    {
        "ir",
        "acercarse",
        "recoger",
        "depositar",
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
CLAVES_ORIENTAR = frozenset({"accion", "rumbo", "hacia"})
CLAVES_PIEZA = frozenset({"numero", "cual", "color", "tamano", "respecto", "lado"})
CLAVES_ACERCARSE = CLAVES_PIEZA | {"accion"}
CLAVES_RECOGER = CLAVES_PIEZA | {"accion", "cuantas", "depositar", "excepto"}
CLAVES_MIRAR = CLAVES_PIEZA | {"accion", "casilla"}
CLAVES_MOVER = frozenset({"accion", "hacia", "cm"})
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
    hacia = _validar_opcion(paso.get("hacia"), DIRECCIONES_MOVER, "hacia")
    recorrido = _validar_entero_rango(
        paso.get("cm"),
        (RECORRIDO_MINIMO_CM, RECORRIDO_MAXIMO_CM),
        f"El campo cm debe ser un entero entre {RECORRIDO_MINIMO_CM} y {RECORRIDO_MAXIMO_CM}.",
    )
    return {"accion": "mover", "hacia": hacia, "cm": recorrido}


def _validar_paso_orientar(paso: dict[str, Any]) -> dict[str, Any]:
    _exigir_claves(paso, CLAVES_ORIENTAR)
    if "hacia" not in paso:
        return {"accion": "orientar", "rumbo": _validar_rumbo(paso.get("rumbo"))}
    if "rumbo" in paso:
        raise ValueError("Un paso «orientar» lleva rumbo o hacia, no ambos.")
    hacia = _validar_opcion(paso["hacia"], DIRECCIONES_ABSOLUTAS, "hacia")
    return {"accion": "orientar", "hacia": hacia}


def _validar_opcion(valor: Any, opciones: tuple[str, ...], nombre_campo: str) -> str:
    if valor not in opciones:
        lista = ", ".join(opciones)
        raise ValueError(f"El campo {nombre_campo} no admite {valor!r}: usa {lista}.")
    return valor


def _validar_numero_pieza(valor: Any) -> int:
    if not _es_entero_estricto(valor) or valor < NUMERO_PIEZA_MINIMO:
        raise ValueError(
            f"El campo numero debe ser un entero mayor o igual que {NUMERO_PIEZA_MINIMO}."
        )
    return valor


def _validar_criterio_pieza(paso: dict[str, Any]) -> dict[str, Any]:
    """Cuál de las que cumplen: por número, por lado o por distancia."""
    if "numero" in paso:
        if {"cual", "respecto", "lado"} & set(paso):
            raise ValueError("Una pieza con numero no admite cual, respecto ni lado.")
        return {"numero": _validar_numero_pieza(paso["numero"])}
    if "lado" in paso:
        if {"cual", "respecto"} & set(paso):
            raise ValueError("Una pieza se elige con lado, o con cual y respecto.")
        lado = _validar_opcion(paso["lado"], DIRECCIONES_ABSOLUTAS, "lado")
        return {"lado": lado}
    cual = _validar_opcion(paso.get("cual", CUAL_POR_DEFECTO), CUALES_PIEZA, "cual")
    if "respecto" not in paso:
        return {"cual": cual}
    return {"cual": cual, "respecto": _normalizar_casilla(paso["respecto"])}


def _validar_campos_pieza(paso: dict[str, Any]) -> dict[str, Any]:
    campos = _validar_criterio_pieza(paso)
    if "color" in paso:
        campos["color"] = _validar_opcion(paso["color"], COLORES_PIEZA, "color")
    if "tamano" in paso:
        campos["tamano"] = _validar_opcion(paso["tamano"], TAMANOS_PIEZA, "tamano")
    colores_del_tamano = PIEZAS_EXISTENTES.get(campos.get("tamano"), COLORES_PIEZA)
    if campos.get("color", colores_del_tamano[0]) not in colores_del_tamano:
        lista = ", ".join(colores_del_tamano)
        raise ValueError(
            f"No hay piezas {campos['tamano']} de color {campos['color']}: hay {lista}."
        )
    return campos


def _validar_cuantas(valor: Any) -> int | str:
    if valor == CUANTAS_TODAS:
        return CUANTAS_TODAS
    if _es_entero_estricto(valor) and CUANTAS_MINIMO <= valor <= CUANTAS_MAXIMO:
        return valor
    raise ValueError(
        f"El campo cuantas debe ser un entero entre {CUANTAS_MINIMO} y {CUANTAS_MAXIMO} o {CUANTAS_TODAS!r}."
    )


def _validar_elemento_excepto(valor: Any) -> str | int:
    if valor in COLORES_PIEZA or valor in TAMANOS_PIEZA:
        return valor
    if _es_entero_estricto(valor) and valor >= NUMERO_PIEZA_MINIMO:
        return valor
    raise ValueError(
        f"Elemento no válido en «excepto»: {valor!r}. "
        "Usa un color, un tamaño (2x2, 2x4, 2x6) o un número de pieza."
    )


def _validar_excepto(valor: Any) -> list[str | int]:
    if not isinstance(valor, list) or not valor:
        raise ValueError("El campo «excepto» debe ser una lista no vacía.")
    return list(dict.fromkeys(_validar_elemento_excepto(item) for item in valor))


def _queda_algun_tipo(campos: dict[str, Any], excepto: list[str | int]) -> bool:
    color_pedido = campos.get("color")
    tamano_pedido = campos.get("tamano")
    for tamano, colores in PIEZAS_EXISTENTES.items():
        if tamano in excepto or (tamano_pedido and tamano != tamano_pedido):
            continue
        if any(
            color not in excepto and (not color_pedido or color == color_pedido)
            for color in colores
        ):
            return True
    return False


def _comprobar_contradiccion_excepto(
    campos: dict[str, Any], excepto: list[str | int]
) -> None:
    if campos.get("color") in excepto:
        raise ValueError(
            f"Contradicción: pides color {campos['color']} y lo excluyes en «excepto»."
        )
    if campos.get("tamano") in excepto:
        raise ValueError(
            f"Contradicción: pides tamaño {campos['tamano']} y lo excluyes en «excepto»."
        )
    if not _queda_algun_tipo(campos, excepto):
        raise ValueError(
            "Contradicción: con ese «excepto» no queda ningún tipo de pieza posible."
        )


def _validar_paso_recoger(paso: dict[str, Any]) -> dict[str, Any]:
    """Con cuantas>1 elige esas N extremas; con «todas», cual/respecto fijan orden y lado filtra ese lado."""
    _exigir_claves(paso, CLAVES_RECOGER)
    cuantas = _validar_cuantas(paso.get("cuantas", CUANTAS_POR_DEFECTO))
    depositar = paso.get("depositar", DEPOSITAR_POR_DEFECTO)
    if not isinstance(depositar, bool):
        raise ValueError("El campo depositar debe ser un booleano.")  # noqa: TRY004
    if cuantas != CUANTAS_POR_DEFECTO and not depositar:
        raise ValueError(
            "Solo puedo llevar una pieza en la pinza: si son varias, tengo que dejarlas en la caja."
        )
    if "numero" in paso and cuantas != CUANTAS_POR_DEFECTO:
        raise ValueError(
            "Un número señala una sola pieza: no puede ir con varias ni «todas»."
        )
    if "numero" in paso and "excepto" in paso:
        raise ValueError(
            "Un número señala una sola pieza: no se combina con «excepto»."
        )
    campos = _validar_campos_pieza(paso)
    resultado: dict[str, Any] = {
        "accion": "recoger",
        "cuantas": cuantas,
        "depositar": depositar,
        **campos,
    }
    if "excepto" in paso:
        excepto = _validar_excepto(paso["excepto"])
        _comprobar_contradiccion_excepto(campos, excepto)
        resultado["excepto"] = excepto
    return resultado


def _validar_paso_mirar(paso: dict[str, Any]) -> dict[str, Any]:
    _exigir_claves(paso, CLAVES_MIRAR)
    if "casilla" not in paso:
        return {"accion": "mirar", **_validar_campos_pieza(paso)}
    if set(paso) & CLAVES_PIEZA:
        raise ValueError("Un paso «mirar» lleva casilla o campos de pieza, no ambos.")
    return {"accion": "mirar", "casilla": _normalizar_casilla(paso["casilla"])}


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
    if not isinstance(accion, str) or accion not in ACCIONES_PLAN:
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
        return _validar_paso_orientar(paso)
    if accion == "mirar":
        return _validar_paso_mirar(paso)
    if accion == "acercarse":
        _exigir_claves(paso, CLAVES_ACERCARSE)
        return {"accion": "acercarse", **_validar_campos_pieza(paso)}
    if accion == "recoger":
        return _validar_paso_recoger(paso)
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


def _casilla_en_malla(casilla: str, primera: str, ultima: str) -> bool:
    columna_valida = primera[0] <= casilla[0] <= ultima[0]
    return columna_valida and int(primera[1:]) <= int(casilla[1:]) <= int(ultima[1:])


def _sentido_texto(grados: int) -> str:
    return "izquierda" if grados > 0 else "derecha"


def _lado_texto(lado: str) -> str:
    return " ".join(
        f"a la {palabra}" if palabra in ("izquierda", "derecha") else palabra
        for palabra in lado.split()
    )


def _resumen_mover(paso: dict[str, Any]) -> str:
    hacia, recorrido = paso["hacia"], paso["cm"]
    if hacia in TEXTOS_LADO_ROBOT:
        return TEXTOS_LADO_ROBOT[hacia].format(recorrido)
    if hacia in PUNTOS_CARDINALES:
        return f"Mover {recorrido} cm al {hacia}"
    return f"Mover {recorrido} cm {_lado_texto(hacia)} en la pantalla"


def _resumen_orientar(paso: dict[str, Any]) -> str:
    if "hacia" not in paso:
        return f"Orientar a {paso['rumbo']}°"
    hacia = paso["hacia"]
    if hacia in PUNTOS_CARDINALES:
        return f"Mirar al {hacia}"
    return f"Mirar {_lado_texto(hacia)} en la pantalla"


def _destino_texto(casilla: str) -> str:
    return "al Depósito" if casilla == DEPOSITO_DESTINO else f"a {casilla}"


def _color_femenino(color: str, plural: bool = False) -> str:
    if not color:
        return ""
    singular = f"{color[:-1]}a" if color.endswith("o") else color
    if not plural:
        return singular
    return f"{singular}es" if singular.endswith("l") else f"{singular}s"


def _criterio_lado(lado: str) -> str:
    if lado in PUNTOS_CARDINALES:
        return f"del {lado}"
    return f"de {_lado_texto(lado).removeprefix('a ')}"


def _criterio_pieza(paso: dict[str, Any]) -> str:
    if "numero" in paso:
        return str(paso["numero"])
    if "lado" in paso:
        return _criterio_lado(paso["lado"])
    return f"más {paso['cual']}"


def _texto_elemento_excepto(elemento: str | int) -> str:
    if isinstance(elemento, int):
        return f"la {elemento}"
    if elemento in COLORES_PIEZA:
        return f"las {_color_femenino(elemento, plural=True)}"
    return f"las {elemento}"


def _texto_excepto(excepto: list[str | int]) -> str:
    if not excepto:
        return ""
    elementos = [_texto_elemento_excepto(elemento) for elemento in excepto]
    if len(elementos) == 1:
        return f"menos {elementos[0]}"
    return f"menos {', '.join(elementos[:-1])} y {elementos[-1]}"


def _orden_todas(paso: dict[str, Any]) -> list[str]:
    if paso["cual"] == CUAL_POR_DEFECTO and "respecto" not in paso:
        return []
    partes = [f"empezando por la más {paso['cual']}"]
    if "respecto" in paso:
        partes.append(_destino_texto(paso["respecto"]))
    return partes


def _descripcion_pieza(paso: dict[str, Any]) -> str:
    color = _color_femenino(paso.get("color", ""))
    partes = ["pieza", paso.get("tamano", ""), color, _criterio_pieza(paso)]
    if "respecto" in paso:
        partes.append(_destino_texto(paso["respecto"]))
    if "excepto" in paso:
        partes.append(_texto_excepto(paso["excepto"]))
    return " ".join(parte for parte in partes if parte)


def _descripcion_piezas_varias(paso: dict[str, Any]) -> str:
    color = _color_femenino(paso.get("color", ""), plural=True)
    partes = ["piezas", paso.get("tamano", ""), color]
    excepto = _texto_excepto(paso.get("excepto", []))
    if "lado" in paso:
        partes.extend((_criterio_lado(paso["lado"]), excepto))
    elif paso["cuantas"] != CUANTAS_TODAS:
        partes.append(f"más {paso['cual']}s")
        if "respecto" in paso:
            partes.append(_destino_texto(paso["respecto"]))
        partes.append(excepto)
    else:
        partes.extend((excepto, *_orden_todas(paso)))
    return " ".join(parte for parte in partes if parte)


def _resumen_recoger(paso: dict[str, Any]) -> str:
    cuantas = paso["cuantas"]
    if cuantas == CUANTAS_POR_DEFECTO:
        base = f"Recoger la {_descripcion_pieza(paso)}"
        return f"{base} y dejarla en la caja" if paso["depositar"] else base
    prefijo = "todas las" if cuantas == CUANTAS_TODAS else f"las {cuantas}"
    piezas = _descripcion_piezas_varias(paso)
    return f"Recoger {prefijo} {piezas} y dejarlas en la caja, una a una"


def _resumen_paso(paso: dict[str, Any]) -> str:
    accion = paso["accion"]
    if accion == "acercarse":
        descripcion = _descripcion_pieza(paso)
        return descripcion[0].upper() + descripcion[1:]
    if accion == "recoger":
        return _resumen_recoger(paso)
    if accion == "depositar":
        return "Dejar la pieza en la caja"
    if accion == "mirar" and "casilla" not in paso:
        return f"Mirar a la {_descripcion_pieza(paso)}"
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
        return _resumen_orientar(paso)
    if accion == "mirar":
        return f"Mirar {_destino_texto(paso['casilla'])}"
    if accion == "mover":
        return _resumen_mover(paso)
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


def comprobar_casillas_en_malla(
    pasos: list[dict[str, Any]], malla: dict[str, str]
) -> None:
    """Lanza ValueError si alguna casilla del plan (destino o respecto) cae fuera de la malla."""
    primera, ultima = malla["primera"], malla["ultima"]
    for paso in pasos:
        for clave in ("casilla", "respecto"):
            casilla = paso.get(clave, DEPOSITO_DESTINO)
            if casilla != DEPOSITO_DESTINO and not _casilla_en_malla(
                casilla, primera, ultima
            ):
                raise ValueError(
                    f"La casilla {casilla} no existe: la malla va de {primera} a {ultima}."
                )


def resumen_plan(pasos: list[dict[str, Any]]) -> str:
    """Devuelve un resumen corto en español de los pasos del plan."""
    if not pasos:
        return ""
    return " → ".join(_resumen_paso(paso) for paso in pasos)
