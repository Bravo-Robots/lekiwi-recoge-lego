import http.client
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest import mock

import numpy as np

import hoja_robot
import malla
import malla_vista
from detector_piezas import Deteccion, area, interseccion
from malla_test import _cuadro, _malla_real, _ver

# --- Constantes ---

ALTURA_ROBOT_PRUEBA = 14.0
CENTRO_ROBOT_PRUEBA = (60, 60)
ALTURA_BATERIA_CM = 8
DISTANCIA_PIEZA_CM = malla_vista.DIAMETRO_BASE_CM / 2 + 1
SEMILADO_CAJA_PX = 8
PUERTO_PRUEBA = 18791
JPEG_FALSO = b"\xff\xd8jpeg-de-prueba\xff\xd9"
LIMITE_CIERRE_S = 3.0
ESPERAS_SIN_IMAGEN = 1.5
TAMANO_IMAGEN_QUE_ATASCA = (
    64 * 1024 * 1024
)  # mayor que los búferes del socket: la escritura se bloquea


# --- Internas ---


def _escena_y_vistos():
    real = _malla_real()
    lineas = [
        malla_vista._a_vista(real.a_pixel(np.c_[linea, np.zeros(len(linea))]))
        for linea in malla_vista._lineas_suelo(real)
    ]
    marcadores = (
        (
            "robot",
            malla.ID_ROBOT,
            (malla.LADO_ROBOT_CM, ALTURA_ROBOT_PRUEBA),
            malla_vista.NARANJA,
        ),
    )
    vistos = _ver(real)
    vistos[malla.ID_ROBOT] = real.a_pixel(
        _cuadro(CENTRO_ROBOT_PRUEBA, 30.0, (malla.LADO_ROBOT_CM, ALTURA_ROBOT_PRUEBA))
    )
    return malla_vista.Escena(real, lineas, marcadores), vistos


def _leer_parte(respuesta):
    respuesta.fp.readline()
    cabeceras = http.client.parse_headers(respuesta.fp)
    parte = respuesta.fp.read(int(cabeceras["Content-Length"]))
    respuesta.fp.readline()
    return parte


def _hay_color(vista, color):
    return bool(np.all(vista == color, axis=2).any())


# --- Pruebas ---


