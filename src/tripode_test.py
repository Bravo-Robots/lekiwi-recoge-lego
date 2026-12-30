import json
import math
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

import hoja_robot
import malla
import malla_vista
import tripode
from detector_piezas import Deteccion
from malla_test import (
    _cuadro,
    _esquinas_caso_real,
    _malla_caso_real,
    _malla_real,
    _ver,
)
from odometria import Odometria
from tripode import ConflictoVideo, Tripode, TripodeNoDisponible

# --- Constantes ---

TAMANO = (1920, 1080)
FORMA = (1080, 1920, 3)
ESPERA_S = 4
SONDEO_S = 0.01
ESPERA_CIERRE_PRUEBA_S = 0.05
LIMITE_CIERRE_PRUEBA_S = 1.0
ETIQUETAS = ("encendida", "entrenar")
CONFIRMACION_PRUEBA = 3
CALIBRACION_PRUEBA = 3
PERIODO_PRUEBA_S = 0.005
REINTENTO_PRUEBA_S = 10.0
IMAGENES_VIDEO_RECALIBRACION = 8


INICIO_OCULTACION = 20
ENTRADA_CON_ROBOT = 40
FIN_OCULTACION = 50
TURNOS_ENTRADA = 70
FRECUENCIA_ENTRADA = 10
RUIDO_ENTRADA_CM = 0.4
DESPLAZAMIENTO_SALTO_PX = 40.0
PASO_RELOJ_PRUEBA_S = 0.1
RUEDAS_PARADAS = {"x.vel": 0.0, "y.vel": 0.0, "theta.vel": 0.0}
PIEZA = Deteccion("2x4 verde", 0.9, (100, 100, 140, 120))


# --- Tipos ---


class _DetectorFalso:
    def __init__(self):
        self.cargas = []
        self.imagenes = []

    def cargar(self, ruta):
        self.cargas.append(threading.get_ident())
        return self

    def detectar(self, imagen, zona):
        self.imagenes.append(imagen)
        return [PIEZA]


class _Camara:
    def __init__(self):
        self.imagen = np.zeros(FORMA, np.uint8)
        self.hilo = None
        self.liberada = False
        self.conectada = True

    def read(self):
        self.hilo = threading.get_ident()
        return self.conectada, self.imagen

    @contextmanager
    def abrir(self):
        try:
            yield self
        finally:
            self.liberada = True


# --- Internas ---


def _esperar(condicion):
    limite = time.monotonic() + ESPERA_S
    while not condicion():
        assert time.monotonic() < limite
        time.sleep(SONDEO_S)


@pytest.fixture(autouse=True)
def detector_falso(monkeypatch):
    detector = _DetectorFalso()
    monkeypatch.setattr(tripode, "DetectorPiezas", detector.cargar)
    return detector


@pytest.fixture
def detector_lento(detector_falso, monkeypatch):
    ocupado = threading.Event()
    continuar = threading.Event()

    def detectar(imagen, zona):
        detector_falso.imagenes.append(imagen)
        ocupado.set()
        continuar.wait(ESPERA_S)
        continuar.clear()
        return [PIEZA]

    monkeypatch.setattr(detector_falso, "detectar", detectar)
    try:
        yield ocupado, continuar
    finally:
        continuar.set()


@pytest.fixture
def camara():
    return _Camara()


@pytest.fixture
def captura(tmp_path, camara):
    dispositivo = Tripode(tmp_path, camara.abrir)
    dispositivo.arrancar()
    try:
        _esperar(lambda: dispositivo.estado()["disponible"])
        yield dispositivo
    finally:
        dispositivo.cerrar()


@pytest.fixture
def captura_bloqueada(captura, camara, monkeypatch):
    leyendo = threading.Event()
    continuar = threading.Event()
    leer = camara.read

    def leer_con_bloqueo():
        leyendo.set()
        continuar.wait(timeout=ESPERA_S)
        return leer()

    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    captura.empezar_video(*ETIQUETAS)
    monkeypatch.setattr(camara, "read", leer_con_bloqueo)
    try:
        assert leyendo.wait(timeout=ESPERA_S)
        yield captura, camara, continuar
    finally:
        continuar.set()


def _verificar_archivos(carpeta, resumen):
    ruta = carpeta / resumen["nombre"]
    datos = json.loads(ruta.with_suffix(".json").read_text())
    assert datetime.fromisoformat(datos.pop("inicio"))
    assert datos.pop("ancho") == TAMANO[0]
    assert datos.pop("alto") == TAMANO[1]
    assert {"nombre": ruta.name, **datos} == resumen
    video = cv2.VideoCapture(str(ruta))
    try:
        assert video.isOpened()
        assert video.get(cv2.CAP_PROP_FPS) == malla_vista.IMAGENES_POR_SEGUNDO_VISTA
        assert video.get(cv2.CAP_PROP_FOURCC) == cv2.VideoWriter_fourcc(*"MJPG")
        assert video.get(cv2.CAP_PROP_FRAME_COUNT) == datos["imagenes"] > 0
        for _ in range(datos["imagenes"]):
            correcto, imagen = video.read()
            assert correcto and imagen.shape == FORMA
            assert not imagen.any()
    finally:
        video.release()


def _vistos_con_robot_y_caja(calculada):
    vistos = _ver(calculada)
    forma = malla.LADO_ROBOT_CM, malla_vista.ALTURA_ROBOT_CM
    vistos[malla.ID_ROBOT] = calculada.a_pixel(_cuadro((65, 60), 0, forma))
    vistos[malla.ID_CAJA] = calculada.a_pixel(
        _cuadro((45, 50), 0, (malla.LADO_SUELO_CM, 0))
    )
    return vistos


def _deteccion_en(calculada, punto):
    forma = (2, malla_vista.ALTURA_PIEZA_CM / 2)
    esquinas = calculada.a_pixel(_cuadro(punto, 0, forma))
    return replace(PIEZA, caja=(*esquinas.min(axis=0), *esquinas.max(axis=0)))


def _captura_numerada(camara, monkeypatch):
    escena = malla_vista.construir_escena(_malla_real())
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    dispositivo = Tripode(fuente=camara.abrir)
    dispositivo._detector = Mock()
    vistos = _ver(escena.calculada)
    monkeypatch.setattr(malla, "detectar", lambda imagen: vistos)
    return dispositivo, gestor


# --- Pruebas ---


def test_rotulos_estables_con_orden_inverso_parpadeo_y_resultado_repetido(
    camara, monkeypatch
):
    dispositivo, gestor = _captura_numerada(camara, monkeypatch)
    izquierda = _deteccion_en(gestor.escena.calculada, (15, 15))
    derecha = _deteccion_en(gestor.escena.calculada, (95, 45))
    confundida = replace(derecha, etiqueta="2x6 naranja")
    repetida = [derecha, izquierda]
    pintar = Mock()
    monkeypatch.setattr(malla_vista, "_pintar_carteles", pintar)
    for piezas in (
        repetida,
        repetida,
        [izquierda, derecha],
        [confundida, izquierda],
        [],
    ):
        dispositivo._detector.actualizar.return_value = piezas
        dispositivo._capturar(camara, gestor)
        rotulos = pintar.call_args.args[1]
        assert {texto: caja for texto, caja, _ in rotulos} == {
            "1 · 2x4 verde B2": tuple(malla_vista._a_vista(izquierda.caja)),
            "2 · 2x4 verde J5": tuple(malla_vista._a_vista(derecha.caja)),
        }
        assert {pieza.numero: pieza.casilla for pieza in dispositivo.piezas()} == {
            1: "B2",
            2: "J5",
        }


