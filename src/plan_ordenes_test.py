"""Pruebas de validación de datos y resumen de planes de órdenes."""

from __future__ import annotations

from typing import Any

import pytest

import plan_ordenes
from plan_ordenes import DEPOSITO_DESTINO, resumen_plan, validar_plan

# --- Pruebas de validación ---


def test_no_existe_respaldo_plan() -> None:
    assert not hasattr(plan_ordenes, "respaldo_plan")


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        ([{"accion": "ir", "casilla": "H7"}], [{"accion": "ir", "casilla": "H7"}]),
        ([{"accion": "ir", "casilla": "h7"}], [{"accion": "ir", "casilla": "H7"}]),
        (
            [{"accion": "ir", "casilla": "deposito"}],
            [{"accion": "ir", "casilla": DEPOSITO_DESTINO}],
        ),
        (
            [{"accion": "ir", "casilla": "H7", "giro": -90}],
            [{"accion": "ir", "casilla": "H7", "giro": -90}],
        ),
        (
            [{"accion": "ir", "casilla": "H7", "rumbo": 180}],
            [{"accion": "ir", "casilla": "H7", "rumbo": 180}],
        ),
        ([{"accion": "girar", "grados": 5}], [{"accion": "girar", "grados": 5}]),
        ([{"accion": "girar", "grados": -180}], [{"accion": "girar", "grados": -180}]),
        ([{"accion": "orientar", "rumbo": 0}], [{"accion": "orientar", "rumbo": 0}]),
        (
            [{"accion": "orientar", "rumbo": 359}],
            [{"accion": "orientar", "rumbo": 359}],
        ),
        (
            [{"accion": "mirar", "casilla": "Depósito"}],
            [{"accion": "mirar", "casilla": DEPOSITO_DESTINO}],
        ),
        (
            [{"accion": "mover", "hacia": "delante", "cm": 20}],
            [{"accion": "mover", "hacia": "delante", "cm": 20}],
        ),
        (
            [{"accion": "mover", "hacia": "arriba derecha", "cm": 100}],
            [{"accion": "mover", "hacia": "arriba derecha", "cm": 100}],
        ),
        ([{"accion": "volver"}], [{"accion": "volver"}]),
        ([{"accion": "inicio"}], [{"accion": "inicio"}]),
        ([{"accion": "guardar_inicio"}], [{"accion": "guardar_inicio"}]),
        ([{"accion": "velocidad", "cm_s": 5}], [{"accion": "velocidad", "cm_s": 5}]),
        ([{"accion": "velocidad", "cm_s": 15}], [{"accion": "velocidad", "cm_s": 15}]),
        (
            [{"accion": "esperar", "segundos": 1}],
            [{"accion": "esperar", "segundos": 1}],
        ),
        (
            [{"accion": "esperar", "segundos": 60}],
            [{"accion": "esperar", "segundos": 60}],
        ),
        (
            [
                {"accion": "ir", "casilla": "G11"},
                {"accion": "esperar", "segundos": 5},
                {"accion": "volver"},
            ],
            [
                {"accion": "ir", "casilla": "G11"},
                {"accion": "esperar", "segundos": 5},
                {"accion": "volver"},
            ],
        ),
    ],
)
def test_validar_plan_acepta_pasos_validos(
    pasos: list[dict[str, Any]], esperado: list[dict[str, Any]]
) -> None:
    assert validar_plan(pasos) == esperado


