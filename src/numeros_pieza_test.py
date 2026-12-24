from dataclasses import replace
from random import Random
from types import SimpleNamespace

import pytest

from numeros_pieza import CAMBIO_SITIO_S
from piezas_malla import MemoriaPiezas, PiezaSituada

# --- Constantes ---

AZUL = PiezaSituada("2x2 azul", "B2", 15, 15)
VECINA = replace(AZUL, x=16.6)
VERDE = PiezaSituada("2x4 verde", "B5", 15, 45)
LEJOS = replace(AZUL, x=90, casilla="J2")
CONFUNDIDA = replace(AZUL, etiqueta="2x4 morado")
RUIDO_CM = 0.4
PARPADEO = 0.15
CONFUSION = 0.05
DURACION_OCULTACION = 35
CICLO_OCULTACION = 8
TURNOS = 500
SEMILLA = 194
PERIODO_S = 0.1
POSICIONES = (15, 16.6, 18.2, 65, 66.6, 105)


# --- Internas ---


def _lectura(instante, piezas, version="a"):
    return SimpleNamespace(
        instante=instante, piezas_nuevas=piezas, version_malla=version
    )


def _numeros(memoria, instante, piezas):
    memoria.anotar(_lectura(instante, piezas))
    return {pieza.punto: pieza.numero for pieza in memoria.confirmadas(instante)}


def _escena(azar, turno):
    visibles = []
    for numero, centro in enumerate(POSICIONES, 1):
        if turno and (
            azar.random() < PARPADEO
            or (turno // DURACION_OCULTACION) % CICLO_OCULTACION == numero
        ):
            continue
        x = centro + azar.uniform(-RUIDO_CM, RUIDO_CM)
        y = AZUL.y + azar.uniform(-RUIDO_CM, RUIDO_CM)
        pieza = CONFUNDIDA if azar.random() < CONFUSION else AZUL
        visibles.append((numero, replace(pieza, x=x, y=y)))
    azar.shuffle(visibles)
    return visibles


# --- Pruebas ---


def test_orden_global_por_aparicion_luego_x_luego_y():
    memoria = MemoriaPiezas()
    assert _numeros(memoria, 0, (VECINA, VERDE, AZUL)) == {
        AZUL.punto: 1,
        VERDE.punto: 2,
        VECINA.punto: 3,
    }
    izquierda = replace(VERDE, x=5)
    piezas = (izquierda, AZUL, VERDE, VECINA)
    _numeros(memoria, 1, piezas)
    assert _numeros(memoria, 1.1, piezas)[izquierda.punto] == 4


def test_una_falsa_no_gasta_numero():
    memoria = MemoriaPiezas()
    for turno, piezas in enumerate(
        [(AZUL,), (AZUL, VERDE), (AZUL,), (AZUL, LEJOS), (LEJOS, AZUL), (LEJOS, AZUL)]
    ):
        numeros = _numeros(memoria, turno * PERIODO_S, piezas)
    assert numeros == {AZUL.punto: 1, LEJOS.punto: 2}


@pytest.mark.parametrize("espera, numero", [(4.99, 1), (CAMBIO_SITIO_S, 2), (60, 2)])
def test_cambio_desde_la_ultima_deteccion_real(espera, numero):
    memoria = MemoriaPiezas()
    _numeros(memoria, 0, (AZUL,))
    _numeros(memoria, 1, ())
    assert _numeros(memoria, espera, (LEJOS,)) == {LEJOS.punto: numero}


def test_oculta_minutos_y_recalibrada_conserva_numero():
    memoria = MemoriaPiezas()
    _numeros(memoria, 0, (AZUL, VERDE))
    _numeros(memoria, 60, (VERDE,))
    memoria.anotar(_lectura(120, (VERDE, AZUL), "b"))
    assert [pieza.numero for pieza in memoria.confirmadas(120)] == [1, 2]


@pytest.mark.parametrize("paso", [0.4, 0.8, 1.0])
def test_movimiento_continuo_y_confusiones(paso):
    memoria = MemoriaPiezas()
    for turno in range(80):
        pieza = CONFUNDIDA if turno in (20, 21, 22) else AZUL
        vista = replace(pieza, x=pieza.x + turno * paso)
        instante = turno * PERIODO_S
        assert memoria.anotar(_lectura(instante, (vista,))) == (1,)
        (confirmada,) = memoria.confirmadas(instante)
        assert confirmada.numero == 1
        assert confirmada.x == pytest.approx(vista.x, abs=1.2)


def test_simulacion_iguales_pegadas_con_ruido_parpadeos_y_oclusiones():
    memoria = MemoriaPiezas()
    azar = Random(SEMILLA)
    cambios = observaciones = 0
    for turno in range(TURNOS):
        visibles = _escena(azar, turno)
        piezas = tuple(pieza for _, pieza in visibles)
        numeros = memoria.anotar(_lectura(turno * PERIODO_S, piezas))
        for (esperado, _), numero in zip(visibles, numeros, strict=True):
            observaciones += 1
            cambios += numero != esperado
    print(
        f"{TURNOS} imágenes, {observaciones} detecciones, {cambios} cambios indebidos"
    )
    assert cambios == 0


def test_confirmadas_a_la_vez_respeta_la_primera_aparicion():
    memoria = MemoriaPiezas()
    for turno, piezas in enumerate([(), (VERDE,), (AZUL,), (VERDE, AZUL)]):
        numeros = _numeros(memoria, turno * PERIODO_S, piezas)
    assert numeros == {VERDE.punto: 1, AZUL.punto: 2}


def test_una_pieza_discrepante_lejos_no_hereda_el_numero():
    memoria = MemoriaPiezas()
    _numeros(memoria, 0, (AZUL,))
    assert _numeros(memoria, 2, (VERDE,)) == {VERDE.punto: 2}
    assert _numeros(memoria, 60, (AZUL, VERDE)) == {AZUL.punto: 1, VERDE.punto: 2}


def test_salto_hereda_de_la_mas_cercana_disponible():
    memoria = MemoriaPiezas()
    _numeros(memoria, 0, (AZUL, LEJOS))
    movida = replace(LEJOS, x=80)
    assert _numeros(memoria, 2, (movida,)) == {movida.punto: 2}


def test_plazo_del_salto_hasta_la_aparicion_aunque_se_confirme_mas_tarde():
    memoria = MemoriaPiezas()
    _numeros(memoria, 0, (AZUL,))
    _numeros(memoria, 4, ())
    assert memoria.anotar(_lectura(4.9, (LEJOS,))) == (None,)
    assert memoria.anotar(_lectura(5.1, (LEJOS,))) == (1,)


def test_no_hereda_de_una_pieza_que_volvio_antes_de_confirmarse():
    memoria = MemoriaPiezas()
    for turno in range(10):
        _numeros(memoria, turno * PERIODO_S, (AZUL,))
    for turno in range(10, 20):
        piezas = (LEJOS, AZUL) if turno == 11 else (LEJOS,)
        numeros = _numeros(memoria, turno * PERIODO_S, piezas)
    assert numeros == {LEJOS.punto: 2}