def test_consultas_concurrentes_no_asignan_numeros(camara, monkeypatch):
    dispositivo, gestor = _captura_numerada(camara, monkeypatch)
    primera = _deteccion_en(gestor.escena.calculada, (95, 45))
    segunda = _deteccion_en(gestor.escena.calculada, (15, 15))
    dispositivo._detector.actualizar.return_value = [primera]
    dispositivo._capturar(camara, gestor)
    lecturas = []

    def consultar():
        lecturas.extend(dispositivo.piezas() for _ in range(100))

    hilo = threading.Thread(target=consultar)
    hilo.start()
    consultar()
    hilo.join()
    assert all(lectura is lecturas[0] for lectura in lecturas)
    gestor.escena = malla_vista.construir_escena(gestor.escena.calculada)
    dispositivo._detector.actualizar.return_value = [segunda, primera]
    dispositivo._capturar(camara, gestor)
    assert {pieza.casilla: pieza.numero for pieza in dispositivo.piezas()} == {
        "J5": 1,
        "B2": 2,
    }


def test_memoria_de_caja_solo_bajo_la_base_y_con_la_misma_malla():
    dispositivo = Tripode()
    calculada = _malla_real()
    caja = malla.Postura(119, 69, 88)
    lejos = malla.Postura(60, 60, 0)
    visible = tripode.LecturaNavegacion(1, calculada, lejos, caja)
    tapada = replace(visible, instante=2, robot=malla.Postura(104, 69, 0), caja=None)

    def publicar(lectura):
        dispositivo._grabar_y_publicar(None, (b"vista", {"estado": "vigente"}, lectura))
        return dispositivo.lectura_navegacion()

    assert publicar(tapada).caja is None
    assert publicar(visible).caja == caja
    assert publicar(None) is None
    assert publicar(replace(tapada, robot=None)).caja is None
    assert publicar(tapada) == replace(tapada, caja=caja)
    assert publicar(replace(tapada, calculada=replace(calculada))).caja is None
    assert publicar(tapada).caja is None
    publicar(visible)
    assert publicar(replace(tapada, robot=lejos)).caja is None
    assert publicar(tapada).caja is None
    publicar(visible)
    dudosa = replace(tapada, caja_dudosa=True)
    assert publicar(dudosa) == dudosa
    assert publicar(tapada).caja is None


def test_postura_al_capturar_sin_mirar_el_video(camara, monkeypatch):
    calculada = _malla_real()
    escena = malla_vista.construir_escena(calculada)
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    dispositivo = Tripode(fuente=camara.abrir)
    dispositivo._detector = Mock()
    dispositivo._detector.actualizar.return_value = ()
    vistos = _vistos_con_robot_y_caja(calculada)
    reloj = Mock(return_value=1.0)
    monkeypatch.setattr(tripode, "monotonic", reloj)

    def detectar(_imagen):
        reloj.return_value = 2.0
        return vistos

    monkeypatch.setattr(malla, "detectar", detectar)
    dispositivo._capturar(camara, gestor)
    robot, instante = dispositivo.postura_robot()
    assert instante == 1.0
    assert robot.y == pytest.approx(67.1)
    assert dispositivo.lectura_navegacion().caja.x == pytest.approx(45)
    del vistos[malla.ID_ROBOT]
    dispositivo._capturar(camara, gestor)
    assert dispositivo.postura_robot() is None
    assert dispositivo.lectura_navegacion().instante == 2.0
    vistos.clear()
    dispositivo._capturar(camara, gestor)
    assert dispositivo.lectura_navegacion() is None


def test_con_el_aruco_tapado_sigue_por_las_ruedas(camara, monkeypatch):
    escena = malla_vista.construir_escena(_malla_real())
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    ruedas, reloj = Odometria(), Mock(return_value=0.0)
    dispositivo = Tripode(fuente=camara.abrir, odometria=ruedas)
    dispositivo._detector = Mock()
    dispositivo._detector.actualizar.return_value = ()
    vistos = _vistos_con_robot_y_caja(escena.calculada)
    monkeypatch.setattr(malla, "detectar", lambda imagen: vistos)
    monkeypatch.setattr(tripode, "monotonic", reloj)
    velocidades = {"x.vel": 0.1, "y.vel": 0.0, "theta.vel": 0.0}

    def capturar(imagenes):
        for _ in range(imagenes):
            reloj.return_value += 0.1
            ruedas.anotar(velocidades, reloj.return_value)
            dispositivo._capturar(camara, gestor)
        return dispositivo.lectura_navegacion()

    velocidades["x.vel"] = 0.0
    visto = capturar(4)
    assert not visto.seguimiento.estimado
    velocidades["x.vel"] = 0.1
    del vistos[malla.ID_ROBOT]
    tapado = capturar(10)
    assert tapado.seguimiento.estimado
    recorrido = math.dist(
        (visto.robot.x, visto.robot.y), (tapado.robot.x, tapado.robot.y)
    )
    assert recorrido == pytest.approx(10, abs=0.1)
    assert dispositivo.postura_robot() == (tapado.robot, tapado.instante)
    reloj.return_value += 1
    dispositivo._capturar(camara, gestor)
    assert dispositivo.lectura_navegacion().robot is None


def test_robot_recordado_filtra_piezas_sin_pasarse_a_navegacion(camara, monkeypatch):
    escena = malla_vista.construir_escena(_malla_real())
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    dispositivo = Tripode(fuente=camara.abrir)
    dispositivo._detector = Mock()
    vistos = _vistos_con_robot_y_caja(escena.calculada)
    esquinas = vistos[malla.ID_ROBOT]
    caja = (*esquinas.min(axis=0), *esquinas.max(axis=0))
    dispositivo._detector.actualizar.return_value = [replace(PIEZA, caja=caja)]
    monkeypatch.setattr(malla, "detectar", lambda imagen: vistos)
    monkeypatch.setattr(malla_vista, "time", Mock(monotonic=Mock(return_value=1.0)))
    dispositivo._capturar(camara, gestor)
    assert dispositivo.lectura_navegacion().robot is not None
    del vistos[malla.ID_ROBOT]
    dispositivo._capturar(camara, gestor)
    assert not escena.anclas_piezas
    assert dispositivo.lectura_navegacion().robot is None


@pytest.mark.parametrize("sin_datos", [None, tripode.AVISO_DETECTOR])
def test_piezas_situadas_y_sin_datos_no_es_cero_piezas(camara, monkeypatch, sin_datos):
    escena = malla_vista.construir_escena(_malla_real())
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    dispositivo = Tripode(fuente=camara.abrir)
    dispositivo._detector = Mock()
    vistos = _vistos_con_robot_y_caja(escena.calculada)
    monkeypatch.setattr(malla, "detectar", lambda imagen: vistos)
    esquinas = escena.calculada.a_pixel(_cuadro((95, 45), 0, (2, 0)))
    caja = (*esquinas.min(axis=0), *esquinas.max(axis=0))
    fuera = escena.calculada.a_pixel(_cuadro((-15, 45), 0, (2, 0)))
    detecciones = [
        replace(PIEZA, caja=caja),
        replace(PIEZA, caja=(*fuera.min(axis=0), *fuera.max(axis=0))),
    ]
    dispositivo._detector.actualizar.return_value = sin_datos
    dispositivo._capturar(camara, gestor)
    assert dispositivo.piezas() is None
    dispositivo._detector.actualizar.return_value = detecciones
    dispositivo._capturar(camara, gestor)
    (pieza,) = dispositivo.piezas()
    assert pieza.numero == 1
    assert (pieza.etiqueta, pieza.casilla) == ("2x4 verde", "J5")
    assert pieza.punto == pytest.approx((95, 45), abs=1.5)
    dispositivo._capturar(camara, gestor)
    assert dispositivo._lectura.piezas_nuevas is None
    dispositivo._cerrar_captura("Cámara cerrada")
    assert dispositivo.piezas() is None


