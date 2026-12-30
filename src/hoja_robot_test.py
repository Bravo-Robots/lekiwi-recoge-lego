import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from itertools import product
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

import hoja_robot
import malla
import malla_vista
from malla_test import _cuadro, _malla_real

# --- Constantes ---

RUTA_VISTAS_REALES = Path(__file__).with_name("datos_prueba") / "hoja_robot_vistas.json"
ALTURAS_REALES_ESPERADAS = (12.6, 12.1, 10.4, 10.8)
TOLERANCIA_ALTURA_REAL_CM = 0.8
ERROR_PLANA_MINIMO_PX = 2.5
ERROR_APRENDIDA_MAXIMO_PX = 1.0
DIFERENCIA_POSITIVA_MINIMA_GRADOS = 15.0
DIFERENCIA_NEGATIVA_MAXIMA_GRADOS = -16.0
ERROR_RUMBO_SINTETICO_MAXIMO_GRADOS = 1.5
RUIDO_SINTETICO_PX = 0.5
COSTE_MAXIMO_FOTOGRAMA_MS = 3.0
REPETICIONES_COSTE = 100
TOTAL_FOTOGRAMAS_VIDEO_LARGO = 800
MARGEN_MUESTRAS_VIDEO = 20
FORMAS_SINTETICAS = (
    ("inclinada 2 cm", (8.0, 8.0, 10.0, 10.0)),
    ("inclinada de lado 3 cm", (7.5, 10.5, 10.5, 7.5)),
    ("esquina levantada 3 cm", (9.0, 9.0, 9.0, 12.0)),
    ("combada", (7.5, 10.0, 7.5, 10.0)),
)
ARCHIVOS_ROTOS = (
    "{no es json",
    "{}",
    '{"alturas": [1, 2, 3]}',
    '{"alturas": [true, 9, 9, 9]}',
    '{"alturas": [-1, 9, 9, 9]}',
    '{"alturas": [9, 9, 9, 80]}',
)


# --- Internas ---


def _cargar_vistas_reales():
    datos = json.loads(RUTA_VISTAS_REALES.read_text(encoding="utf-8"))
    malla_datos = datos["malla"]
    malla_datos["centros"] = {
        int(identificador): centro
        for identificador, centro in malla_datos["centros"].items()
    }
    malla_datos["angulos"] = {
        int(identificador): angulo
        for identificador, angulo in malla_datos["angulos"].items()
    }
    calculada = malla.Malla(**malla_datos)
    vistas = [np.asarray(vista["esquinas"], dtype=float) for vista in datos["vistas"]]
    return calculada, vistas


def _suelo_de_malla(calculada: malla.Malla) -> dict:
    return {
        identificador: calculada.a_pixel(
            _cuadro(
                centro,
                calculada.angulos[identificador],
                (malla.LADO_SUELO_CM, 0.0),
            )
        )
        for identificador, centro in calculada.centros.items()
    }


def _diferencia_angular(primero: float, segundo: float) -> float:
    return float((primero - segundo + 180.0) % 360.0 - 180.0)


def _esquinas_sinteticas(calculada: malla.Malla, postura_y_alturas, azar=None):
    (x, y, angulo_grados), alturas = postura_y_alturas
    estado = np.array([x, y, np.radians(angulo_grados)], dtype=float)
    puntos = hoja_robot._puntos_mundo(estado, np.asarray(alturas, dtype=float))
    pixeles = calculada.a_pixel(puntos)
    if azar is not None:
        pixeles = pixeles + azar.normal(0.0, RUIDO_SINTETICO_PX, pixeles.shape)
    return pixeles


def _lecturas_vuelta_sintetica(calculada: malla.Malla, alturas, azar) -> list:
    lecturas = []
    for angulo in range(0, 360, 18):
        radianes = np.radians(angulo)
        postura = (60.0 + 4.0 * np.cos(radianes), 60.0 + 4.0 * np.sin(radianes), angulo)
        lecturas.append(
            (calculada, _esquinas_sinteticas(calculada, (postura, alturas), azar))
        )
    return lecturas


def _error_maximo_en_malla(calculada: malla.Malla, alturas_y_forma, azar) -> float:
    alturas, forma = alturas_y_forma
    errores = []
    for x, y, angulo in product((20.0, 110.0), (20.0, 100.0), range(7, 360, 45)):
        esquinas = _esquinas_sinteticas(calculada, ((x, y, angulo), alturas), azar)
        encaje = hoja_robot.situar(calculada, esquinas, forma)
        if encaje is None:
            return float("inf")
        errores.append(abs(_diferencia_angular(encaje.postura.angulo, angulo)))
    return max(errores)


