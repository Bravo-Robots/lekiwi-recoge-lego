import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

import malla
from generar_arucos import DICCIONARIO_ARUCO

# --- Constantes ---

CENTROS = {3: (0, 0), 2: (130, 0), 1: (133, 129), 0: (-1, 131)}
PIXELES_POR_CM = 12
ORIGEN_CM = 60


# --- Internas ---


def _mirar(camara, objetivo):
    fondo = np.subtract(objetivo, camara) / np.linalg.norm(
        np.subtract(objetivo, camara)
    )
    derecha = np.cross(fondo, (0, 0, 1))
    derecha /= np.linalg.norm(derecha)
    rotacion = np.array([derecha, np.cross(fondo, derecha), fondo])
    return cv2.Rodrigues(rotacion)[0].ravel(), -rotacion @ np.array(camara, float)


def _malla_real():
    giro, traslacion = _mirar((50, -165, 134), (65, 60, 0))
    return malla.Malla(1440.0, -0.3, giro.tolist(), traslacion.tolist(), CENTROS, 0.0)


def _cuadro(centro, angulo, forma):
    lado, altura = forma
    giradas = malla._girar(malla.ESQUINAS_UNIDAD * lado, np.radians(angulo))
    return np.c_[giradas + centro, np.full(4, altura)]


def _ver(real, ruido=0.0):
    azar = np.random.default_rng(1)
    vista = {
        i: real.a_pixel(_cuadro(centro, 2.0 * i, (malla.LADO_SUELO_CM, 0)))
        for i, centro in CENTROS.items()
    }
    return {
        i: esquinas + azar.normal(0, ruido, (4, 2)) for i, esquinas in vista.items()
    }


def _pintar(real, identificador, cuadro):
    imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN), 190, np.uint8)
    dibujo = cv2.aruco.generateImageMarker(
        cv2.aruco.getPredefinedDictionary(DICCIONARIO_ARUCO), identificador, 300
    )
    dibujo = cv2.copyMakeBorder(dibujo, 50, 50, 50, 50, cv2.BORDER_CONSTANT, value=255)
    origen = np.float32([[49.5, 49.5], [349.5, 49.5], [349.5, 349.5], [49.5, 349.5]])
    cambio = cv2.getPerspectiveTransform(
        origen, real.a_pixel(cuadro).astype(np.float32)
    )
    tamano = (malla.ANCHO_IMAGEN, malla.ALTO_IMAGEN)
    mascara = cv2.warpPerspective(np.full_like(dibujo, 255), cambio, tamano)
    return np.where(
        mascara > 127, cv2.warpPerspective(dibujo, cambio, tamano), imagen
    ).astype(np.uint8)


# --- Pruebas ---


