import json
import tempfile
import unittest
from dataclasses import replace
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np

import malla
from generar_arucos import DICCIONARIO_ARUCO

# --- Constantes ---

CARPETA_PRUEBAS = Path(__file__).with_name("datos_prueba")
RUTA_ARUCO_ROZADO = CARPETA_PRUEBAS / "aruco_robot_rozado_por_brazo.png"
CENTROS = {3: (0, 0), 2: (130, 0), 1: (133, 129), 0: (-1, 131)}
ANGULOS = {3: 6.0, 2: 4.0, 1: 2.0, 0: 0.0}
DESPLAZAMIENTO_ARUCO_CM = 20
ERROR_CENTRO_MAXIMO_PX = 1.0
PIXELES_POR_CM = 12
ORIGEN_CM = 60
FACTOR_ESCALA_REAL = 1920 / 1120
ORIGEN_RECORTE_REAL = (1085 - 433, 805 - 434)
ESCALA_RECORTE_REAL = 10.0
ESQUINAS_RECORTE_REAL = ((168, 178), (498, 178), (438, 328), (78, 325))
ALTURA_ROBOT_REAL_CM = 9.0
DEFORMACION_REAL_ESPERADA = 21.57
TOLERANCIA_PLANO_GRADOS = 0.05
TOLERANCIA_REAL_GRADOS = 0.1
RUMBOS_PRUEBA = (0, 30, 45, 90, -135)
POSICIONES_PRUEBA = ((15, 15), (65, 65), (115, 115))


# --- Internas ---


def _mirar(camara, objetivo):
    fondo = np.subtract(objetivo, camara) / np.linalg.norm(
        np.subtract(objetivo, camara)
    )
    derecha = np.cross(fondo, (0, 0, 1))
    derecha /= np.linalg.norm(derecha)
    rotacion = np.array([derecha, np.cross(fondo, derecha), fondo])
    return cv2.Rodrigues(rotacion)[0].ravel(), -rotacion @ np.array(camara, float)


def _malla_real(camara=(50, -165, 134)):
    giro, traslacion = _mirar(camara, (65, 60, 0))
    return malla.Malla(
        1440.0, -0.3, giro.tolist(), traslacion.tolist(), CENTROS, 0.0, ANGULOS
    )


def _cuadro(centro, angulo, forma):
    lado, altura = forma
    giradas = malla._girar(malla.ESQUINAS_UNIDAD * lado, np.radians(angulo))
    return np.c_[giradas + centro, np.full(4, altura)]


def _ver(real, ruido=0.0):
    azar = np.random.default_rng(1)
    vista = {
        i: real.a_pixel(_cuadro(centro, real.angulos[i], (malla.LADO_SUELO_CM, 0)))
        for i, centro in real.centros.items()
    }
    return {
        i: esquinas + azar.normal(0, ruido, (4, 2)) for i, esquinas in vista.items()
    }


def _tripode_movido():
    return _malla_real((95, -140, 155))


def _malla_caso_real():
    return malla.Malla(
        focal=1412.2616416374,
        distorsion=-0.34949771102741817,
        giro=[1.9669153342360728, -0.02572467064197398, 0.05480341888743463],
        traslacion=[-70.72672628156741, 60.27411874046014, 197.86869642050027],
        centros={
            3: [0.0, 0.0],
            2: [129.93135870167785, 0.0],
            1: [133.5446961171292, 128.27244190695126],
            0: [-0.8051462450444765, 128.6076779686451],
        },
        error_pixeles=0.9520568522949502,
        angulos={
            3: 0.6070974802007918,
            2: -0.9361150278241026,
            1: 0.2218632386107074,
            0: 0.0716544653627019,
        },
    )


