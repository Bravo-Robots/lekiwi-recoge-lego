"""Calibra la malla del suelo y la enseña en vivo, en el navegador, con la cámara del trípode.

python src/malla_vista.py calibrar --medida 3-2=130.5
python src/malla_vista.py ver
"""

import argparse
import os
import re
import string
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations, islice, product
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

import hoja_robot
import malla
from detector_piezas import area, interseccion
from piezas_malla import PiezaSituada

# --- Constantes ---

# La elige instalar/app.sh en cada ordenador; sin ella, la del equipo de desarrollo.
RUTA_CAMARA = os.environ.get(
    "LEKIWI_CAMARA",
    "/dev/v4l/by-id/usb-HD_Web_Camera_HD_Web_Camera_Ucamera001-video-index0",
)
RUTA_MALLA = Path(__file__).resolve().parent.parent / "calibracion" / "malla.json"
RUTA_HOJA_ROBOT = hoja_robot.RUTA_HOJA_ROBOT
FOTOGRAMAS_ARRANQUE = 30
FOTOGRAMAS_CALIBRACION = 25
IMAGENES_POR_SEGUNDO_VISTA = (
    15  # cada imagen cuesta ~40 ms (leer 13, ArUcos 25, pintar 2): caben ~25
)
PERIODO_VISTA_S = 1 / IMAGENES_POR_SEGUNDO_VISTA
CALIDAD_JPEG = 80

ALTURA_ROBOT_CM = 9.0
# El centro de giro del robot está 7,1 cm por delante del centro de la hoja del ArUco 10.
DESVIO_CENTRO_CM = {"robot": 7.1}
PASO_CM = 10
COLUMNAS = string.ascii_uppercase
TOLERANCIA_BORDE_CM = 3
FUERA = "fuera"
SEPARACION_EJE_CM = 5
MARGEN_CARDINAL_CM = 3
SEPARADOR_NUMERO = " · "
RADIO_PUNTO = 2
ESCALA_EJE = 0.55
MARGEN_EJE = 3
PUNTOS_POR_LINEA = 30
MUESTRAS_POR_LADO = 5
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
DIAMETRO_BASE_CM = 22
ALTURA_FILTRO_ROBOT_CM = 15
MEMORIA_ROBOT_S = 2.0
PUNTOS_BASE = 72
ANGULOS_BASE = np.linspace(0, 2 * np.pi, PUNTOS_BASE, endpoint=False)
CIRCULO_BASE_CM = (DIAMETRO_BASE_CM / 2) * np.c_[
    np.cos(ANGULOS_BASE), np.sin(ANGULOS_BASE), np.zeros(PUNTOS_BASE)
]
REJILLA_PX = 8
TOLERANCIA_ANCLA_PX = 2
MARGEN_CARTEL = 5
PASO_ANILLO = 40
RADIO_ANILLOS = 9
MAXIMO_CANDIDATOS = 192
CACHE_MEDIDAS = 256
EJE_ANILLOS = range(-RADIO_ANILLOS, RADIO_ANILLOS + 1)
ANILLOS = sorted(
    ((x, y) for x, y in product(EJE_ANILLOS, repeat=2) if x or y),
    key=lambda par: sum(
        (MARGEN_CARTEL + (abs(paso) - 1) * PASO_ANILLO) ** 2 for paso in par if paso
    ),
)
AVISO_TRIPODE = "Tripode movido o ArUcos del suelo tapados: sin posiciones"

# OpenCV pinta en BGR.
AMARILLO = (0, 220, 255)
NARANJA = (0, 120, 255)
AZUL = (255, 160, 80)
ROJO = (0, 0, 255)


MARGEN_ZONA = 64
ALTURA_PIEZA_CM = 1.9
FUENTE = cv2.FONT_HERSHEY_SIMPLEX
ESCALA_CARTEL = 0.72
GROSOR_CARTEL = 2
GROSOR_CONTORNO = 4
BLANCO = (255, 255, 255)
NEGRO = (0, 0, 0)
COLORES_PIEZAS = {
    "amarillo": AMARILLO,
    "azul": (255, 110, 0),
    "blanco": BLANCO,
    "morado": (230, 60, 200),
    "naranja": NARANJA,
    "verde": (40, 230, 40),
}