def _ejecutar_cli_falso(video, detectar, argumentos):
    salida, error_salida = StringIO(), StringIO()
    with (
        mock.patch.object(hoja_robot.cv2, "VideoCapture", return_value=video),
        mock.patch.object(malla, "detectar", side_effect=detectar),
        mock.patch.object(sys, "argv", argumentos),
        redirect_stdout(salida),
        redirect_stderr(error_salida),
    ):
        codigo = hoja_robot.main()
    return codigo, salida.getvalue(), error_salida.getvalue()


class _VideoFalso:
    def __init__(self, total: int):
        self._total = total
        self._indice = -1
        self.liberado = False
        self.recuperados = 0

    def isOpened(self) -> bool:
        return True

    def get(self, propiedad: int) -> float:
        if propiedad == cv2.CAP_PROP_FRAME_COUNT:
            return float(self._total)
        return 0.0

    def grab(self) -> bool:
        self._indice += 1
        return self._indice < self._total

    def retrieve(self):
        self.recuperados += 1
        return True, self._indice

    def release(self) -> None:
        self.liberado = True


# --- Pruebas ---


class HojaRobotTest(unittest.TestCase):
    def test_vistas_reales_aprende_con_unas_y_encaja_en_otras(self):
        calculada, vistas = _cargar_vistas_reales()
        entrenamiento = [(calculada, esquinas) for esquinas in vistas[::2]]
        evaluacion = vistas[1::2]
        resultado = hoja_robot.aprender(entrenamiento)
        np.testing.assert_allclose(
            resultado.forma.alturas,
            ALTURAS_REALES_ESPERADAS,
            atol=TOLERANCIA_ALTURA_REAL_CM,
        )
        plana = hoja_robot.FormaHoja((9.0, 9.0, 9.0, 9.0))
        errores_plana = [
            hoja_robot.situar(calculada, esquinas, plana).error_pixeles
            for esquinas in evaluacion
        ]
        errores_aprendida = [
            hoja_robot.situar(calculada, esquinas, resultado.forma).error_pixeles
            for esquinas in evaluacion
        ]
        self.assertGreater(float(np.mean(errores_plana)), ERROR_PLANA_MINIMO_PX)
        self.assertLess(float(np.mean(errores_aprendida)), ERROR_APRENDIDA_MAXIMO_PX)

    def test_vistas_reales_rumbo_app_antes_y_despues(self):
        calculada, vistas = _cargar_vistas_reales()
        resultado = hoja_robot.aprender([(calculada, esquinas) for esquinas in vistas])
        escena_sin_forma = malla_vista.construir_escena(calculada)
        escena_con_forma = malla_vista.construir_escena(
            calculada, forma_robot=resultado.forma
        )
        suelo = _suelo_de_malla(calculada)
        diferencias = []
        for esquinas in vistas:
            vistos = {**suelo, malla.ID_ROBOT: esquinas}
            antes = malla_vista._posturas(escena_sin_forma, vistos)[malla.ID_ROBOT]
            despues = malla_vista._posturas(escena_con_forma, vistos)[malla.ID_ROBOT]
            diferencias.append(_diferencia_angular(despues.angulo, antes.angulo))
        self.assertGreaterEqual(max(diferencias), DIFERENCIA_POSITIVA_MINIMA_GRADOS)
        self.assertLessEqual(min(diferencias), DIFERENCIA_NEGATIVA_MAXIMA_GRADOS)

    def test_sinteticas_por_toda_la_malla_bajo_error_de_rumbo(self):
        calculada, _ = _cargar_vistas_reales()
        azar = np.random.default_rng(1)
        for nombre, alturas in FORMAS_SINTETICAS:
            with self.subTest(nombre):
                lecturas = _lecturas_vuelta_sintetica(calculada, alturas, azar)
                resultado = hoja_robot.aprender(lecturas)
                error_maximo = _error_maximo_en_malla(
                    calculada, (alturas, resultado.forma), azar
                )
                self.assertLess(error_maximo, ERROR_RUMBO_SINTETICO_MAXIMO_GRADOS)

    def test_rechaza_pocas_lecturas_arco_corto_y_encaje_malo(self):
        calculada, vistas = _cargar_vistas_reales()
        with self.assertRaisesRegex(hoja_robot.HojaNoAprendible, "6 lecturas"):
            hoja_robot.aprender([(calculada, esquinas) for esquinas in vistas[:5]])

        azar = np.random.default_rng(2)
        alturas = (12.0, 11.5, 10.0, 10.5)
        arco_corto = [
            (
                calculada,
                _esquinas_sinteticas(calculada, ((60.0, 60.0, angulo), alturas), azar),
            )
            for angulo in (170.0, 175.0, 180.0, -175.0, -170.0, -165.0, -160.0)
        ]
        with self.assertRaisesRegex(hoja_robot.HojaNoAprendible, "60"):
            hoja_robot.aprender(arco_corto)

        mezcladas = [
            (
                calculada,
                _esquinas_sinteticas(
                    calculada,
                    (
                        (60.0, 60.0, angulo),
                        (8.0, 8.0, 12.0, 12.0)
                        if indice % 2
                        else (12.0, 12.0, 8.0, 8.0),
                    ),
                ),
            )
            for indice, angulo in enumerate(range(0, 360, 30))
        ]
        with self.assertRaisesRegex(hoja_robot.HojaNoAprendible, "no usadas"):
            hoja_robot.aprender(mezcladas)

    def test_guardar_atomico_y_cargar(self):
        forma = hoja_robot.FormaHoja(ALTURAS_REALES_ESPERADAS)
        reemplazos = []
        reemplazar_real = os.replace

        def reemplazar_espia(origen, destino):
            reemplazos.append((Path(origen), Path(destino)))
            reemplazar_real(origen, destino)

        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "calibracion" / "hoja_robot.json"
            self.assertIsNone(hoja_robot.cargar_si_existe(ruta))
            with mock.patch.object(
                hoja_robot.os, "replace", side_effect=reemplazar_espia
            ):
                hoja_robot.guardar(forma, ruta)
            self.assertEqual(len(reemplazos), 1)
            self.assertEqual(reemplazos[0][1], ruta)
            self.assertEqual(hoja_robot.cargar(ruta), forma)
            self.assertEqual(hoja_robot.cargar_si_existe(ruta), forma)

    def test_cargar_archivo_roto_devuelve_none(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "hoja_robot.json"
            for roto in ARCHIVOS_ROTOS:
                ruta.write_text(roto, encoding="utf-8")
                with redirect_stderr(StringIO()):
                    self.assertIsNone(hoja_robot.cargar_si_existe(ruta))

    def test_lectura_absurda_y_no_convergencia(self):
        calculada = _malla_real()
        forma = hoja_robot.FormaHoja(ALTURAS_REALES_ESPERADAS)
        for invalida in (
            np.zeros((4, 2)),
            np.full((4, 2), np.nan),
            np.array([[100.0, 100.0]]),
            np.array([[960.0, 10.0], [970.0, 10.0], [970.0, 15.0], [960.0, 15.0]]),
        ):
            encaje = hoja_robot.situar(calculada, invalida, forma)
            self.assertTrue(
                encaje is None
                or encaje.error_pixeles > hoja_robot.ERROR_ENCAJE_MAXIMO_PX
            )
            self.assertFalse(
                hoja_robot.es_creible_hoja(calculada, invalida, forma.altura_media)
            )
        pequeno = calculada.a_pixel(_cuadro((60, 30), 25, (4.0, 11.5)))
        self.assertFalse(
            hoja_robot.es_creible_hoja(calculada, pequeno, forma.altura_media)
        )
        with mock.patch.object(hoja_robot, "ITERACIONES_POSTURA", 0):
            valida = _esquinas_sinteticas(
                calculada, ((60.0, 60.0, 30.0), forma.alturas)
            )
            self.assertIsNone(hoja_robot.situar(calculada, valida, forma))

    def test_cli_aprende_de_video_largo(self):
        calculada, vistas = _cargar_vistas_reales()
        suelo = _suelo_de_malla(calculada)
        video = _VideoFalso(TOTAL_FOTOGRAMAS_VIDEO_LARGO)
        detectar = lambda indice: {
            **suelo,
            malla.ID_ROBOT: vistas[indice % len(vistas)],
        }
        with tempfile.TemporaryDirectory() as carpeta:
            ruta_malla = Path(carpeta) / "malla.json"
            ruta_salida = Path(carpeta) / "hoja_robot.json"
            malla.guardar(calculada, ruta_malla)
            argumentos = [
                "hoja_robot.py",
                "vuelta.avi",
                "--malla",
                str(ruta_malla),
                "--salida",
                str(ruta_salida),
            ]
            codigo, salida, _ = _ejecutar_cli_falso(video, detectar, argumentos)
            self.assertEqual(codigo, 0)
            self.assertTrue(video.liberado)
            self.assertLessEqual(
                video.recuperados,
                hoja_robot.MUESTRAS_VIDEO_MAXIMAS + MARGEN_MUESTRAS_VIDEO,
            )
            self.assertIn("Guardada en", salida)
            guardada = hoja_robot.cargar(ruta_salida)
            np.testing.assert_allclose(
                guardada.alturas,
                ALTURAS_REALES_ESPERADAS,
                atol=TOLERANCIA_ALTURA_REAL_CM,
            )

    def test_cli_se_niega_a_guardar_si_no_cumple(self):
        calculada, vistas = _cargar_vistas_reales()
        suelo = _suelo_de_malla(calculada)
        video_corto = _VideoFalso(3)
        detectar = lambda indice: {**suelo, malla.ID_ROBOT: vistas[indice]}
        with tempfile.TemporaryDirectory() as carpeta:
            ruta_malla = Path(carpeta) / "malla.json"
            ruta_salida = Path(carpeta) / "rechazada.json"
            malla.guardar(calculada, ruta_malla)
            argumentos = [
                "hoja_robot.py",
                "corto.avi",
                "--malla",
                str(ruta_malla),
                "--salida",
                str(ruta_salida),
            ]
            codigo, _, error_salida = _ejecutar_cli_falso(
                video_corto, detectar, argumentos
            )
            self.assertEqual(codigo, 1)
            self.assertFalse(ruta_salida.exists())
            self.assertIn("Error:", error_salida)

    def test_guardar_conserva_respaldo_anterior_y_es_atomico_si_falla(self):
        primera = hoja_robot.FormaHoja((10.0, 10.0, 10.0, 10.0))
        segunda = hoja_robot.FormaHoja(ALTURAS_REALES_ESPERADAS)
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "calibracion" / "hoja_robot.json"
            respaldo = ruta.with_name(hoja_robot.NOMBRE_RESPALDO)
            hoja_robot.guardar(primera, ruta)
            self.assertFalse(respaldo.exists())
            hoja_robot.guardar(segunda, ruta)
            self.assertEqual(hoja_robot.cargar(ruta), segunda)
            self.assertEqual(hoja_robot.cargar(respaldo), primera)
            with (
                mock.patch.object(
                    hoja_robot.os, "replace", side_effect=OSError("disco lleno")
                ),
                self.assertRaises(OSError),
            ):
                hoja_robot.guardar(primera, ruta)
            self.assertEqual(hoja_robot.cargar(ruta), segunda)

    def test_evaluar_validacion_mide_error_en_subconjunto_de_validacion(self):
        calculada, vistas = _cargar_vistas_reales()
        lecturas = [(calculada, esquinas) for esquinas in vistas]
        plana = hoja_robot.FormaHoja((9.0, 9.0, 9.0, 9.0))
        resultado = hoja_robot.aprender(lecturas)
        error_plana = hoja_robot.evaluar_validacion(lecturas, plana)
        error_nueva = hoja_robot.evaluar_validacion(lecturas, resultado.forma)
        self.assertIsNotNone(error_plana)
        self.assertIsNotNone(error_nueva)
        self.assertGreater(error_plana, ERROR_PLANA_MINIMO_PX)
        self.assertLess(error_nueva, ERROR_APRENDIDA_MAXIMO_PX)
        self.assertIsNone(hoja_robot.evaluar_validacion(lecturas[:3], plana))

    def test_coste_por_fotograma_debajo_de_tres_ms(self):
        calculada, vistas = _cargar_vistas_reales()
        forma = hoja_robot.FormaHoja(ALTURAS_REALES_ESPERADAS)
        hoja_robot.situar(calculada, vistas[0], forma)
        inicio = time.perf_counter()
        for indice in range(REPETICIONES_COSTE):
            hoja_robot.situar(calculada, vistas[indice % len(vistas)], forma)
        duracion_ms = (time.perf_counter() - inicio) * 1000.0 / REPETICIONES_COSTE
        self.assertLess(duracion_ms, COSTE_MAXIMO_FOTOGRAMA_MS)


# --- Entrada ---

if __name__ == "__main__":
    unittest.main()