class MallaVistaTest(unittest.TestCase):
    def test_postura_del_robot_compartida_con_la_vista(self):
        escena, vistos = _escena_y_vistos()
        postura = malla_vista._posturas(escena, vistos)[malla.ID_ROBOT]
        # _cuadro gira el borde superior 30 grados desde el eje y; el centro de giro va 7,1 cm delante.
        self.assertAlmostEqual(postura.angulo, 120, places=2)
        self.assertAlmostEqual(postura.x, CENTRO_ROBOT_PRUEBA[0] - 3.55, places=2)
        self.assertAlmostEqual(postura.y, CENTRO_ROBOT_PRUEBA[1] + 6.149, places=2)
        self.assertIsNone(malla_vista._posturas(escena, {}))
        vistos[malla.ID_ROBOT] = np.zeros((4, 2))
        self.assertEqual(malla_vista._posturas(escena, vistos), {})

    def test_pinta_el_robot_cuando_la_malla_vale(self):
        escena, vistos = _escena_y_vistos()
        imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), 190, np.uint8)
        vista, _, _ = malla_vista._pintar_vista(escena, imagen, vistos)
        self.assertEqual(
            vista.shape[:2],
            (
                round(malla.ALTO_IMAGEN * malla_vista.ESCALA_VISTA),
                round(malla.ANCHO_IMAGEN * malla_vista.ESCALA_VISTA),
            ),
        )
        self.assertTrue(_hay_color(vista, malla_vista.NARANJA))
        self.assertFalse(_hay_color(vista, malla_vista.ROJO))

    def test_si_no_se_ve_dibuja_donde_dicen_las_ruedas(self):
        escena, vistos = _escena_y_vistos()
        imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), 190, np.uint8)
        escena.robot_estimado = malla.Postura(60.0, 30.0, 270.0)
        _, posturas, rotulos = malla_vista._pintar_vista(escena, imagen, vistos)
        self.assertIsNot(posturas[malla.ID_ROBOT], escena.robot_estimado)
        self.assertNotIn("sin ver", rotulos[0][0])
        del vistos[malla.ID_ROBOT]
        vista, posturas, rotulos = malla_vista._pintar_vista(escena, imagen, vistos)
        self.assertIs(posturas[malla.ID_ROBOT], escena.robot_estimado)
        self.assertIn("270 grados (sin ver)", rotulos[0][0])
        self.assertTrue(_hay_color(vista, malla_vista.NARANJA))

    def test_el_centro_del_robot_queda_delante_del_marcador(self):
        centro = malla_vista._desplazar(
            malla.Postura(60.0, 30.0, 90.0), malla_vista.DESVIO_CENTRO_CM["robot"]
        )
        self.assertAlmostEqual(centro.x, 60.0)
        self.assertAlmostEqual(centro.y, 37.1)
        self.assertEqual(centro.angulo, 90.0)

    def test_avisa_y_no_pinta_posiciones_sin_arucos_del_suelo_suficientes(self):
        escena, vistos = _escena_y_vistos()
        vistos = {
            malla.IDS_SUELO[0]: vistos[malla.IDS_SUELO[0]],
            malla.ID_ROBOT: vistos[malla.ID_ROBOT],
        }
        imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), 190, np.uint8)
        with mock.patch.object(
            malla_vista, "_codificar_jpeg", side_effect=lambda vista: vista
        ):
            vista, vigente = malla_vista.vista_jpeg(escena, imagen, vistos)
        self.assertFalse(vigente)
        self.assertTrue(_hay_color(vista, malla_vista.ROJO))
        self.assertFalse(_hay_color(vista, malla_vista.NARANJA))

    def test_ver_publica_jpeg_y_libera_camara(self):
        imagen = np.zeros((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), np.uint8)
        with (
            mock.patch.object(malla_vista.cv2, "VideoCapture") as captura,
            mock.patch.object(malla_vista, "_servir", return_value=nullcontext("demo")),
            mock.patch.object(malla_vista.threading, "Thread"),
            mock.patch.object(malla_vista.UltimaImagen, "publicar") as publicar,
            redirect_stdout(StringIO()) as salida,
        ):
            camara = captura.return_value
            camara.read.return_value = True, imagen
            camara.retrieve.return_value = True, imagen
            camara.grab.side_effect = [True, False]
            with self.assertRaisesRegex(RuntimeError, "ha dejado de dar imagen"):
                malla_vista._ver(malla_vista.ALTURA_ROBOT_CM)
        camara.release.assert_called_once()
        publicar.assert_called_once()
        self.assertTrue(publicar.call_args.args[0].startswith(b"\xff\xd8"))
        self.assertIn("AVISO", salida.getvalue())

    def test_calibrar_conserva_medidas_y_numero_de_imagenes(self):
        calculada = _malla_real()
        vistos = _ver(calculada)
        medidas = {(3, 2): 130.5}
        with (
            mock.patch.object(
                malla_vista, "abrir_camara", return_value=nullcontext(None)
            ),
            mock.patch.object(malla_vista, "leer_imagen") as leer,
            mock.patch.object(malla, "detectar", return_value=vistos),
            mock.patch.object(malla, "calibrar", return_value=calculada) as calibrar,
            mock.patch.object(malla, "guardar") as guardar,
            redirect_stdout(StringIO()),
        ):
            malla_vista._calibrar(medidas)
        cantidad = malla_vista.FOTOGRAMAS_CALIBRACION
        self.assertEqual(leer.call_count, cantidad)
        calibrar.assert_called_once_with([vistos] * cantidad, medidas)
        guardar.assert_called_once_with(calculada, malla_vista.RUTA_MALLA)

    def test_sirve_la_pagina_y_una_imagen_completa_del_video(self):
        ultima = malla_vista.UltimaImagen()
        ultima.publicar(JPEG_FALSO)
        with (
            mock.patch.object(malla_vista, "PUERTO_VISTA", PUERTO_PRUEBA),
            malla_vista._servir(ultima),
        ):
            conexion = http.client.HTTPConnection(
                malla_vista.HOST_LOCAL, PUERTO_PRUEBA, timeout=5
            )
            conexion.request("GET", "/")
            self.assertIn(b'src="/video"', conexion.getresponse().read())
            conexion = http.client.HTTPConnection(
                malla_vista.HOST_LOCAL, PUERTO_PRUEBA, timeout=5
            )
            conexion.request("GET", "/video")
            respuesta = conexion.getresponse()
            self.assertIn(
                "multipart/x-mixed-replace", respuesta.getheader("Content-Type")
            )
            self.assertEqual(
                respuesta.fp.readline(), f"--{malla_vista.FRONTERA_MJPEG}\r\n".encode()
            )
            cabeceras = http.client.parse_headers(respuesta.fp)
            self.assertEqual(cabeceras["Content-Type"], "image/jpeg")
            self.assertEqual(
                respuesta.fp.read(int(cabeceras["Content-Length"])), JPEG_FALSO
            )
            conexion.close()

    def test_cerrar_espera_al_cliente_atascado_sin_colgarse(self):
        ultima = malla_vista.UltimaImagen()
        ultima.publicar(bytes(TAMANO_IMAGEN_QUE_ATASCA))
        with (
            mock.patch.object(malla_vista, "PUERTO_VISTA", PUERTO_PRUEBA),
            malla_vista._servir(ultima),
        ):
            conexion = http.client.HTTPConnection(
                malla_vista.HOST_LOCAL, PUERTO_PRUEBA, timeout=5
            )
            conexion.request("GET", "/video")
            respuesta = conexion.getresponse()
            respuesta.fp.readline()
            inicio = time.monotonic()
        self.assertLess(time.monotonic() - inicio, LIMITE_CIERRE_S)
        self.assertEqual(
            [
                hilo
                for hilo in threading.enumerate()
                if "process_request_thread" in hilo.name
            ],
            [],
        )
        self.assertTrue(ultima.cerrada)
        self.assertIsNone(ultima.esperar_nueva(b""))
        conexion.close()

    def test_el_video_solo_envia_imagenes_nuevas(self):
        ultima = malla_vista.UltimaImagen()
        with (
            mock.patch.object(malla_vista, "PUERTO_VISTA", PUERTO_PRUEBA),
            malla_vista._servir(ultima),
        ):
            conexion = http.client.HTTPConnection(
                malla_vista.HOST_LOCAL, PUERTO_PRUEBA, timeout=5
            )
            conexion.request("GET", "/video")
            zocalo = conexion.sock
            respuesta = conexion.getresponse()
            ultima.publicar(JPEG_FALSO)
            self.assertEqual(_leer_parte(respuesta), JPEG_FALSO)
            zocalo.settimeout(malla_vista.ESPERA_IMAGEN_S * ESPERAS_SIN_IMAGEN)
            with self.assertRaises(TimeoutError):
                respuesta.fp.readline()
            conexion.close()

    def test_vista_jpeg_reutiliza_vistos_y_soporta_sin_escena(self):
        escena, vistos = _escena_y_vistos()
        imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), 120, np.uint8)
        with mock.patch.object(malla, "detectar") as detectar:
            jpeg, vigente = malla_vista.vista_jpeg(escena, imagen, vistos=vistos)
            jpeg_sin_malla, vigente_sin_malla = malla_vista.vista_jpeg(
                None, imagen, vistos={}
            )
        detectar.assert_not_called()
        self.assertTrue(jpeg.startswith(b"\xff\xd8"))
        self.assertTrue(vigente)
        self.assertTrue(jpeg_sin_malla.startswith(b"\xff\xd8"))
        self.assertFalse(vigente_sin_malla)