# --- Tipos ---


@dataclass
class Escena:
    calculada: malla.Malla
    lineas: list
    marcadores: tuple
    anclas_piezas: tuple = ()
    ejes: tuple = ()
    cardinales: tuple = field(default=(), kw_only=True)
    forma_robot: hoja_robot.FormaHoja | None = field(default=None, kw_only=True)
    altura_robot_base: float = field(default=ALTURA_ROBOT_CM, kw_only=True)
    version: str = field(default_factory=lambda: uuid4().hex)
    robot_para_filtro: malla.Postura | None = field(default=None, init=False)
    filtrar_hasta: float = field(default=0.0, init=False)
    # Por dónde irá si el brazo tapa su ArUco.
    robot_estimado: malla.Postura | None = field(default=None, init=False)
    ultimo_error_robot: float | None = field(default=None, init=False)
    _firma_hoja: tuple[int, int, int, int] | None = field(default=None, init=False)

    def __post_init__(self):
        self._firma_hoja = _firma_hoja(RUTA_HOJA_ROBOT)


@dataclass(frozen=True)
class PiezaRotulada:
    pieza: PiezaSituada
    caja: tuple

    @property
    def etiqueta(self):
        return self.pieza.etiqueta


@dataclass(frozen=True)
class Reservas:
    avisos: tuple = ()
    ejes: tuple = ()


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


def _medidas_suelo(calculada):
    return np.max(list(calculada.centros.values()), axis=0)


def _tablero(calculada):
    """Columnas y filas. La tira que sobra cuenta como casilla si llega a medio cuadro."""
    columnas, filas = (
        max(1, round(lado / PASO_CM)) for lado in _medidas_suelo(calculada)
    )
    return min(columnas, len(COLUMNAS)), filas


