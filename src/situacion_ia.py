"""Lo que la IA sabe del robot y de la malla cuando interpreta una orden."""

import math
import time
from contextlib import suppress
from dataclasses import replace
from statistics import fmean

import malla_vista
from malla import Postura
from piezas_malla import ordenar_por_distancia
from plan_ordenes import LADOS_PANTALLA
from seleccion_piezas import con_tapadas
from viaje import EDAD_MAXIMA_S, VUELTA_GRADOS

# --- Constantes ---

DATOS_CAMARA = ("casilla", "rumbo", "inicio", "malla", "deposito", "piezas")


# --- Internas ---


def _describir_pieza(pieza, origen=None):
    datos = {
        "numero": pieza.numero,
        "pieza": pieza.etiqueta,
        "casilla": pieza.casilla,
    }
    if origen is not None:
        datos["distancia_cm"] = round(math.dist(pieza.punto, origen))
    return datos


def _describir_piezas(piezas, robot):
    if piezas is None:
        return None
    if robot is None:
        return [_describir_pieza(pieza) for pieza in piezas]
    origen = robot.x, robot.y
    return [
        _describir_pieza(pieza, origen)
        for pieza in ordenar_por_distancia(piezas, origen)
    ]


def _casilla(lectura, postura):
    if postura is None:
        return None
    casilla = malla_vista.casilla_de_postura(lectura.calculada, postura)
    return None if casilla == malla_vista.FUERA else casilla


def _lectura_vigente(tripode):
    lectura = tripode.lectura_navegacion() if tripode else None
    if lectura is None or time.monotonic() - lectura.instante > EDAD_MAXIMA_S:
        return None
    robot = lectura.robot
    if robot and not all(map(math.isfinite, (robot.x, robot.y, robot.angulo))):
        return replace(lectura, robot=None)
    return lectura


def _esquinas_en_pantalla(calculada):
    derecha = malla_vista.rumbo_derecha(calculada)
    return {
        lado: malla_vista.casilla_esquina(calculada, derecha + grados)
        for lado, grados in LADOS_PANTALLA.items()
        if " " in lado
    }


def _datos_malla(lectura, inicio):
    primera, ultima = malla_vista.extremos_tablero(lectura.calculada)
    centros = (
        malla_vista.centro_casilla(lectura.calculada, casilla)
        for casilla in (primera, ultima)
    )
    centro = Postura(*map(fmean, zip(*centros, strict=True)), 0)
    robot = lectura.robot
    return {
        "casilla": _casilla(lectura, robot),
        "rumbo": round(robot.angulo) % VUELTA_GRADOS if robot else None,
        "inicio": _casilla(lectura, inicio),
        "malla": {
            "primera": primera,
            "ultima": ultima,
            "centro": _casilla(lectura, centro),
            "en_pantalla": _esquinas_en_pantalla(lectura.calculada),
        },
        "deposito": _casilla(lectura, lectura.caja),
    }


def _piezas_conocidas(tripode, memoria):
    piezas = tripode.piezas()
    if piezas is None:
        return None
    return con_tapadas(piezas, memoria.get("tapadas", ()))


# --- API pública ---


def describir_situacion(tripode, navegacion):
    """Sin cámara o sin robot a la vista, los datos que falten van a None."""
    estado, memoria = navegacion.estado(), navegacion.memoria()
    situacion = dict.fromkeys(DATOS_CAMARA) | {
        "velocidad_cm_s": estado["velocidad_maxima_cm_s"],
        "ultimo_plan": memoria["ultimo_plan"],
        "ultimo_mensaje": estado["mensaje"],
        "puede_agarrar": bool(estado.get("puede_agarrar", False)),
        "lleva_pieza": bool(memoria.get("lleva_pieza", False)),
    }
    # Un fallo de la cámara no debe impedir las órdenes que no la necesitan.
    with suppress(Exception):
        if lectura := _lectura_vigente(tripode):
            situacion |= _datos_malla(lectura, memoria["inicio"])
            piezas = _piezas_conocidas(tripode, memoria)
            situacion["piezas"] = _describir_piezas(piezas, lectura.robot)
    return situacion