def _esquinas_caso_real():
    origen_x, origen_y = ORIGEN_RECORTE_REAL
    return np.array(
        [
            (
                (origen_x + x / ESCALA_RECORTE_REAL) * FACTOR_ESCALA_REAL,
                (origen_y + y / ESCALA_RECORTE_REAL) * FACTOR_ESCALA_REAL,
            )
            for x, y in ESQUINAS_RECORTE_REAL
        ],
        float,
    )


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
            self.assertAlmostEqual(calculada.angulos[i], ANGULOS[i], places=3)
        self.assertLess(calculada.error_pixeles, 0.05)

    def test_calibrar_normaliza_angulos_al_alinear_el_eje(self):
        angulos = {3: 20.0, 2: -170.0, 1: 170.0, 0: 0.0}
        real = replace(_malla_real(), angulos=angulos)
        calculada = malla.calibrar([_ver(real)])
        for i, esperado in angulos.items():
            self.assertAlmostEqual(calculada.angulos[i], esperado, places=3)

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

    def test_lee_el_robot_aunque_el_brazo_roce_el_margen(self):
        imagen = cv2.imread(str(RUTA_ARUCO_ROZADO))
        self.assertIn(malla.ID_ROBOT, malla.detectar(imagen))

    def test_tripode_movido(self):
        real = _malla_real()
        vista = _ver(real)
        self.assertLess(malla.desplazamiento(real, vista), 1)
        self.assertTrue(malla.vigente(real, vista))
        self.assertFalse(malla.vigente(real, {i: e + 12 for i, e in vista.items()}))
        self.assertFalse(malla.vigente(real, {3: vista[3]}))

    def test_situar_sin_mover(self):
        real = _malla_real()
        situacion = malla.situar(real, _ver(real))
        self.assertEqual(situacion.estado, "vigente")
        self.assertIs(situacion.malla, real)
        self.assertEqual(situacion.referencias, len(CENTROS))

    def test_dos_referencias_solo_permiten_confirmar_vigencia(self):
        inicial = _malla_real()
        quieta = _ver(inicial)
        movida = _ver(_tripode_movido())
        for pareja in combinations(CENTROS, 2):
            with self.subTest(pareja):
                vigente = malla.situar(inicial, {i: quieta[i] for i in pareja})
                self.assertEqual(vigente.estado, "vigente")
                situacion = malla.situar(inicial, {i: movida[i] for i in pareja})
                self.assertEqual(situacion.estado, "faltan_arucos")
                self.assertEqual(situacion.referencias, 2)
                self.assertIs(situacion.malla, inicial)

    def test_recolocar_con_cuatro_o_tres(self):
        inicial = malla.calibrar([_ver(_malla_real())])
        vistos = _ver(_tripode_movido())
        for grupo in (malla.IDS_SUELO, *combinations(CENTROS, 3)):
            with self.subTest(grupo):
                visibles = {i: vistos[i] for i in grupo}
                situacion = malla.situar(inicial, visibles)
                self.assertEqual(situacion.estado, "recolocada")
                self.assertEqual(situacion.referencias, len(grupo))
                nueva = situacion.malla
                self.assertGreater(nueva.camara()[2], 0)
                self.assertIs(nueva.centros, inicial.centros)
                self.assertIs(nueva.angulos, inicial.angulos)
                self.assertEqual(nueva.focal, inicial.focal)
                self.assertEqual(nueva.distorsion, inicial.distorsion)
                self._comprobar_centros(nueva, vistos)

    def _comprobar_centros(self, nueva, vistos):
        for i, cuadro in vistos.items():
            centro = nueva.a_pixel([*nueva.centros[i], 0])[0]
            error = np.linalg.norm(centro - cuadro.mean(0))
            self.assertLess(error, ERROR_CENTRO_MAXIMO_PX)

    def test_reproyeccion_de_esquinas_detectadas_en_imagen(self):
        real = _tripode_movido()
        imagen = np.minimum.reduce(
            [
                _pintar(
                    real, i, _cuadro(centro, real.angulos[i], (malla.LADO_SUELO_CM, 0))
                )
                for i, centro in CENTROS.items()
            ]
        )
        vistos = malla.detectar(imagen)
        situacion = malla.situar(_malla_real(), vistos)
        self.assertEqual(situacion.referencias, len(CENTROS))
        self.assertEqual(situacion.estado, "recolocada")
        self._comprobar_centros(situacion.malla, vistos)
        proyectados = _ver(situacion.malla)
        residuos = np.vstack([proyectados[i] - vistos[i] for i in vistos])
        esperado = np.linalg.norm(residuos) / np.sqrt(len(residuos))
        self.assertAlmostEqual(situacion.malla.error_pixeles, esperado)

    def test_rechaza_camara_bajo_el_suelo(self):
        debajo = _malla_real((95, -140, -155))
        situacion = malla.situar(_malla_real(), _ver(debajo))
        self.assertEqual(situacion.estado, "arucos_movidos")

    def test_aruco_desplazado(self):
        inicial = _malla_real()
        for i, (x, y) in CENTROS.items():
            centros = {**CENTROS, i: (x + DESPLAZAMIENTO_ARUCO_CM, y)}
            vistos = _ver(replace(_tripode_movido(), centros=centros))
            situacion = malla.situar(inicial, vistos)
            self.assertEqual(situacion.estado, "arucos_movidos")
            self.assertIs(situacion.malla, inicial)

    def test_faltan_referencias_del_suelo(self):
        inicial = _malla_real()
        cuadro = _ver(_tripode_movido())[3]
        for suelo in ({}, {3: cuadro}):
            vistos = {**suelo, malla.ID_ROBOT: cuadro, malla.ID_CAJA: cuadro}
            situacion = malla.situar(inicial, vistos)
            self.assertEqual(situacion.estado, "faltan_arucos")
            self.assertEqual(situacion.referencias, len(suelo))
            self.assertIs(situacion.malla, inicial)

    def test_angulos_parciales_exigen_cuatro_centros(self):
        parciales = {i: ANGULOS[i] for i in (0, 1, 2)}
        inicial = replace(_malla_real(), angulos=parciales)
        vistos = _ver(_tripode_movido())
        tres = {i: vistos[i] for i in parciales}
        self.assertEqual(malla.situar(inicial, tres).estado, "faltan_arucos")
        situacion = malla.situar(inicial, vistos)
        self.assertEqual(situacion.estado, "recolocada")
        self._comprobar_centros(situacion.malla, vistos)

    def test_json_antiguo_necesita_cuatro_para_recolocar(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "antigua.json"
            datos = vars(_malla_real()).copy()
            del datos["angulos"]
            ruta.write_text(json.dumps(datos))
            antigua = malla.cargar(ruta)
        self.assertEqual(antigua.angulos, {})
        vistos = _ver(_tripode_movido())
        tres = {i: vistos[i] for i in (0, 1, 2)}
        self.assertEqual(malla.situar(antigua, tres).estado, "faltan_arucos")
        situacion = malla.situar(antigua, vistos)
        self.assertEqual(situacion.estado, "recolocada")
        self._comprobar_centros(situacion.malla, vistos)

    def test_guardar_y_cargar(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "nueva" / "malla.json"
            malla.guardar(_malla_real(), ruta)
            self.assertEqual(malla.cargar(ruta).angulos, ANGULOS)
            self.assertEqual(malla.cargar(ruta).centros[3], list(CENTROS[3]))
            np.testing.assert_allclose(
                malla.cargar(ruta).camara(), _malla_real().camara()
            )

    def test_deformacion_hoja_plana_en_varios_rumbos(self):
        calculada = _malla_caso_real()
        forma = (malla.LADO_ROBOT_CM, ALTURA_ROBOT_REAL_CM)
        for centro in POSICIONES_PRUEBA:
            for angulo in RUMBOS_PRUEBA:
                esquinas = calculada.a_pixel(_cuadro(centro, angulo, forma))
                self.assertLess(
                    malla.deformacion(calculada, esquinas, ALTURA_ROBOT_REAL_CM),
                    TOLERANCIA_PLANO_GRADOS,
                )

    def test_deformacion_caso_real_y_orden_esquinas(self):
        calculada = _malla_caso_real()
        esquinas = _esquinas_caso_real()
        for variante in (
            esquinas,
            np.roll(esquinas, 1, axis=0),
            np.roll(esquinas, 2, axis=0),
            esquinas[::-1],
        ):
            self.assertAlmostEqual(
                malla.deformacion(calculada, variante, ALTURA_ROBOT_REAL_CM),
                DEFORMACION_REAL_ESPERADA,
                delta=TOLERANCIA_REAL_GRADOS,
            )
        self.assertEqual(
            malla.deformacion(calculada, np.zeros((4, 2)), ALTURA_ROBOT_REAL_CM),
            malla.ANGULO_RECTO_GRADOS,
        )


# --- Punto de entrada ---

if __name__ == "__main__":
    unittest.main()
