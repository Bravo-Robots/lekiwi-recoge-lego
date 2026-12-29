import math
from collections import deque
from dataclasses import replace
from types import SimpleNamespace

import pytest

import ajuste_frontal
from ajuste_frontal import AjusteFrontal
from grabacion_motor import VELOCIDAD_ANGULAR
from malla import Postura
from malla_test import _malla_real
from odometria import Seguimiento
from tripode import LecturaNavegacion
from viaje import PARADA, SEPARACION_PIEZA_CM

# --- Constantes ---

CICLO_S = 0.05
CICLOS_POR_IMAGEN = 2
RETRASO_CICLOS = 6
VELOCIDAD_CM_S = 10
MALLA = _malla_real()
LECTURA = LecturaNavegacion(0.0, MALLA, Postura(60, 60, 0), Postura(115, 60, 90))


# --- Tipos ---


class _Mundo:
    """La base se mueve con las órdenes y la cámara ve el desvío con retraso."""

    def __init__(self, monkeypatch, desvio, traccion=1.0):
        self.desvio = desvio
        self.traccion = traccion
        self.visible = True
        self.capturas = []
        self.ordenes = []
        self.ahora = 0.0
        falso = SimpleNamespace(
            buscar=lambda imagen, color, tamano: self._buscar(imagen, color, tamano),
            desvio=lambda vista: vista,
            orientacion=lambda imagen, color, tamano: (imagen, color, tamano),
            centrada=lambda desvio: math.hypot(*desvio) <= 1,
            orden=lambda desvio: (0.1 * desvio[0], 0.1 * desvio[1], 0.0),
        )
        monkeypatch.setattr(ajuste_frontal, "centrado_pieza", falso)
        self.ajuste = AjusteFrontal("2x4 morado", self.ahora)

    def _buscar(self, imagen, color, tamano):
        assert (color, tamano) == ("morado", "2x4")
        return imagen

    def _vista(self):
        ciclo = len(self.ordenes)
        if ciclo % CICLOS_POR_IMAGEN == 0:
            self.capturas.append((self.ahora, self.desvio if self.visible else None))
        listas = [
            c for c in self.capturas if c[0] <= self.ahora - RETRASO_CICLOS * CICLO_S
        ]
        return listas[-1] if listas else None

    def paso(self, lectura=LECTURA):
        orden = self.ajuste.actualizar(self._vista(), lectura, self.ahora)
        self.ahora += CICLO_S
        if orden is None:
            return False
        self.ordenes.append(orden)
        avance = self.traccion * VELOCIDAD_CM_S * CICLO_S
        self.desvio = tuple(
            falta - avance * mueve
            for falta, mueve in zip(self.desvio, orden[:2], strict=True)
        )
        return True

    def terminar(self, lectura=LECTURA):
        while self.paso(lectura):
            assert self.ahora < 2 * ajuste_frontal.PLAZO_S
        return self.ahora


# --- Pruebas ---


@pytest.mark.parametrize("desvio", [(6, 0), (-4, 3), (0, -6), (0.5, 0.5)])
@pytest.mark.parametrize("traccion", [0.7, 1.0])
def test_deja_la_pieza_centrada(monkeypatch, desvio, traccion):
    mundo = _Mundo(monkeypatch, desvio, traccion)
    assert mundo.terminar() < ajuste_frontal.PLAZO_S
    assert math.hypot(*mundo.desvio) <= 1.2
    assert mundo.ordenes[-1] == PARADA


@pytest.mark.parametrize("desvio", [(3, 0), (11, 0), (0, -30)])
def test_sin_verla_o_viendo_otra_lejana_no_se_mueve(monkeypatch, desvio):
    mundo = _Mundo(monkeypatch, desvio)
    mundo.visible = desvio != (3, 0)
    esperado = ajuste_frontal.SIN_VERLA_S + ajuste_frontal.ASENTAR_S
    assert mundo.terminar() == pytest.approx(esperado, abs=0.2)
    assert set(mundo.ordenes) == {PARADA}
    assert mundo.ajuste.no_la_ha_visto()
    assert mundo.ajuste.orientacion() is None