class MarcadoresTest(unittest.TestCase):
    def setUp(self):
        escena, self.vistos = _escena_y_vistos()
        self.escena = malla_vista.construir_escena(
            escena.calculada, ALTURA_ROBOT_PRUEBA
        )
        self.vistos[malla.ID_CAJA] = escena.calculada.a_pixel(
            _cuadro((85, 65), 15, (malla.LADO_SUELO_CM, 0))
        )
        self.robot = malla_vista._posturas(self.escena, self.vistos)[malla.ID_ROBOT]
        self.imagen = np.zeros((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), np.uint8)

    def _pieza(self, etiqueta, desplazamiento):
        punto = np.add((self.robot.x, self.robot.y, 0), desplazamiento)
        x, y = self.escena.calculada.a_pixel([punto])[0]
        margen = SEMILADO_CAJA_PX
        return Deteccion(
            etiqueta, 0.9, (x - margen, y - margen, x + margen, y + margen)
        )

    def _carteles(self, piezas=()):
        with (
            mock.patch.object(malla, "detectar", side_effect=AssertionError),
            mock.patch.object(
                malla_vista, "_pintar_cartel", wraps=malla_vista._pintar_cartel
            ) as pintar,
        ):
            malla_vista.vista_jpeg(self.escena, self.imagen, self.vistos, piezas)
        return [(llamada.args[1], llamada.args[2]) for llamada in pintar.call_args_list]

    def test_base_en_suelo_flecha_y_contorno_real_del_deposito(self):
        with (
            mock.patch.object(malla_vista.cv2, "polylines") as lineas,
            mock.patch.object(malla_vista.cv2, "arrowedLine") as flecha,
        ):
            self._carteles()
        flecha.assert_called_once()
        _, robot, deposito = lineas.call_args_list
        self.assertTrue(robot.args[2] and deposito.args[2])
        suelo = self.escena.calculada.a_suelo(robot.args[1][0])
        centro = np.array([60, 60]) + 7.1 * np.array([-0.5, np.sqrt(3) / 2])
        np.testing.assert_allclose(
            np.linalg.norm(suelo - centro, axis=1), 11, atol=0.25
        )
        np.testing.assert_array_equal(
            deposito.args[1][0], malla_vista._a_vista(self.vistos[malla.ID_CAJA])
        )

    def test_prioridad_con_pieza_delante_del_robot_y_sin_detector(self):
        textos = ["ROBOT F7 120 grados", "DEPOSITO I7"]
        self.assertEqual([texto for texto, _ in self._carteles()], textos)
        aviso = "YOLO no disponible"
        self.assertEqual(
            [texto for texto, _ in self._carteles(aviso)], [aviso, *textos]
        )
        pieza = self._pieza("2x4 verde", (0, -DISTANCIA_PIEZA_CM, 0))
        carteles = self._carteles([pieza])
        self.assertEqual([texto for texto, _ in carteles[:2]], textos)
        self.assertTrue(carteles[2][0].startswith("2x4 verde "))
        for indice, (_, caja) in enumerate(carteles):
            for _, anterior in carteles[:indice]:
                self.assertEqual(area(interseccion(caja, anterior)), 0)

    def test_filtra_por_el_centro_en_la_imagen_original_sin_mutar_detecciones(self):
        bateria = self._pieza("2x4 azul", (0, 0, ALTURA_BATERIA_CM))
        base = self._pieza("2x2 blanco", (0, 0, 0))
        radio = malla_vista.DIAMETRO_BASE_CM / 2
        techo = self._pieza(
            "2x4 azul", (0, radio - 1, malla_vista.ALTURA_FILTRO_ROBOT_CM)
        )
        delante = self._pieza("2x4 verde", (0, -DISTANCIA_PIEZA_CM, 0))
        lateral = self._pieza("2x2 morado", (DISTANCIA_PIEZA_CM, 0, 0))
        diagonal = DISTANCIA_PIEZA_CM / np.sqrt(2)
        esquina = self._pieza("2x4 naranja", (diagonal, -diagonal, 0))
        piezas = [bateria, delante, base, lateral, techo, esquina]
        originales = piezas.copy()
        with (
            mock.patch.object(malla_vista, "ESCALA_VISTA", 0.5),
            mock.patch.object(malla_vista, "_pintar_piezas", return_value=[]) as pintar,
        ):
            self._carteles(piezas)
        self.assertEqual(pintar.call_args.args[1], [delante, lateral, esquina])
        self.assertEqual(piezas, originales)

    def test_sin_robot_o_sin_malla_vigente_conserva_la_pieza(self):
        piezas = [self._pieza("2x4 azul", (0, 0, ALTURA_BATERIA_CM))]
        marcador = self.vistos.pop(malla.ID_ROBOT)
        self.assertTrue(self._carteles(piezas)[-1][0].startswith("2x4 azul "))
        self.vistos[malla.ID_ROBOT] = marcador
        self._carteles()
        self.vistos.clear()
        self.assertEqual(self._carteles(piezas)[-1][0], "2x4 azul")

    def test_memoria_del_filtro_caduca_desde_la_ultima_postura(self):
        piezas = [self._pieza("2x4 azul", (0, 0, ALTURA_BATERIA_CM))]
        with mock.patch.object(malla_vista, "time") as reloj:
            reloj.monotonic.side_effect = [0, 1.9, 2.1]
            self._carteles()
            del self.vistos[malla.ID_ROBOT]
            self.assertEqual(
                [texto for texto, _ in self._carteles(piezas)], ["DEPOSITO I7"]
            )
            self.assertTrue(self._carteles(piezas)[-1][0].startswith("2x4 azul "))

    def test_cambiar_de_escena_olvida_el_robot_incluso_con_la_misma_malla(self):
        piezas = [self._pieza("2x4 azul", (0, 0, ALTURA_BATERIA_CM))]
        self._carteles()
        del self.vistos[malla.ID_ROBOT]
        self.escena = replace(self.escena)
        self.assertTrue(self._carteles(piezas)[-1][0].startswith("2x4 azul "))

    def test_sin_posiciones_antiguas_ni_marcadores_increibles(self):
        self.assertEqual(len(self._carteles()), 2)
        del self.vistos[malla.ID_ROBOT]
        self.assertEqual([texto for texto, _ in self._carteles()], ["DEPOSITO I7"])
        self.vistos[malla.ID_CAJA] = np.zeros((4, 2))
        self.assertEqual(self._carteles(), [])

    def test_preparar_escena_carga_hoja_o_sigue_igual_si_falta_o_esta_rota(self):
        calculada = _malla_real()
        forma = hoja_robot.FormaHoja((12.6, 12.1, 10.4, 10.8))
        with tempfile.TemporaryDirectory() as carpeta:
            ruta_malla = Path(carpeta) / "malla.json"
            ruta_hoja = Path(carpeta) / "hoja_robot.json"
            malla.guardar(calculada, ruta_malla)
            with (
                mock.patch.object(malla_vista, "RUTA_MALLA", ruta_malla),
                mock.patch.object(malla_vista, "RUTA_HOJA_ROBOT", ruta_hoja),
                redirect_stderr(StringIO()),
            ):
                self.assertIsNone(malla_vista.preparar_escena().forma_robot)
                ruta_hoja.write_text("{roto", encoding="utf-8")
                self.assertIsNone(malla_vista.preparar_escena().forma_robot)
                hoja_robot.guardar(forma, ruta_hoja)
                self.assertEqual(malla_vista.preparar_escena().forma_robot, forma)

    def test_hoja_robot_dibuja_circulo_y_flecha_desde_postura_nueva(self):
        calculada = _malla_real()
        forma = hoja_robot.FormaHoja((12.6, 12.1, 10.4, 10.8))
        estado = np.array([60.0, 60.0, np.radians(15.0)])
        esquinas = calculada.a_pixel(
            hoja_robot._puntos_mundo(estado, np.asarray(forma.alturas))
        )
        escena = malla_vista.construir_escena(calculada, forma_robot=forma)
        vistos = {**_ver(calculada), malla.ID_ROBOT: esquinas}
        postura = malla_vista._posturas(escena, vistos)[malla.ID_ROBOT]
        self.assertAlmostEqual(postura.angulo, 15.0, delta=0.2)
        self.assertAlmostEqual(
            postura.x, 60.0 + 7.1 * np.cos(np.radians(15.0)), delta=0.2
        )
        self.assertAlmostEqual(
            postura.y, 60.0 + 7.1 * np.sin(np.radians(15.0)), delta=0.2
        )
        with (
            mock.patch.object(malla_vista.cv2, "polylines") as lineas,
            mock.patch.object(malla_vista.cv2, "arrowedLine") as flecha,
        ):
            malla_vista._pintar_vista(escena, self.imagen, vistos)
        _, robot_circulo = lineas.call_args_list
        suelo_circulo = calculada.a_suelo(robot_circulo.args[1][0])
        np.testing.assert_allclose(
            np.linalg.norm(suelo_circulo - (postura.x, postura.y), axis=1),
            11.0,
            atol=0.25,
        )
        flecha_esperada = malla_vista._a_vista(
            calculada.a_pixel(
                np.c_[malla_vista._flecha(postura), np.full(2, forma.altura_media)]
            )
        )
        self.assertEqual(flecha.call_args.args[1], tuple(flecha_esperada[0]))
        self.assertEqual(flecha.call_args.args[2], tuple(flecha_esperada[1]))

    def test_hoja_robot_descarta_lectura_absurda_o_con_encaje_malisimo(self):
        calculada = _malla_real()
        forma = hoja_robot.FormaHoja((12.6, 12.1, 10.4, 10.8))
        estado = np.array([60.0, 60.0, np.radians(15.0)])
        esquinas = calculada.a_pixel(
            hoja_robot._puntos_mundo(estado, np.asarray(forma.alturas))
        )
        escena = malla_vista.construir_escena(calculada, forma_robot=forma)
        suelo = _ver(calculada)
        self.assertEqual(
            malla_vista._posturas(
                escena, {**suelo, malla.ID_ROBOT: np.full((4, 2), np.nan)}
            ),
            {},
        )
        torcida = esquinas + np.array([[25.0, 0.0], [0, 0], [0, 0], [0, 0]])
        self.assertEqual(
            malla_vista._posturas(escena, {**suelo, malla.ID_ROBOT: torcida}), {}
        )

    def test_escena_usa_hoja_nueva_en_vivo_sin_reiniciar_y_conserva_si_esta_rota(self):
        calculada = _malla_real()
        suelo = _ver(calculada)
        primera = hoja_robot.FormaHoja((12.6, 12.1, 10.4, 10.8))
        segunda = hoja_robot.FormaHoja((11.0, 11.4, 12.8, 12.4))
        estado = np.array([60.0, 60.0, np.radians(25.0)])
        esquinas_primera = calculada.a_pixel(
            hoja_robot._puntos_mundo(estado, np.asarray(primera.alturas))
        )
        esquinas_segunda = calculada.a_pixel(
            hoja_robot._puntos_mundo(estado, np.asarray(segunda.alturas))
        )
        with tempfile.TemporaryDirectory() as carpeta:
            ruta_malla = Path(carpeta) / "malla.json"
            ruta_hoja = Path(carpeta) / "hoja_robot.json"
            malla.guardar(calculada, ruta_malla)
            with (
                mock.patch.object(malla_vista, "RUTA_MALLA", ruta_malla),
                mock.patch.object(malla_vista, "RUTA_HOJA_ROBOT", ruta_hoja),
            ):
                escena = malla_vista.preparar_escena()
                self.assertIsNone(escena.forma_robot)
                hoja_robot.guardar(primera, ruta_hoja)
                postura = malla_vista._posturas(
                    escena, {**suelo, malla.ID_ROBOT: esquinas_primera}
                )[malla.ID_ROBOT]
                self.assertEqual(escena.forma_robot, primera)
                self.assertAlmostEqual(
                    escena.marcadores[0][2][1], primera.altura_media, places=4
                )
                self.assertAlmostEqual(postura.angulo, 25.0, delta=0.2)

                with mock.patch.object(
                    hoja_robot, "cargar", wraps=hoja_robot.cargar
                ) as cargar:
                    malla_vista._posturas(
                        escena, {**suelo, malla.ID_ROBOT: esquinas_primera}
                    )
                    cargar.assert_not_called()

                hoja_robot.guardar(segunda, ruta_hoja)
                postura_nueva = malla_vista._posturas(
                    escena, {**suelo, malla.ID_ROBOT: esquinas_segunda}
                )[malla.ID_ROBOT]
                self.assertEqual(escena.forma_robot, segunda)
                self.assertAlmostEqual(
                    escena.marcadores[0][2][1], segunda.altura_media, places=4
                )
                self.assertAlmostEqual(postura_nueva.angulo, 25.0, delta=0.2)

                ruta_hoja.write_text("{corrupto", encoding="utf-8")
                with redirect_stderr(StringIO()):
                    malla_vista._posturas(
                        escena, {**suelo, malla.ID_ROBOT: esquinas_segunda}
                    )
                self.assertEqual(escena.forma_robot, segunda)

                ruta_hoja.unlink()
                malla_vista._posturas(escena, suelo)
                self.assertIsNone(escena.forma_robot)
                self.assertEqual(
                    escena.marcadores[0][2][1], malla_vista.ALTURA_ROBOT_CM
                )


