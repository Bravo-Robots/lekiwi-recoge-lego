import json

import cv2
import numpy as np
import pytest

import registro_intentos


@pytest.fixture(autouse=True)
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(registro_intentos, "CARPETA", tmp_path / "intentos")
    return tmp_path / "intentos"


def _anotar(vista, datos):
    registro_intentos.anotar(vista, datos).join()


def _lineas(carpeta):
    texto = (carpeta / "intentos.jsonl").read_text(encoding="utf-8")
    return [json.loads(linea) for linea in texto.splitlines()]


def test_guarda_los_datos_y_la_foto_con_sus_colores(carpeta):
    imagen = np.full((48, 64, 3), (200, 40, 10), np.uint8)
    _anotar((1.0, imagen), {"pieza": "2x6 azul"})
    (linea,) = _lineas(carpeta)
    assert linea["pieza"] == "2x6 azul"
    guardada = cv2.imread(str(carpeta / linea["foto"]))
    assert guardada[0, 0] == pytest.approx((10, 40, 200), abs=6)


def test_sin_imagen_guarda_solo_los_datos(carpeta):
    _anotar(None, {"pieza": "2x6 azul"})
    assert _lineas(carpeta)[0]["foto"] is None


def test_solo_conserva_las_ultimas_fotos(carpeta, monkeypatch):
    monkeypatch.setattr(registro_intentos, "MAXIMO_FOTOS", 2)
    for _ in range(4):
        _anotar((1.0, np.zeros((4, 4, 3), np.uint8)), {})
    ultimas = [linea["foto"] for linea in _lineas(carpeta)][-2:]
    assert sorted(foto.name for foto in carpeta.glob("*.jpg")) == ultimas


@pytest.mark.parametrize(
    "vista, datos",
    [((1.0, np.zeros((0, 0, 3), np.uint8)), {}), (None, {"giro": object()})],
)
def test_lo_que_no_se_puede_guardar_no_impide_lo_siguiente(carpeta, vista, datos):
    _anotar(vista, datos)
    _anotar(None, {"pieza": "2x6 azul"})
    assert _lineas(carpeta)[-1]["pieza"] == "2x6 azul"


def test_sin_carpeta_no_falla(carpeta):
    carpeta.write_text("")
    _anotar(None, {})
