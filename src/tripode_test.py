import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime

import cv2
import numpy as np
import pytest

import malla_vista
import tripode
from tripode import ConflictoVideo, Tripode, TripodeNoDisponible

# --- Constantes ---

TAMANO = (1920, 1080)
FORMA = (1080, 1920, 3)
ESPERA_S = 4
SONDEO_S = 0.01
ESPERA_CIERRE_PRUEBA_S = 0.05
LIMITE_CIERRE_PRUEBA_S = 1.0
ETIQUETAS = ("encendida", "entrenar")


# --- Tipos ---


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


# --- Pruebas ---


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
    assert actual["nombre"].endswith("_encendida_entrenar.avi")
    with pytest.raises(ConflictoVideo):
        captura.empezar_video(*ETIQUETAS)
    estado = captura.parar_video()
    assert not estado["grabando"] and estado["actual"] is None
    assert estado["videos"][0]["segundos"] > 0
    _verificar_archivos(tmp_path, estado["videos"][0])


def test_corte_a_los_180_segundos(captura, tmp_path, monkeypatch):
    ahora = 0.0
    monkeypatch.setattr(tripode, "monotonic", lambda: ahora)
    captura.empezar_video(*ETIQUETAS)
    ahora = 179.0
    _esperar(lambda: captura.estado()["actual"]["segundos"] == ahora)
    ahora = 180.0
    _esperar(lambda: not captura.estado()["grabando"])
    resumen = captura.estado()["videos"][0]
    assert resumen["segundos"] == ahora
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