@pytest.mark.parametrize(
    "pasos",
    [
        None,
        {"accion": "ir", "casilla": "H7"},
        [],
        [{"accion": "volver"}] * 11,
        ["ir H7"],
        [{"accion": "parar"}],
        [{"accion": "volar"}],
        [{"accion": "ir", "casilla": "G0"}],
        [{"accion": "ir", "casilla": "G100"}],
        [{"accion": "ir", "casilla": "G11 y H3"}],
        [{"accion": "ir", "casilla": 11}],
        [{"accion": "ir", "casilla": "Depósito", "giro": -90}],
        [{"accion": "ir", "casilla": "Depósito", "rumbo": 90}],
        [{"accion": "ir", "casilla": "H7", "giro": -90, "rumbo": 90}],
        [{"accion": "ir", "casilla": "H7", "giro": 4}],
        [{"accion": "ir", "casilla": "H7", "giro": -181}],
        [{"accion": "ir", "casilla": "H7", "rumbo": 360}],
        [{"accion": "ir", "casilla": "H7", "extra": 1}],
        [{"accion": "girar", "grados": 0}],
        [{"accion": "girar", "grados": 4}],
        [{"accion": "girar", "grados": 181}],
        [{"accion": "girar", "grados": True}],
        [{"accion": "girar", "grados": 90.0}],
        [{"accion": "orientar", "rumbo": -1}],
        [{"accion": "orientar", "rumbo": 360}],
        [{"accion": "orientar", "rumbo": False}],
        [{"accion": "mirar", "casilla": ""}],
        [{"accion": "mover", "cm": 20}],
        [{"accion": "mover", "hacia": "derecha"}],
        [{"accion": "mover", "hacia": "derecha", "cm": 4}],
        [{"accion": "mover", "hacia": "derecha", "cm": 101}],
        [{"accion": "mover", "hacia": "derecha", "cm": True}],
        [{"accion": "mover", "hacia": "derecha", "cm": -20}],
        [{"accion": "mover", "hacia": "derecha arriba", "cm": 20}],
        [{"accion": "mover", "hacia": ["derecha"], "cm": 20}],
        [{"accion": "orientar", "hacia": "arriba", "rumbo": 90}],
        [{"accion": "orientar", "hacia": "tu derecha"}],
        [{"accion": "acercarse", "lado": "delante"}],
        [{"accion": "acercarse", "lado": "arriba", "respecto": "C4"}],
        [{"accion": "acercarse", "lado": "arriba", "cual": "lejana"}],
        [{"accion": ["mover"], "hacia": "derecha", "cm": 20}],
        [{"accion": "volver", "extra": 1}],
        [{"accion": "inicio", "casilla": "A1"}],
        [{"accion": "guardar_inicio", "nombre": "casa"}],
        [{"accion": "velocidad", "cm_s": 4}],
        [{"accion": "velocidad", "cm_s": 16}],
        [{"accion": "esperar", "segundos": 0}],
        [{"accion": "esperar", "segundos": 61}],
    ],
)
def test_validar_plan_rechaza_planes_invalidos(pasos: Any) -> None:
    with pytest.raises(ValueError):
        validar_plan(pasos)


# --- Pruebas de resumen ---


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        ([], ""),
        ([{"accion": "ir", "casilla": "H7"}], "H7"),
        (
            [{"accion": "ir", "casilla": "H7", "giro": -90}],
            "H7 girando 90° a la derecha",
        ),
        (
            [{"accion": "ir", "casilla": "H7", "giro": 45}],
            "H7 girando 45° a la izquierda",
        ),
        ([{"accion": "ir", "casilla": "H7", "rumbo": 180}], "H7 rumbo 180°"),
        ([{"accion": "girar", "grados": -90}], "Girar 90° a la derecha"),
        ([{"accion": "orientar", "rumbo": 90}], "Orientar a 90°"),
        ([{"accion": "mirar", "casilla": "H7"}], "Mirar a H7"),
        ([{"accion": "mirar", "casilla": "Depósito"}], "Mirar al Depósito"),
        ([{"accion": "mover", "hacia": "delante", "cm": 20}], "Avanzar 20 cm"),
        ([{"accion": "mover", "hacia": "atras", "cm": 15}], "Retroceder 15 cm"),
        (
            [{"accion": "mover", "hacia": "izquierda", "cm": 10}],
            "Mover 10 cm a la izquierda en la pantalla",
        ),
        (
            [{"accion": "mover", "hacia": "arriba derecha", "cm": 20}],
            "Mover 20 cm arriba a la derecha en la pantalla",
        ),
        (
            [{"accion": "mover", "hacia": "tu derecha", "cm": 20}],
            "Mover 20 cm a la derecha del robot",
        ),
        (
            [{"accion": "orientar", "hacia": "arriba"}],
            "Mirar arriba en la pantalla",
        ),
        ([{"accion": "volver"}], "Volver"),
        ([{"accion": "inicio"}], "Ir al inicio"),
        ([{"accion": "guardar_inicio"}], "Guardar inicio"),
        ([{"accion": "velocidad", "cm_s": 12}], "Velocidad 12 cm/s"),
        ([{"accion": "esperar", "segundos": 5}], "Esperar 5 s"),
        (
            [
                {"accion": "ir", "casilla": "G11"},
                {"accion": "esperar", "segundos": 5},
                {"accion": "volver"},
            ],
            "G11 → Esperar 5 s → Volver",
        ),
    ],
)
def test_resumen_plan(pasos: list[dict[str, Any]], esperado: str) -> None:
    assert resumen_plan(pasos) == esperado


# --- Pruebas de piezas ---