def test_vista_pintada_y_video_crudo(captura, camara, tmp_path):
    assert camara.hilo != threading.get_ident()
    vista = cv2.imdecode(np.frombuffer(captura.fotograma(), np.uint8), cv2.IMREAD_COLOR)
    assert vista.shape == FORMA and vista.any()
    assert not captura.estado()["malla_vigente"]
    with pytest.raises(ConflictoVideo):
        captura.parar_video()
    with pytest.raises(ValueError):
        captura.empezar_video("../", "entrenar")
    actual = captura.empezar_video(*ETIQUETAS)["actual"]
    _esperar(lambda: captura._detector._piezas == [PIEZA])
    _esperar(
        lambda: (
            cv2.imdecode(
                np.frombuffer(captura.fotograma(), np.uint8), cv2.IMREAD_COLOR
            )[100, 110, 1]
            > 100
        )
    )
    assert actual["nombre"].endswith("_encendida_entrenar.avi")
    with pytest.raises(ConflictoVideo):
        captura.empezar_video(*ETIQUETAS)
    estado = captura.parar_video()
    assert not estado["grabando"] and estado["actual"] is None
    assert estado["videos"][0]["segundos"] > 0
    _verificar_archivos(tmp_path, estado["videos"][0])


def test_corte_a_los_180_segundos(captura, tmp_path, monkeypatch):
    # Atrasar el reloj dejaría a un hilo esperando la hora de antes.
    inicio = ahora = float(math.ceil(time.monotonic()))
    monkeypatch.setattr(tripode, "monotonic", lambda: ahora)
    captura.empezar_video(*ETIQUETAS)
    ahora = inicio + 179
    _esperar(lambda: captura.estado()["actual"]["segundos"] == 179)
    ahora = inicio + 180
    _esperar(lambda: not captura.estado()["grabando"])
    resumen = captura.estado()["videos"][0]
    assert resumen["segundos"] == 180
    _verificar_archivos(tmp_path, resumen)


def test_cerrar_grabando_y_recargar_historial(captura, camara, tmp_path):
    captura.empezar_video("mezcla", "validar")
    captura.parar_video()
    captura.empezar_video(*ETIQUETAS)
    captura.cerrar()
    assert camara.liberada and captura.fotograma() is None
    videos = captura.estado()["videos"]
    assert [video["uso"] for video in videos] == ["entrenar", "validar"]
    _verificar_archivos(tmp_path, videos[0])
    (tmp_path / "roto.json").write_text("{")
    camara.conectada = False
    otro = Tripode(tmp_path, camara.abrir)
    otro.arrancar()
    try:
        _esperar(lambda: otro.estado()["error"])
        assert otro.estado()["videos"] == videos
        assert not otro.estado()["disponible"]
        with pytest.raises(TripodeNoDisponible, match="cámara"):
            otro.empezar_video(*ETIQUETAS)
    finally:
        otro.cerrar()


def test_desconexion_grabando(captura, camara, tmp_path):
    captura.empezar_video(*ETIQUETAS)
    camara.conectada = False
    _esperar(lambda: captura.estado()["error"])
    assert not captura.estado()["grabando"]
    _verificar_archivos(tmp_path, captura.estado()["videos"][0])


def test_cerrar_con_lectura_bloqueada(captura_bloqueada, tmp_path, capsys):
    captura, camara, continuar = captura_bloqueada
    inicio = time.monotonic()
    captura.cerrar()
    assert time.monotonic() - inicio < LIMITE_CIERRE_PRUEBA_S
    assert "El hilo del trípode no terminó" in capsys.readouterr().err
    assert not camara.liberada
    estado = captura.estado()
    assert not estado["disponible"] and not estado["grabando"]
    assert captura.fotograma() is None
    _verificar_archivos(tmp_path, estado["videos"][0])
    continuar.set()
    _esperar(lambda: camara.liberada)
    captura.cerrar()
    assert captura.estado()["videos"] == estado["videos"]
    assert captura.fotograma() is None


def _preparar_entorno_malla(tmp_path, monkeypatch, guardar_inicial=True):
    ruta_malla = tmp_path / "malla.json"
    base = _malla_real()
    inicial = replace(
        base,
        centros={
            identificador: list(centro)
            for identificador, centro in base.centros.items()
        },
    )
    if guardar_inicial:
        malla.guardar(inicial, ruta_malla)
    monkeypatch.setattr(malla_vista, "RUTA_MALLA", ruta_malla)
    monkeypatch.setattr(
        malla_vista, "RUTA_HOJA_ROBOT", tmp_path / hoja_robot.NOMBRE_ARCHIVO
    )
    monkeypatch.setattr(malla_vista, "FOTOGRAMAS_CALIBRACION", CALIBRACION_PRUEBA)
    monkeypatch.setattr(malla_vista, "PERIODO_VISTA_S", PERIODO_PRUEBA_S)
    monkeypatch.setattr(tripode, "FOTOGRAMAS_CONFIRMACION_MALLA", CONFIRMACION_PRUEBA)
    return ruta_malla, inicial


@contextmanager
def _arrancar_tripode(tmp_path, camara):
    dispositivo = Tripode(tmp_path / "videos", camara.abrir)
    dispositivo.arrancar()
    try:
        yield dispositivo
    finally:
        dispositivo.cerrar()


def _situar_hasta_adoptar(objetivo, estado_previo):
    def _situar(actual, _vistos):
        if actual == objetivo:
            return malla.Situacion("vigente", actual, 4)
        destino = objetivo if estado_previo == "recolocada" else actual
        return malla.Situacion(estado_previo, destino, 4)

    return _situar


def test_adopcion_tras_n_recolocadas_y_escritura_atomica(tmp_path, camara, monkeypatch):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    recolocada = replace(inicial, traslacion=[1.0, 2.0, 120.0], error_pixeles=0.3)
    reemplazos, reemplazar_real = [], os.replace

    def reemplazar_espia(origen, destino):
        reemplazos.append((origen, destino))
        return reemplazar_real(origen, destino)

    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(recolocada, "recolocada")
    )
    monkeypatch.setattr(os, "replace", reemplazar_espia)
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
        assert dispositivo.estado()["malla_vigente"] is True
        assert len(reemplazos) == 1 and reemplazos[0][1] == ruta_malla
        assert reemplazos[0][0] != ruta_malla
        assert malla.cargar(ruta_malla) == recolocada
    assert not any(hilo.name == "malla-tripode" for hilo in threading.enumerate())