class MallaTest(unittest.TestCase):
    def test_ida_y_vuelta(self):
        real = _malla_real()
        puntos = np.array([[0, 0, 0], [130, 130, 0], [65, 40, 0]], float)
        np.testing.assert_allclose(
            real.a_suelo(real.a_pixel(puntos)), puntos[:, :2], atol=0.01
        )
        puntos[:, 2] = 20
        np.testing.assert_allclose(
            real.a_suelo(real.a_pixel(puntos), 20), puntos[:, :2], atol=0.01
        )

    def test_calibrar_sin_ruido_recupera_la_zona(self):
        calculada = malla.calibrar([_ver(_malla_real())])
        for i, centro in CENTROS.items():
            np.testing.assert_allclose(calculada.centros[i], centro, atol=0.2)
        self.assertLess(calculada.error_pixeles, 0.05)

    def test_la_cinta_mejora_con_ruido(self):
        real = _malla_real()
        vistas = [_ver(real, ruido=0.6)]
        medidas = {
            (3, 2): 130.0,
            (0, 1): float(np.linalg.norm(np.subtract(CENTROS[0], CENTROS[1]))),
        }
        sin_cinta, con_cinta = (
            max(
                np.linalg.norm(np.subtract(calculada.centros[i], c))
                for i, c in CENTROS.items()
            )
            for calculada in (malla.calibrar(vistas), malla.calibrar(vistas, medidas))
        )
        self.assertLess(con_cinta, sin_cinta)

    def test_rechaza_calibraciones_malas(self):
        vista = _ver(_malla_real())
        movida = {i: esquinas + 40 for i, esquinas in vista.items()}
        casos = {
            "movido": ([vista] * 14 + [movida] * 11, {}),
            "no se ve": (
                [vista] + [{i: e for i, e in vista.items() if i != 2}] * 9,
                {},
            ),
            "no cuadra": ([vista], {(3, 2): 80.0}),
        }
        for motivo, (vistas, medidas) in casos.items():
            with (
                self.subTest(motivo),
                self.assertRaisesRegex(malla.MallaNoCalibrable, motivo),
            ):
                malla.calibrar(vistas, medidas)

    def test_lecturas_falsas_del_robot(self):
        real = _malla_real()
        bueno, pequeno = (
            real.a_pixel(_cuadro((60, 30), 25, (lado, 15))) for lado in (11, 4)
        )
        self.assertTrue(malla.es_creible(real, bueno, (malla.LADO_ROBOT_CM, 15)))
        self.assertFalse(malla.es_creible(real, pequeno, (malla.LADO_ROBOT_CM, 15)))
        dos = [
            _pintar(real, malla.ID_ROBOT, _cuadro(c, 25, (11, 15)))
            for c in ((30, 30), (90, 30))
        ]
        self.assertEqual(malla.detectar(np.where(dos[0] == 190, dos[1], dos[0])), {})

    def test_falta_un_marcador(self):
        vista = _ver(_malla_real())
        del vista[1]
        with self.assertRaisesRegex(malla.MallaNoCalibrable, "1"):
            malla.calibrar([vista])

    def test_postura_y_altura_del_robot(self):
        real = _malla_real()
        for angulo in (0, 90, -135):
            esquinas = real.a_pixel(
                _cuadro((60, 30), angulo, (malla.LADO_ROBOT_CM, 15))
            )
            vista = malla.postura(real, esquinas, 15)
            np.testing.assert_allclose((vista.x, vista.y), (60, 30), atol=0.1)
            diferencia = (vista.angulo - (angulo + 90) + 180) % 360 - 180
            self.assertAlmostEqual(diferencia, 0, delta=0.2)
            self.assertAlmostEqual(
                malla.altura_marcador(real, esquinas, malla.LADO_ROBOT_CM),
                15,
                delta=0.6,
            )

    def test_detectar_en_imagen(self):
        real = _malla_real()
        cuadro = _cuadro((60, 30), 25, (malla.LADO_ROBOT_CM, 15))
        vistos = malla.detectar(_pintar(real, malla.ID_ROBOT, cuadro))
        self.assertEqual(list(vistos), [malla.ID_ROBOT])
        np.testing.assert_allclose(
            vistos[malla.ID_ROBOT], real.a_pixel(cuadro), atol=1.5
        )
        self.assertEqual(malla.detectar(np.full((1080, 1920), 190, np.uint8)), {})

    def test_tripode_movido(self):
        real = _malla_real()
        vista = _ver(real)
        self.assertLess(malla.desplazamiento(real, vista), 1)
        self.assertTrue(malla.vigente(real, vista))
        self.assertFalse(malla.vigente(real, {i: e + 12 for i, e in vista.items()}))
        self.assertFalse(malla.vigente(real, {3: vista[3]}))

    def test_guardar_y_cargar(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "nueva" / "malla.json"
            malla.guardar(_malla_real(), ruta)
            self.assertEqual(malla.cargar(ruta).centros[3], list(CENTROS[3]))
            np.testing.assert_allclose(
                malla.cargar(ruta).camara(), _malla_real().camara()
            )


# --- Punto de entrada ---

if __name__ == "__main__":
    unittest.main()
