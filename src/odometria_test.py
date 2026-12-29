"""La cuenta de las ruedas contra un movimiento conocido, sin dispositivos."""

import math
import random
from dataclasses import replace

import pytest

import odometria
from malla import Postura
from odometria import Odometria, Seguimiento

# --- Constantes ---

LECTURAS_POR_SEGUNDO = 30
INICIO = Postura(60.0, 60.0, 0.0)
QUIETO = (0, 0, 0)
GIRO_DERECHA = (0, 0, -9)
GIRO_IZQUIERDA = (0, 0, 9)
AVANCE = (8, 0, 0)
# Solo se compara si es la misma.
MALLA = object()
SEMILLA = 7


# --- Tipos ---


class _Base:
    """Gira de verdad `escala` veces lo que cuentan sus ruedas."""

    def __init__(self, escala=1.0):
        self.escala = escala
        self.postura = INICIO
        self.reloj = 0.0
        self.ruedas = Odometria()
        self.mover(QUIETO, 1)

    def _desplazar(self, velocidades):
        avance, lateral, giro = (valor / LECTURAS_POR_SEGUNDO for valor in velocidades)
        medio = math.radians(self.postura.angulo + giro / 2)
        self.postura = Postura(
            self.postura.x + avance * math.cos(medio) - lateral * math.sin(medio),
            self.postura.y + avance * math.sin(medio) + lateral * math.cos(medio),
            self.postura.angulo + giro,
        )

    def anotar(self, avance, lateral, giro):
        self.reloj += 1 / LECTURAS_POR_SEGUNDO
        self.ruedas.anotar(
            {
                "x.vel": avance / odometria.CM_POR_METRO,
                "y.vel": lateral / odometria.CM_POR_METRO,
                "theta.vel": giro / self.escala,
            },
            self.reloj,
        )

    def ver(self, giro=0.0):
        vista = replace(self.postura, angulo=self.postura.angulo + giro)
        self.ruedas.situar(vista, self.reloj, MALLA)

    def mover(self, velocidades, segundos, visto=True):
        for _ in range(round(segundos * LECTURAS_POR_SEGUNDO)):
            self._desplazar(velocidades)
            self.anotar(*velocidades)
            if visto:
                self.ver()

    def estimar(self):
        return self.ruedas.estimar(self.reloj, MALLA)

    def recolocaciones(self):
        return self.ruedas.elegir(None, self.reloj, MALLA)[1].recolocaciones

    def errores(self):
        estimada = self.estimar()
        distancia = math.dist(
            (estimada.x, estimada.y), (self.postura.x, self.postura.y)
        )
        giro = math.remainder(estimada.angulo - self.postura.angulo, 360)
        return distancia, abs(giro)


# --- Pruebas ---


@pytest.mark.parametrize(
    "velocidades", [AVANCE, (0, 8, 0), GIRO_DERECHA, (6, -4, 12), (-5, 3, -9)]
)
def test_sigue_al_robot_sin_ver_el_aruco(velocidades):
    base = _Base()
    base.mover(GIRO_IZQUIERDA, 4)
    base.mover(velocidades, 5, visto=False)
    distancia, giro = base.errores()
    assert distancia < 0.5 and giro < 0.5


def test_lateral_positivo_es_la_izquierda_del_robot():
    base = _Base()
    base.mover((0, 8, 0), 5, visto=False)
    estimada = base.estimar()
    assert (estimada.x, estimada.y) == pytest.approx((60, 100), abs=0.1)


@pytest.mark.parametrize("escala", [0.8, 1.15, 1.4])
def test_aprende_cuanto_gira_de_verdad(escala):
    sin_aprender, aprendida = _Base(escala), _Base(escala)
    sin_aprender.mover(GIRO_DERECHA, 10, visto=False)
    aprendida.mover(GIRO_IZQUIERDA, 20)
    aprendida.mover(GIRO_DERECHA, 10, visto=False)
    assert sin_aprender.errores()[1] == pytest.approx(90 * abs(1 - 1 / escala), abs=1)
    assert aprendida.errores()[1] < 5


def test_aprende_tambien_de_lo_girado_a_ciegas():
    base = _Base(escala=1.3)
    base.mover(GIRO_DERECHA, 8, visto=False)
    primero = base.errores()[1]
    base.mover(QUIETO, 1)
    base.mover(GIRO_DERECHA, 8, visto=False)
    assert base.errores()[1] < primero / 2


