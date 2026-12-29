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


# --- Pruebas de números de pieza y puntos cardinales ---


def test_puntos_cardinales_tienen_rumbos_fijos_de_malla() -> None:
    assert plan_ordenes.PUNTOS_CARDINALES == {
        "este": 0,
        "noreste": 45,
        "norte": 90,
        "noroeste": 135,
        "oeste": 180,
        "suroeste": 225,
        "sur": 270,
        "sureste": 315,
    }


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        (
            [{"accion": "acercarse", "numero": 1}],
            [{"accion": "acercarse", "numero": 1}],
        ),
        (
            [{"accion": "acercarse", "numero": 1, "color": "naranja", "tamano": "2x6"}],
            [{"accion": "acercarse", "numero": 1, "color": "naranja", "tamano": "2x6"}],
        ),
        ([{"accion": "mirar", "numero": 3}], [{"accion": "mirar", "numero": 3}]),
        (
            [{"accion": "mirar", "numero": 2, "color": "azul"}],
            [{"accion": "mirar", "numero": 2, "color": "azul"}],
        ),
        (
            [{"accion": "recoger", "numero": 4}],
            [{"accion": "recoger", "cuantas": 1, "depositar": True, "numero": 4}],
        ),
        (
            [
                {
                    "accion": "recoger",
                    "numero": 4,
                    "depositar": False,
                    "color": "morado",
                    "tamano": "2x4",
                }
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": False,
                    "numero": 4,
                    "color": "morado",
                    "tamano": "2x4",
                }
            ],
        ),
        (
            [{"accion": "mover", "hacia": "norte", "cm": 20}],
            [{"accion": "mover", "hacia": "norte", "cm": 20}],
        ),
        (
            [{"accion": "mover", "hacia": "suroeste", "cm": 35}],
            [{"accion": "mover", "hacia": "suroeste", "cm": 35}],
        ),
        (
            [{"accion": "orientar", "hacia": "sureste"}],
            [{"accion": "orientar", "hacia": "sureste"}],
        ),
        (
            [{"accion": "acercarse", "lado": "este"}],
            [{"accion": "acercarse", "lado": "este"}],
        ),
        (
            [{"accion": "mirar", "lado": "noroeste", "color": "verde"}],
            [{"accion": "mirar", "lado": "noroeste", "color": "verde"}],
        ),
        (
            [{"accion": "recoger", "cuantas": "todas", "lado": "norte"}],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "lado": "norte",
                }
            ],
        ),
    ],
)
def test_valida_numero_de_pieza_y_puntos_cardinales(
    pasos: list[dict[str, Any]], esperado: list[dict[str, Any]]
) -> None:
    assert validar_plan(pasos) == esperado


@pytest.mark.parametrize(
    ("paso", "texto_error"),
    [
        ({"accion": "acercarse", "numero": 0}, "numero"),
        ({"accion": "acercarse", "numero": -2}, "numero"),
        ({"accion": "acercarse", "numero": True}, "numero"),
        ({"accion": "acercarse", "numero": 1.0}, "numero"),
        ({"accion": "acercarse", "numero": "1"}, "numero"),
        ({"accion": "acercarse", "numero": 1, "cual": "cercana"}, "numero"),
        ({"accion": "acercarse", "numero": 1, "cual": "lejana"}, "numero"),
        ({"accion": "acercarse", "numero": 1, "respecto": "C4"}, "numero"),
        ({"accion": "acercarse", "numero": 1, "lado": "este"}, "numero"),
        ({"accion": "mirar", "numero": 3, "casilla": "H7"}, "no ambos"),
        ({"accion": "mirar", "numero": 3, "lado": "norte"}, "numero"),
        ({"accion": "recoger", "numero": 4, "cual": "cercana"}, "numero"),
        ({"accion": "recoger", "numero": 4, "respecto": "Depósito"}, "numero"),
        ({"accion": "recoger", "numero": 4, "lado": "sur"}, "numero"),
        ({"accion": "recoger", "numero": 4, "cuantas": 2}, "sola pieza"),
        ({"accion": "recoger", "numero": 4, "cuantas": "todas"}, "sola pieza"),
        (
            {"accion": "acercarse", "numero": 4, "color": "morado", "tamano": "2x6"},
            "azul, amarillo, naranja",
        ),
        ({"accion": "ir", "casilla": "H7", "numero": 1}, "numero"),
    ],
)
def test_rechaza_numero_de_pieza_invalido(
    paso: dict[str, Any], texto_error: str
) -> None:
    with pytest.raises(ValueError, match=texto_error):
        validar_plan([paso])


