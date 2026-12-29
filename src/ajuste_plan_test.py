"""Planes que la IA partió en varios pasos y acabaron en otra pieza."""

import pytest

from ajuste_plan import ajustar_plan
from plan_ordenes import validar_plan

# --- Constantes ---

CONTEXTO = {
    "deposito": "L7",
    "lleva_pieza": False,
    "piezas": [
        {"numero": 22, "pieza": "2x4 morado", "casilla": "K2"},
        {"numero": 3, "pieza": "2x6 azul", "casilla": "C2"},
        {"numero": 17, "pieza": "2x6 amarillo", "casilla": "B8"},
        {"numero": 23, "pieza": "2x6 azul", "casilla": "F13"},
        {"numero": 7, "pieza": "2x4 morado", "casilla": "L12"},
    ],
}
AL_DEPOSITO = {"accion": "ir", "casilla": "Depósito"}


# --- Internas ---


def _ir(casilla, **resto):
    return {"accion": "ir", "casilla": casilla, **resto}


def _acercarse(**pieza):
    return {"accion": "acercarse", **pieza}


def _recoger(**pieza):
    return {"accion": "recoger", **pieza}


def _ajustar(pasos, contexto=CONTEXTO):
    return ajustar_plan(validar_plan(pasos), contexto)


# --- Pruebas ---


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        (
            [
                _ir("L12"),
                _acercarse(numero=7, color="morado"),
                _recoger(color="morado"),
            ],
            [_recoger(numero=7, color="morado")],
        ),
        (
            [
                _ir("F13"),
                _acercarse(numero=23, color="azul"),
                _recoger(color="azul"),
                _ir("L7"),
            ],
            [_recoger(numero=23, color="azul")],
        ),
        (
            [_ir("B8"), _recoger(color="amarillo")],
            [_recoger(numero=17, color="amarillo")],
        ),
        ([_ir("L12"), _recoger(numero=7)], [_recoger(numero=7)]),
        ([_ir("K2"), _recoger(numero=7)], [_recoger(numero=7)]),
        ([_acercarse(numero=7), _recoger(numero=7)], [_recoger(numero=7)]),
        (
            [_acercarse(numero=7), _recoger(color="morado")],
            [_recoger(numero=7, color="morado")],
        ),
        (
            [_acercarse(color="azul", cual="lejana"), _recoger(depositar=False)],
            [_recoger(color="azul", cual="lejana", depositar=False)],
        ),
        (
            [
                _recoger(numero=7),
                AL_DEPOSITO,
                _recoger(numero=22),
                AL_DEPOSITO,
                {"accion": "depositar"},
            ],
            [_recoger(numero=7), _recoger(numero=22)],
        ),
    ],
)
def test_un_solo_recoger_conserva_la_pieza_pedida(pasos, esperado) -> None:
    assert _ajustar(pasos) == validar_plan(esperado)


@pytest.mark.parametrize(
    "pasos",
    [
        [_acercarse(color="azul"), _recoger(color="morado")],
        [_acercarse(numero=7), _recoger(numero=22)],
        [_acercarse(numero=7), _recoger(color="amarillo")],
        [_acercarse(color="azul"), _recoger(tamano="2x4")],
        [_acercarse(lado="izquierda"), _recoger(color="morado")],
        [_acercarse(numero=7), _recoger(cual="lejana")],
        [_acercarse(numero=7), _recoger(color="morado", cuantas="todas")],
        [_ir("G7"), _recoger(numero=7)],
        [_ir("G7"), _recoger(color="morado")],
        [_ir("L12", rumbo=90), _recoger(numero=7)],
        [_ir("L12"), _recoger(color="azul")],
        [_recoger(numero=7, depositar=False), AL_DEPOSITO],
        [_recoger(numero=7), _ir("G7")],
        [AL_DEPOSITO, _recoger(numero=7)],
    ],
)
def test_respeta_los_pasos_que_piden_otra_cosa(pasos) -> None:
    assert _ajustar(pasos) == validar_plan(pasos)


def test_sin_ver_las_piezas_no_adivina() -> None:
    pasos = validar_plan([_ir("L12"), _recoger(color="morado")])
    for piezas in (None, [], [{"pieza": "2x4 morado", "casilla": "L12"}]):
        assert ajustar_plan(pasos, {"piezas": piezas}) == pasos


@pytest.mark.parametrize("rasgos", [{"color": "amarillo"}, {"tamano": "2x2"}])
def test_un_numero_que_no_cuadra_con_la_pieza_no_se_ejecuta(rasgos) -> None:
    with pytest.raises(ValueError, match="La pieza 7 es 2x4 morado"):
        _ajustar([_recoger(numero=7, **rasgos)])


def test_un_numero_que_no_se_ve_lo_decide_la_navegacion() -> None:
    assert _ajustar([_recoger(numero=40)]) == validar_plan([_recoger(numero=40)])


@pytest.mark.parametrize(
    "pasos",
    [
        [_acercarse(numero=7), _recoger(excepto=["blanco"])],
        [_acercarse(color="morado"), _recoger(excepto=["morado"])],
        [_ir("L12"), _recoger(excepto=["blanco"])],
    ],
)
def test_recoger_con_excepto_no_se_fusiona_con_paso_previo(pasos) -> None:
    assert _ajustar(pasos) == validar_plan(pasos)


def test_recoger_con_excepto_quita_deposito_redundante() -> None:
    pasos = [_recoger(cuantas="todas", excepto=["blanco"]), AL_DEPOSITO]
    assert _ajustar(pasos) == validar_plan(
        [_recoger(cuantas="todas", excepto=["blanco"])]
    )