def test_recolocada_no_es_vigente_antes_de_adoptar(tmp_path, monkeypatch):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    recolocada = replace(inicial, traslacion=[1.0, 2.0, 120.0], error_pixeles=0.3)
    vistos = _ver(inicial)
    gestor = tripode._GestorMalla(
        malla_vista.construir_escena(inicial), threading.Event(), threading.Lock()
    )
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(recolocada, "recolocada")
    )
    for _ in range(CONFIRMACION_PRUEBA - 1):
        estado = gestor.actualizar(vistos)
        assert estado["estado"] == "recalibrando"
        assert estado["estado"] not in tripode.ESTADOS_MALLA_VIGENTE
        assert gestor.escena.calculada == inicial
    assert gestor.actualizar(vistos)["estado"] == "recalibrando"
    _esperar(lambda: gestor._trabajo is not None and gestor._trabajo[0].done())
    assert gestor.actualizar(vistos)["estado"] == "recolocada"
    assert gestor.escena.calculada == recolocada
    assert malla.cargar(ruta_malla) == recolocada


def test_recalibracion_tras_arucos_movidos_con_respaldo(tmp_path, camara, monkeypatch):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    contenido_anterior = ruta_malla.read_text(encoding="utf-8")
    calibrada = replace(inicial, focal=1450.0, error_pixeles=0.2)
    vistas_recibidas = []
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(calibrada, "arucos_movidos")
    )
    monkeypatch.setattr(
        malla,
        "calibrar",
        lambda vistas: (vistas_recibidas.append(vistas), calibrada)[1],
    )
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
        assert len(vistas_recibidas) == 1
        assert len(vistas_recibidas[0]) == CALIBRACION_PRUEBA
        assert malla.cargar(ruta_malla) == calibrada
        respaldo = tmp_path / tripode.NOMBRE_RESPALDO_MALLA
        assert respaldo.read_text(encoding="utf-8") == contenido_anterior


def test_reintento_tras_malla_no_calibrable(tmp_path, camara, monkeypatch):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    calibrada = replace(inicial, focal=1460.0, error_pixeles=0.25)
    ahora, intentos = 100.0, 0

    def calibrar_falso(_vistas):
        nonlocal intentos
        intentos += 1
        if intentos == 1:
            raise malla.MallaNoCalibrable("ArUcos tapados")
        return calibrada

    monkeypatch.setattr(tripode, "monotonic", lambda: ahora)
    monkeypatch.setattr(tripode, "ESPERA_REINTENTO_CALIBRACION_S", REINTENTO_PRUEBA_S)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(calibrada, "arucos_movidos")
    )
    monkeypatch.setattr(malla, "calibrar", calibrar_falso)
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        _esperar(lambda: dispositivo.estado()["malla"]["mensaje"] == "ArUcos tapados")
        time.sleep(PERIODO_PRUEBA_S * 5)
        assert intentos == 1
        ahora += REINTENTO_PRUEBA_S
        _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
        assert intentos == 2 and malla.cargar(ruta_malla) == calibrada


def test_arranque_sin_malla_json_y_calibracion_automatica(
    tmp_path, camara, monkeypatch
):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch, False)
    vistos_actuales = {}
    calibrada = replace(inicial, focal=1420.0, error_pixeles=0.2)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: vistos_actuales)
    monkeypatch.setattr(malla, "calibrar", lambda _vistas: calibrada)
    monkeypatch.setattr(
        malla, "situar", lambda actual, _vistos: malla.Situacion("vigente", actual, 4)
    )
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        _esperar(lambda: dispositivo.estado()["disponible"])
        assert dispositivo.estado()["malla"]["estado"] == "sin_malla"
        assert dispositivo.estado()["malla_vigente"] is False
        vistos_actuales = _ver(inicial)
        _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
        assert malla.cargar(ruta_malla) == calibrada


def _parchear_reemplazo_lento(monkeypatch):
    guardando, liberar = threading.Event(), threading.Event()
    reemplazar_real = os.replace

    def reemplazar_lento(origen, destino):
        guardando.set()
        assert liberar.wait(timeout=ESPERA_S)
        return reemplazar_real(origen, destino)

    monkeypatch.setattr(os, "replace", reemplazar_lento)
    return guardando, liberar


def test_video_no_pierde_imagenes_con_escritura_lenta(tmp_path, monkeypatch):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    calibrada = replace(inicial, focal=1470.0, error_pixeles=0.2)
    guardando, liberar = _parchear_reemplazo_lento(monkeypatch)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(calibrada, "arucos_movidos")
    )
    monkeypatch.setattr(malla, "calibrar", lambda _vistas: calibrada)
    with _arrancar_tripode(tmp_path, _Camara()) as dispositivo:
        try:
            assert guardando.wait(timeout=ESPERA_S)
            dispositivo.empezar_video(*ETIQUETAS)
            _esperar(
                lambda: (
                    dispositivo.estado()["actual"]["imagenes"]
                    >= IMAGENES_VIDEO_RECALIBRACION
                )
            )
            assert (
                dispositivo.parar_video()["videos"][0]["imagenes"]
                >= IMAGENES_VIDEO_RECALIBRACION
            )
            liberar.set()
            _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
            assert malla.cargar(ruta_malla) == calibrada
        finally:
            liberar.set()


def test_cerrar_impide_sobrescribir_malla_despues_de_retornar(
    tmp_path, camara, monkeypatch
):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    contenido_original = ruta_malla.read_text(encoding="utf-8")
    recolocada = replace(inicial, traslacion=[1.0, 2.0, 120.0], error_pixeles=0.3)
    bloqueada, liberar, llamadas = threading.Event(), threading.Event(), 0

    def detectar_bloqueado(_imagen):
        nonlocal llamadas
        llamadas += 1
        if llamadas == CONFIRMACION_PRUEBA:
            bloqueada.set()
            liberar.wait(timeout=ESPERA_S)
        return _ver(inicial)

    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    monkeypatch.setattr(malla, "detectar", detectar_bloqueado)
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(recolocada, "recolocada")
    )
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        try:
            assert bloqueada.wait(timeout=ESPERA_S)
            dispositivo.cerrar()
            liberar.set()
            _esperar(lambda: camara.liberada)
            assert ruta_malla.read_text(encoding="utf-8") == contenido_original
        finally:
            liberar.set()


def test_error_disco_y_excepcion_futura_no_cortan_video(tmp_path, camara, monkeypatch):
    _, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    recolocada = replace(inicial, traslacion=[1.0, 2.0, 120.0], error_pixeles=0.3)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(recolocada, "recolocada")
    )
    monkeypatch.setattr(
        os, "replace", lambda _o, _d: (_ for _ in ()).throw(OSError("disco lleno"))
    )
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        _esperar(lambda: dispositivo.estado()["disponible"])
        dispositivo.empezar_video(*ETIQUETAS)
        _esperar(lambda: dispositivo.estado()["malla"]["mensaje"] == "disco lleno")
        estado = dispositivo.estado()
        assert estado["disponible"] and estado["grabando"] and estado["error"] is None
        assert dispositivo.parar_video()["videos"][0]["imagenes"] > 0


def test_excepcion_inesperada_en_calibrar_no_corta_captura(
    tmp_path, camara, monkeypatch
):
    _, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    calibrada = replace(inicial, focal=1490.0, error_pixeles=0.2)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(calibrada, "arucos_movidos")
    )
    monkeypatch.setattr(
        malla,
        "calibrar",
        lambda _v: (_ for _ in ()).throw(RuntimeError("error interno")),
    )
    with _arrancar_tripode(tmp_path, camara) as dispositivo:
        _esperar(lambda: dispositivo.estado()["malla"]["mensaje"] == "error interno")
        assert dispositivo.estado()["disponible"] is True
        assert dispositivo.estado()["error"] is None


