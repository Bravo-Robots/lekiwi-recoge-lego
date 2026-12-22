"""Calibra la malla del suelo y la enseña en vivo, en el navegador, con la cámara del trípode.

python src/malla_vista.py calibrar --medida 3-2=130.5
python src/malla_vista.py ver
"""

import argparse
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np

import malla

# --- Constantes ---

RUTA_CAMARA = "/dev/v4l/by-id/usb-HD_Web_Camera_HD_Web_Camera_Ucamera001-video-index0"
RUTA_MALLA = Path(__file__).resolve().parent.parent / "calibracion" / "malla.json"
FOTOGRAMAS_ARRANQUE = 30
FOTOGRAMAS_CALIBRACION = 25
IMAGENES_POR_SEGUNDO_VISTA = (
    15  # cada imagen cuesta ~40 ms (leer 13, ArUcos 25, pintar 2): caben ~25
)
PERIODO_VISTA_S = 1 / IMAGENES_POR_SEGUNDO_VISTA
CALIDAD_JPEG = 80

ALTURA_ROBOT_CM = 9.0
# El ArUco 10 está a medio radio (base de 22 cm) del centro, hacia atrás: el centro queda delante.
DESVIO_CENTRO_CM = {"robot": 5.5}
PASO_CM = 10
PUNTOS_POR_LINEA = 30
LARGO_FRENTE_CM = 20

HOST_LOCAL = "127.0.0.1"
PUERTO_VISTA = 8791
ESCALA_VISTA = 1.0
ESPERA_IMAGEN_S = 1.0
ESPERA_ESCRITURA_S = 2.0
FRONTERA_MJPEG = "fotograma"
PAGINA = (
    '<!doctype html><meta charset="utf-8"><title>Malla LeKiwi</title>'
    '<body style="margin:0;background:#111"><img src="/video" alt="Trípode con la malla" style="width:100%">'
).encode()

GROSOR_MALLA = 1
GROSOR_FLECHA = 2
TAMANO_TEXTO = 0.7
GROSOR_TEXTO = 1
SEPARACION_TEXTO = 10
POSICION_AVISO = (20, 40)
AVISO_TRIPODE = "Tripode movido o ArUcos del suelo tapados: sin posiciones"

# OpenCV pinta en BGR.
AMARILLO = (0, 220, 255)
NARANJA = (0, 120, 255)
AZUL = (255, 160, 80)
ROJO = (0, 0, 255)


# --- Tipos ---


@dataclass
class Escena:
    calculada: malla.Malla
    lineas: list
    marcadores: tuple


# --- Estado ---


class UltimaImagen:
    def __init__(self):
        self.jpeg = b""
        self.cerrada = False
        self._cambio = threading.Condition()

    def publicar(self, jpeg: bytes) -> None:
        with self._cambio:
            self.jpeg = jpeg
            self._cambio.notify_all()

    def cerrar(self) -> None:
        with self._cambio:
            self.cerrada = True
            self._cambio.notify_all()

    def esperar_nueva(self, anterior: bytes) -> bytes | None:
        """La imagen siguiente a `anterior` (la misma si no llega ninguna a tiempo); None al cerrar."""
        with self._cambio:
            self._cambio.wait_for(
                lambda: self.cerrada or self.jpeg is not anterior,
                timeout=ESPERA_IMAGEN_S,
            )
            return None if self.cerrada else self.jpeg


# --- Internas ---


def _medida(texto):
    pareja, _, distancia = texto.partition("=")
    primero, _, segundo = pareja.partition("-")
    par = tuple(sorted((int(primero), int(segundo)), key=malla.IDS_SUELO.index))
    if par[0] == par[1] or not 0 < float(distancia) < float("inf"):
        raise ValueError(texto)
    return par, float(distancia)


def _lineas_suelo(calculada):
    ancho, fondo = np.max(list(calculada.centros.values()), axis=0)
    xs, ys = np.arange(0, ancho + 1, PASO_CM), np.arange(0, fondo + 1, PASO_CM)
    largo_x, largo_y = (
        np.linspace(0, limite, PUNTOS_POR_LINEA) for limite in (ancho, fondo)
    )
    verticales = [np.c_[np.full(PUNTOS_POR_LINEA, x), largo_y] for x in xs]
    return verticales + [np.c_[largo_x, np.full(PUNTOS_POR_LINEA, y)] for y in ys]


def _flecha(postura):
    angulo = np.radians(postura.angulo)
    origen = np.array([postura.x, postura.y])
    return np.stack(
        [origen, origen + LARGO_FRENTE_CM * np.array([np.cos(angulo), np.sin(angulo)])]
    )


def _desplazar(postura, distancia):
    angulo = np.radians(postura.angulo)
    return malla.Postura(
        postura.x + distancia * np.cos(angulo),
        postura.y + distancia * np.sin(angulo),
        postura.angulo,
    )


