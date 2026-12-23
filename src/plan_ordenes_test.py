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
            [{"accion": "mover", "avance_cm": 20, "lateral_cm": 0}],
            [{"accion": "mover", "avance_cm": 20, "lateral_cm": 0}],
        ),
        (
            [{"accion": "mover", "avance_cm": -70, "lateral_cm": 70}],
            [{"accion": "mover", "avance_cm": -70, "lateral_cm": 70}],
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
        [{"accion": "mover", "avance_cm": 20}],
        [{"accion": "mover", "avance_cm": 4, "lateral_cm": 0}],
        [{"accion": "mover", "avance_cm": 101, "lateral_cm": 0}],
        [{"accion": "mover", "avance_cm": 80, "lateral_cm": 80}],
        [{"accion": "mover", "avance_cm": True, "lateral_cm": 0}],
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
        ([{"accion": "mover", "avance_cm": 20, "lateral_cm": 0}], "Avanzar 20 cm"),
        ([{"accion": "mover", "avance_cm": -15, "lateral_cm": 0}], "Retroceder 15 cm"),
        (
            [{"accion": "mover", "avance_cm": 0, "lateral_cm": 10}],
            "Mover 10 cm a la izquierda",
        ),
        (
            [{"accion": "mover", "avance_cm": 20, "lateral_cm": -10}],
            "Avanzar 20 cm y 10 cm a la derecha",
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
