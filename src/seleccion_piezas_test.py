"""Selección y asociación en la malla, sin motores ni cámaras."""

from dataclasses import replace

import pytest

import seleccion_piezas
from malla import Postura
from malla_test import _malla_real
from piezas_malla import PiezaNoVista, PiezaSituada
from seleccion_piezas import (
    MemoriaSuelo,
    emparejar,
    en_suelo,
    localizar,
    seleccionar,
    sin_exceptuadas,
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
    ("punto", "caida"),
    [
        ((35, 130), True),
        ((35, 95), False),
        ((75, 130), False),
        ((35, 145), False),
    ],
)
def test_caida_se_mide_desde_el_borde_de_la_caja_girada(punto, caida):
    caja = Postura(35, 65, 180)
    pieza = replace(OBJETIVO, x=punto[0], y=punto[1])
    vigilancia = seleccion_piezas.VigilanciaCaja(OBJETIVO)
    lectura = LecturaNavegacion(0, _malla_real(), ROBOT, caja, piezas_nuevas=(pieza,))
    vigilancia.despues(lectura)
    assert vigilancia.caida is None
    vigilancia.despues(replace(lectura, instante=1))
    assert vigilancia.caida == (pieza if caida else None)


@pytest.mark.parametrize("tapada", [False, True])
def test_una_lectura_o_la_pieza_en_la_pinza_no_ocultan_la_caida(tapada):
    caja = Postura(105, 55, 90)
    robot = Postura(caja.x, caja.y, 0)
    pieza = replace(OBJETIVO, x=125, y=80 if tapada else 25)
    lectura = LecturaNavegacion(0, _malla_real(), robot, caja, piezas_nuevas=(pieza,))
    assert seleccion_piezas._tapada(pieza, lectura) == tapada
    vigilancia = seleccion_piezas.VigilanciaCaja(OBJETIVO)
    vigilancia.antes(lectura)
    vigilancia.antes(replace(lectura, instante=1) if tapada else lectura)
    salida = replace(lectura, robot=Postura(80, 55, 0))
    vigilancia.despues(replace(salida, instante=2))
    vigilancia.despues(replace(salida, instante=3))
    assert vigilancia.caida == pieza


def test_dos_lecturas_previas_despejadas_excluyen_una_pieza_que_ya_estaba():
    caja = Postura(105, 55, 90)
    robot = Postura(caja.x, caja.y, 0)
    pieza = replace(OBJETIVO, x=125, y=25)
    lectura = LecturaNavegacion(0, _malla_real(), robot, caja, piezas_nuevas=(pieza,))
    vigilancia = seleccion_piezas.VigilanciaCaja(OBJETIVO)
    vigilancia.antes(lectura)
    vigilancia.antes(replace(lectura, instante=1))
    vigilancia.despues(replace(lectura, instante=2))
    vigilancia.despues(replace(lectura, instante=3))
    assert vigilancia.caida is None


def test_caida_exige_dos_lecturas_distintas_en_el_mismo_sitio():
    caja = Postura(35, 65, 180)
    pieza = replace(OBJETIVO, y=130)
    otra = replace(pieza, x=45)
    vigilancia = seleccion_piezas.VigilanciaCaja(OBJETIVO)
    lectura = LecturaNavegacion(0, _malla_real(), ROBOT, caja, piezas_nuevas=(pieza,))
    vigilancia.despues(lectura)
    vigilancia.despues(lectura)
    vigilancia.despues(replace(lectura, instante=1, piezas_nuevas=None))
    vigilancia.despues(replace(lectura, instante=2, piezas_nuevas=(otra,)))
    assert vigilancia.caida is None
    movida = replace(otra, etiqueta="2x6 morado", x=44)
    vigilancia.despues(replace(lectura, instante=3, piezas_nuevas=(movida,)))
    assert vigilancia.caida == movida


@pytest.mark.parametrize(("lateral", "caida"), [(12, False), (-12, True), (24, True)])
def test_solo_se_proyecta_hacia_el_lado_opuesto_al_tripode(lateral, caida):
    caja = Postura(85, 55, 90)
    pieza = replace(OBJETIVO, x=115, y=caja.y + lateral)
    lectura = LecturaNavegacion(
        0, _malla_real(), Postura(35, 55, 0), caja, piezas_nuevas=(pieza,)
    )
    vigilancia = seleccion_piezas.VigilanciaCaja(OBJETIVO)
    vigilancia.despues(lectura)
    vigilancia.despues(replace(lectura, instante=1))
    assert vigilancia.caida == (pieza if caida else None)