def test_sin_imagenes_no_se_da_por_no_vista(monkeypatch):
    mundo = _Mundo(monkeypatch, (3, 0))
    monkeypatch.setattr(mundo, "_vista", lambda: None)
    mundo.terminar()
    assert not mundo.ajuste.no_la_ha_visto()


def _de_frente(robot, pieza):
    """La pieza vista desde el robot, respecto a donde la coge el brazo."""
    este, norte = pieza[0] - robot.x, pieza[1] - robot.y
    seno, coseno = (
        math.sin(math.radians(robot.angulo)),
        math.cos(math.radians(robot.angulo)),
    )
    avance = este * coseno + norte * seno
    return avance - SEPARACION_PIEZA_CM, norte * coseno - este * seno


class _MundoTorcido(_Mundo):
    """El robot cree mirar a la pieza, pero está girado `error` grados."""

    def __init__(self, monkeypatch, error):
        super().__init__(monkeypatch, (0, 0))
        self.ajuste = AjusteFrontal("2x4 morado", 0.0, barrer=True)
        self.pieza = (60 + SEPARACION_PIEZA_CM, 60)
        self.real = Postura(60, 60, error)
        self.error = error
        self.desvio = _de_frente(self.real, self.pieza)

    def paso(self, _lectura=None):
        creida = replace(self.real, angulo=self.real.angulo - self.error)
        orden = self.ajuste.actualizar(
            self._vista(), replace(LECTURA, robot=creida, caja=None), self.ahora
        )
        self.ahora += CICLO_S
        if orden is None:
            return False
        self.ordenes.append(orden)
        self._mover(orden)
        self.desvio = _de_frente(self.real, self.pieza)
        return True

    def _mover(self, orden):
        avance, lateral = (VELOCIDAD_CM_S * CICLO_S * mueve for mueve in orden[:2])
        rumbo = math.radians(self.real.angulo)
        self.real = Postura(
            self.real.x + avance * math.cos(rumbo) - lateral * math.sin(rumbo),
            self.real.y + avance * math.sin(rumbo) + lateral * math.cos(rumbo),
            self.real.angulo + VELOCIDAD_ANGULAR * CICLO_S * orden[2],
        )

    def terminar(self):
        while self.paso():
            assert self.ahora < 2 * ajuste_frontal.PLAZO_BARRIDO_S
        return self.ahora


@pytest.mark.parametrize("error", [-45, -31, -20, 20, 31, 45])
def test_si_llega_torcido_gira_hasta_verla_y_se_centra(monkeypatch, error):
    mundo = _MundoTorcido(monkeypatch, error)
    segundos = mundo.terminar()
    print(f"error {error}: centrada en {segundos:.1f} s")
    assert math.hypot(*mundo.desvio) <= 1.2
    assert not mundo.ajuste.no_la_ha_visto()


def test_si_no_esta_mira_a_los_dos_lados_y_vuelve_a_donde_estaba(monkeypatch):
    mundo = _MundoTorcido(monkeypatch, 0)
    mundo.visible = False
    rumbos = []
    while mundo.paso():
        rumbos.append(mundo.real.angulo)
    assert max(rumbos) >= 35 and min(rumbos) <= -35
    assert abs(rumbos[-1]) <= ajuste_frontal.TOLERANCIA_BARRIDO_GRADOS + 1
    assert mundo.ajuste.no_la_ha_visto()


def _barriendo(robot, rumbos):
    ajuste = AjusteFrontal("2x4 morado", 0.0, barrer=True)
    ajuste._barrer(replace(robot, angulo=0), 0.0)
    ajuste._rumbos = deque(rumbos)
    return ajuste


def test_al_llegar_al_ultimo_rumbo_deja_de_girar_ya():
    ajuste = _barriendo(LECTURA.robot, [0])
    ajuste._barrer(replace(LECTURA.robot, angulo=-4), 1.0)
    assert ajuste._orden == PARADA and not ajuste._rumbos