@pytest.mark.parametrize(
    ("pasos", "resumen"),
    [
        ([{"accion": "acercarse", "numero": 1}], "Pieza 1"),
        (
            [{"accion": "acercarse", "numero": 1, "color": "naranja"}],
            "Pieza naranja 1",
        ),
        (
            [
                {
                    "accion": "acercarse",
                    "numero": 4,
                    "color": "morado",
                    "tamano": "2x4",
                }
            ],
            "Pieza 2x4 morada 4",
        ),
        ([{"accion": "mirar", "numero": 3}], "Mirar a la pieza 3"),
        (
            [{"accion": "recoger", "cuantas": 1, "depositar": True, "numero": 4}],
            "Recoger la pieza 4 y dejarla en la caja",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": False,
                    "numero": 4,
                    "color": "verde",
                }
            ],
            "Recoger la pieza verde 4",
        ),
        (
            [{"accion": "mover", "hacia": "norte", "cm": 20}],
            "Mover 20 cm al norte",
        ),
        (
            [{"accion": "orientar", "hacia": "sureste"}],
            "Mirar al sureste",
        ),
        (
            [{"accion": "acercarse", "lado": "este"}],
            "Pieza del este",
        ),
        (
            [{"accion": "mirar", "lado": "noroeste", "color": "azul"}],
            "Mirar a la pieza azul del noroeste",
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "lado": "norte",
                }
            ],
            "Recoger todas las piezas del norte y dejarlas en la caja, una a una",
        ),
    ],
)
def test_resumen_de_numeros_y_cardinales(
    pasos: list[dict[str, Any]], resumen: str
) -> None:
    assert resumen_plan(pasos) == resumen


# --- Pruebas de exclusiones en recoger ---


@pytest.mark.parametrize(
    ("pasos", "esperado"),
    [
        (
            [{"accion": "recoger", "cuantas": "todas", "excepto": ["blanco"]}],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "excepto": ["blanco"],
                }
            ],
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "color": "azul",
                    "excepto": ["2x6"],
                }
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "color": "azul",
                    "excepto": ["2x6"],
                }
            ],
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "excepto": ["blanco", 5, "blanco", "2x2", 5],
                }
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "cual": "cercana",
                    "excepto": ["blanco", 5, "2x2"],
                }
            ],
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": False,
                    "color": "blanco",
                    "excepto": [5],
                }
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": 1,
                    "depositar": False,
                    "cual": "cercana",
                    "color": "blanco",
                    "excepto": [5],
                }
            ],
        ),
        (
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "lado": "arriba",
                    "excepto": ["verde"],
                }
            ],
            [
                {
                    "accion": "recoger",
                    "cuantas": "todas",
                    "depositar": True,
                    "lado": "arriba",
                    "excepto": ["verde"],
                }
            ],
        ),
    ],
)
def test_valida_pasos_con_excepto(
    pasos: list[dict[str, Any]], esperado: list[dict[str, Any]]
) -> None:
    assert validar_plan(pasos) == esperado


@pytest.mark.parametrize(
    ("paso", "texto_error"),
    [
        ({"accion": "acercarse", "excepto": ["blanco"]}, "excepto"),
        ({"accion": "mirar", "excepto": ["blanco"]}, "excepto"),
        ({"accion": "ir", "casilla": "H7", "excepto": ["blanco"]}, "excepto"),
        ({"accion": "depositar", "excepto": ["blanco"]}, "excepto"),
        ({"accion": "recoger", "numero": 5, "excepto": ["blanco"]}, "excepto"),
        ({"accion": "recoger", "cuantas": "todas", "excepto": []}, "lista no vacía"),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": "blanco"},
            "lista no vacía",
        ),
        ({"accion": "recoger", "cuantas": "todas", "excepto": 5}, "lista no vacía"),
        ({"accion": "recoger", "cuantas": "todas", "excepto": None}, "lista no vacía"),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": ["rojo"]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": ["2x8"]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": [0]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": [-2]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": [True]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": [5.0]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": ["5"]},
            "Elemento no válido",
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": [["blanco"]]},
            "Elemento no válido",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "color": "blanco",
                "excepto": ["blanco"],
            },
            "Contradicción",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "tamano": "2x4",
                "excepto": ["2x4"],
            },
            "Contradicción",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "color": "blanco",
                "excepto": ["2x4"],
            },
            "Contradicción",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "tamano": "2x2",
                "excepto": ["azul", "amarillo", "morado"],
            },
            "Contradicción",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "excepto": ["2x2", "2x4", "2x6"],
            },
            "Contradicción",
        ),
    ],
)
def test_rechaza_excepto_invalido_o_contradictorio(
    paso: dict[str, Any], texto_error: str
) -> None:
    with pytest.raises(ValueError, match=texto_error):
        validar_plan([paso])


@pytest.mark.parametrize(
    ("paso", "resumen"),
    [
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": ["blanco"],
            },
            "Recoger todas las piezas menos las blancas y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "color": "azul",
                "excepto": ["2x6"],
            },
            "Recoger todas las piezas azules menos las 2x6 y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": ["blanco", 5],
            },
            "Recoger todas las piezas menos las blancas y la 5 y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": ["blanco", "2x6", 5],
            },
            "Recoger todas las piezas menos las blancas, las 2x6 y la 5 y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "lejana",
                "excepto": ["blanco"],
            },
            "Recoger todas las piezas menos las blancas empezando por la más lejana y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "lado": "arriba",
                "excepto": ["verde"],
            },
            "Recoger todas las piezas de arriba menos las verdes y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": 2,
                "depositar": True,
                "cual": "cercana",
                "excepto": ["blanco"],
            },
            "Recoger las 2 piezas más cercanas menos las blancas y dejarlas en la caja, una a una",
        ),
        (
            {
                "accion": "recoger",
                "cuantas": 1,
                "depositar": False,
                "cual": "cercana",
                "excepto": ["blanco"],
            },
            "Recoger la pieza más cercana menos las blancas",
        ),
    ],
)
def test_resumen_con_excepto(paso: dict[str, Any], resumen: str) -> None:
    assert resumen_plan([paso]) == resumen