@pytest.mark.parametrize("salto", [90, 180, -90, 35])
def test_un_salto_del_aruco_justo_antes_de_taparse_no_cuenta(salto):
    base = _Base()
    base.anotar(*QUIETO)
    base.ver(giro=salto)
    base.mover(AVANCE, 5, visto=False)
    distancia, giro = base.errores()
    assert distancia < 0.5 and giro < 0.5


def test_si_mueven_el_robot_a_mano_manda_la_camara():
    base = _Base()
    base.postura = Postura(100.0, 30.0, 120.0)
    base.mover(QUIETO, odometria.CONFIRMACIONES / LECTURAS_POR_SEGUNDO)
    base.mover(AVANCE, 3, visto=False)
    distancia, giro = base.errores()
    assert distancia < 0.5 and giro < 0.5


def test_girarlo_a_mano_no_estropea_lo_aprendido():
    base = _Base()
    base.mover(GIRO_IZQUIERDA, 20)
    for grados in (30, -30, 25, 40, -35):
        base.mover(GIRO_DERECHA, 1)
        base.postura = replace(base.postura, angulo=base.postura.angulo + grados)
        base.mover(GIRO_DERECHA, 2)
    assert base.ruedas.resumen()["escala_giro"] == pytest.approx(1, abs=0.02)


def test_moverlo_a_mano_tras_girar_tapado_no_ensena_nada():
    base = _Base()
    base.mover(GIRO_DERECHA, 4, visto=False)
    base.postura = replace(base.postura, x=20.0, angulo=base.postura.angulo - 12)
    base.mover(QUIETO, 1)
    assert base.recolocaciones() == 1
    assert base.ruedas.resumen()["escala_giro"] == 1


def test_una_sola_lectura_no_basta_para_empezar_a_contar():
    base = _Base()
    base.ruedas = Odometria()
    base.anotar(*QUIETO)
    base.anotar(*QUIETO)
    base.ver()
    assert base.estimar() is None


@pytest.mark.parametrize(
    "corte", [lambda base: setattr(base, "reloj", base.reloj + 1), None]
)
def test_sin_datos_de_las_ruedas_deja_de_estimar(corte):
    base = _Base()
    if corte:
        corte(base)
        assert base.estimar() is None
        base.anotar(*QUIETO)
    else:
        base.anotar(math.nan, 0, 0)
    assert base.estimar() is None
    base.mover(QUIETO, 0.5)
    assert base.estimar() is not None


@pytest.mark.parametrize("velocidades", [AVANCE, GIRO_DERECHA])
def test_la_cuenta_caduca_aunque_vaya_y_vuelva(velocidades):
    base = _Base()
    tramos = 0
    while base.estimar() is not None:
        base.mover(velocidades, 2, visto=False)
        velocidades = tuple(-valor for valor in velocidades)
        tramos += 1
        assert tramos < 20
    assert tramos > 3
    base.mover(QUIETO, 0.5)
    assert base.estimar() is not None


def test_llega_mas_lejos_a_ciegas_cuando_ha_aprendido_a_girar():
    recorridos = []
    for segundos_girando in (0, 30):
        base = _Base(escala=1.2)
        base.mover(GIRO_IZQUIERDA, segundos_girando)
        base.mover(GIRO_DERECHA, 6, visto=False)
        avanzado = 0
        while base.estimar() is not None:
            assert base.errores()[0] <= odometria.ERROR_MAXIMO_CM
            base.mover(AVANCE, 0.5, visto=False)
            avanzado += AVANCE[0] / 2
        recorridos.append(avanzado)
    assert 40 < recorridos[0] < 55 and 75 < recorridos[1] < 100


@pytest.mark.parametrize(
    "velocidad, eje, limite",
    [
        pytest.param(AVANCE, 0, 100, id="recto"),
        pytest.param(GIRO_IZQUIERDA, 2, 360, id="girando"),
    ],
)
def test_a_ciegas_nunca_pasa_de_un_metro_ni_de_una_vuelta(velocidad, eje, limite):
    base = _Base(escala=1.0)
    base.mover(GIRO_IZQUIERDA, 60)
    recorrido = 0
    while base.estimar() is not None:
        base.mover(velocidad, 0.5, visto=False)
        recorrido += velocidad[eje] / 2
    assert limite / 2 < recorrido <= limite * 1.05