def _a_vista(pixeles):
    return np.round(np.asarray(pixeles) * ESCALA_VISTA).astype(np.int32)


def _pintar_marcador(vista, calculada, marcador):
    nombre, esquinas, altura, color = marcador
    situado = _desplazar(
        malla.postura(calculada, esquinas, altura), DESVIO_CENTRO_CM.get(nombre, 0.0)
    )
    origen, punta = (
        tuple(punto)
        for punto in _a_vista(
            calculada.a_pixel(np.c_[_flecha(situado), np.full(2, altura)])
        )
    )
    cv2.arrowedLine(vista, origen, punta, color, GROSOR_FLECHA, cv2.LINE_AA)
    texto = (
        f"{nombre} x={situado.x:.0f} y={situado.y:.0f} cm, {situado.angulo:.0f} grados"
    )
    posicion = (origen[0] + SEPARACION_TEXTO, origen[1] - SEPARACION_TEXTO)
    cv2.putText(
        vista,
        texto,
        posicion,
        cv2.FONT_HERSHEY_SIMPLEX,
        TAMANO_TEXTO,
        color,
        GROSOR_TEXTO,
        cv2.LINE_AA,
    )


def _pintar_vista(escena, imagen, vistos):
    vista = cv2.resize(
        imagen, None, fx=ESCALA_VISTA, fy=ESCALA_VISTA, interpolation=cv2.INTER_AREA
    )
    cv2.polylines(vista, escena.lineas, False, AMARILLO, GROSOR_MALLA, cv2.LINE_AA)
    if not malla.vigente(escena.calculada, vistos):
        fuente = cv2.FONT_HERSHEY_SIMPLEX
        cv2.putText(
            vista,
            AVISO_TRIPODE,
            POSICION_AVISO,
            fuente,
            TAMANO_TEXTO,
            ROJO,
            GROSOR_TEXTO,
            cv2.LINE_AA,
        )
        return vista
    for nombre, i, (lado, altura), color in escena.marcadores:
        if i in vistos and malla.es_creible(
            escena.calculada, vistos[i], (lado, altura)
        ):
            _pintar_marcador(
                vista, escena.calculada, (nombre, vistos[i], altura, color)
            )
    return vista


def _crear_manejador(ultima):
    class Manejador(BaseHTTPRequestHandler):
        timeout = ESPERA_ESCRITURA_S

        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(PAGINA)))
                self.end_headers()
                self.wfile.write(PAGINA)
            elif self.path == "/video":
                self._emitir_video()
            else:
                self.send_error(404)

        def _emitir_video(self):
            self.send_response(200)
            self.send_header(
                "Content-Type", f"multipart/x-mixed-replace; boundary={FRONTERA_MJPEG}"
            )
            self.end_headers()
            enviada = b""
            try:
                while (jpeg := ultima.esperar_nueva(enviada)) is not None:
                    if jpeg is enviada:
                        continue
                    cabecera = f"--{FRONTERA_MJPEG}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n"
                    self.wfile.write(cabecera.encode() + jpeg + b"\r\n")
                    enviada = jpeg
            except OSError:
                return

    return Manejador


@contextmanager
def _servir(ultima):
    servidor = ThreadingHTTPServer((HOST_LOCAL, PUERTO_VISTA), _crear_manejador(ultima))
    servidor.daemon_threads = (
        False  # ThreadingHTTPServer los trae a True y entonces server_close() no espera
    )
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        yield f"http://{HOST_LOCAL}:{PUERTO_VISTA}/"
    finally:
        ultima.cerrar()
        servidor.shutdown()
        servidor.server_close()


def _calibrar(medidas):
    with abrir_camara() as camara:
        vistas = [
            malla.detectar(leer_imagen(camara)) for _ in range(FOTOGRAMAS_CALIBRACION)
        ]
    calculada = malla.calibrar(vistas, medidas)
    malla.guardar(calculada, RUTA_MALLA)
    print(
        f"Guardada en {RUTA_MALLA}. Error de ajuste: {calculada.error_pixeles:.2f} px"
    )
    for a, b in combinations(malla.IDS_SUELO, 2):
        distancia = np.linalg.norm(
            np.subtract(calculada.centros[a], calculada.centros[b])
        )
        cinta = f"  (cinta: {medidas[(a, b)]:.1f})" if (a, b) in medidas else ""
        print(f"  {a}-{b}: {distancia:.1f} cm{cinta}")
    robot = [vista[malla.ID_ROBOT] for vista in vistas if malla.ID_ROBOT in vista]
    if robot:
        altura = malla.altura_marcador(
            calculada, np.median(robot, axis=0), malla.LADO_ROBOT_CM
        )
        print(f"  Altura estimada del marcador del robot: {altura:.1f} cm")