def _casilla(calculada, x, y):
    ancho, fondo = _medidas_suelo(calculada) + TOLERANCIA_BORDE_CM
    if not (-TOLERANCIA_BORDE_CM <= x <= ancho and -TOLERANCIA_BORDE_CM <= y <= fondo):
        return FUERA
    columna, fila = (
        min(max(int(valor // PASO_CM), 0), total - 1)
        for valor, total in zip((x, y), _tablero(calculada), strict=True)
    )
    return f"{COLUMNAS[columna]}{fila + 1}"


def _ejes(calculada):
    """Letras y números del borde con su caja en la vista."""
    columnas, filas = _tablero(calculada)
    centro = PASO_CM / 2
    puntos = [(i * PASO_CM + centro, -SEPARACION_EJE_CM, 0) for i in range(columnas)]
    puntos += [(-SEPARACION_EJE_CM, i * PASO_CM + centro, 0) for i in range(filas)]
    textos = [*COLUMNAS[:columnas], *(str(i + 1) for i in range(filas))]
    ejes = []
    for indice, (x, y) in enumerate(_a_vista(calculada.a_pixel(np.array(puntos)))):
        ancho, alto = _tamano_eje(textos[indice])
        # Al fondo las filas distan menos que la altura del número: van al tresbolillo.
        if indice >= columnas and (indice - columnas) % 2:
            x -= _tamano_eje(str(filas))[0]
        izquierda, arriba = int(x) - ancho // 2, int(y) - alto // 2
        caja = (izquierda, arriba, izquierda + ancho, arriba + alto)
        ejes.append((textos[indice], caja))
    return tuple(ejes)


def _cardinales(calculada):
    ancho, fondo = _medidas_suelo(calculada)
    margen = MARGEN_CARDINAL_CM
    puntos = [
        (ancho / 2, fondo - margen, 0),
        (ancho / 2, margen, 0),
        (ancho - margen, fondo / 2, 0),
        (margen, fondo / 2, 0),
    ]
    centros = _a_vista(calculada.a_pixel(np.array(puntos)))
    cardinales = []
    for letra, (x, y) in zip("NSEO", centros, strict=True):
        ancho, alto = _tamano_eje(letra)
        izquierda, arriba = int(x) - ancho // 2, int(y) - alto // 2
        cardinales.append(
            (letra, (izquierda, arriba, izquierda + ancho, arriba + alto))
        )
    return tuple(cardinales)


def _tamano_eje(texto):
    (ancho, alto), _ = cv2.getTextSize(texto, FUENTE, ESCALA_EJE, GROSOR_CARTEL)
    return ancho + 2 * MARGEN_EJE, alto + 2 * MARGEN_EJE


def _pintar_ejes(vista, ejes, color=AMARILLO):
    for texto, (x, y, derecha, abajo) in ejes:
        cv2.rectangle(vista, (x, y), (derecha - 1, abajo - 1), NEGRO, cv2.FILLED)
        origen = (x + MARGEN_EJE, abajo - MARGEN_EJE)
        cv2.putText(
            vista,
            texto,
            origen,
            FUENTE,
            ESCALA_EJE,
            color,
            GROSOR_CARTEL,
            cv2.LINE_AA,
        )


def _lineas_suelo(calculada):
    ancho, fondo = _medidas_suelo(calculada)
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


def _base_robot(situado):
    return CIRCULO_BASE_CM + (situado.x, situado.y, 0)


def _firma_hoja(ruta: Path) -> tuple[int, int, int, int] | None:
    try:
        datos = ruta.stat()
    except OSError:
        return None
    return (datos.st_dev, datos.st_ino, datos.st_mtime_ns, datos.st_size)


def _marcadores_con_altura(marcadores: tuple, altura: float) -> tuple:
    actualizados = []
    for nombre, identificador, medidas, color in marcadores:
        if nombre == "robot":
            medidas = (medidas[0], altura)
        actualizados.append((nombre, identificador, medidas, color))
    return tuple(actualizados)


def _sincronizar_forma_robot(escena: Escena) -> None:
    firma = _firma_hoja(RUTA_HOJA_ROBOT)
    if firma == escena._firma_hoja:
        return
    escena._firma_hoja = firma
    if firma is None:
        aplicar_forma_robot(escena, None)
        return
    try:
        nueva = hoja_robot.cargar(RUTA_HOJA_ROBOT)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"Aviso: no se pudo cargar {RUTA_HOJA_ROBOT}: {error}", file=sys.stderr)
        return
    aplicar_forma_robot(escena, nueva)


def _postura_robot_con_hoja(escena, esquinas):
    forma = escena.forma_robot
    if not hoja_robot.es_creible_hoja(escena.calculada, esquinas, forma.altura_media):
        return None
    encaje = hoja_robot.situar(escena.calculada, esquinas, forma)
    if encaje is None:
        escena.ultimo_error_robot = float("inf")
        return None
    escena.ultimo_error_robot = encaje.error_pixeles
    if encaje.error_pixeles > hoja_robot.ERROR_ENCAJE_MAXIMO_PX:
        return None
    return encaje.postura


def _postura_marcador(escena, marcador):
    nombre, esquinas, medidas = marcador
    if nombre == "robot" and escena.forma_robot is not None:
        return _postura_robot_con_hoja(escena, esquinas)
    if not malla.es_creible(escena.calculada, esquinas, medidas):
        return None
    _, altura = medidas
    return malla.postura(escena.calculada, esquinas, altura)


def _posturas(escena, vistos):
    if escena is None:
        return None
    _sincronizar_forma_robot(escena)
    if not malla.vigente(escena.calculada, vistos):
        return None
    escena.ultimo_error_robot = None
    posturas = {}
    for nombre, identificador, medidas, _ in escena.marcadores:
        esquinas = vistos.get(identificador)
        if esquinas is None:
            continue
        centro = _postura_marcador(escena, (nombre, esquinas, medidas))
        if centro is None:
            continue
        posturas[identificador] = _desplazar(centro, DESVIO_CENTRO_CM.get(nombre, 0.0))
    if escena.robot_estimado is not None:
        posturas.setdefault(malla.ID_ROBOT, escena.robot_estimado)
    return posturas


def _pintar_marcador(vista, calculada, marcador):
    nombre, esquinas, altura, color, situado = marcador
    posicion = casilla_de_postura(calculada, situado)
    if nombre == "robot":
        contorno = _a_vista(calculada.a_pixel(_base_robot(situado)))
        frente = _a_vista(
            calculada.a_pixel(np.c_[_flecha(situado), np.full(2, altura)])
        )
        cv2.arrowedLine(
            vista, tuple(frente[0]), tuple(frente[1]), color, GROSOR_FLECHA, cv2.LINE_AA
        )
        texto = f"ROBOT {posicion} {situado.angulo:.0f} grados"
        if esquinas is None:
            texto += " (sin ver)"
        limites = np.vstack((contorno, frente))
    else:
        contorno = _a_vista(esquinas)
        texto = f"DEPOSITO {posicion}"
        limites = contorno
    cv2.polylines(vista, [contorno], True, color, GROSOR_CARTEL, cv2.LINE_AA)
    x, y, ancho, alto = cv2.boundingRect(limites)
    return texto, (x, y, x + ancho, y + alto), color


def _pintar_vista(escena, imagen, vistos):
    vista = cv2.resize(
        imagen, None, fx=ESCALA_VISTA, fy=ESCALA_VISTA, interpolation=cv2.INTER_AREA
    )
    if escena is None:
        return vista, None, []
    cv2.polylines(vista, escena.lineas, False, AMARILLO, GROSOR_MALLA, cv2.LINE_AA)
    _pintar_ejes(vista, escena.ejes)
    _pintar_ejes(vista, escena.cardinales, BLANCO)
    posturas = _posturas(escena, vistos)
    if posturas is None:
        return vista, None, []
    rotulos = []
    for nombre, i, (_, altura), color in escena.marcadores:
        if i not in posturas:
            continue
        esquinas = None if posturas[i] is escena.robot_estimado else vistos[i]
        marcador = (nombre, esquinas, altura, color, posturas[i])
        rotulos.append(_pintar_marcador(vista, escena.calculada, marcador))
    return vista, posturas, rotulos


def _centro_caja(caja):
    izquierda, arriba, derecha, abajo = caja
    return (izquierda + derecha) / 2, (arriba + abajo) / 2


def _filtrar_robot(escena, robot, piezas):
    ahora = time.monotonic()
    if robot is not None:
        escena.robot_para_filtro = robot
        escena.filtrar_hasta = ahora + MEMORIA_ROBOT_S
    elif ahora > escena.filtrar_hasta:
        escena.robot_para_filtro = None
    if escena.robot_para_filtro is None or not piezas or isinstance(piezas, str):
        return piezas
    zona = _zona_robot(escena)
    return [
        pieza
        for pieza in piezas
        if cv2.pointPolygonTest(zona, _centro_caja(pieza.caja), False) < 0
    ]


def _zona_robot(escena):
    base = _base_robot(escena.robot_para_filtro)
    cilindro = np.vstack((base, base + (0, 0, ALTURA_FILTRO_ROBOT_CM)))
    return cv2.convexHull(escena.calculada.a_pixel(cilindro).astype(np.float32))


def _situar(piezas, calculada):
    if not piezas:
        return []
    centros = [_centro_caja(pieza.caja) for pieza in piezas]
    return [
        PiezaSituada(pieza.etiqueta, _casilla(calculada, x, y), float(x), float(y))
        for pieza, (x, y) in zip(
            piezas, calculada.a_suelo(centros, ALTURA_PIEZA_CM / 2), strict=True
        )
    ]


def _textos_piezas(piezas, calculada):
    if piezas and isinstance(piezas[0], PiezaRotulada):
        return [
            f"{vista.pieza.numero}{SEPARADOR_NUMERO}{vista.etiqueta} {vista.pieza.casilla}"
            if vista.pieza.numero is not None
            else f"{vista.etiqueta} {vista.pieza.casilla}"
            for vista in piezas
        ]
    if calculada is None:
        return [pieza.etiqueta for pieza in piezas]
    return [f"{pieza.etiqueta} {pieza.casilla}" for pieza in _situar(piezas, calculada)]


@lru_cache(maxsize=CACHE_MEDIDAS)
def _tamano_cartel(texto):
    (ancho, alto), base = cv2.getTextSize(
        texto.replace(SEPARADOR_NUMERO, "   "), FUENTE, ESCALA_CARTEL, GROSOR_CARTEL
    )
    return ancho + 2 * MARGEN_CARTEL, alto + base + 2 * MARGEN_CARTEL, base


def _eje(inicio, fin, largo):
    posiciones = {0: (inicio + fin - largo) // 2}
    for paso in range(1, RADIO_ANILLOS + 1):
        distancia = MARGEN_CARTEL + (paso - 1) * PASO_ANILLO
        posiciones[-paso] = inicio - largo - distancia
        posiciones[paso] = fin + distancia
    return posiciones


def _posiciones(caja, tamano, forma):
    izquierda, arriba, derecha, abajo = caja
    ancho, alto = tamano
    limite_y, limite_x = forma[:2]
    columnas = _eje(izquierda, derecha, ancho)
    filas = _eje(arriba, abajo, alto)
    emitidos = set()
    for horizontal, vertical in ANILLOS:
        x = max(0, min(columnas[horizontal], limite_x - ancho))
        y = max(0, min(filas[vertical], limite_y - alto))
        if (x, y) in emitidos:
            continue
        emitidos.add((x, y))
        yield x, y, x + ancho, y + alto
        if len(emitidos) >= MAXIMO_CANDIDATOS:
            return


def _libre(cartel, ocupados):
    x, y, derecha, abajo = cartel
    for izquierda, arriba, fin_x, fin_y in ocupados:
        if izquierda < derecha and arriba < abajo and fin_x > x and fin_y > y:
            return False
    return True


def _ubicar(opciones, cajas, reservados):
    respaldo = None
    for cartel in opciones:
        if not _libre(cartel, reservados):
            continue
        if _libre(cartel, cajas):
            return cartel
        if respaldo is None:
            respaldo = cartel
    return respaldo


def _hueco_global(tamano, forma, reservados):
    ancho, alto = tamano
    columnas = sorted({0, *(caja[2] for caja in reservados)})
    filas = sorted({0, *(caja[3] for caja in reservados)})
    for y, x in islice(product(filas, columnas), MAXIMO_CANDIDATOS):
        cartel = x, y, x + ancho, y + alto
        if (
            cartel[2] <= forma[1]
            and cartel[3] <= forma[0]
            and _libre(cartel, reservados)
        ):
            return cartel
    return None


def _pintar_cartel(vista, texto, cartel):
    x, y, derecha, abajo = cartel
    cv2.rectangle(vista, (x, y), (derecha - 1, abajo - 1), NEGRO, cv2.FILLED)
    origen = (x + MARGEN_CARTEL, abajo - MARGEN_CARTEL - _tamano_cartel(texto)[2])
    # Hershey solo admite ASCII. El punto medio ocupa el espacio central.
    numero, separador, resto = texto.partition(SEPARADOR_NUMERO)
    if separador:
        ancho, alto = cv2.getTextSize(
            numero + " ", FUENTE, ESCALA_CARTEL, GROSOR_CARTEL
        )[0]
        espacio = cv2.getTextSize(" ", FUENTE, ESCALA_CARTEL, GROSOR_CARTEL)[0][0]
        centro = (origen[0] + ancho + espacio // 2, origen[1] - alto // 2)
        cv2.circle(vista, centro, RADIO_PUNTO, BLANCO, cv2.FILLED, cv2.LINE_AA)
        texto = f"{numero}   {resto}"
    cv2.putText(
        vista, texto, origen, FUENTE, ESCALA_CARTEL, BLANCO, GROSOR_CARTEL, cv2.LINE_AA
    )


def _unir_cartel(vista, extremos, color):
    caja, cartel = extremos
    centro = tuple((a + b) // 2 for a, b in zip(caja[:2], caja[2:]))
    fin = tuple(max(a, min(b, c)) for a, b, c in zip(cartel[:2], cartel[2:], centro))
    inicio = tuple(max(a, min(b, c)) for a, b, c in zip(caja[:2], caja[2:], fin))
    cv2.line(vista, inicio, fin, NEGRO, GROSOR_CONTORNO, cv2.LINE_AA)
    cv2.line(vista, inicio, fin, color, GROSOR_CARTEL, cv2.LINE_AA)


def _ajustar_rejilla(caja):
    return tuple(round(valor / REJILLA_PX) * REJILLA_PX for valor in caja)


def _ancla_cercana(caja, anteriores):
    for ancla in anteriores:
        if all(abs(a - b) <= TOLERANCIA_ANCLA_PX for a, b in zip(ancla, caja)):
            anteriores.remove(ancla)
            return ancla
    return caja


def _anclar_rotulos(rotulos, escena):
    # Solo se estabiliza la colocación. Cajas y coordenadas proceden de la imagen actual.
    anteriores = list(escena.anclas_piezas) if escena else []
    anclados = [
        (texto, _ancla_cercana(caja, anteriores), color)
        for texto, caja, color in rotulos
    ]
    if escena:
        escena.anclas_piezas = tuple(caja for _, caja, _ in anclados)
    return sorted(anclados, key=lambda dato: (_ajustar_rejilla(dato[1]), dato[0]))


def _pintar_piezas(vista, piezas, calculada):
    rotulos = []
    textos = _textos_piezas(piezas, calculada)
    for pieza, texto in zip(piezas, textos, strict=True):
        caja = tuple(map(int, _a_vista(pieza.caja)))
        color = COLORES_PIEZAS.get(pieza.etiqueta.split()[-1], BLANCO)
        cv2.rectangle(vista, caja[:2], caja[2:], color, GROSOR_CARTEL)
        rotulos.append((texto, caja, color))
    return rotulos


def _reservar_avisos(avisos):
    carteles = []
    y = MARGEN_CARTEL
    for aviso in avisos:
        ancho, alto, _ = _tamano_cartel(aviso)
        carteles.append((aviso, (0, y, ancho, y + alto), ROJO))
        y += alto + MARGEN_CARTEL
    return carteles


def _pintar_carteles(vista, rotulos, reservas=Reservas()):
    cajas = [_ajustar_rejilla(caja) for _, caja, _ in rotulos]
    carteles = _reservar_avisos(reservas.avisos)
    reservados = [cartel for _, cartel, _ in carteles]
    reservados += [caja for _, caja in reservas.ejes]
    for (texto, caja, color), ajustada in zip(rotulos, cajas, strict=True):
        tamano = _tamano_cartel(texto)[:2]
        opciones = _posiciones(ajustada, tamano, vista.shape)
        cartel = _ubicar(opciones, cajas, reservados)
        if cartel is None:
            cartel = _hueco_global(tamano, vista.shape, reservados)
        if cartel is None:
            return _compactar_carteles(vista, rotulos, reservas.avisos)
        reservados.append(cartel)
        carteles.append((texto, cartel, color))
        _unir_cartel(vista, (caja, cartel), color)
    for texto, cartel, color in carteles:
        _pintar_cartel(vista, texto, cartel)
        x, y, _, abajo = cartel
        vista[y:abajo, x : x + GROSOR_CARTEL] = color


def _compactar_carteles(vista, rotulos, avisos):
    x = y = 0
    for texto in [*avisos, *(texto for texto, _, _ in rotulos)]:
        ancho, alto, _ = _tamano_cartel(texto)
        if x + ancho > vista.shape[1]:
            x = 0
            y += alto
        _pintar_cartel(vista, texto, (x, y, x + ancho, y + alto))
        x += ancho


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


def casillas_proyectadas(calculada):
    """Contornos en píxeles de la vista, con la distorsión de la cámara."""
    columnas, filas = _tablero(calculada)
    ancho, fondo = _medidas_suelo(calculada)
    bordes_x = [*range(0, columnas * PASO_CM, PASO_CM), ancho]
    bordes_y = [*range(0, filas * PASO_CM, PASO_CM), fondo]
    casillas = {}
    for fila in range(filas):
        cerca, lejos = bordes_y[fila : fila + 2]
        for columna in range(columnas):
            izquierda, derecha = bordes_x[columna : columna + 2]
            casillas[f"{COLUMNAS[columna]}{fila + 1}"] = [
                (izquierda, cerca, 0),
                (derecha, cerca, 0),
                (derecha, lejos, 0),
                (izquierda, lejos, 0),
            ]
    esquinas = np.array(list(casillas.values()))
    lados = np.linspace(
        esquinas,
        np.roll(esquinas, -1, axis=1),
        MUESTRAS_POR_LADO,
        endpoint=False,
        axis=2,
    )
    pixeles = calculada.a_pixel(lados) * ESCALA_VISTA
    contornos = pixeles.reshape(len(casillas), -1, 2).round(2).tolist()
    return dict(zip(casillas, contornos, strict=True))


def casilla_de_postura(calculada, postura):
    return _casilla(calculada, postura.x, postura.y)


def pixel_de_postura(calculada, postura):
    """Punto del suelo bajo la postura, en píxeles de la vista."""
    suelo = [[postura.x, postura.y, 0]]
    return (calculada.a_pixel(suelo)[0] * ESCALA_VISTA).round(1).tolist()


def extremos_tablero(calculada):
    """Primera y última casilla, por ejemplo («A1», «M13»)."""
    columnas, filas = _tablero(calculada)
    return f"{COLUMNAS[0]}1", f"{COLUMNAS[columnas - 1]}{filas}"


def rumbo_derecha(calculada):
    """Rumbo de la malla (0, 90, 180 o 270) que más va hacia la derecha en la imagen."""
    centro = _medidas_suelo(calculada) / 2
    rumbos = np.arange(0, 360, 90)
    angulos = np.radians(rumbos)
    suelo = np.vstack(
        (centro, centro + PASO_CM * np.c_[np.cos(angulos), np.sin(angulos)])
    )
    pixeles = calculada.a_pixel(np.c_[suelo, np.zeros(len(suelo))])
    pasos = pixeles[1:] - pixeles[0]
    return int(rumbos[np.argmax(pasos[:, 0] / np.linalg.norm(pasos, axis=1))])


def casilla_esquina(calculada, rumbo):
    """La casilla de la esquina que queda hacia ese rumbo diagonal."""
    columnas, filas = _tablero(calculada)
    angulo = np.radians(rumbo)
    columna = COLUMNAS[columnas - 1 if np.cos(angulo) > 0 else 0]
    return f"{columna}{filas if np.sin(angulo) > 0 else 1}"


def tapada_por_robot(escena, pieza):
    if escena.robot_para_filtro is None:
        return False
    centro = escena.calculada.a_pixel(
        np.array([[pieza.x, pieza.y, ALTURA_PIEZA_CM / 2]])
    )[0]
    return (
        cv2.pointPolygonTest(_zona_robot(escena), tuple(map(float, centro)), False) >= 0
    )


def situar_visibles(escena, robot, piezas):
    visibles = _filtrar_robot(escena, robot, piezas)
    situadas = _situar(visibles, escena.calculada)
    return [
        (pieza, vista.caja) for pieza, vista in zip(situadas, visibles, strict=True)
    ]


def situar_piezas(escena, posturas, piezas):
    """Piezas sobre la malla, sin las que caen en el robot. None si YOLO no da datos."""
    if piezas is None or isinstance(piezas, str):
        return None
    return tuple(
        pieza
        for pieza, _ in situar_visibles(escena, posturas.get(malla.ID_ROBOT), piezas)
        if pieza.casilla != FUERA
    )


def normalizar_casilla(casilla):
    texto = casilla.strip().upper()
    if re.fullmatch(r"[1-9][0-9]*[A-Z]", texto):
        return texto[-1] + texto[:-1]
    return texto


def centro_casilla(calculada, casilla):
    casilla = normalizar_casilla(casilla)
    columnas, filas = _tablero(calculada)
    if (
        not re.fullmatch(r"[A-Z][1-9][0-9]*", casilla)
        or len(casilla) > len(str(filas)) + 1
    ):
        raise ValueError(
            "Casilla inválida. Escribe una letra y una fila, por ejemplo G11."
        )
    columna, fila = COLUMNAS.index(casilla[0]), int(casilla[1:]) - 1
    if columna >= columnas or fila >= filas:
        raise ValueError(f"La casilla {casilla} no existe en esta malla.")
    return (columna + 0.5) * PASO_CM, (fila + 0.5) * PASO_CM


def dentro_malla(calculada, postura, margen=0):
    # La tolerancia del rótulo de la vista no amplía la zona de movimiento.
    ancho, fondo = _medidas_suelo(calculada)
    return (
        margen <= postura.x <= ancho - margen and margen <= postura.y <= fondo - margen
    )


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


def cargar_forma_robot() -> hoja_robot.FormaHoja | None:
    return hoja_robot.cargar_si_existe(RUTA_HOJA_ROBOT)


def aplicar_forma_robot(escena: Escena, forma: hoja_robot.FormaHoja | None) -> None:
    """Actualiza la forma del ArUco 10 en una escena ya en uso sin reiniciar la app."""
    escena.forma_robot = forma
    altura = forma.altura_media if forma is not None else escena.altura_robot_base
    escena.marcadores = _marcadores_con_altura(escena.marcadores, altura)
    escena.ultimo_error_robot = None


def construir_escena(
    calculada,
    altura_robot=ALTURA_ROBOT_CM,
    forma_robot: hoja_robot.FormaHoja | None = None,
):
    lineas = [
        _a_vista(calculada.a_pixel(np.c_[linea, np.zeros(len(linea))]))
        for linea in _lineas_suelo(calculada)
    ]
    altura_dibujo = (
        forma_robot.altura_media if forma_robot is not None else altura_robot
    )
    marcadores = (
        ("robot", malla.ID_ROBOT, (malla.LADO_ROBOT_CM, altura_dibujo), NARANJA),
        ("caja", malla.ID_CAJA, (malla.LADO_SUELO_CM, 0.0), AZUL),
    )
    return Escena(
        calculada,
        lineas,
        marcadores,
        ejes=_ejes(calculada),
        cardinales=_cardinales(calculada),
        forma_robot=forma_robot,
        altura_robot_base=altura_robot,
    )


def preparar_escena(altura_robot=ALTURA_ROBOT_CM):
    firma = _firma_hoja(RUTA_HOJA_ROBOT)
    escena = construir_escena(
        malla.cargar(RUTA_MALLA), altura_robot, cargar_forma_robot()
    )
    escena._firma_hoja = firma
    return escena


def zona_piezas(escena, imagen):
    alto, ancho = imagen.shape[:2]
    completa = (0, 0, ancho, alto)
    if escena is None:
        return completa
    puntos = np.concatenate(escena.lineas) / ESCALA_VISTA
    izquierda, arriba = puntos.min(axis=0).astype(int) - MARGEN_ZONA
    derecha, abajo = puntos.max(axis=0).astype(int) + MARGEN_ZONA
    zona = interseccion(completa, (izquierda, arriba, derecha, abajo))
    return zona if area(zona) else completa


def vista_jpeg(escena, imagen, vistos=None, piezas=()):
    if escena is not None and vistos is None:
        vistos = malla.detectar(imagen)
    jpeg, posturas = vista_con_posturas(escena, imagen, (vistos, piezas))
    return jpeg, posturas is not None


def vista_con_posturas(escena, imagen, detecciones):
    """Devuelve el JPEG y sus posturas por ArUco, o None si la malla no es vigente."""
    vistos, piezas = detecciones
    preparada = preparar_vista(escena, imagen, vistos)
    return terminar_vista(escena, preparada, piezas), preparada[1]


def preparar_vista(escena, imagen, vistos):
    return _pintar_vista(escena, imagen, vistos)


def terminar_vista(escena, preparada, piezas):
    vista, posturas, rotulos = preparada
    vigente = posturas is not None
    if vigente:
        piezas = _filtrar_robot(escena, posturas.get(malla.ID_ROBOT), piezas)
    avisos = [AVISO_TRIPODE] if escena is not None and not vigente else []
    etiquetas = []
    if isinstance(piezas, str):
        avisos.append(piezas)
    elif piezas:
        etiquetas = _pintar_piezas(vista, piezas, escena.calculada if vigente else None)
    rotulos.extend(_anclar_rotulos(etiquetas, escena))
    ejes = escena.ejes + escena.cardinales if escena is not None else ()
    _pintar_carteles(vista, rotulos, Reservas(tuple(avisos), ejes))
    return _codificar_jpeg(vista)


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