def test_al_llegar_a_un_lado_ya_gira_hacia_el_otro():
    ajuste = _barriendo(LECTURA.robot, [40, -40, 0])
    ajuste._barrer(replace(LECTURA.robot, angulo=37), 1.0)
    assert ajuste._orden[2] < 0 and list(ajuste._rumbos) == [-40, 0]


def test_si_no_consigue_girar_acaba_parado():
    ajuste = _barriendo(LECTURA.robot, [40, -40, 0])
    ajuste._barrer(replace(LECTURA.robot, angulo=0), ajuste_frontal.PLAZO_BARRIDO_S)
    assert ajuste._orden == PARADA and not ajuste._rumbos


def test_si_la_ve_de_primeras_no_gira(monkeypatch):
    mundo = _MundoTorcido(monkeypatch, 8)
    mundo.terminar()
    assert not any(orden[2] for orden in mundo.ordenes)


# 28-dic: buscando la blanca se paró de cara al trípode y la quiso coger desde ahí.
@pytest.mark.parametrize("imagenes", [1, 2, 5])
@pytest.mark.parametrize("rumbo", [25, -25])
def test_si_girando_cree_verla_y_la_pierde_sigue_buscando(monkeypatch, imagenes, rumbo):
    mundo = _MundoTorcido(monkeypatch, 0)
    falsas = [(3, 0)] * imagenes
    rumbos = []

    def buscar(*_):
        cerca = abs(mundo.real.angulo - rumbo) <= 3
        return falsas.pop() if falsas and cerca else None

    monkeypatch.setattr(ajuste_frontal.centrado_pieza, "buscar", buscar)
    while mundo.paso():
        rumbos.append(mundo.real.angulo)
    assert not falsas
    assert max(rumbos) >= 35 and min(rumbos) <= -35
    assert abs(rumbos[-1]) <= ajuste_frontal.TOLERANCIA_BARRIDO_GRADOS + 1
    assert mundo.ajuste.no_la_ha_visto()


def test_una_falsa_al_llegar_no_evita_que_la_busque(monkeypatch):
    mundo = _MundoTorcido(monkeypatch, 31)
    buscar, falsas = mundo._buscar, [(3, 0)]
    monkeypatch.setattr(
        ajuste_frontal.centrado_pieza,
        "buscar",
        lambda *datos: falsas.pop() if falsas else buscar(*datos),
    )
    mundo.terminar()
    assert math.hypot(*mundo.desvio) <= 1.2
    assert not mundo.ajuste.no_la_ha_visto()


def test_si_la_pierde_a_medias_para_enseguida_y_acaba(monkeypatch):
    mundo = _Mundo(monkeypatch, (8, 0))
    while not any(mundo.ordenes[-1:][0][:2] if mundo.ordenes else ()):
        assert mundo.paso()
    mundo.visible = False
    perdida = mundo.ahora
    mundo.terminar()
    quieta = next(
        i for i in range(len(mundo.ordenes)) if set(mundo.ordenes[i:]) == {PARADA}
    )
    limite = perdida + RETRASO_CICLOS * CICLO_S + ajuste_frontal.CICLO_MAXIMO_S
    assert quieta * CICLO_S <= limite + 2 * CICLO_S


@pytest.mark.parametrize(
    ("robot", "caja", "estimado"),
    [
        (Postura(96, 60, 0), LECTURA.caja, False),
        (Postura(88, 60, 0), LECTURA.caja, True),
        (Postura(1, 60, 0), LECTURA.caja, False),
        (Postura(10, 10, 0), None, False),
    ],
)
def test_sin_sitio_no_se_mueve(monkeypatch, robot, caja, estimado):
    seguimiento = Seguimiento(estimado=estimado, error_cm=4)
    lectura = replace(LECTURA, robot=robot, caja=caja, seguimiento=seguimiento)
    mundo = _Mundo(monkeypatch, (5, 0))
    mundo.terminar(lectura)
    assert set(mundo.ordenes) == {PARADA}