def test_piezas_coinciden_con_las_del_servidor() -> None:
    import grabacion_servidor

    assert plan_ordenes.PIEZAS_EXISTENTES == grabacion_servidor.PIEZAS_REALES
    assert plan_ordenes.COLORES_PIEZA == grabacion_servidor.COLORES


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        (
            [{"accion": "acercarse"}],
            [{"accion": "acercarse", "cual": "cercana"}],
        ),
        (
            [
                {
                    "accion": "acercarse",
                    "respecto": "deposito",
                    "tamano": "2x4",
                    "color": "morado",
                    "cual": "lejana",
                }
            ],
            [
                {
                    "accion": "acercarse",
                    "cual": "lejana",
                    "color": "morado",
                    "tamano": "2x4",
                    "respecto": DEPOSITO_DESTINO,
                }
            ],
        ),
        (
            [{"accion": "mirar", "color": "azul", "respecto": "c4"}],
            [{"accion": "mirar", "cual": "cercana", "color": "azul", "respecto": "C4"}],
        ),
    ],
)
def test_valida_pasos_de_pieza(
    pasos: list[dict[str, Any]], esperado: list[dict[str, Any]]
) -> None:
    assert validar_plan(pasos) == esperado


@pytest.mark.parametrize(
    ("paso", "texto_error"),
    [
        ({"accion": "acercarse", "color": "rojo"}, "azul, amarillo"),
        ({"accion": "acercarse", "tamano": "2x8"}, "2x2, 2x4, 2x6"),
        ({"accion": "acercarse", "cual": "media"}, "cercana, lejana"),
        (
            {"accion": "acercarse", "color": "morado", "tamano": "2x6"},
            "azul, amarillo, naranja",
        ),
        ({"accion": "acercarse", "casilla": "C4"}, "casilla"),
        ({"accion": "mirar", "casilla": "C4", "color": "azul"}, "no ambos"),
        ({"accion": "acercarse", "respecto": "C4 y D5"}, "Casilla no válida"),
    ],
)
def test_rechaza_pasos_de_pieza_invalidos(
    paso: dict[str, Any], texto_error: str
) -> None:
    with pytest.raises(ValueError, match=texto_error):
        validar_plan([paso])


@pytest.mark.parametrize(
    ("paso", "resumen"),
    [
        (
            {
                "accion": "acercarse",
                "cual": "lejana",
                "color": "morado",
                "tamano": "2x4",
            },
            "Pieza 2x4 morada más lejana",
        ),
        (
            {"accion": "mirar", "cual": "cercana", "color": "azul"},
            "Mirar a la pieza azul más cercana",
        ),
        (
            {"accion": "acercarse", "cual": "cercana", "respecto": "C4"},
            "Pieza más cercana a C4",
        ),
        (
            {"accion": "acercarse", "lado": "arriba derecha", "color": "morado"},
            "Pieza morada de arriba a la derecha",
        ),
        (
            {"accion": "mirar", "lado": "derecha", "tamano": "2x2"},
            "Mirar a la pieza 2x2 de la derecha",
        ),
        (
            {
                "accion": "mirar",
                "cual": "lejana",
                "color": "blanco",
                "respecto": DEPOSITO_DESTINO,
            },
            "Mirar a la pieza blanca más lejana al Depósito",
        ),
    ],
)
def test_resumen_de_pasos_de_pieza(paso: dict[str, Any], resumen: str) -> None:
    assert resumen_plan([paso]) == resumen


@pytest.mark.parametrize(
    ("paso", "casilla"),
    [
        ({"accion": "ir", "casilla": "J15"}, "J15"),
        ({"accion": "mirar", "casilla": "N1"}, "N1"),
        ({"accion": "acercarse", "cual": "cercana", "respecto": "A14"}, "A14"),
    ],
)
def test_casillas_fuera_de_la_malla(paso: dict[str, Any], casilla: str) -> None:
    malla = {"primera": "A1", "ultima": "M13"}
    with pytest.raises(
        ValueError, match=f"La casilla {casilla} no existe: la malla va de A1 a M13."
    ):
        plan_ordenes.comprobar_casillas_en_malla([paso], malla)


def test_casillas_dentro_de_la_malla_y_deposito() -> None:
    pasos = [
        {"accion": "ir", "casilla": "M13"},
        {"accion": "ir", "casilla": DEPOSITO_DESTINO},
        {"accion": "volver"},
    ]
    plan_ordenes.comprobar_casillas_en_malla(pasos, {"primera": "A1", "ultima": "M13"})


