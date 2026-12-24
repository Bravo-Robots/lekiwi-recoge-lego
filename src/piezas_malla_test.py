from dataclasses import replace
from types import SimpleNamespace

import pytest

from piezas_malla import (
    MEMORIA_S,
    MemoriaPiezas,
    PiezaNoVista,
    PiezaSituada,
    elegir_pieza,
)

# --- Constantes ---

MORADA = PiezaSituada("2x4 morado", "B2", 15, 15)
MORADA_LEJOS = PiezaSituada("2x2 morado", "J5", 95, 45)
VERDE = PiezaSituada("2x4 verde", "C4", 25, 35)
ORIGEN = (0, 0)
PERIODO_S = 0.1


# --- Internas ---


def _lectura(instante, piezas, malla="a"):
    return SimpleNamespace(instante=instante, piezas_nuevas=piezas, version_malla=malla)


def _anotar(memoria, *resultados):
    for turno, piezas in enumerate(resultados):
        memoria.anotar(_lectura(turno * PERIODO_S, piezas))
    return (len(resultados) - 1) * PERIODO_S


# --- Entrada ---


def test_un_parpadeo_no_borra_la_pieza_ni_una_falsa_la_inventa():
    memoria = MemoriaPiezas()
    ahora = _anotar(memoria, (MORADA,), (), (MORADA, VERDE), (MORADA,))
    assert memoria.confirmadas(ahora) == (replace(MORADA, numero=1),)


def test_etiqueta_y_posicion_de_una_pieza_que_baila():
    memoria = MemoriaPiezas()
    dudosa = PiezaSituada("2x2 morado", "B2", 15.4, 15.2)
    ultima = PiezaSituada("2x4 morado", "B2", 15.6, 15.1)
    ahora = _anotar(memoria, (MORADA,), (dudosa,), (ultima,))
    assert memoria.confirmadas(ahora) == (
        replace(dudosa, etiqueta="2x4 morado", numero=1),
    )


def test_piezas_iguales_pegadas_siguen_siendo_dos():
    memoria = MemoriaPiezas()
    vecina = PiezaSituada("2x4 morado", "B2", 15, 16.6)
    ahora = _anotar(memoria, *[(MORADA, vecina)] * 3)
    assert memoria.confirmadas(ahora) == (
        replace(MORADA, numero=1),
        replace(vecina, numero=2),
    )


def test_una_pieza_vista_doble_en_una_sola_imagen_no_cuenta_dos_veces():
    memoria = MemoriaPiezas()
    doble = PiezaSituada("2x4 morado", "B2", 15.8, 15)
    ahora = _anotar(memoria, (MORADA, doble), (), (), ())
    assert memoria.confirmadas(ahora) == ()


def test_una_pieza_larga_que_oscila_sigue_siendo_una():
    memoria = MemoriaPiezas()
    oscilada = PiezaSituada("2x4 morado", "B2", 16.6, 15)
    ahora = _anotar(memoria, *[(MORADA,), (oscilada,)] * 3)
    assert len(memoria.confirmadas(ahora)) == 1


def test_un_salto_del_centro_no_parte_la_pieza_en_dos():
    memoria = MemoriaPiezas()
    saltada = PiezaSituada("2x4 morado", "B2", 17.4, 15)
    vuelta = PiezaSituada("2x4 morado", "B2", 14.8, 15)
    resultados = [(MORADA,)] * 3 + [(saltada,), ()] + [(vuelta,)] * 4
    (pieza,) = memoria.confirmadas(_anotar(memoria, *resultados))
    assert pieza in (replace(MORADA, numero=1), replace(vuelta, numero=1))


def test_dos_piezas_juntas_que_parpadean_siguen_siendo_dos():
    memoria = MemoriaPiezas()
    azul = PiezaSituada("2x2 azul", "B2", 15, 15)
    morada = PiezaSituada("2x2 morado", "B2", 17, 15)
    resultados = (azul,), (morada,), (azul, morada), (azul, morada), (morada,)
    ahora = _anotar(memoria, *resultados)
    assert set(memoria.confirmadas(ahora)) == {
        replace(azul, numero=1),
        replace(morada, numero=2),
    }