@pytest.mark.parametrize(
    ("robot", "tapada"),
    [
        (Postura(35, 25, 90), True),
        (Postura(56, 34, 135), True),
        (Postura(66, 34, 135), False),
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


def test_sin_exceptuadas_filtra_por_color_tamano_y_numero():
    blanca = PiezaSituada("2x4 blanco", "B2", 15, 15, 1)
    azul_grande = PiezaSituada("2x6 azul", "C3", 25, 25, 2)
    morada = PiezaSituada("2x4 morado", "D4", 35, 35, 5)
    verde_sin_numero = PiezaSituada("2x4 verde", "E5", 45, 45)
    piezas = (blanca, azul_grande, morada, verde_sin_numero)

    assert sin_exceptuadas(piezas, {"accion": "recoger"}) == list(piezas)
    assert sin_exceptuadas(piezas, {"excepto": ["blanco"]}) == [
        azul_grande,
        morada,
        verde_sin_numero,
    ]
    assert sin_exceptuadas(piezas, {"excepto": ["2x6"]}) == [
        blanca,
        morada,
        verde_sin_numero,
    ]
    assert sin_exceptuadas(piezas, {"excepto": [5]}) == [
        blanca,
        azul_grande,
        verde_sin_numero,
    ]
    assert sin_exceptuadas(piezas, {"excepto": ["blanco", "2x6", 5]}) == [
        verde_sin_numero
    ]


# Posturas del 28-dic: tras soltar la azul en L7, la app iba a por otra en M9.
ANTE_LA_CAJA = LecturaNavegacion(
    0, _malla_real(), Postura(115, 75, 359), Postura(119, 69, 88)
)
JUNTO_A_LA_CAJA = PiezaSituada("2x2 azul", "M9", 125, 85, 5)


def test_la_pieza_vista_en_alto_al_soltarla_no_se_recuerda_en_el_suelo():
    memoria = MemoriaSuelo((OBJETIVO,))
    for ahora in (0, 0.5, 1):
        vistas = memoria.completar([JUNTO_A_LA_CAJA], ANTE_LA_CAJA, ahora)
        assert JUNTO_A_LA_CAJA in vistas
    assert memoria.completar([], ANTE_LA_CAJA, 1.1) == []


def test_la_que_ya_estaba_junto_a_la_caja_se_recuerda_al_ir_a_soltar():
    memoria = MemoriaSuelo()
    memoria.completar([JUNTO_A_LA_CAJA], replace(ANTE_LA_CAJA, robot=ROBOT), 0)
    memoria.completar([JUNTO_A_LA_CAJA], ANTE_LA_CAJA, 1)
    assert memoria.completar([], ANTE_LA_CAJA, 60) == [JUNTO_A_LA_CAJA]


def test_la_que_cambia_de_numero_junto_a_la_caja_se_sigue_recordando():
    memoria = MemoriaSuelo()
    memoria.completar([JUNTO_A_LA_CAJA], replace(ANTE_LA_CAJA, robot=ROBOT), 0)
    renumerada = replace(JUNTO_A_LA_CAJA, numero=9)
    memoria.completar([renumerada], ANTE_LA_CAJA, 1)
    assert memoria.completar([], ANTE_LA_CAJA, 60) == [renumerada]


def test_congelada_no_apunta_lo_nuevo_ni_olvida_lo_que_sabia():
    memoria = MemoriaSuelo((OBJETIVO,))
    tapando = LecturaNavegacion(0, _malla_real(), Postura(35, 25, 90))
    memoria.congelada = True
    for ahora in (0, 5):
        assert ARRIBA in memoria.completar(
            [ARRIBA], replace(tapando, robot=ROBOT), ahora
        )
    memoria.congelada = False
    assert memoria.completar([], tapando, 6) == [OBJETIVO]


# 28-dic: el robot, ante la blanca de A9, tapaba la amarilla de B12 y se olvidó de ella.
@pytest.mark.parametrize("robot", [(37, 104, -178), (39, 98, 177), (40, 90, 165)])
def test_recuerda_la_que_tapan_las_ruedas_o_el_brazo(robot):
    amarilla = PiezaSituada("2x6 amarillo", "B12", 15, 115)
    lectura = LecturaNavegacion(0, _malla_real((60, -162, 134)), Postura(*robot))
    memoria = MemoriaSuelo((amarilla,))
    for ahora in (0, 5, 60):
        assert memoria.completar([], lectura, ahora) == [amarilla]


def test_la_tapada_que_aparece_empujada_no_se_cuenta_dos_veces():
    tapando = LecturaNavegacion(0, _malla_real(), Postura(35, 25, 90))
    memoria = MemoriaSuelo((OBJETIVO,))
    empujada = replace(OBJETIVO, y=OBJETIVO.y + 4)
    assert memoria.completar([empujada], tapando, 0) == [empujada]
    lejana = replace(OBJETIVO, y=OBJETIVO.y + 8)
    assert MemoriaSuelo((OBJETIVO,)).completar([lejana], tapando, 0) == [
        lejana,
        OBJETIVO,
    ]