# --- Pruebas de recoger y depositar ---


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        (
            [{"accion": "recoger"}],
            [{"accion": "recoger", "cuantas": 1, "depositar": True, "cual": "cercana"}],
        ),
        (
            [{"accion": "recoger", "color": "morado", "tamano": "2x4"}],
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": True,
                    "cual": "cercana",
                    "color": "morado",
                    "tamano": "2x4",
                }
            ],
        ),
        (
            [{"accion": "recoger", "depositar": False, "color": "blanco"}],
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": False,
                    "cual": "cercana",
                    "color": "blanco",
                }
            ],
        ),
        (
            [{"accion": "recoger", "cuantas": "todas", "color": "morado"}],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "color": "morado",
                }
            ],
        ),
        (
            [{"accion": "recoger", "cuantas": 2, "lado": "izquierda"}],
            [
                {
                    "accion": "recoger",
                    "cuantas": 2,
                    "depositar": True,
                    "lado": "izquierda",
                }
            ],
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 20,
                    "cual": "lejana",
                    "respecto": "deposito",
                }
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": 20,
                    "depositar": True,
                    "cual": "lejana",
                    "respecto": DEPOSITO_DESTINO,
                }
            ],
        ),
        (
            [{"accion": "recoger", "cuantas": "todas", "lado": "arriba"}],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "lado": "arriba",
                }
            ],
        ),
        ([{"accion": "depositar"}], [{"accion": "depositar"}]),
        (
            [
                {"accion": "recoger", "cuantas": "todas", "color": "azul"},
                {"accion": "inicio"},
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "color": "azul",
                },
                {"accion": "inicio"},
            ],
        ),
    ],
)
def test_valida_pasos_de_recoger_y_depositar(
    pasos: list[dict[str, Any]], esperado: list[dict[str, Any]]
) -> None:
    assert validar_plan(pasos) == esperado


@pytest.mark.parametrize(
    ("paso", "texto_error"),
    [
        ({"accion": "recoger", "cuantas": 0}, "cuantas"),
        ({"accion": "recoger", "cuantas": -1}, "cuantas"),
        ({"accion": "recoger", "cuantas": 21}, "cuantas"),
        ({"accion": "recoger", "cuantas": True}, "cuantas"),
        ({"accion": "recoger", "cuantas": 2.0}, "cuantas"),
        ({"accion": "recoger", "cuantas": "varias"}, "cuantas"),
        ({"accion": "recoger", "depositar": "si"}, "booleano"),
        ({"accion": "recoger", "depositar": 1}, "booleano"),
        (
            {"accion": "recoger", "cuantas": 2, "depositar": False},
            "Solo puedo llevar una pieza en la pinza",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "depositar": False},
            "Solo puedo llevar una pieza en la pinza",
        ),
        (
            {"accion": "recoger", "color": "morado", "tamano": "2x6"},
            "azul, amarillo, naranja",
        ),
        ({"accion": "recoger", "lado": "arriba", "cual": "lejana"}, "lado"),
        ({"accion": "recoger", "casilla": "C4"}, "casilla"),
        ({"accion": "depositar", "casilla": "Depósito"}, "casilla"),
        ({"accion": "depositar", "color": "azul"}, "color"),
    ],
)
def test_rechaza_recoger_y_depositar_invalidos(
    paso: dict[str, Any], texto_error: str
) -> None:
    with pytest.raises(ValueError, match=texto_error):
        validar_plan([paso])


def test_recoger_comprueba_respecto_en_malla() -> None:
    paso = validar_plan([{"accion": "recoger", "cuantas": 2, "respecto": "Z9"}])[0]
    with pytest.raises(ValueError, match="Z9"):
        plan_ordenes.comprobar_casillas_en_malla(
            [paso], {"primera": "A1", "ultima": "M13"}
        )


@pytest.mark.parametrize(
    ("pasos", "resumen"),
    [
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "color": "morado",
                }
            ],
            "Recoger todas las piezas moradas y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                }
            ],
            "Recoger todas las piezas y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "lado": "arriba",
                }
            ],
            "Recoger todas las piezas de arriba y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "lejana",
                    "color": "verde",
                }
            ],
            "Recoger todas las piezas verdes empezando por la más lejana y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "respecto": DEPOSITO_DESTINO,
                }
            ],
            "Recoger todas las piezas empezando por la más cercana al Depósito y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 2,
                    "depositar": True,
                    "lado": "izquierda",
                }
            ],
            "Recoger las 2 piezas de la izquierda y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 3,
                    "depositar": True,
                    "cual": "lejana",
                }
            ],
            "Recoger las 3 piezas más lejanas y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 2,
                    "depositar": True,
                    "cual": "cercana",
                    "color": "azul",
                    "tamano": "2x6",
                    "respecto": "C4",
                }
            ],
            "Recoger las 2 piezas 2x6 azules más cercanas a C4 y dejarlas en la caja, una a una",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": True,
                    "cual": "cercana",
                    "color": "blanco",
                }
            ],
            "Recoger la pieza blanca más cercana y dejarla en la caja",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": False,
                    "cual": "cercana",
                    "color": "blanco",
                }
            ],
            "Recoger la pieza blanca más cercana",
        ),
        ([{"accion": "depositar"}], "Dejar la pieza en la caja"),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "color": "azul",
                },
                {"accion": "inicio"},
            ],
            "Recoger todas las piezas azules y dejarlas en la caja, una a una → Ir al inicio",
        ),
    ],
)
def test_resumen_de_recoger_y_depositar(
    pasos: list[dict[str, Any]], resumen: str
) -> None:
    assert resumen_plan(pasos) == resumen