def _ver(altura_robot):
    escena = preparar_escena(altura_robot)
    ultima = UltimaImagen()
    avisado = False
    with abrir_camara() as camara, _servir(ultima) as direccion:
        print(f"Vista en {direccion} (Ctrl+C para terminar)")
        threading.Thread(target=webbrowser.open, args=(direccion,), daemon=True).start()
        siguiente = time.monotonic()
        while True:
            if not camara.grab():
                raise RuntimeError("La cámara del trípode ha dejado de dar imagen.")
            if time.monotonic() < siguiente:
                continue
            siguiente = time.monotonic() + PERIODO_VISTA_S
            imagen = camara.retrieve()[1]
            jpeg, vigente = vista_jpeg(escena, imagen)
            if not vigente and not avisado:
                print(
                    "AVISO: se ha movido el trípode o hay ArUcos del suelo tapados. No se muestran posiciones."
                )
            avisado = not vigente
            ultima.publicar(jpeg)


def _argumentos():
    analizador = argparse.ArgumentParser(
        description="Malla del suelo con la cámara del trípode"
    )
    ordenes = analizador.add_subparsers(dest="orden", required=True)
    calibrar = ordenes.add_parser("calibrar", help="calcula y guarda la malla")
    calibrar.add_argument(
        "--medida",
        type=_medida,
        action="append",
        default=[],
        metavar="A-B=CM",
        help="distancia medida con cinta entre los centros de dos ArUcos del suelo; se puede repetir",
    )
    ver = ordenes.add_parser("ver", help="enseña la malla en vivo")
    ver.add_argument(
        "--altura-robot",
        type=float,
        default=ALTURA_ROBOT_CM,
        help="cm del suelo al ArUco 10",
    )
    return analizador.parse_args()


def _codificar_jpeg(vista):
    correcto, jpeg = cv2.imencode(
        ".jpg", vista, [cv2.IMWRITE_JPEG_QUALITY, CALIDAD_JPEG]
    )
    if not correcto:
        raise RuntimeError("No se pudo codificar la vista del trípode.")
    return jpeg.tobytes()


# --- API pública ---


@contextmanager
def abrir_camara():
    camara = cv2.VideoCapture(RUTA_CAMARA, cv2.CAP_V4L2)
    try:
        camara.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camara.set(cv2.CAP_PROP_FRAME_WIDTH, malla.ANCHO_IMAGEN)
        camara.set(cv2.CAP_PROP_FRAME_HEIGHT, malla.ALTO_IMAGEN)
        camara.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        for _ in range(FOTOGRAMAS_ARRANQUE):
            leer_imagen(camara)
        yield camara
    finally:
        camara.release()


def leer_imagen(camara):
    correcto, imagen = camara.read()
    if not correcto:
        raise RuntimeError(
            "La cámara del trípode no da imagen. ¿Está enchufada o la usa otro programa?"
        )
    if imagen.shape[:2] != (malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN):
        raise RuntimeError(
            f"La cámara da {imagen.shape[1]}×{imagen.shape[0]} y la malla necesita 1920×1080."
        )
    return imagen


def construir_escena(calculada, altura_robot=ALTURA_ROBOT_CM):
    lineas = [
        _a_vista(calculada.a_pixel(np.c_[linea, np.zeros(len(linea))]))
        for linea in _lineas_suelo(calculada)
    ]
    marcadores = (
        ("robot", malla.ID_ROBOT, (malla.LADO_ROBOT_CM, altura_robot), NARANJA),
        ("caja", malla.ID_CAJA, (malla.LADO_SUELO_CM, 0.0), AZUL),
    )
    return Escena(calculada, lineas, marcadores)


def preparar_escena(altura_robot):
    return construir_escena(malla.cargar(RUTA_MALLA), altura_robot)


def vista_jpeg(escena, imagen, vistos=None):
    if escena is None:
        vista = cv2.resize(
            imagen, None, fx=ESCALA_VISTA, fy=ESCALA_VISTA, interpolation=cv2.INTER_AREA
        )
        return _codificar_jpeg(vista), False
    detectados = malla.detectar(imagen) if vistos is None else vistos
    vigente = malla.vigente(escena.calculada, detectados)
    vista = _pintar_vista(escena, imagen, detectados)
    return _codificar_jpeg(vista), bool(vigente)


# --- Punto de entrada ---


def main() -> int:
    opciones = _argumentos()
    try:
        if opciones.orden == "calibrar":
            if len(dict(opciones.medida)) < len(opciones.medida):
                raise malla.MallaNoCalibrable("Hay dos medidas para la misma pareja.")
            _calibrar(dict(opciones.medida))
        else:
            _ver(opciones.altura_robot)
    except KeyboardInterrupt:
        return 0
    except (RuntimeError, malla.MallaNoCalibrable, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