def test_recogida_reinicia_si_faltan_arucos_y_contrasta_al_adoptar(
    tmp_path, monkeypatch
):
    _, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    calibrada = replace(inicial, focal=1480.0, error_pixeles=0.2)
    vistos = _ver(inicial)
    gestor = tripode._GestorMalla(
        malla_vista.construir_escena(inicial), threading.Event(), threading.Lock()
    )
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(calibrada, "arucos_movidos")
    )
    monkeypatch.setattr(malla, "calibrar", lambda _vistas: calibrada)
    for _ in range(CONFIRMACION_PRUEBA + 1):
        gestor.actualizar(vistos)
    assert gestor._vistas_calibracion is not None
    gestor.actualizar({})
    assert gestor._vistas_calibracion is None and gestor._trabajo is None
    # La última lanza el cálculo; una más podría recogerlo antes de la espera.
    for _ in range(CONFIRMACION_PRUEBA + CALIBRACION_PRUEBA - 2):
        gestor.actualizar(vistos)
    _esperar(lambda: gestor._trabajo is not None and gestor._trabajo[0].done())
    monkeypatch.setattr(
        malla, "situar", lambda actual, _v: malla.Situacion("faltan_arucos", actual, 0)
    )
    estado = gestor.actualizar({})
    assert estado == {"estado": "faltan_arucos", "referencias": 0, "mensaje": None}


def test_escribir_atomico_limpia_temporal_si_falla_close(tmp_path, monkeypatch):
    destino = tmp_path / "malla.json"
    cerrar_real = os.close

    def close_roto(descriptor):
        cerrar_real(descriptor)
        raise OSError("fallo close")

    monkeypatch.setattr(os, "close", close_roto)
    with pytest.raises(OSError, match="fallo close"):
        tripode._escribir_atomico(destino, lambda _ruta: None)
    assert list(tmp_path.iterdir()) == []


def _hay_hilo_malla():
    return any(hilo.name == "malla-tripode" for hilo in threading.enumerate())


def _parchear_calibrar_dos(monkeypatch, vieja, nueva):
    en_vuelo, liberar, llamadas = threading.Event(), threading.Event(), 0

    def calibrar_dos(_vistas):
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            en_vuelo.set()
            assert liberar.wait(timeout=ESPERA_S)
            return vieja
        return nueva

    monkeypatch.setattr(malla, "calibrar", calibrar_dos)
    return en_vuelo, liberar


def test_trabajo_viejo_no_sobrescribe_malla_tras_rearranque(
    tmp_path, camara, monkeypatch
):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    vieja = replace(inicial, focal=1410.0, error_pixeles=0.2)
    nueva = replace(inicial, focal=1495.0, error_pixeles=0.2)
    en_vuelo, liberar_vieja = _parchear_calibrar_dos(monkeypatch, vieja, nueva)
    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(malla, "situar", _situar_hasta_adoptar(nueva, "arucos_movidos"))
    dispositivo = Tripode(tmp_path / "videos", camara.abrir)
    try:
        dispositivo.arrancar()
        assert en_vuelo.wait(timeout=ESPERA_S)
        dispositivo.cerrar()
        dispositivo.arrancar()
        assert "guardado de la malla anterior" in dispositivo.estado()["error"]
        liberar_vieja.set()
        _esperar(lambda: not _hay_hilo_malla())
        assert malla.cargar(ruta_malla) == inicial
        dispositivo.arrancar()
        _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
        assert malla.cargar(ruta_malla) == nueva
    finally:
        liberar_vieja.set()
        dispositivo.cerrar()


def _parchear_guardar_bloqueado(monkeypatch):
    guardando, liberar = threading.Event(), threading.Event()
    guardar_real = malla.guardar

    def guardar_bloqueado(calculada, ruta):
        guardando.set()
        assert liberar.wait(timeout=ESPERA_S)
        return guardar_real(calculada, ruta)

    monkeypatch.setattr(malla, "guardar", guardar_bloqueado)
    return guardando, liberar


def test_cerrar_acotado_si_guardado_bloqueado_y_no_sobrescribe(
    tmp_path, camara, monkeypatch
):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    contenido_original = ruta_malla.read_text(encoding="utf-8")
    recolocada = replace(inicial, traslacion=[1.0, 2.0, 120.0], error_pixeles=0.3)
    guardando, liberar = _parchear_guardar_bloqueado(monkeypatch)
    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(recolocada, "recolocada")
    )
    dispositivo = Tripode(tmp_path / "videos", camara.abrir)
    dispositivo.arrancar()
    try:
        assert guardando.wait(timeout=ESPERA_S)
        inicio = time.monotonic()
        dispositivo.cerrar()
        assert time.monotonic() - inicio < LIMITE_CIERRE_PRUEBA_S
        liberar.set()
        _esperar(lambda: not _hay_hilo_malla())
        assert ruta_malla.read_text(encoding="utf-8") == contenido_original
        assert [ruta.name for ruta in tmp_path.iterdir()] == ["malla.json"]
    finally:
        liberar.set()
        dispositivo.cerrar()


def _parchear_reemplazo_respaldo(monkeypatch):
    en_respaldo, liberar = threading.Event(), threading.Event()
    reemplazar_real = os.replace

    def reemplazar_respaldo(origen, destino):
        if destino.name == tripode.NOMBRE_RESPALDO_MALLA:
            en_respaldo.set()
            assert liberar.wait(timeout=ESPERA_S)
        return reemplazar_real(origen, destino)

    monkeypatch.setattr(os, "replace", reemplazar_respaldo)
    return en_respaldo, liberar


def test_cierre_en_respaldo_no_reemplaza_malla_y_bloquea_rearranque(
    tmp_path, camara, monkeypatch, capsys
):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    contenido_original = ruta_malla.read_text(encoding="utf-8")
    calibrada = replace(inicial, focal=1485.0, error_pixeles=0.2)
    en_respaldo, liberar = _parchear_reemplazo_respaldo(monkeypatch)
    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(
        malla, "situar", _situar_hasta_adoptar(calibrada, "arucos_movidos")
    )
    monkeypatch.setattr(malla, "calibrar", lambda _vistas: calibrada)
    dispositivo = Tripode(tmp_path / "videos", camara.abrir)
    dispositivo.arrancar()
    try:
        assert en_respaldo.wait(timeout=ESPERA_S)
        dispositivo.cerrar()
        assert "El guardado de la malla no terminó" in capsys.readouterr().err
        dispositivo.arrancar()
        assert "guardado de la malla anterior" in dispositivo.estado()["error"]
        liberar.set()
        _esperar(lambda: not _hay_hilo_malla())
        assert ruta_malla.read_text(encoding="utf-8") == contenido_original
        dispositivo.arrancar()
        _esperar(lambda: dispositivo.estado()["disponible"])
    finally:
        liberar.set()
        dispositivo.cerrar()


