import time
from unittest.mock import Mock

import pytest

from malla import Postura
from malla_test import _malla_real
from piezas_malla import PiezaSituada
from situacion_ia import describir_situacion
from tripode import LecturaNavegacion

# --- Constantes ---

ROBOT = Postura(65, 65, -90)
CAJA = Postura(119, 69, 88)
LEJOS = PiezaSituada("2x4 morado", "B2", 15, 15, 4)
CERCA = PiezaSituada("2x2 azul", "G5", 65, 45, 1)
PLAN = [{"accion": "girar", "grados": 90}]


# --- Internas ---


def _situacion(robot=ROBOT, piezas=(LEJOS, CERCA), caja=CAJA, edad=0):
    tripode, navegacion = Mock(), Mock()
    tripode.lectura_navegacion.return_value = LecturaNavegacion(
        time.monotonic() - edad, _malla_real(), robot, caja
    )
    tripode.piezas.return_value = piezas
    navegacion.estado.return_value = {
        "velocidad_maxima_cm_s": 10,
        "mensaje": "Destino alcanzado.",
    }
    navegacion.memoria.return_value = {"ultimo_plan": PLAN, "inicio": Postura(5, 5, 0)}
    return describir_situacion(tripode, navegacion), tripode, navegacion


# --- Entrada ---


def test_la_ia_recibe_todo_lo_necesario_para_moverse():
    situacion, _, _ = _situacion()
    assert situacion == {
        "casilla": "G7",
        "rumbo": 270,
        "velocidad_cm_s": 10,
        "inicio": "A1",
        "ultimo_plan": PLAN,
        "ultimo_mensaje": "Destino alcanzado.",
        "puede_agarrar": False,
        "lleva_pieza": False,
        "malla": {
            "primera": "A1",
            "ultima": "M13",
            "centro": "G7",
            "en_pantalla": {
                "arriba izquierda": "A13",
                "arriba derecha": "M13",
                "abajo izquierda": "A1",
                "abajo derecha": "M1",
            },
        },
        "deposito": "L7",
        "piezas": [
            {"numero": 1, "pieza": "2x2 azul", "casilla": "G5", "distancia_cm": 20},
            {"numero": 4, "pieza": "2x4 morado", "casilla": "B2", "distancia_cm": 71},
        ],
    }


@pytest.mark.parametrize("piezas, esperado", [(None, None), ((), [])])
def test_no_ver_la_malla_no_es_lo_mismo_que_no_ver_piezas(piezas, esperado):
    assert _situacion(piezas=piezas)[0]["piezas"] == esperado


def test_sin_ver_el_robot_las_piezas_van_sin_distancia():
    situacion, _, _ = _situacion(robot=None, caja=None)
    assert situacion["casilla"] is situacion["rumbo"] is situacion["deposito"] is None
    assert situacion["piezas"][0] == {
        "numero": 4,
        "pieza": "2x4 morado",
        "casilla": "B2",
    }


def test_pieza_sin_numero_expone_none():
    sin_numero = PiezaSituada("2x4 verde", "E3", 45, 25)
    situacion, _, _ = _situacion(piezas=(sin_numero,))
    assert situacion["piezas"] == [
        {"numero": None, "pieza": "2x4 verde", "casilla": "E3", "distancia_cm": 45}
    ]


@pytest.mark.parametrize("sin_tripode", [True, False])
def test_sin_camara_conserva_lo_que_sabe_la_navegacion(sin_tripode):
    _, tripode, navegacion = _situacion()
    tripode.lectura_navegacion.return_value = None
    situacion = describir_situacion(None if sin_tripode else tripode, navegacion)
    assert situacion["ultimo_plan"] == PLAN
    assert situacion["piezas"] is situacion["malla"] is None


def test_si_fallan_las_piezas_la_ia_conserva_el_resto():
    _, tripode, navegacion = _situacion()
    tripode.piezas.side_effect = RuntimeError("cámara")
    situacion = describir_situacion(tripode, navegacion)
    assert situacion["piezas"] is None
    assert (situacion["casilla"], situacion["deposito"]) == ("G7", "L7")


def test_si_falla_la_camara_la_ia_sigue_disponible():
    _, tripode, navegacion = _situacion()
    tripode.lectura_navegacion.side_effect = RuntimeError("cámara")
    assert describir_situacion(tripode, navegacion)["velocidad_cm_s"] == 10


@pytest.mark.parametrize("malo", [(float("nan"), 65, 0), (65, 65, float("nan"))])
def test_una_postura_sin_sentido_cuenta_como_robot_no_visto(malo):
    situacion, _, _ = _situacion(robot=Postura(*malo))
    assert situacion["casilla"] is situacion["rumbo"] is None
    assert situacion["deposito"] == "L7" and len(situacion["piezas"]) == 2


def test_una_lectura_congelada_no_se_da_por_buena():
    situacion, _, _ = _situacion(edad=5)
    assert situacion["casilla"] is situacion["malla"] is situacion["piezas"] is None


def test_lo_que_esta_fuera_de_la_malla_no_tiene_casilla():
    fuera = Postura(-20, 65, 0)
    situacion, _, _ = _situacion(robot=fuera, caja=fuera)
    assert situacion["casilla"] is situacion["deposito"] is None


@pytest.mark.parametrize(
    ("extra", "esperado"),
    [({}, False), ({"puede_agarrar": False}, False), ({"puede_agarrar": True}, True)],
)
def test_incluye_si_el_brazo_puede_agarrar(extra, esperado):
    _, tripode, navegacion = _situacion()
    navegacion.estado.return_value |= extra
    assert describir_situacion(tripode, navegacion)["puede_agarrar"] is esperado


def test_incluye_si_lleva_una_pieza():
    _, tripode, navegacion = _situacion()
    navegacion.memoria.return_value |= {"lleva_pieza": True}
    assert describir_situacion(tripode, navegacion)["lleva_pieza"] is True