class TableroTest(unittest.TestCase):
    def test_casillas_proyectadas_comparten_lados_y_cubren_el_resto_del_suelo(self):
        calculada = _malla_real()
        contornos = malla_vista.casillas_proyectadas(calculada)
        self.assertEqual(len(contornos), 13 * 13)
        muestras = malla_vista.MUESTRAS_POR_LADO
        ultimo = contornos["M13"]
        esquinas = calculada.a_pixel(
            [(120, 120, 0), (133, 120, 0), (133, 131, 0), (120, 131, 0)]
        )
        np.testing.assert_allclose(ultimo[::muestras], esquinas, atol=0.01)
        lado = contornos["G11"][muestras : 2 * muestras + 1]
        vecino = contornos["H11"]
        self.assertEqual(lado, [vecino[0], *vecino[: 3 * muestras - 1 : -1]])

    def test_fila_antes_de_columna(self):
        calculada = _malla_real()
        self.assertEqual(malla_vista.normalizar_casilla(" 7g "), "G7")
        self.assertEqual(malla_vista.centro_casilla(calculada, "11g"), (65, 105))
        for invalida in ("07G", "0G", "7GG", "7 G", "7G1"):
            with self.assertRaises(ValueError):
                malla_vista.centro_casilla(calculada, invalida)

    def test_centros_y_limites_para_navegar(self):
        calculada = _malla_real()
        self.assertEqual(malla_vista.centro_casilla(calculada, "G11"), (65, 105))
        self.assertEqual(malla_vista.centro_casilla(calculada, "M13"), (125, 125))
        for invalida in ("", "A0", "B01", "AA3", "N1", "C14", "C-1", "B1.5"):
            with self.assertRaises(ValueError):
                malla_vista.centro_casilla(calculada, invalida)
        self.assertFalse(malla_vista.dentro_malla(calculada, malla.Postura(-1, 50, 0)))

    def test_casillas_bordes_y_fuera(self):
        calculada = mock.Mock(centros={3: (0, 0), 1: (130.8, 123.8)})
        casos = {
            (0, 0): "A1",
            (9.9, 10): "A2",
            (64, 86): "G9",
            (130.7, 123.7): "M12",
            (-2, 50): "A6",
            (-4, 50): "fuera",
            (50, 128): "fuera",
            (float("nan"), 5): "fuera",
        }
        for (x, y), casilla in casos.items():
            with self.subTest(x=x, y=y):
                self.assertEqual(malla_vista._casilla(calculada, x, y), casilla)

    def test_ejes_completos_sin_pisarse_ni_quedar_tapados(self):
        escena, vistos = _escena_y_vistos()
        escena = malla_vista.construir_escena(escena.calculada, ALTURA_ROBOT_PRUEBA)
        columnas, filas = malla_vista._tablero(escena.calculada)
        self.assertEqual(len(escena.ejes), columnas + filas)
        cajas = [caja for _, caja in escena.ejes + escena.cardinales]
        for indice, caja in enumerate(cajas):
            self.assertFalse(any(area(interseccion(caja, c)) for c in cajas[:indice]))
        piezas = [
            Deteccion("2x4 blanco", 0.9, (x - 40, y, x - 20, y + 20))
            for _, (x, y, _, _) in escena.ejes[columnas:]
        ]
        imagen = np.zeros((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), np.uint8)
        with mock.patch.object(malla_vista, "_pintar_cartel") as pintar:
            malla_vista.vista_jpeg(escena, imagen, vistos, piezas)
        for llamada in pintar.call_args_list:
            cartel = llamada.args[2]
            self.assertFalse(any(area(interseccion(cartel, c)) for c in cajas))