def test_desconexion_cancela_trabajador_antes_de_rearrancar_sin_cerrar(
    tmp_path, camara, monkeypatch
):
    ruta_malla, inicial = _preparar_entorno_malla(tmp_path, monkeypatch)
    vieja = replace(inicial, focal=1415.0, error_pixeles=0.2)
    nueva = replace(inicial, focal=1498.0, error_pixeles=0.2)
    en_vuelo, liberar_vieja = _parchear_calibrar_dos(monkeypatch, vieja, nueva)
    monkeypatch.setattr(malla, "detectar", lambda _imagen: _ver(inicial))
    monkeypatch.setattr(malla, "situar", _situar_hasta_adoptar(nueva, "arucos_movidos"))
    dispositivo = Tripode(tmp_path / "videos", camara.abrir)
    try:
        dispositivo.arrancar()
        assert en_vuelo.wait(timeout=ESPERA_S)
        camara.conectada = False
        _esperar(lambda: dispositivo.estado()["error"] is not None)
        liberar_vieja.set()
        _esperar(lambda: not _hay_hilo_malla())
        assert malla.cargar(ruta_malla) == inicial
        camara.conectada = True
        dispositivo.arrancar()
        _esperar(lambda: dispositivo.estado()["malla"]["estado"] == "vigente")
        assert malla.cargar(ruta_malla) == nueva
    finally:
        liberar_vieja.set()
        dispositivo.cerrar()


def test_solo_mientras_se_mira_y_rearranque(captura, detector_falso, monkeypatch):
    anterior = captura.estado()
    _esperar(lambda: captura.estado() is not anterior)
    assert not detector_falso.cargas
    monkeypatch.setattr(tripode, "VIGENCIA_VISTA_S", 0.35)
    captura.fotograma()
    _esperar(lambda: captura._detector._piezas == [PIEZA])
    hilo = captura._detector.hilo
    assert detector_falso.cargas == [hilo.ident]
    _esperar(lambda: not captura._detector._piezas)
    cantidad = len(detector_falso.imagenes)
    anterior = captura.estado()
    _esperar(lambda: captura.estado() is not anterior)
    assert len(detector_falso.imagenes) == cantidad
    captura.cerrar()
    assert not hilo.is_alive()
    captura.arrancar()
    _esperar(lambda: captura.estado()["disponible"])
    captura.fotograma()
    _esperar(lambda: len(detector_falso.imagenes) > cantidad)


@pytest.mark.parametrize("fallo_carga", [True, False])
def test_fallo_detector_una_vez_sin_perder_vista(captura, monkeypatch, fallo_carga):
    intentos = []
    avisos = []
    pintar = malla_vista._pintar_cartel

    def registrar(vista, texto, cartel):
        avisos.append(texto)
        pintar(vista, texto, cartel)

    def fallar(*argumentos):
        intentos.append(argumentos)
        raise RuntimeError("fallo simulado")

    monkeypatch.setattr(malla_vista, "_pintar_cartel", registrar)
    if fallo_carga:
        monkeypatch.setattr(tripode, "DetectorPiezas", fallar)
    else:
        monkeypatch.setattr(_DetectorFalso, "detectar", fallar)
    captura.fotograma()
    _esperar(lambda: avisos.count(tripode.AVISO_DETECTOR) >= 2)
    assert len(intentos) == 1
    assert captura.fotograma().startswith(b"\xff\xd8")
    assert captura.estado()["disponible"]


def test_ultima_imagen_y_descarte_al_recolocar(detector_falso, detector_lento):
    parada = threading.Event()
    detector = tripode._DetectorEnVivo(parada)
    ocupado, continuar = detector_lento
    imagenes = [np.full((40, 40, 3), valor, np.uint8) for valor in range(3)]
    escena = malla_vista.construir_escena(_malla_real())
    detector.hilo.start()
    try:
        detector.mirar()
        detector.actualizar(imagenes[0], escena)
        assert ocupado.wait(ESPERA_S)
        ocupado.clear()
        detector.actualizar(imagenes[1], escena)
        detector.actualizar(imagenes[2], replace(escena))
        continuar.set()
        assert ocupado.wait(ESPERA_S)
        assert detector_falso.imagenes[1] is imagenes[2]
        assert not detector._piezas
        continuar.set()
        _esperar(lambda: detector._piezas == [PIEZA])
    finally:
        parada.set()
        continuar.set()
        detector.detener()
        detector.hilo.join(ESPERA_S)


def test_detector_lento_no_frena_captura_ni_cierre(
    captura, monkeypatch, detector_lento
):
    ocupado, continuar = detector_lento
    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    detector = captura._detector
    captura.fotograma()
    assert ocupado.wait(ESPERA_S)
    captura.empezar_video(*ETIQUETAS)
    _esperar(lambda: captura.estado()["actual"]["imagenes"] >= 3)
    assert not detector._piezas
    inicio = time.monotonic()
    captura.cerrar()
    assert time.monotonic() - inicio < LIMITE_CIERRE_PRUEBA_S
    continuar.set()
    _esperar(lambda: not detector.hilo.is_alive())
    assert not detector._piezas


def test_rearranque_espera_al_detector_anterior(captura, monkeypatch, detector_lento):
    ocupado, continuar = detector_lento
    monkeypatch.setattr(tripode, "ESPERA_CIERRE_S", ESPERA_CIERRE_PRUEBA_S)
    anterior = captura._detector
    captura.fotograma()
    assert ocupado.wait(ESPERA_S)
    captura.cerrar()
    _esperar(lambda: not captura._hilo.is_alive())
    captura.arrancar()
    assert captura._detector is anterior
    assert "YOLO anterior" in captura.estado()["error"]
    assert not captura.estado()["disponible"]
    continuar.set()
    _esperar(lambda: not anterior.hilo.is_alive())
    captura.arrancar()
    _esperar(lambda: captura.estado()["disponible"])
    assert captura._detector is not anterior


@pytest.mark.parametrize("dudosa", [True, False])
def test_memoria_lejos_caduca_desde_la_ultima_deteccion(dudosa):
    memoria = tripode._MemoriaCaja()
    caja = malla.Postura(119, 69, 88)
    visible = tripode.LecturaNavegacion(
        0, _malla_real(), malla.Postura(60, 60, 0), caja
    )
    memoria.actualizar(visible)
    perdida = replace(
        visible, instante=tripode.MEMORIA_CAJA_S, caja=None, caja_dudosa=dudosa
    )
    recordada = memoria.actualizar(perdida)
    assert recordada.caja == caja and recordada.caja_recordada
    assert (
        memoria.actualizar(replace(perdida, instante=perdida.instante + 0.01)).caja
        is None
    )


def test_desplazamiento_aislado_antes_de_tapar_no_sustituye_la_caja():
    memoria = tripode._MemoriaCaja()
    caja = malla.Postura(119, 69, 88)
    visible = tripode.LecturaNavegacion(
        0, _malla_real(), malla.Postura(104, 69, 0), caja
    )
    memoria.actualizar(visible)
    desplazada = replace(visible, instante=0.1, caja=replace(caja, x=caja.x + 10))
    assert memoria.actualizar(desplazada) == desplazada
    assert memoria.actualizar(replace(visible, instante=0.2, caja=None)).caja == caja


@pytest.mark.parametrize("distancia", [25, 40, 45, 45.1])
def test_memoria_con_ocultacion_oblicua_se_limita_a_45_cm(distancia):
    memoria = tripode._MemoriaCaja()
    caja = malla.Postura(119, 69, 88)
    visible = tripode.LecturaNavegacion(
        0, _malla_real(), malla.Postura(60, 60, 0), caja
    )
    memoria.actualizar(visible)
    robot = malla.Postura(caja.x - distancia, caja.y, 0)
    tapada = replace(visible, instante=2, robot=robot, caja=None)
    assert memoria.actualizar(tapada).caja == (caja if distancia <= 45 else None)


