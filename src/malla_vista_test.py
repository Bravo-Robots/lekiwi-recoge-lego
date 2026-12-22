import http.client
import threading
import time
import unittest
from contextlib import nullcontext, redirect_stdout
from io import StringIO
from unittest import mock

import numpy as np

import malla
import malla_vista
from malla_test import _cuadro, _malla_real, _ver

# --- Constantes ---

ALTURA_ROBOT_PRUEBA = 14.0
CENTRO_ROBOT_PRUEBA = (60, 60)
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
    def test_pinta_el_robot_cuando_la_malla_vale(self):
        escena, vistos = _escena_y_vistos()
        imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), 190, np.uint8)
        vista = malla_vista._pintar_vista(escena, imagen, vistos)
        self.assertEqual(
            vista.shape[:2],
            (
                round(malla.ALTO_IMAGEN * malla_vista.ESCALA_VISTA),
                round(malla.ANCHO_IMAGEN * malla_vista.ESCALA_VISTA),
            ),
        )
        self.assertTrue(_hay_color(vista, malla_vista.NARANJA))
        self.assertFalse(_hay_color(vista, malla_vista.ROJO))

    def test_el_centro_del_robot_queda_delante_del_marcador(self):
        centro = malla_vista._desplazar(malla.Postura(60.0, 30.0, 90.0), 5.5)
        self.assertAlmostEqual(centro.x, 60.0)
        self.assertAlmostEqual(centro.y, 35.5)
        self.assertEqual(centro.angulo, 90.0)

    def test_avisa_y_no_pinta_posiciones_sin_arucos_del_suelo_suficientes(self):
        escena, vistos = _escena_y_vistos()
        vistos = {
            malla.IDS_SUELO[0]: vistos[malla.IDS_SUELO[0]],
            malla.ID_ROBOT: vistos[malla.ID_ROBOT],
        }
        imagen = np.full((malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), 190, np.uint8)
        vista = malla_vista._pintar_vista(escena, imagen, vistos)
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


if __name__ == "__main__":
    unittest.main()
