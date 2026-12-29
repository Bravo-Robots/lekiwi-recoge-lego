"""Lectura frontal y corrección de la entrada, sin dispositivos."""

import math
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

import ajuste_caja
import malla
import malla_vista
from malla_test import _malla_real
from tripode import LecturaNavegacion
from viaje import PARADA, desplazado

# --- Constantes ---

FOTOS = Path(__file__).with_name("datos_prueba")
DISTANCIA_FOTOS_CM = 34.6
ERROR_MAXIMO_GRADOS = 2.3
DISTANCIA_CM = 34
CAJA = malla.Postura(105, 55, 90)
ROBOT = malla.Postura(CAJA.x - DISTANCIA_CM, CAJA.y, 0)
LECTURA = LecturaNavegacion(0, _malla_real(), ROBOT, CAJA)
BLANCO = 255
RESOLUCION = (640, 480)
LADO_PIXELES = 180
DICCIONARIO = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
PASO_S = 0.1
FOCAL = 363
CENTRO_U = 344
HORIZONTE_V = 293.2
ALTURA_CM = 5.98
AVANCE_CAMARA_CM = 14.5
DERECHA_CAMARA_CM = 1.2
PASO_CONTROL_S = PASO_S / 5
CICLOS = 100
GIROS = (-20, -10, -5, 5, 10, 20)

# --- Internas ---


def _proyectar(robot, lado):
    mitad = lado / 2
    frente = np.array([-mitad, mitad, mitad, -mitad]) + CAJA.x - robot.x
    izquierda = np.array([mitad, mitad, -mitad, -mitad]) + CAJA.y - robot.y
    giro = math.radians(robot.angulo)
    derecha = frente * math.sin(giro) - izquierda * math.cos(giro) - DERECHA_CAMARA_CM
    fondo = frente * math.cos(giro) + izquierda * math.sin(giro) - AVANCE_CAMARA_CM
    columna = CENTRO_U + FOCAL * derecha / fondo
    fila = HORIZONTE_V + FOCAL * ALTURA_CM / fondo
    return np.float32([columna, fila]).T.copy()


def imagen_frontal(robot, lado=9, identificador=4):
    marcador = cv2.aruco.generateImageMarker(DICCIONARIO, identificador, LADO_PIXELES)
    fin = LADO_PIXELES - 1
    origen = np.float32([[0, 0], [fin, 0], [fin, fin], [0, fin]])
    matriz = cv2.getPerspectiveTransform(origen, _proyectar(robot, lado))
    gris = cv2.warpPerspective(marcador, matriz, RESOLUCION, borderValue=BLANCO)
    return cv2.cvtColor(gris, cv2.COLOR_GRAY2RGB)


def _ante_marcador(giro):
    punto = desplazado((CAJA.x, CAJA.y), giro, -DISTANCIA_CM)
    return malla.Postura(*punto, giro)


# --- Pruebas ---


@pytest.mark.parametrize(
    "nombre, giro", [("frontal", 0), ("menos16", -16.3), ("mas13", 12.8)]
)
def test_foto_real(nombre, giro):
    ruta = FOTOS / f"aruco_caja_{nombre}.png"
    imagen = cv2.cvtColor(cv2.imread(str(ruta)), cv2.COLOR_BGR2RGB)
    vista = ajuste_caja.leer_caja(imagen)
    assert vista.giro == pytest.approx(giro, abs=ERROR_MAXIMO_GRADOS)
    assert vista.distancia_centro == pytest.approx(DISTANCIA_FOTOS_CM, abs=0.6)
    if giro == 0:
        assert vista.distancia == pytest.approx(19.5, abs=0.6)
        assert vista.giro == pytest.approx(0, abs=1)


@pytest.mark.parametrize("angulo", [0, 90, 180, -90])
def test_parada_a_34_cm_del_centro_sin_desplazar_el_robot_de_lado(angulo):
    caja = replace(CAJA, angulo=angulo)
    destino = ajuste_caja.aproximacion(caja)
    assert destino.rumbo == angulo - 90
    marcador = desplazado(destino.punto, destino.rumbo, DISTANCIA_CM)
    assert marcador == pytest.approx((caja.x, caja.y))


@pytest.mark.parametrize("giro", GIROS)
def test_signo_del_giro_del_robot(giro):
    imagen = imagen_frontal(_ante_marcador(giro))
    vista = ajuste_caja.leer_caja(imagen)
    assert vista.giro == pytest.approx(giro, abs=1)
    assert vista.derecha == pytest.approx(-DERECHA_CAMARA_CM, abs=0.5)
    assert vista.distancia == pytest.approx(DISTANCIA_CM - AVANCE_CAMARA_CM, abs=0.5)
    assert vista.distancia_centro == pytest.approx(DISTANCIA_CM, abs=0.5)


@pytest.mark.parametrize("lado, identificador", [(5, 4), (13, 4), (9, 10)])
def test_descarta_medidas_o_numero_imposibles(lado, identificador):
    imagen = imagen_frontal(ROBOT, lado, identificador)
    assert ajuste_caja.leer_caja(imagen) is None


