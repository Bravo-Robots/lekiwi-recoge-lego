import numpy as np

import detector_piezas as detector
from detector_piezas import Deteccion

# --- Constantes ---

ZONA = (370, 505, 1650, 1080)


# --- Internas ---


def _detectar_en_zona(zona):
    modelo = object.__new__(detector.DetectorPiezas)
    modelo._nombres = {"0": "2x6 amarillo"}
    salida = np.array([[[0, 40, 10, 90, 0.8, 0]]])
    modelo._inferir = lambda imagen, ventanas: salida
    return modelo.detectar(np.zeros((400, 400, 3), np.uint8), zona)


# --- Pruebas ---


def test_teselas_cubren_zona_con_solape_y_ajuste_final():
    ventanas = list(detector.teselas(ZONA))
    assert len(ventanas) == 10
    assert ventanas[:2] == [(370, 505, 690, 825), (626, 505, 946, 825)]
    assert ventanas[-1] == (1330, 760, 1650, 1080)


def test_ampliacion_y_recorte_sin_salir_de_zona():
    imagen = np.zeros((30, 50, 3), np.uint8)
    zona = (10, 10, 50, 30)
    grande = detector.ampliar(imagen, zona)
    assert grande.shape == (640, 640, 3)
    assert not grande[0, 0].any()
    assert tuple(grande[-1, -1]) == detector.FONDO
    assert detector.caja_global((4, 8, 100, 100), zona) == (12, 14, 50, 30)


def test_descarta_cortes_interiores_y_relleno_sin_modelo(monkeypatch):
    modelo = object.__new__(detector.DetectorPiezas)
    modelo._nombres = {"0": "2x4 verde"}
    predicciones = np.array(
        [
            [[0, 0, 20, 20, 0.9, 0], [610, 30, 639, 60, 0.8, 0]],
            [[0, 80, 20, 90, 0.9, 0], [0, 0, 0, 0, 0, 0]],
        ]
    )
    monkeypatch.setattr(modelo, "_inferir", lambda imagen, ventanas: predicciones)
    imagen = np.zeros((320, 500, 3), np.uint8)
    assert modelo.detectar(imagen, None) == [
        Deteccion("2x4 verde", 0.9, (0, 0, 10, 10))
    ]


def test_unir_conserva_vecina_y_duplicado_mas_fiable():
    primera = Deteccion("2x4 verde", 0.9, (10, 20, 30, 30))
    duplicada = Deteccion("2x2 azul", 0.6, (11, 20, 30, 31))
    vecina = Deteccion("2x4 verde", 0.8, (28, 20, 48, 30))
    assert detector.unir([duplicada, vecina, primera]) == [primera, vecina]


def test_descarta_tira_cortada_por_borde_de_zona_interior():
    assert _detectar_en_zona((50, 40, 370, 360)) == []


def test_conserva_caja_en_borde_de_imagen():
    assert _detectar_en_zona((0, 40, 320, 360)) == [
        Deteccion("2x6 amarillo", 0.8, (0, 60, 5, 85))
    ]


def test_colores_distintos_con_solape_moderado_se_conservan():
    amarilla = Deteccion("2x6 amarillo", 0.9, (0, 0, 20, 10))
    naranja = Deteccion("2x6 naranja", 0.8, (6, 0, 26, 10))
    assert detector.unir([amarilla, naranja]) == [amarilla, naranja]


def test_mismo_color_con_tamanos_distintos_se_funde():
    larga = Deteccion("2x6 azul", 0.9, (0, 0, 20, 10))
    corta = Deteccion("2x2 azul", 0.8, (6, 0, 26, 10))
    assert detector.unir([corta, larga]) == [larga]


def test_confianza_minima():
    modelo = object.__new__(detector.DetectorPiezas)
    modelo._nombres = {"0": "2x4 verde"}
    resultado = np.array([[10, 10, 20, 20, 0.34, 0], [30, 30, 40, 40, 0.36, 0]])
    limites = (0, 0, 320, 320)
    assert list(modelo._predicciones(resultado, (limites, limites))) == [
        Deteccion("2x4 verde", 0.36, (15, 15, 20, 20))
    ]