class PantallaTest(unittest.TestCase):
    def test_cardinales_fijos_al_suelo_con_la_camara_a_cada_lado(self):
        for camara in (
            (50, -165, 134),
            (285, 60, 134),
            (80, 285, 134),
            (-165, 60, 134),
        ):
            calculada = _malla_real(camara)
            escena = malla_vista.construir_escena(calculada)
            self.assertEqual({letra for letra, _ in escena.cardinales}, set("NSEO"))
            centros = [
                ((x + fin) / 2, (y + abajo) / 2)
                for _, (x, y, fin, abajo) in escena.cardinales
            ]
            suelo = dict(
                zip(
                    (letra for letra, _ in escena.cardinales),
                    calculada.a_suelo(centros, 0),
                    strict=True,
                )
            )
            ancho, fondo = malla_vista._medidas_suelo(calculada)
            margen = malla_vista.MARGEN_CARDINAL_CM
            esperados = {
                "N": (ancho / 2, fondo - margen),
                "S": (ancho / 2, margen),
                "E": (ancho - margen, fondo / 2),
                "O": (margen, fondo / 2),
            }
            for letra, esperado in esperados.items():
                np.testing.assert_allclose(suelo[letra], esperado, atol=1)

    def test_derecha_y_esquinas_segun_donde_este_la_camara(self):
        casos = (
            ((50, -165, 134), 0, "M13"),
            ((180, -130, 134), 0, "M13"),
            ((285, 60, 134), 90, "A13"),
            ((80, 285, 134), 180, "A1"),
            ((-165, 60, 134), 270, "M1"),
        )
        for camara, rumbo, arriba_derecha in casos:
            with self.subTest(camara=camara):
                calculada = _malla_real(camara)
                self.assertEqual(malla_vista.rumbo_derecha(calculada), rumbo)
                esquina = malla_vista.casilla_esquina(calculada, rumbo + 45)
                self.assertEqual(esquina, arriba_derecha)