def test_fuera_se_rotula_sin_numero_y_no_entra_en_la_memoria(camara, monkeypatch):
    dispositivo, gestor = _captura_numerada(camara, monkeypatch)
    dentro = _deteccion_en(gestor.escena.calculada, (15, 15))
    fuera = _deteccion_en(gestor.escena.calculada, (-15, 45))
    dispositivo._detector.actualizar.return_value = [fuera, dentro]
    pintar = Mock()
    monkeypatch.setattr(malla_vista, "_pintar_carteles", pintar)
    for _ in range(2):
        dispositivo._capturar(camara, gestor)
        textos = {texto for texto, _, _ in pintar.call_args.args[1]}
        assert textos == {"1 · 2x4 verde B2", "2x4 verde fuera"}
        assert [pieza.numero for pieza in dispositivo.piezas()] == [1]


def _centros_entrada(turno, tapada):
    centros = [] if turno == INICIO_OCULTACION else [(25, 25)]
    if turno >= (ENTRADA_CON_ROBOT if tapada else INICIO_OCULTACION):
        centros.append((75, 75))
    return centros


@pytest.mark.parametrize("tapada", [False, True])
def test_simulacion_entrada_igual_con_parpadeo_o_robot(camara, monkeypatch, tapada):
    dispositivo, gestor = _captura_numerada(camara, monkeypatch)
    escena = gestor.escena
    reloj = Mock()
    monkeypatch.setattr(malla_vista, "time", reloj)
    azar = np.random.default_rng(194)
    cambios = 0
    for turno in range(TURNOS_ENTRADA):
        instante = turno / FRECUENCIA_ENTRADA
        reloj.monotonic.return_value = instante
        encima = tapada and INICIO_OCULTACION <= turno < FIN_OCULTACION
        robot = malla.Postura(25, 25, 0) if encima else malla.Postura(105, 105, 0)
        lectura = tripode.LecturaNavegacion(instante, escena.calculada, robot)
        centros = _centros_entrada(turno, tapada)
        azar.shuffle(centros)
        ruido = azar.uniform(-RUIDO_ENTRADA_CM, RUIDO_ENTRADA_CM, (len(centros), 2))
        piezas = [
            _deteccion_en(escena.calculada, centro + error)
            for centro, error in zip(centros, ruido, strict=True)
        ]
        _, rotuladas = dispositivo._numerar(escena, lectura, piezas)
        for vista in rotuladas:
            cambios += vista.pieza.numero != {"C3": 1, "H8": 2}[vista.pieza.casilla]
    print(f"Robot tapando={tapada}, {cambios} asignaciones indebidas")
    assert cambios == 0
    assert {vista.pieza.numero for vista in rotuladas} == {1, 2}


def _entorno_deformacion(camara, monkeypatch):
    calculada = _malla_caso_real()
    escena = malla_vista.construir_escena(calculada)
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    ruedas = Odometria()
    dispositivo = Tripode(fuente=camara.abrir, odometria=ruedas)
    dispositivo._detector = Mock()
    dispositivo._detector.actualizar.return_value = ()
    estado_vistos = {"actual": _ver(calculada)}
    monkeypatch.setattr(malla, "detectar", lambda _imagen: estado_vistos["actual"])
    return dispositivo, gestor, estado_vistos


def _vistos_robot_plano(calculada, rumbo):
    vistos = _ver(calculada)
    forma = (malla.LADO_ROBOT_CM, malla_vista.ALTURA_ROBOT_CM)
    vistos[malla.ID_ROBOT] = calculada.a_pixel(_cuadro((113, 69), rumbo, forma))
    return vistos


def test_hoja_plana_en_varios_rumbos_no_avisa(camara, monkeypatch):
    dispositivo, gestor, estado_vistos = _entorno_deformacion(camara, monkeypatch)
    calculada = gestor.escena.calculada
    for rumbo in (0, 30, 45, 90, -135):
        estado_vistos["actual"] = _vistos_robot_plano(calculada, rumbo)
        for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT + 1):
            dispositivo._capturar(camara, gestor)
            assert dispositivo.estado()["malla_vigente"] is True
            assert dispositivo.estado()["aruco_robot_deformado"] is False


def test_aruco_deformado_sostenido_avisa_y_desaparece(camara, monkeypatch):
    dispositivo, gestor, estado_vistos = _entorno_deformacion(camara, monkeypatch)
    calculada = gestor.escena.calculada
    plano = _vistos_robot_plano(calculada, 0)
    deformado = {**_ver(calculada), malla.ID_ROBOT: _esquinas_caso_real()}
    estado_vistos["actual"] = deformado
    dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is False
    estado_vistos["actual"] = plano
    dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is False
    estado_vistos["actual"] = deformado
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT - 1):
        dispositivo._capturar(camara, gestor)
        assert dispositivo.estado()["aruco_robot_deformado"] is False
    dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is True
    assert dispositivo.estado()["malla_vigente"] is True
    assert dispositivo.lectura_navegacion().robot is not None
    estado_vistos["actual"] = plano
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT):
        dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is False


def test_robot_sin_ver_no_avisa_y_limpia_aviso(camara, monkeypatch):
    dispositivo, gestor, estado_vistos = _entorno_deformacion(camara, monkeypatch)
    calculada = gestor.escena.calculada
    sin_robot = _ver(calculada)
    deformado = {**sin_robot, malla.ID_ROBOT: _esquinas_caso_real()}
    estado_vistos["actual"] = sin_robot
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT + 1):
        dispositivo._capturar(camara, gestor)
        assert dispositivo.estado()["aruco_robot_deformado"] is False
    estado_vistos["actual"] = deformado
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT):
        dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is True
    estado_vistos["actual"] = sin_robot
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT):
        dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is False


def _capturar_con_ruedas_paradas(camara, monkeypatch):
    dispositivo, gestor, estado_vistos = _entorno_deformacion(camara, monkeypatch)
    reloj = Mock(return_value=0.0)
    monkeypatch.setattr(tripode, "monotonic", reloj)

    def capturar(vistos):
        estado_vistos["actual"] = vistos
        reloj.return_value += PASO_RELOJ_PRUEBA_S
        dispositivo._odometria.anotar(RUEDAS_PARADAS, reloj.return_value)
        dispositivo._capturar(camara, gestor)
        return dispositivo.lectura_navegacion()

    return dispositivo, gestor.escena.calculada, capturar


def test_lecturas_rechazadas_por_odometria_no_activan_aviso(camara, monkeypatch):
    dispositivo, calculada, capturar = _capturar_con_ruedas_paradas(camara, monkeypatch)
    base = _ver(calculada)
    plano = _vistos_robot_plano(calculada, 0)
    for _ in range(3):
        capturar(plano)
    deformado = _esquinas_caso_real()
    for turno in range(tripode.LECTURAS_DEFORMACION_ROBOT):
        salto = DESPLAZAMIENTO_SALTO_PX * (1 if turno % 2 else -1)
        lectura = capturar({**base, malla.ID_ROBOT: deformado + (salto, 0.0)})
        assert lectura.seguimiento.estimado is True
    assert dispositivo.estado()["aruco_robot_deformado"] is False


