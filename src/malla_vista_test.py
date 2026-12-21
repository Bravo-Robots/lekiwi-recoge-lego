import http.client
import threading
import time
import unittest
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
            vista.shape[:2], (malla.ALTO_IMAGEN // 2, malla.ANCHO_IMAGEN // 2)
        )
        self.assertTrue(_hay_color(vista, malla_vista.NARANJA))
        self.assertFalse(_hay_color(vista, malla_vista.ROJO))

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


if __name__ == "__main__":
    unittest.main()