@pytest.mark.parametrize("turno", [0, 4, 8])
@pytest.mark.parametrize("x_falsa", [49.8, 50.4])
def test_una_falsa_pegada_a_la_real_no_la_duplica_ni_la_borra(turno, x_falsa):
    memoria = MemoriaPiezas()
    falsa = PiezaSituada("2x4 azul", "F6", x_falsa, 50)
    resultados = [
        (PiezaSituada("2x4 morado", "F6", 50.3 if numero % 2 else 49.9, 50),)
        for numero in range(9)
    ]
    resultados[turno] += (falsa,)
    resultados += [(), ()]
    (pieza,) = memoria.confirmadas(_anotar(memoria, *resultados))
    assert pieza.etiqueta == "2x4 morado"


def test_yolo_atascado_no_mantiene_vivas_las_piezas():
    memoria = MemoriaPiezas()
    _anotar(memoria, (MORADA,))
    memoria.anotar(_lectura(MEMORIA_S, None))
    assert memoria.confirmadas(MEMORIA_S) == (replace(MORADA, numero=1),)
    assert memoria.confirmadas(MEMORIA_S + PERIODO_S) is None


def test_al_cambiar_la_malla_olvida_las_piezas():
    memoria = MemoriaPiezas()
    ahora = _anotar(memoria, (MORADA,), (MORADA,))
    memoria.anotar(_lectura(ahora, None, "b"))
    assert memoria.confirmadas(ahora) is None


def test_sin_lecturas_recientes_no_es_lo_mismo_que_sin_piezas():
    memoria = MemoriaPiezas()
    assert memoria.confirmadas(0) is None
    ahora = _anotar(memoria, (), ())
    assert memoria.confirmadas(ahora) == ()
    assert memoria.confirmadas(ahora + MEMORIA_S + PERIODO_S) is None


@pytest.mark.parametrize(
    "pedida, elegida",
    [
        ({"cual": "cercana"}, MORADA),
        ({"cual": "lejana"}, MORADA_LEJOS),
        ({"cual": "lejana", "tamano": "2x4"}, VERDE),
        ({"cual": "lejana", "tamano": "2x4", "color": "morado"}, MORADA),
    ],
)
def test_elegir_pieza(pedida, elegida):
    assert elegir_pieza((VERDE, MORADA_LEJOS, MORADA), pedida, ORIGEN) == elegida


@pytest.mark.parametrize(
    "pedida, motivo",
    [
        ({"color": "azul"}, "No veo ninguna pieza azul en la malla."),
        ({"color": "verde", "tamano": "2x2"}, "No veo ninguna pieza 2x2 verde en"),
    ],
)
def test_no_elige_otra_si_no_ve_la_pedida(pedida, motivo):
    with pytest.raises(PiezaNoVista, match=motivo):
        elegir_pieza((VERDE, MORADA), {"cual": "cercana", **pedida}, ORIGEN)


def test_sin_ninguna_pieza():
    with pytest.raises(PiezaNoVista, match="No veo ninguna pieza en la malla."):
        elegir_pieza((), {"cual": "cercana"}, ORIGEN)


def test_numero_con_tamano_y_color_tiene_prioridad_sobre_distancia():
    pedida = replace(MORADA_LEJOS, numero=4)
    paso = {"numero": 4, "color": "morado", "tamano": "2x2"}
    assert elegir_pieza((replace(MORADA, numero=1), pedida), paso, ORIGEN) is pedida


@pytest.mark.parametrize("rasgo", [{"color": "verde"}, {"tamano": "2x6"}])
def test_numero_con_rasgos_distintos_dice_cual_es(rasgo):
    piezas = (replace(MORADA, numero=4), replace(VERDE, numero=2))
    with pytest.raises(PiezaNoVista, match=r"^La 4 es 2x4 morado\.$"):
        elegir_pieza(piezas, {"numero": 4, **rasgo}, ORIGEN)


def test_numero_ausente_no_elige_otra_igual():
    with pytest.raises(PiezaNoVista, match="No veo la pieza 4"):
        elegir_pieza((replace(MORADA, numero=3),), {"numero": 4}, ORIGEN)


def test_numero_duplicado_se_rechaza_y_dice_el_numero():
    piezas = (replace(MORADA, numero=4), replace(MORADA_LEJOS, numero=4))
    with pytest.raises(PiezaNoVista, match="4"):
        elegir_pieza(piezas, {"numero": 4}, ORIGEN)