class CartelesTest(unittest.TestCase):
    def test_punto_medio_dibujado_sin_interrogaciones_de_hershey(self):
        vista = np.zeros((60, 400, 3), np.uint8)
        with mock.patch.object(malla_vista.cv2, "putText") as pintar:
            malla_vista._pintar_cartel(vista, "4 · 2x6 naranja B12", (0, 0, 300, 40))
        self.assertEqual(pintar.call_args.args[1], "4   2x6 naranja B12")
        self.assertTrue(vista.any())

    def test_carteles_legibles_en_bordes_y_monton(self):
        vista = np.full((480, 640, 3), 127, np.uint8)
        centros = [(0, 0), (615, 455), (300, 240), (325, 240), (310, 265)]
        piezas = [
            Deteccion("2x4 verde", 0.9, (x, y, x + 20, y + 20)) for x, y in centros
        ]
        with mock.patch.object(
            malla_vista, "_pintar_cartel", wraps=malla_vista._pintar_cartel
        ) as pintar:
            rotulos = malla_vista._pintar_piezas(vista, piezas, None)
            malla_vista._pintar_carteles(vista, rotulos)
        self.assertEqual(pintar.call_count, len(piezas))
        ocupados = []
        for llamada in pintar.call_args_list:
            _, texto, cartel = llamada.args
            self.assertEqual(texto, "2x4 verde")
            self.assertEqual(interseccion(cartel, (0, 0, 640, 480)), cartel)
            self.assertFalse(any(area(interseccion(cartel, otro)) for otro in ocupados))
            ocupados.append(cartel)
            x, y, derecha, abajo = cartel
            fondo = vista[y:abajo, x + 2 : derecha]
            self.assertFalse(fondo[0].any())
            self.assertTrue((fondo == 255).all(axis=2).any())

    def test_centro_a_media_altura_solo_con_malla_vigente(self):
        escena, vistos = _escena_y_vistos()
        pieza = Deteccion("2x4 verde", 0.9, (100, 100, 140, 120))
        calculada = mock.Mock()
        calculada.centros = {3: (0, 0), 1: (130, 120)}
        calculada.a_suelo.return_value = [(45, 32), (64, 15)]
        otra = Deteccion("2x2 azul", 0.9, (200, 200, 220, 220))
        self.assertEqual(
            malla_vista._textos_piezas([pieza, otra], calculada),
            ["2x4 verde E4", "2x2 azul G2"],
        )
        calculada.a_suelo.assert_called_once_with([(120, 110), (210, 210)], 0.95)
        imagen = np.zeros((1080, 1920, 3), np.uint8)
        with mock.patch.object(
            malla_vista, "_textos_piezas", return_value=["verde"]
        ) as texto:
            malla_vista.vista_jpeg(escena, imagen, vistos, [pieza])
            texto.assert_called_with([pieza], escena.calculada)
            malla_vista.vista_jpeg(escena, imagen, {}, [pieza])
            texto.assert_called_with([pieza], None)
            malla_vista.vista_jpeg(None, imagen, {}, [pieza])
            texto.assert_called_with([pieza], None)

    def _carteles_piezas(self, piezas, escena=None):
        vista = np.zeros((1080, 1920, 3), np.uint8)
        with mock.patch.object(malla_vista, "_pintar_cartel") as pintar:
            rotulos = malla_vista._pintar_piezas(vista, piezas, None)
            malla_vista._pintar_carteles(
                vista, malla_vista._anclar_rotulos(rotulos, escena)
            )
        self.assertEqual(pintar.call_count, len(piezas))
        carteles = {
            llamada.args[1]: llamada.args[2] for llamada in pintar.call_args_list
        }
        self.assertEqual(len(carteles), len(piezas))
        ocupados = []
        for cartel in carteles.values():
            self.assertEqual(interseccion(cartel, (0, 0, 1920, 1080)), cartel)
            self.assertFalse(any(area(interseccion(cartel, otro)) for otro in ocupados))
            ocupados.append(cartel)
        return carteles

    def test_monton_estable_al_invertir_orden_y_mover_un_pixel(self):
        escena, _ = _escena_y_vistos()
        piezas = []
        for indice in range(16):
            x = 844 + (indice % 4) * 35
            y = 500 + (indice // 4) * 25
            piezas.append(
                Deteccion(f"2x6 amarillo {indice},40", 0.9, (x, y, x + 24, y + 16))
            )
        original = self._carteles_piezas(piezas, escena)
        self.assertEqual(original, self._carteles_piezas(list(reversed(piezas))))
        movidas = [
            Deteccion(
                pieza.etiqueta, 0.8, tuple(valor + (-1) ** i for valor in pieza.caja)
            )
            for i, pieza in enumerate(reversed(piezas))
        ]
        self.assertEqual(original, self._carteles_piezas(movidas, escena))

    def test_piezas_en_cada_borde_y_respaldo_sin_hueco_local(self):
        puntos = [(0, 0), (0, 540), (900, 0), (1900, 500), (940, 1060), (1900, 1060)]
        piezas = [
            Deteccion(f"2x4 verde {i},20", 0.8, (x, y, x + 20, y + 20))
            for i, (x, y) in enumerate(puntos)
        ]
        self._carteles_piezas(piezas)
        with mock.patch.object(
            malla_vista, "_posiciones", return_value=[(0, 0, 220, 35)]
        ):
            self._carteles_piezas(piezas)

    def test_candidatos_acotados_y_sin_repetir(self):
        for x, y in [(0, 0), (900, 540)]:
            posiciones = list(
                malla_vista._posiciones((x, y, x + 20, y + 20), (220, 35), (1080, 1920))
            )
            self.assertEqual(len(posiciones), len(set(posiciones)))
            self.assertLessEqual(len(posiciones), malla_vista.MAXIMO_CANDIDATOS)
            self.assertGreater(len({p[0] for p in posiciones}), 3)

    def test_aviso_reserva_fondo_negro_y_medicion_unica(self):
        escena, _ = _escena_y_vistos()
        imagen = np.full((1080, 1920, 3), 127, np.uint8)
        pieza = Deteccion("2x4 verde", 0.9, (80, 50, 100, 70))
        malla_vista._tamano_cartel.cache_clear()
        with (
            mock.patch.object(
                malla_vista.cv2, "getTextSize", wraps=malla_vista.cv2.getTextSize
            ) as medir,
            mock.patch.object(
                malla_vista, "_pintar_cartel", wraps=malla_vista._pintar_cartel
            ) as pintar,
        ):
            malla_vista.vista_jpeg(escena, imagen, {}, [pieza])
        self.assertEqual(medir.call_count, 2)
        aviso, pieza = pintar.call_args_list
        vista, texto, caja = aviso.args
        self.assertEqual(texto, malla_vista.AVISO_TRIPODE)
        self.assertFalse(vista[caja[1], caja[0] + 5 : caja[2]].any())
        self.assertEqual(area(interseccion(caja, pieza.args[2])), 0)

    def test_zona_limitada_a_imagen(self):
        imagen = np.zeros((480, 640, 3), np.uint8)
        escena = mock.Mock(lineas=[np.array([[10, 100], [500, 470]])])
        self.assertEqual(malla_vista.zona_piezas(escena, imagen), (0, 36, 564, 480))
        self.assertEqual(malla_vista.zona_piezas(None, imagen), (0, 0, 640, 480))


if __name__ == "__main__":
    unittest.main()
