"""Selección y asociación en la malla, sin motores ni cámaras."""

from dataclasses import replace

import pytest

from malla import Postura
from malla_test import _malla_real
from piezas_malla import PiezaNoVista, PiezaSituada
from seleccion_piezas import (
    MemoriaSuelo,
    emparejar,
    en_suelo,
    localizar,
    seleccionar,
    vecinas,
)
from tripode import LecturaNavegacion

# --- Constantes ---

ROBOT = Postura(85, 55, 0)
OBJETIVO = PiezaSituada("2x4 morado", "D6", 35, 55)
ARRIBA = replace(OBJETIVO, casilla="D10", y=95)
DERECHA = replace(OBJETIVO, casilla="I6", x=85)
CONTIGUA = replace(OBJETIVO, x=36.6)
PASO = {"cuantas": "todas", "lado": "derecha"}


# --- Pruebas ---


@pytest.mark.parametrize(
    ("camara", "esperada"),
    [
        ((50, -165, 134), DERECHA),
        ((295, 60, 134), ARRIBA),
        ((65, 295, 134), OBJETIVO),
        ((-165, 60, 134), OBJETIVO),
    ],
)
def test_derecha_de_pantalla(camara, esperada):
    lectura = LecturaNavegacion(0, _malla_real(camara), ROBOT)
    piezas = [OBJETIVO, ARRIBA, DERECHA]
    assert seleccionar(piezas, PASO, lectura) == esperada
    assert seleccionar([esperada], dict(PASO, lado="izquierda"), lectura) is None


@pytest.mark.parametrize(
    "camara",
    [(50, -165, 134), (295, 60, 134), (65, 295, 134), (-165, 60, 134)],
)
def test_puntos_cardinales_no_dependen_de_la_camara(camara):
    lectura = LecturaNavegacion(0, _malla_real(camara), ROBOT)
    piezas = [OBJETIVO, ARRIBA, DERECHA]
    assert seleccionar(piezas, {"lado": "este"}, lectura) == DERECHA
    assert seleccionar(piezas, {"lado": "norte"}, lectura) == ARRIBA
    assert seleccionar(piezas, {"lado": "sureste"}, lectura) == DERECHA
    assert (
        seleccionar([OBJETIVO], {"cuantas": "todas", "lado": "este"}, lectura) is None
    )


def test_emparejamiento_uno_a_uno_con_ruido():
    conocidas = [OBJETIVO, CONTIGUA]
    actuales = [replace(pieza, x=pieza.x - 1) for pieza in conocidas]
    libres, asociadas = emparejar([*actuales, ARRIBA], conocidas)
    assert libres == [ARRIBA]
    assert asociadas == actuales


def test_si_sale_la_contigua_tambien_baja_el_recuento():
    entorno = vecinas([OBJETIVO, CONTIGUA], OBJETIVO)
    restante = replace(OBJETIVO, x=34)
    assert localizar([restante], OBJETIVO, entorno) is None
    assert localizar([restante, CONTIGUA], OBJETIVO, entorno) == restante


def test_vecina_con_ruido_y_objetivo_empujado():
    otra = replace(OBJETIVO, x=40.2)
    entorno = vecinas([OBJETIVO, otra], OBJETIVO)
    empujada = replace(OBJETIVO, x=38)
    movida = replace(otra, x=39.8)
    assert localizar([empujada, movida], OBJETIVO, entorno) == empujada
    assert localizar([movida], OBJETIVO, entorno) is None


def test_caja_hacia_arriba():
    caja = Postura(35, 65, 180)
    assert en_suelo([OBJETIVO, ARRIBA, DERECHA], caja) == [OBJETIVO, DERECHA]


@pytest.mark.parametrize(
    ("robot", "tapada"),
    [
        (Postura(35, 25, 90), True),
        (Postura(56, 34, 135), False),
        (Postura(5, 55, 0), False),
        (Postura(35, 85, -90), False),
    ],
)
def test_recuerda_solo_lo_que_tapa_el_robot(robot, tapada):
    memoria = MemoriaSuelo()
    lectura = LecturaNavegacion(0, _malla_real(), robot)
    assert memoria.completar([OBJETIVO, ARRIBA], lectura, 0) == [OBJETIVO, ARRIBA]
    for ahora in (0.1, 10):
        vistas = memoria.completar([ARRIBA], lectura, ahora)
        assert vistas == [ARRIBA] + [OBJETIVO] * tapada
    memoria.olvidar(OBJETIVO)
    assert memoria.completar([ARRIBA], lectura, 11) == [ARRIBA]


def test_lo_que_se_quita_a_la_vista_no_reaparece_al_taparlo():
    memoria = MemoriaSuelo()
    lejos = LecturaNavegacion(0, _malla_real(), ROBOT)
    tapando = replace(lejos, robot=Postura(35, 25, 90))
    memoria.completar([OBJETIVO], lejos, 0)
    assert memoria.completar([], lejos, 1) == []
    assert memoria.completar([], tapando, 2) == [OBJETIVO]
    assert memoria.completar([], lejos, 3) == []
    assert memoria.completar([], lejos, 5) == []
    assert memoria.completar([], tapando, 6) == []


def test_localizar_respeta_el_numero_y_rechaza_duplicados():
    cuatro = replace(OBJETIVO, numero=4)
    cinco = replace(CONTIGUA, numero=5)
    assert localizar([cinco], cuatro) is None
    assert localizar([replace(OBJETIVO, numero=5)], cuatro) is None
    assert localizar([cuatro, replace(ARRIBA, numero=4)], cuatro) is None
    assert localizar([cuatro, cinco], cuatro) == cuatro
    assert vecinas([cuatro, cinco], cuatro) == [cinco]


def test_seleccionar_por_numero_propaga_motivo_con_numero():
    lectura = LecturaNavegacion(0, _malla_real(), ROBOT)
    cuatro = replace(OBJETIVO, numero=4)
    with pytest.raises(PiezaNoVista, match="No veo la pieza 9"):
        seleccionar([cuatro], {"numero": 9}, lectura)
    with pytest.raises(PiezaNoVista, match=r"^La 4 es 2x4 morado\.$"):
        seleccionar([cuatro], {"numero": 4, "color": "verde"}, lectura)