def test_lecturas_estimadas_no_cortan_ni_limpian_la_racha(camara, monkeypatch):
    dispositivo, calculada, capturar = _capturar_con_ruedas_paradas(camara, monkeypatch)
    base = _ver(calculada)
    deformado = _esquinas_caso_real()
    real = {**base, malla.ID_ROBOT: deformado}
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT - 1):
        capturar(real)
    girado = np.roll(deformado, 1, axis=0)
    salto = {**base, malla.ID_ROBOT: girado + (DESPLAZAMIENTO_SALTO_PX, 0.0)}
    assert capturar(salto).seguimiento.estimado is True
    assert dispositivo.estado()["aruco_robot_deformado"] is False
    capturar(real)
    assert dispositivo.estado()["aruco_robot_deformado"] is True
    for turno in range(tripode.LECTURAS_DEFORMACION_ROBOT):
        desvio = DESPLAZAMIENTO_SALTO_PX * (1 if turno % 2 else -1)
        lectura = capturar({**base, malla.ID_ROBOT: girado + (desvio, 0.0)})
        assert lectura.seguimiento.estimado is True
    assert dispositivo.estado()["aruco_robot_deformado"] is True


def _entorno_hoja_guardada(camara, monkeypatch, forma):
    calculada = _malla_caso_real()
    escena = malla_vista.construir_escena(calculada, forma_robot=forma)
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    dispositivo = Tripode(fuente=camara.abrir, odometria=Odometria())
    dispositivo._detector = Mock()
    dispositivo._detector.actualizar.return_value = ()
    estado_vistos = {"actual": _ver(calculada)}
    monkeypatch.setattr(malla, "detectar", lambda _imagen: estado_vistos["actual"])
    return dispositivo, gestor, estado_vistos


def _esquinas_hoja(calculada, alturas):
    estado = np.array([65.0, 65.0, np.radians(20.0)])
    return calculada.a_pixel(hoja_robot._puntos_mundo(estado, np.asarray(alturas)))


def test_hoja_guardada_encaje_malo_sostenido_avisa_y_desaparece(camara, monkeypatch):
    forma = hoja_robot.FormaHoja((12.6, 12.1, 10.4, 10.8))
    dispositivo, gestor, estado_vistos = _entorno_hoja_guardada(
        camara, monkeypatch, forma
    )
    calculada = gestor.escena.calculada
    base = _ver(calculada)
    bueno = _esquinas_hoja(calculada, forma.alturas)
    movido = _esquinas_hoja(calculada, (9.0, 9.0, 9.0, 9.0))
    estado_vistos["actual"] = {**base, malla.ID_ROBOT: bueno}
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT + 1):
        dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_deformado"] is False
    assert dispositivo.estado()["aruco_robot_movido"] is False
    assert dispositivo.lectura_navegacion().robot.angulo == pytest.approx(20.0, abs=0.2)
    estado_vistos["actual"] = {**base, malla.ID_ROBOT: movido}
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT - 1):
        dispositivo._capturar(camara, gestor)
        assert dispositivo.estado()["aruco_robot_movido"] is False
    dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_movido"] is True
    assert dispositivo.estado()["aruco_robot_deformado"] is False
    estado_vistos["actual"] = {**base, malla.ID_ROBOT: bueno}
    for _ in range(tripode.LECTURAS_DEFORMACION_ROBOT):
        dispositivo._capturar(camara, gestor)
    assert dispositivo.estado()["aruco_robot_movido"] is False


def test_hoja_guardada_lectura_absurda_se_descarta_sin_excepcion(camara, monkeypatch):
    forma = hoja_robot.FormaHoja((12.6, 12.1, 10.4, 10.8))
    dispositivo, gestor, estado_vistos = _entorno_hoja_guardada(
        camara, monkeypatch, forma
    )
    base = _ver(gestor.escena.calculada)
    estado_vistos["actual"] = {**base, malla.ID_ROBOT: np.full((4, 2), np.nan)}
    dispositivo._capturar(camara, gestor)
    assert dispositivo.lectura_navegacion().robot is None
    assert dispositivo.estado()["aruco_robot_movido"] is False


def test_piezas_fuera_en_lectura_solo_si_hay_deteccion_nueva(camara, monkeypatch):
    dispositivo, gestor = _captura_numerada(camara, monkeypatch)
    dentro = _deteccion_en(gestor.escena.calculada, (15, 15))
    fuera = _deteccion_en(gestor.escena.calculada, (-15, 45))
    detecciones = [fuera, dentro]
    dispositivo._detector.actualizar.return_value = detecciones
    dispositivo._capturar(camara, gestor)
    lectura = dispositivo.lectura_navegacion()
    assert len(lectura.piezas_fuera) == 1
    assert lectura.piezas_fuera[0].casilla == malla_vista.FUERA
    assert lectura.piezas_fuera[0].etiqueta == "2x4 verde"
    assert lectura.piezas_fuera[0].numero is None
    assert lectura.piezas_fuera[0].punto == pytest.approx((-15, 45), abs=1.5)
    assert [pieza.casilla for pieza in lectura.piezas_nuevas] == ["B2"]
    assert [pieza.casilla for pieza in dispositivo.piezas()] == ["B2"]
    dispositivo._capturar(camara, gestor)
    repetida = dispositivo.lectura_navegacion()
    assert repetida.piezas_nuevas is None
    assert repetida.piezas_fuera is None
    dispositivo._detector.actualizar.return_value = [dentro]
    dispositivo._capturar(camara, gestor)
    solo_dentro = dispositivo.lectura_navegacion()
    assert solo_dentro.piezas_fuera == ()
    assert [pieza.casilla for pieza in solo_dentro.piezas_nuevas] == ["B2"]
    dispositivo._detector.actualizar.return_value = tripode.AVISO_DETECTOR
    dispositivo._capturar(camara, gestor)
    sin_datos = dispositivo.lectura_navegacion()
    assert sin_datos.piezas_nuevas is None
    assert sin_datos.piezas_fuera is None


def test_solo_pieza_fuera_no_entra_en_nuevas_ni_en_piezas(camara, monkeypatch):
    dispositivo, gestor = _captura_numerada(camara, monkeypatch)
    fuera = _deteccion_en(gestor.escena.calculada, (-15, 45))
    dispositivo._detector.actualizar.return_value = [fuera]
    dispositivo._capturar(camara, gestor)
    lectura = dispositivo.lectura_navegacion()
    assert len(lectura.piezas_fuera) == 1
    assert lectura.piezas_fuera[0].casilla == malla_vista.FUERA
    assert lectura.piezas_nuevas == ()
    assert dispositivo.piezas() == ()


def test_lectura_navegacion_expone_esquinas_aruco_robot_solo_si_se_ve(
    camara, monkeypatch
):
    dispositivo = Tripode()
    dispositivo._detector = Mock()
    dispositivo._detector.actualizar.return_value = None
    escena = malla_vista.construir_escena(_malla_real(), malla_vista.ALTURA_ROBOT_CM)
    gestor = tripode._GestorMalla(escena, threading.Event(), threading.Lock())
    vistos = _vistos_con_robot_y_caja(escena.calculada)
    esquinas_originales = vistos[malla.ID_ROBOT].copy()
    monkeypatch.setattr(malla, "detectar", lambda _imagen: vistos)

    dispositivo._capturar(camara, gestor)
    lectura = dispositivo.lectura_navegacion()
    assert lectura is not None
    assert lectura.esquinas_robot is not None
    assert lectura.esquinas_robot == pytest.approx(esquinas_originales)
    vistos[malla.ID_ROBOT][0, 0] += 50.0
    assert lectura.esquinas_robot == pytest.approx(esquinas_originales)

    del vistos[malla.ID_ROBOT]
    dispositivo._capturar(camara, gestor)
    sin_robot = dispositivo.lectura_navegacion()
    assert sin_robot is not None
    assert sin_robot.esquinas_robot is None