def test_parado_y_tapado_no_caduca_por_el_temblor_de_las_ruedas():
    base, azar = _Base(), random.Random(SEMILLA)
    for _ in range(600 * LECTURAS_POR_SEGUNDO):
        base.anotar(azar.gauss(0, 0.4), azar.gauss(0, 0.2), azar.gauss(0, 1))
    distancia, giro = base.errores()
    assert distancia < 3 and giro < 10


@pytest.mark.parametrize("giro", [None, "nada", math.nan, math.inf])
def test_una_observacion_mala_no_tumba_el_motor(giro):
    base = _Base()
    base.ruedas.anotar({"x.vel": 0, "y.vel": 0, "theta.vel": giro}, base.reloj + 0.03)
    assert base.estimar() is None
    base.ruedas.anotar({"x.vel": 0.1}, base.reloj + 0.06)
    assert base.estimar() is None


def test_con_otra_malla_hay_que_volver_a_verlo():
    base = _Base()
    assert base.ruedas.estimar(base.reloj, object()) is None


def test_con_la_escala_medida_acierta_el_primer_giro_a_ciegas():
    errores = []
    for inicial in (1.0, 0.75):
        base = _Base(escala=0.75)
        base.ruedas = Odometria(inicial)
        base.mover(QUIETO, 1)
        base.mover(GIRO_DERECHA, 6, visto=False)
        errores.append(base.errores()[1])
    assert errores[0] > 15 and errores[1] < 2


def test_al_volver_a_verlo_apunta_cuanto_se_desvio():
    base = _Base(escala=1.25)
    base.mover(GIRO_DERECHA, 5, visto=False)
    base.ver()
    resumen = base.ruedas.resumen()
    assert resumen["escala_giro"] > 1.1
    assert resumen["ultimo_tramo_sin_ver"] == {
        "giro_grados": 35,
        "recorrido_cm": 0,
        "error_grados": -9.0,
        "error_cm": 0.0,
    }


def test_al_reaparecer_en_otro_sitio_espera_a_confirmarlo():
    base = _Base()
    base.mover(GIRO_DERECHA, 3, visto=False)
    reloj = base.reloj
    assert base.ruedas.elegir(None, reloj, MALLA)[1].estimado
    otra = Postura(80.0, 60.0, 90.0)
    for _ in range(odometria.CONFIRMACIONES - 1):
        base.anotar(*QUIETO)
        postura, seguimiento = base.ruedas.elegir(otra, base.reloj, MALLA)
        assert seguimiento.estimado and postura != otra
        assert seguimiento.correcciones == 0
    base.anotar(*QUIETO)
    assert base.ruedas.elegir(otra, base.reloj, MALLA) == (
        otra,
        Seguimiento(correcciones=1, recolocaciones=1),
    )


def test_sin_ruedas_manda_la_camara():
    suelta = Postura(80.0, 60.0, 90.0)
    assert Odometria().elegir(suelta, 0.0, MALLA) == (suelta, Seguimiento())
    assert Odometria().elegir(None, 0.0, MALLA) == (None, Seguimiento())


@pytest.mark.parametrize(
    "escala, salto, recolocado",
    [(1.0, 0, 0), (1.4, 0, 0), (0.7, 0, 0), (1.0, 80, 1), (1.0, -80, 1)],
)
def test_distingue_el_desvio_de_las_ruedas_de_un_empujon(escala, salto, recolocado):
    base = _Base(escala)
    base.mover(GIRO_DERECHA, 10, visto=False)
    base.postura = replace(base.postura, angulo=base.postura.angulo + salto)
    base.mover(QUIETO, 1)
    assert base.recolocaciones() == recolocado
    assert base.errores()[1] < 1


def test_si_lo_mueven_queda_apuntado_cuanto():
    base = _Base()
    base.mover(QUIETO, 1)
    base.postura = replace(base.postura, x=base.postura.x + 30)
    base.mover(QUIETO, 1)
    assert base.recolocaciones() == 1
    assert base.ruedas.resumen()["ultimo_tramo_sin_ver"]["error_cm"] == 30