@pytest.mark.parametrize("giro", GIROS)
def test_corrige_centro_y_rumbo_sin_cambiar_la_hoja(giro, monkeypatch):
    desvio = 7.1
    monkeypatch.setitem(malla_vista.DESVIO_CENTRO_CM, "robot", desvio)
    real = _ante_marcador(giro)
    hoja = desplazado((real.x, real.y), giro, -desvio)
    medida = malla.Postura(*desplazado(hoja, 0, desvio), 0)
    lectura = replace(LECTURA, robot=medida)
    imagen = imagen_frontal(real)
    ajuste = ajuste_caja.AjusteCaja(lectura, 0)
    for ciclo in range(CICLOS):
        ahora = ciclo * PASO_S
        orden = ajuste.actualizar(
            (ahora, imagen), replace(lectura, instante=ahora), ahora
        )
        if orden != PARADA:
            break
    assert orden[2] * giro < 0
    assert ajuste.correccion == pytest.approx(giro, abs=1)
    corregida = ajuste_caja.corregir(lectura, ajuste.correccion)
    assert corregida.robot.x == pytest.approx(real.x, abs=0.15)
    assert corregida.robot.y == pytest.approx(real.y, abs=0.15)
    assert corregida.robot.angulo == pytest.approx(real.angulo, abs=1)


@pytest.mark.parametrize("antigua", [True, False])
def test_imagen_vieja_o_congelada_no_corrige_ni_gira(antigua):
    ajuste = ajuste_caja.AjusteCaja(LECTURA, 0)
    imagen = imagen_frontal(ROBOT)
    for ciclo in range(CICLOS):
        ahora = ciclo * PASO_S
        instante = ahora - 2 if antigua else 0
        orden = ajuste.actualizar(
            (instante, imagen), replace(LECTURA, instante=ahora), ahora
        )
        if orden is None:
            break
        assert orden == PARADA
    assert orden is None and ajuste.correccion is None


def test_exige_tres_imagenes_recientes_coincidentes_y_tripode_nuevo():
    ajuste = ajuste_caja.AjusteCaja(LECTURA, 0)
    recta = imagen_frontal(ROBOT)
    torcida = imagen_frontal(_ante_marcador(10))
    for instante, imagen in [(0.6, torcida), (0.7, recta), (0.8, recta)]:
        lectura = replace(LECTURA, instante=instante)
        assert ajuste.actualizar((instante, imagen), lectura, instante) == PARADA
    assert ajuste.actualizar((0.9, recta), lectura, 0.9) == PARADA
    assert ajuste.actualizar((0.8, recta), replace(LECTURA, instante=1), 1) == PARADA
    assert ajuste.correccion is None
    assert ajuste.actualizar((1.1, recta), replace(LECTURA, instante=1.1), 1.1) is None
    assert ajuste.correccion == pytest.approx(0, abs=1)


def test_no_abandona_una_lectura_lenta_que_progresa():
    ajuste = ajuste_caja.AjusteCaja(LECTURA, 0)
    imagen = imagen_frontal(ROBOT)
    for instante in (0.7, 1.6, 2.5):
        lectura = replace(LECTURA, instante=instante)
        orden = ajuste.actualizar((instante, imagen), lectura, instante)
    assert orden is None
    assert ajuste.correccion == pytest.approx(0, abs=1)


@pytest.mark.parametrize("punto", [(90, 55), (1, 55)])
def test_no_barre_sin_sitio(punto):
    lectura = replace(LECTURA, robot=malla.Postura(*punto, 0))
    ajuste = ajuste_caja.AjusteCaja(lectura, 0)
    imagen = imagen_frontal(ROBOT, identificador=10)
    for ciclo in range(CICLOS):
        ahora = ciclo * PASO_S
        orden = ajuste.actualizar(
            (ahora, imagen), replace(lectura, instante=ahora), ahora
        )
        if orden is None:
            break
        assert orden == PARADA
    assert orden is None and ajuste.correccion is None


def _giro_en_marcha():
    ajuste = ajuste_caja.AjusteCaja(LECTURA, 0)
    imagen = imagen_frontal(_ante_marcador(10))
    for ciclo in range(CICLOS):
        ahora = ciclo * PASO_S
        vista = ahora, imagen
        lectura = replace(LECTURA, instante=ahora)
        orden = ajuste.actualizar(vista, lectura, ahora)
        if orden != PARADA:
            break
    assert orden[2] < 0
    return ajuste, vista, lectura, orden


def test_mantiene_la_orden_hasta_que_caduca_el_tripode():
    ajuste, vista, lectura, orden = _giro_en_marcha()
    ahora = lectura.instante
    for paso in range(1, round(PASO_S / PASO_CONTROL_S)):
        instante = ahora + paso * PASO_CONTROL_S
        assert ajuste.actualizar(vista, lectura, instante) == orden
    caducada = ahora + ajuste_caja.EDAD_MAXIMA_S + PASO_CONTROL_S
    assert ajuste.actualizar((caducada, vista[1]), lectura, caducada) == PARADA


@pytest.mark.parametrize("sin_imagen", [False, True])
def test_el_tripode_gobierna_el_giro_aunque_no_lleguen_imagenes(sin_imagen):
    ajuste, vista, lectura, orden = _giro_en_marcha()
    frontal = None if sin_imagen else vista
    ahora = lectura.instante + PASO_S
    assert ajuste.actualizar(frontal, replace(lectura, instante=ahora), ahora) == orden
    llegada = replace(ROBOT, angulo=-10)
    for _ in range(ajuste_caja.LECTURAS):
        ahora += PASO_CONTROL_S
        actual = replace(lectura, instante=ahora, robot=llegada)
        orden = ajuste.actualizar(frontal, actual, ahora)
    assert orden == PARADA


def test_correccion_fuera_de_la_malla_conserva_la_postura_del_tripode():
    borde = replace(LECTURA, robot=malla.Postura(0.5, 55, 90))
    assert ajuste_caja.corregir(borde, 25) is borde
