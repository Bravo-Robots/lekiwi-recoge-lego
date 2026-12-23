import pytest

from malla import Postura
from tripode import LecturaNavegacion
from velocimetro import EDAD_MAXIMA_S, Velocimetro

# --- Constantes ---

PERIODO_S = 0.1

# --- Internas ---


def _recorrer(avance_cm_s, giro_grados_s, imagenes=20):
    velocimetro = Velocimetro()
    for indice in range(imagenes):
        instante = indice * PERIODO_S
        angulo = (175 + giro_grados_s * instante + 180) % 360 - 180
        robot = Postura(avance_cm_s * instante, 0, angulo)
        medida = velocimetro.medir(LecturaNavegacion(instante, None, robot), instante)
    return velocimetro, medida, instante


# --- Pruebas ---


@pytest.mark.parametrize("avance, giro", [(0, 0), (8, 0), (0, 12), (15, -20)])
def test_mide_avance_y_giro_al_cruzar_180(avance, giro):
    _, medida, _ = _recorrer(avance, giro)
    assert medida == {"cm_s": pytest.approx(avance), "grados_s": abs(giro)}


def test_sin_robot_reciente_no_inventa_velocidad():
    velocimetro, _, instante = _recorrer(8, 0)
    assert velocimetro.medir(None, instante + EDAD_MAXIMA_S / 2) is not None
    assert velocimetro.medir(None, instante + EDAD_MAXIMA_S * 2) is None


def test_no_acumula_lecturas_repetidas():
    velocimetro = Velocimetro()
    lectura = LecturaNavegacion(0, None, Postura(1, 1, 0))
    assert [velocimetro.medir(lectura, 0) for _ in range(10)] == [None] * 10


def test_ignora_posturas_no_finitas():
    velocimetro, medida, instante = _recorrer(8, 0)
    for valores in ((float("nan"), 0, 0), (0, 0, float("inf"))):
        lectura = LecturaNavegacion(instante + PERIODO_S, None, Postura(*valores))
        assert velocimetro.medir(lectura, instante) == medida


def test_cambio_de_malla_empieza_de_cero():
    velocimetro, _, instante = _recorrer(0, 0)
    instante += PERIODO_S
    lectura = LecturaNavegacion(
        instante, None, Postura(50, 50, 0), version_malla="nueva"
    )
    assert velocimetro.medir(lectura, instante) is None