def test_sin_sitio_pero_viendola_espera_a_confirmarla_sin_moverse(monkeypatch):
    monkeypatch.setitem(globals(), "RETRASO_CICLOS", 0)
    mundo = _Mundo(monkeypatch, (5, 0))
    mundo.terminar(replace(LECTURA, robot=Postura(96, 60, 0)))
    assert set(mundo.ordenes) == {PARADA}
    assert not mundo.ajuste.no_la_ha_visto()
    assert mundo.ajuste.orientacion() is not None


def test_el_brazo_espera_a_que_la_base_se_asiente(monkeypatch):
    mundo = _Mundo(monkeypatch, (40, 0), traccion=0)
    mundo.desvio = (8, 0)
    mundo.terminar()
    quieta = ajuste_frontal.ASENTAR_S / CICLO_S
    assert set(mundo.ordenes[-int(quieta) :]) == {PARADA}


def test_el_tiempo_sin_situarse_no_gasta_el_ajuste(monkeypatch):
    mundo = _Mundo(monkeypatch, (6, 0))
    while not mundo.ordenes or mundo.ordenes[-1] == PARADA:
        assert mundo.paso()
    mundo.ahora += 2
    assert mundo.paso()
    mundo.terminar()
    assert math.hypot(*mundo.desvio) <= 1.2


def test_una_imagen_atrasada_no_sirve(monkeypatch):
    ajuste = _Mundo(monkeypatch, (0, 0)).ajuste
    assert ajuste.actualizar((0.5, None), LECTURA, 0.05) == PARADA
    assert ajuste.actualizar((0.4, (8, 0)), LECTURA, 0.1) == PARADA


def test_una_imagen_suelta_sin_verla_no_da_un_tiron(monkeypatch):
    ajuste = _Mundo(monkeypatch, (0, 0)).ajuste
    orden = ajuste.actualizar((0.0, (6, 0)), LECTURA, 0.05)
    assert orden != PARADA
    assert ajuste.actualizar((0.05, None), LECTURA, 0.1) == orden


# Tras un corte de wifi el reloj del viaje no avanza, pero el de la imagen sí.
@pytest.mark.parametrize("vista", [None, (2.0, None)])
def test_sin_verla_no_repite_la_orden_anterior(monkeypatch, vista):
    ajuste = _Mundo(monkeypatch, (0, 0)).ajuste
    assert ajuste.actualizar((0.0, (6, 0)), LECTURA, 0.05) != PARADA
    assert ajuste.actualizar(vista, LECTURA, 0.1) == PARADA


def test_centrada_exige_imagenes_seguidas(monkeypatch):
    ajuste = _Mundo(monkeypatch, (0, 0)).ajuste
    for indice, vista in enumerate([(0, 0), (0, 0), None, (0, 0)]):
        ajuste.actualizar((indice * CICLO_S, vista), LECTURA, indice * CICLO_S)
    assert ajuste.actualizar((1, (3, 0)), LECTURA, 0.25) != PARADA


@pytest.mark.parametrize("traccion", [0, -1])
def test_si_no_lo_consigue_acaba_sin_ir_lejos(monkeypatch, traccion):
    mundo = _Mundo(monkeypatch, (5, 0), traccion)
    mundo.terminar()
    limite = ajuste_frontal.PLAZO_S + ajuste_frontal.ASENTAR_S
    assert mundo.ahora <= limite + 3 * CICLO_S
    assert math.hypot(*mundo.desvio) <= 5 + ajuste_frontal.RECORRIDO_MAXIMO_CM


def test_una_imagen_repetida_no_cuenta_como_otra(monkeypatch):
    mundo = _Mundo(monkeypatch, (0, 0))
    for indice in range(10):
        assert (
            mundo.ajuste.actualizar((0.0, (0, 0)), LECTURA, indice * CICLO_S) == PARADA
        )
