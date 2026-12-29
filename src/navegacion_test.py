"""Simulación determinista de la base y del trípode, sin dispositivos."""

import math
import random
import threading
from collections import deque
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

import malla_vista
import navegacion
import viaje as modulo_viaje
from malla import Postura
from malla_test import _malla_real
from navegacion import Navegacion
from odometria import Odometria, Seguimiento
from piezas_malla import PiezaSituada
from tripode import LecturaNavegacion, _MemoriaCaja
from viaje import PARADA, ViajeRechazado, calcular_orden

# --- Constantes ---

PASOS_POR_SEGUNDO = 140
IMAGENES_POR_SEGUNDO = 14
PASOS_POR_IMAGEN = PASOS_POR_SEGUNDO // IMAGENES_POR_SEGUNDO
PASOS_POR_ORDEN = round(navegacion.PERIODO_CONTROL_S * PASOS_POR_SEGUNDO)
RETRASO_S = 0.2
PASOS_RETRASO = round(RETRASO_S * PASOS_POR_SEGUNDO)
ESPERA_HILO_S = 2
EDAD_CONGELADA_S = modulo_viaje.EDAD_MAXIMA_S + navegacion.PERIODO_CONTROL_S
CADUCIDAD_S = 0.2
VELOCIDAD_CM_S = 10
GIRO_GRADOS_S = 30
VELOCIDAD_GIRO_GRADOS_S = GIRO_GRADOS_S * modulo_viaje.GIRO_MAXIMO
VELOCIDAD_MEDIDA_GRADOS_S = 12.7
FRECUENCIA_MEDIDA_HZ = 15
RETRASO_IMAGENES = round(RETRASO_S * FRECUENCIA_MEDIDA_HZ)
DESVIACION_RUMBO_GRADOS = 0.45
PROBABILIDAD_PICO_RUMBO = 0.09
PICO_RUMBO_GRADOS = 5.75
INTERVALO_GIRO_S = 0.5
PASO_LECTURA_S = 0.1
RUIDO_CM = 0.5
RUIDO_GRADOS = 1
PICO_BAJO_MARGEN_GRADOS = modulo_viaje.MARGEN_RUMBO_GRADOS - RUIDO_GRADOS
SEMILLA = 17
LIMITE_SIMULACION_S = 45
INICIO = Postura(60, 60, 0)
DESTINO = "G11"
CENTRO = (65, 105)
MALLA = _malla_real()
CAJA = Postura(119, 69, 88)
CENTRO_CAJA = (CAJA.x, CAJA.y)
RUMBO_CAJA = -2
EJE_CAJA = (math.cos(math.radians(RUMBO_CAJA)), math.sin(math.radians(RUMBO_CAJA)))
ESPERA = Postura(CAJA.x - 25 * EJE_CAJA[0], CAJA.y - 25 * EJE_CAJA[1], 90)
OCULTACION_CM = 15
CASILLAS_SALIDA = ("C3", "D9", "G11", "H4", "K10", "L4")
RUMBOS_SALIDA = (0, 90, 180, -135)
JUNTO_AL_ARUCO_SUELO = Postura(10, 10, 0)
GIRO_DERECHA = -90
GIRO_IZQUIERDA = 90
MEDIA_VUELTA = 180
SALTOS_RUMBO = (-MEDIA_VUELTA, GIRO_DERECHA, GIRO_IZQUIERDA, MEDIA_VUELTA)
GIRO_COMPLETADO = "Giro completado."
# Mirando a la cámara, el brazo tapa el ArUco.
RUMBO_TAPADO = 270
MARGEN_TAPADO_GRADOS = 50
PASOS_POR_LECTURA_RUEDAS = 5
# Paradas dan ±50 en casi la mitad de las lecturas de las demos.
RESOLUCION_RUEDAS = 50
TEMBLOR_PASOS = 0.7
ANGULOS_RUEDAS = np.radians([150, -90, 30])
# Pasos/s de cada rueda según la velocidad de la base (m/s, m/s, rad/s), como en LeRobot.
MATRIZ_RUEDAS = (
    np.c_[np.cos(ANGULOS_RUEDAS), np.sin(ANGULOS_RUEDAS), np.full(3, 0.125)]
    / 0.05
    * 4096
    / math.tau
)


# --- Tipos ---


class OrdenNoPermitida(Exception):
    pass


class Simulador:
    def __init__(self, inicio=INICIO, error_rumbo=0, caja=None):
        self.robot = inicio
        self.error_rumbo = error_rumbo
        self.azar = random.Random(SEMILLA)
        self.paso = 0
        self.visible = True
        self.caja = caja
        self.memoria = _MemoriaCaja()
        self.ocultaciones = 0
        self.alcance_ocultacion = OCULTACION_CM
        self.malla = MALLA
        self.vistas = ()
        self.fase = "listo"
        self.traccion = 1.0
        self.traccion_giro = 1.0
        self.deriva = 0.0
        self.deriva_angular_por_cm = 0.0
        self.orden = PARADA
        self.vence = 0
        self.recorrido = 0.0
        self.ruedas = None
        self.escala_giro = 1.0
        self.lectura = self.memoria.actualizar(self._captura(-RETRASO_S))
        self.pendientes = deque(
            self._captura(paso / PASOS_POR_SEGUNDO)
            for paso in range(PASOS_POR_IMAGEN - PASOS_RETRASO, 1, PASOS_POR_IMAGEN)
        )
        self.control = Navegacion(self, self, self.reloj)
        self.control._lanzar = Mock()

    def _tapado(self):
        error = math.remainder(self.robot.angulo - RUMBO_TAPADO, 360)
        return self.ruedas is not None and abs(error) < MARGEN_TAPADO_GRADOS

    def _anotar_ruedas(self):
        avance, lateral, giro = self.orden
        metros_s = VELOCIDAD_CM_S / 100
        velocidad = (
            avance * metros_s,
            lateral * metros_s,
            math.radians(giro * GIRO_GRADOS_S / self.escala_giro),
        )
        pasos = MATRIZ_RUEDAS @ velocidad / RESOLUCION_RUEDAS
        contados = [round(rueda + self.azar.gauss(0, TEMBLOR_PASOS)) for rueda in pasos]
        medida = np.array(contados) * RESOLUCION_RUEDAS
        x, y, angular = np.linalg.solve(MATRIZ_RUEDAS, medida)
        observacion = {"x.vel": x, "y.vel": y, "theta.vel": math.degrees(angular)}
        self.ruedas.anotar(observacion, self.reloj())

    def _completar(self, lectura):
        """Como el trípode: si no se ve el ArUco, cuentan las ruedas."""
        if self.ruedas is None:
            return lectura
        robot, seguimiento = self.ruedas.elegir(
            lectura.robot, lectura.instante, lectura.calculada
        )
        return replace(lectura, robot=robot, seguimiento=seguimiento)

    def _medir(self, postura, error_rumbo=0):
        ruido = self.azar.uniform
        return Postura(
            postura.x + ruido(-RUIDO_CM, RUIDO_CM),
            postura.y + ruido(-RUIDO_CM, RUIDO_CM),
            postura.angulo + error_rumbo + ruido(-RUIDO_GRADOS, RUIDO_GRADOS),
        )

    def _captura(self, instante):
        if self.malla is None:
            return None
        postura = self._medir(self.robot, self.error_rumbo)
        caja = self.caja
        if (
            caja
            and math.hypot(self.robot.x - caja.x, self.robot.y - caja.y)
            < self.alcance_ocultacion
        ):
            caja = None
            self.ocultaciones += 1
        elif caja:
            caja = self._medir(caja)
        return LecturaNavegacion(
            instante,
            self.malla,
            postura if self.visible and not self._tapado() else None,
            caja,
        )

    def _rodar(self):
        if self.reloj() >= self.vence:
            self.orden = PARADA
        avance, lateral, giro = self.orden
        lateral += self.deriva * math.hypot(avance, lateral)
        factor = self.traccion * VELOCIDAD_CM_S / PASOS_POR_SEGUNDO
        angulo = math.radians(self.robot.angulo)
        hacia_x = avance * math.cos(angulo) - lateral * math.sin(angulo)
        hacia_y = avance * math.sin(angulo) + lateral * math.cos(angulo)
        recorrido = factor * math.hypot(hacia_x, hacia_y)
        self.recorrido += recorrido
        self.robot = Postura(
            self.robot.x + factor * hacia_x,
            self.robot.y + factor * hacia_y,
            self.robot.angulo
            + giro * GIRO_GRADOS_S * self.traccion_giro / PASOS_POR_SEGUNDO
            + self.deriva_angular_por_cm * recorrido,
        )

    def reloj(self):
        return self.paso / PASOS_POR_SEGUNDO

    def lectura_navegacion(self):
        return self.lectura

    def piezas(self):
        return self.vistas

    def estado(self):
        return {"fase": self.fase}

    def iniciar_viaje(self):
        if self.fase == "pausado":
            self.fase = "listo"

    def terminar_viaje(self):
        self.orden = PARADA

    def mover_base(self, avance, lateral, giro, *, instante=None):
        if self.fase != "listo":
            raise OrdenNoPermitida("Motor en pausa.")
        self.orden = avance, lateral, giro
        self.vence = self.reloj() + CADUCIDAD_S

    def avanzar(self, segundos):
        for _ in range(round(segundos * PASOS_POR_SEGUNDO)):
            self._rodar()
            self.paso += 1
            if self.ruedas and self.paso % PASOS_POR_LECTURA_RUEDAS == 0:
                self._anotar_ruedas()
            if (self.paso + PASOS_RETRASO) % PASOS_POR_IMAGEN == 0:
                self.pendientes.append(self._captura(self.reloj()))
            if self.paso % PASOS_POR_IMAGEN == 0:
                lectura = self._completar(self.pendientes.popleft())
                self.lectura = self.memoria.actualizar(lectura)
            if self.paso % PASOS_POR_ORDEN == 0 and self.control._viaje is not None:
                self.control._paso(self.control._viaje)

    def terminar(self):
        limite = self.reloj() + LIMITE_SIMULACION_S
        while self.control.estado()["activo"]:
            assert self.reloj() < limite
            self.avanzar(navegacion.PERIODO_CONTROL_S)
        return self.control.estado()["mensaje"]

    def hasta_tramo(self, nombre):
        limite = self.reloj() + LIMITE_SIMULACION_S
        while self.control.estado()["mensaje"] != nombre:
            assert self.control.estado()["activo"], self.control.estado()
            assert self.reloj() < limite
            self.avanzar(navegacion.PERIODO_CONTROL_S)


# --- Internas ---


def _control_manual(lectura):
    motor = Mock()
    motor.estado.return_value = {"fase": "listo"}
    tripode = Mock(piezas=Mock(return_value=()))
    tripode.lectura_navegacion.return_value = lectura
    control = Navegacion(
        motor,
        tripode,
        lambda: getattr(tripode.lectura_navegacion.return_value, "instante", 0),
    )
    control._lanzar = Mock()
    return control, motor, tripode


def _leer_rumbo(control, tripode, rumbo):
    anterior = tripode.lectura_navegacion.return_value
    tripode.lectura_navegacion.return_value = replace(
        anterior,
        instante=anterior.instante + 1 / IMAGENES_POR_SEGUNDO,
        robot=replace(anterior.robot, angulo=rumbo),
    )
    return control._paso(control._viaje)


def _confirmar_rumbo(control, tripode):
    for _ in range(modulo_viaje.LECTURAS_RUMBO - 1):
        assert _leer_rumbo(control, tripode, INICIO.angulo)


def _confirmar_llegada_giro(control, tripode, rumbo):
    for _ in range(modulo_viaje.LECTURAS_LLEGADA):
        if not _leer_rumbo(control, tripode, rumbo):
            break
    assert control.estado()["mensaje"] == GIRO_COMPLETADO


def _ruido_rumbo(azar):
    # Variación entre imágenes como en el trípode (p95 ≈ 3,8°, p99 ≈ 5,4°).
    ruido = azar.gauss(0, DESVIACION_RUMBO_GRADOS)
    if azar.random() < PROBABILIDAD_PICO_RUMBO:
        ruido += azar.uniform(0, PICO_RUMBO_GRADOS)
    return ruido


def _recorrer_giro(control, tripode, grados):
    inicio = tripode.lectura_navegacion.return_value
    duracion = abs(grados) / VELOCIDAD_GIRO_GRADOS_S
    pasos = math.ceil(duracion / INTERVALO_GIRO_S)
    for paso in range(1, pasos + 1):
        fraccion = paso / pasos
        rumbo = inicio.robot.angulo + grados * fraccion
        robot = replace(
            inicio.robot, angulo=math.remainder(rumbo, modulo_viaje.VUELTA_GRADOS)
        )
        tripode.lectura_navegacion.return_value = replace(
            inicio, instante=inicio.instante + duracion * fraccion, robot=robot
        )
        if not control._paso(control._viaje):
            return False
    return _leer_rumbo(
        control, tripode, tripode.lectura_navegacion.return_value.robot.angulo
    )


def _distancia_real(simulador, centro):
    return math.dist((simulador.robot.x, simulador.robot.y), centro)


def _comprobar_centrado(simulador):
    assert _distancia_real(simulador, CENTRO_CAJA) <= 1.5
    assert abs(math.remainder(simulador.robot.angulo - RUMBO_CAJA, 360)) <= 2.5


def _comprobar_recorrido(simulador):
    limite = simulador.reloj() + LIMITE_SIMULACION_S
    tramos = []
    while simulador.control.estado()["activo"]:
        assert simulador.reloj() < limite
        tramo = simulador.control.estado()["mensaje"]
        if not tramos or tramos[-1] != tramo:
            tramos.append(tramo)
        robot = simulador.robot
        profundidad = (robot.x - CAJA.x) * EJE_CAJA[0] + (robot.y - CAJA.y) * EJE_CAJA[
            1
        ]
        assert profundidad <= 4
        if tramo not in (modulo_viaje.ENTRADA, modulo_viaje.SALIDA):
            assert _distancia_real(simulador, CENTRO_CAJA) >= 18
        if tramo == modulo_viaje.GIRO:
            assert simulador.orden[:2] == (0, 0)
        if tramo == modulo_viaje.SALIDA:
            assert simulador.orden[2] == 0
        elif _distancia_real(simulador, CENTRO_CAJA) < 18:
            desviado = abs(math.remainder(robot.angulo - RUMBO_CAJA, 360))
            holgura = modulo_viaje.TOLERANCIA_LLEGADA_GRADOS + 3
            assert simulador.orden[2] == 0 or desviado <= holgura
        if tramo == modulo_viaje.SALIDA:
            assert simulador.orden[0] <= 0
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."
    assert simulador.orden == PARADA
    return tramos


# --- Pruebas ---


@pytest.mark.parametrize(
    "rumbo, casilla, centro",
    [
        (0, "g11", CENTRO),
        (90, "C5", (25, 45)),
        (180, "J3", (95, 25)),
        (-135, "K9", (105, 85)),
    ],
)
def test_llega_con_retardo_y_ruido(rumbo, casilla, centro):
    simulador = Simulador(replace(INICIO, angulo=rumbo))
    rumbo_medido = simulador.lectura.robot.angulo
    simulador.control.ir(casilla)
    assert simulador.terminar() == "Destino alcanzado."
    assert simulador.control.estado()["destino"] == casilla.upper()
    assert (
        math.dist((simulador.robot.x, simulador.robot.y), centro)
        <= modulo_viaje.RADIO_LLEGADA_CM
    )
    assert abs(simulador.robot.angulo - rumbo_medido) < RUIDO_GRADOS
    assert simulador.orden == PARADA


def test_ruedas_lentas_y_deriva():
    simulador = Simulador(Postura(20, 20, -135))
    simulador.traccion = 0.7
    simulador.deriva = 0.18
    simulador.control.ir("L11")
    assert simulador.terminar() == "Destino alcanzado."
    assert (
        math.dist((simulador.robot.x, simulador.robot.y), (115, 105))
        <= modulo_viaje.RADIO_LLEGADA_CM
    )
    assert simulador.orden == PARADA


def test_rumbo_invertido_se_aleja_y_cancela():
    simulador = Simulador(error_rumbo=180)
    simulador.control.ir(DESTINO)
    assert "se aleja" in simulador.terminar()
    assert simulador.recorrido <= 12
    assert simulador.orden == PARADA


def test_control_proporcional_y_cruce_de_angulo():
    avance, lateral, giro = calcular_orden(
        Postura(0, 0, 90), modulo_viaje.Tramo("", (50, 50), 0)
    )
    assert avance > 0 and lateral < 0
    assert math.hypot(avance, lateral) == pytest.approx(modulo_viaje.VELOCIDAD_MAXIMA)
    assert giro == -modulo_viaje.GIRO_MAXIMO
    avance, lateral, giro = calcular_orden(
        Postura(0, 0, 179), modulo_viaje.Tramo("", (5, 0), -179)
    )
    assert math.hypot(avance, lateral) < modulo_viaje.VELOCIDAD_MAXIMA
    assert 0 < giro < modulo_viaje.GIRO_MAXIMO


def test_perdida_del_robot_con_malla_vigente():
    simulador = Simulador()
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    simulador.visible = False
    simulador.avanzar(0.5)
    assert simulador.orden == PARADA and simulador.control.estado()["activo"]
    assert "perdió el ArUco" in simulador.terminar()
    assert simulador.reloj() < 3


def test_una_imagen_sin_malla_frena_y_reanuda():
    simulador = Simulador()
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    assert simulador.orden != PARADA
    simulador.malla = None
    simulador.avanzar(1 / IMAGENES_POR_SEGUNDO)
    simulador.malla = MALLA
    simulador.avanzar(RETRASO_S)
    assert simulador.orden == PARADA and simulador.control.estado()["activo"]
    simulador.avanzar(RETRASO_S)
    assert simulador.orden != PARADA
    assert simulador.terminar() == "Destino alcanzado."


def test_malla_perdida_cancela_con_motivo_propio():
    simulador = Simulador()
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    simulador.malla = None
    simulador.avanzar(0.5)
    assert simulador.orden == PARADA and simulador.control.estado()["activo"]
    assert "Se perdió la malla" in simulador.terminar()
    assert simulador.reloj() == pytest.approx(
        1 + modulo_viaje.PERDIDA_MAXIMA_S, abs=0.1
    )


def test_malla_sustituida_cancela_en_la_primera_lectura():
    simulador = Simulador()
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    simulador.malla = replace(MALLA)
    simulador.avanzar(
        RETRASO_S + 1 / IMAGENES_POR_SEGUNDO + navegacion.PERIODO_CONTROL_S
    )
    assert not simulador.control.estado()["activo"]
    assert "Cambió la malla" in simulador.control.estado()["mensaje"]
    assert simulador.orden == PARADA


@pytest.mark.parametrize("perdida", ["malla", "robot"])
def test_reanudacion_con_posicion_cercana_descuenta_la_pausa(perdida):
    simulador = Simulador()
    simulador.traccion = 0
    simulador.control.ir(DESTINO)
    simulador.avanzar(modulo_viaje.PLAZO_PROGRESO_S - 1)
    simulador.malla = None if perdida == "malla" else MALLA
    simulador.visible = perdida != "robot"
    simulador.avanzar(1)
    assert simulador.orden == PARADA and simulador.control.estado()["activo"]
    simulador.robot = Postura(65, 60, 0)
    simulador.malla = MALLA
    simulador.visible = True
    simulador.traccion = 1
    simulador.avanzar(
        RETRASO_S + 1 / IMAGENES_POR_SEGUNDO + navegacion.PERIODO_CONTROL_S
    )
    assert simulador.orden != PARADA
    assert simulador.terminar() == "Destino alcanzado."


def test_reanudacion_filtra_el_primer_salto_y_conserva_la_racha_entre_perdidas():
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    viaje = control._viaje
    salto = Postura(96, 72, 0)
    posiciones = [None, salto] * modulo_viaje.SALTOS_CONSECUTIVOS
    for indice, robot in enumerate(posiciones, start=1):
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO, robot=robot
        )
        control._paso(viaje)
        motor.mover_base.assert_called_with(*PARADA)
        assert control.estado()["activo"] == (indice < len(posiciones))
    assert "saltos" in control.estado()["mensaje"]


def test_parpadeos_no_prolongan_el_atasco_mas_de_una_perdida():
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    viaje = control._viaje
    intervalo = 0.25
    limite = modulo_viaje.PLAZO_PROGRESO_S + modulo_viaje.PERDIDA_MAXIMA_S
    for indice in range(1, round(limite / intervalo) + 1):
        instante = indice * intervalo
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=instante, robot=INICIO if indice % 2 else None
        )
        assert control._paso(viaje) == (instante < limite)
    assert "progreso" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


def test_un_progreso_real_reinicia_el_descuento_de_pausas():
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    viaje = control._viaje
    avance = replace(INICIO, y=INICIO.y + modulo_viaje.PROGRESO_MINIMO_CM + 1)
    instante_avance = 1.0
    intervalo = 0.25
    limite = instante_avance + modulo_viaje.PLAZO_PROGRESO_S
    for indice in range(1, round(limite / intervalo) + 1):
        instante = indice * intervalo
        robot = avance if instante >= instante_avance else None
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=instante, robot=robot
        )
        assert control._paso(viaje) == (instante < limite)
    assert "progreso" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


def test_atasco():
    simulador = Simulador()
    simulador.traccion = 0
    simulador.control.ir(DESTINO)
    assert "progreso" in simulador.terminar()
    assert simulador.reloj() == pytest.approx(modulo_viaje.PLAZO_PROGRESO_S, abs=0.1)
    assert simulador.orden == PARADA


def test_motor_deja_de_estar_listo_y_caduca():
    simulador = Simulador()
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    assert simulador.orden != PARADA
    simulador.fase = "pausado"
    assert "Motor en pausa" in simulador.terminar()
    simulador.avanzar(CADUCIDAD_S)
    assert simulador.orden == PARADA


def test_fallo_al_lanzar_detiene_y_libera_el_viaje():
    control, motor, _ = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    control._lanzar.side_effect = RuntimeError("hilo no disponible")
    with pytest.raises(ViajeRechazado, match="hilo no disponible"):
        control.ir(DESTINO)
    assert not control.estado()["activo"]
    assert "hilo no disponible" in control.estado()["mensaje"]
    assert [llamada.args for llamada in motor.mover_base.call_args_list] == [
        PARADA,
        PARADA,
    ]
    control._lanzar.side_effect = None
    control.ir(DESTINO)
    assert control.estado()["activo"]


def test_cancelar_en_marcha_y_rechazar_ordenes_del_hilo_anterior():
    simulador = Simulador()
    control = simulador.control
    control.ir(DESTINO)
    anterior = control._viaje
    simulador.avanzar(1)
    assert simulador.orden != PARADA
    with pytest.raises(ViajeRechazado, match="en curso"):
        control.ir("F5")
    control.cancelar()
    assert simulador.orden == PARADA and not control.estado()["activo"]
    control.ir("F5")
    assert not control._paso(anterior)
    assert simulador.orden == PARADA
    assert simulador.terminar() == "Destino alcanzado."


def test_cancelar_mientras_llega_la_lectura_no_pisa_la_orden_manual():
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    leyendo = threading.Event()
    continuar = threading.Event()

    def leer():
        leyendo.set()
        continuar.wait(ESPERA_HILO_S)
        return lectura

    tripode.lectura_navegacion.side_effect = leer
    hilo = threading.Thread(target=control._paso, args=(control._viaje,))
    hilo.start()
    assert leyendo.wait(ESPERA_HILO_S)
    manual = (1, 0, 0)
    control.movimiento_manual(manual)
    llamadas = motor.mover_base.call_count
    continuar.set()
    hilo.join(ESPERA_HILO_S)
    assert not hilo.is_alive()
    assert motor.mover_base.call_count == llamadas
    motor.mover_base.assert_called_with(*manual)


def test_salto_aislado_frena_y_tres_seguidos_cancelan():
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    viaje = control._viaje
    salto = replace(INICIO, x=90)
    for indice, robot in enumerate([salto, INICIO, salto, salto, salto], start=1):
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO, robot=robot
        )
        control._paso(viaje)
        assert (motor.mover_base.call_args.args == PARADA) == (robot == salto)
        if control.estado()["activo"]:
            assert control._paso(viaje)
    assert "saltos" in control.estado()["mensaje"]


def test_llegada_exige_tres_lecturas_nuevas_y_seguidas():
    lectura = LecturaNavegacion(0, MALLA, Postura(*CENTRO, 0))
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    viaje = control._viaje
    for indice in range(5):
        robot = None if indice == 1 else lectura.robot
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO, robot=robot
        )
        control._paso(viaje)
        control._paso(viaje)
        assert control.estado()["activo"] == (indice < 4)
    assert all(llamada.args == PARADA for llamada in motor.mover_base.call_args_list)


def test_llegada_no_cuenta_la_lectura_de_salida_ni_sus_repeticiones():
    lectura = LecturaNavegacion(0, MALLA, Postura(*CENTRO, 0))
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    viaje = control._viaje
    for indice in range(modulo_viaje.LECTURAS_LLEGADA + 1):
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO
        )
        control._paso(viaje)
        control._paso(viaje)
        assert control.estado()["activo"] == (indice < modulo_viaje.LECTURAS_LLEGADA)
    assert control.estado()["mensaje"] == "Destino alcanzado."
    assert all(llamada.args == PARADA for llamada in motor.mover_base.call_args_list)


def test_se_congela_la_imagen():
    simulador = Simulador()
    control = simulador.control
    control.ir(DESTINO)
    viaje = control._viaje
    simulador.avanzar(RETRASO_S)
    assert simulador.orden != PARADA
    simulador.paso += round(EDAD_CONGELADA_S * PASOS_POR_SEGUNDO)
    assert control._paso(viaje)
    assert simulador.orden == PARADA
    assert "congelada" in control.estado()["mensaje"]
    simulador.paso += round(modulo_viaje.PERDIDA_MAXIMA_S * PASOS_POR_SEGUNDO)
    assert not control._paso(viaje)
    assert simulador.orden == PARADA
    assert "congelada" in control.estado()["mensaje"]


@pytest.mark.parametrize(
    "fallo, motivo",
    [
        (Postura(-1, 60, 0), "salió"),
        (RuntimeError("fallo de visión"), "fallo de visión"),
    ],
)
def test_cancelacion_por_malla_o_excepcion(fallo, motivo):
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    assert control._paso(control._viaje)
    if isinstance(fallo, Exception):
        tripode.lectura_navegacion.side_effect = fallo
    else:
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=0.1, robot=fallo
        )
    assert not control._paso(control._viaje)
    motor.mover_base.assert_called_with(*PARADA)
    assert motivo in control.estado()["mensaje"]


@pytest.mark.parametrize(
    "casilla, cambios, motivo",
    [
        ("N1", {}, "no existe"),
        ("A1", {}, "ArUco 3"),
        ("B1", {"robot": Postura(17, 5, 0)}, "ArUco 3"),
        (DESTINO, {"robot": None}, "No se ve el ArUco"),
        (DESTINO, {"robot": Postura(-1, 60, 90)}, "fuera"),
        (DESTINO, {"caja": Postura(64, 80, 0)}, "ArUco 4"),
        (DESTINO, {"caja_dudosa": True}, "ArUco 4"),
        (DESTINO, {"caja": Postura(65, 68, 0)}, "ArUco 4"),
    ],
)
def test_rechazar_antes_de_mover(casilla, cambios, motivo):
    lectura = replace(LecturaNavegacion(0, MALLA, INICIO), **cambios)
    control, motor, _ = _control_manual(lectura)
    with pytest.raises(ViajeRechazado, match=motivo):
        control.ir(casilla)
    motor.mover_base.assert_not_called()


def test_permite_alejarse_de_un_marcador_cercano():
    control, _, _ = _control_manual(LecturaNavegacion(0, MALLA, Postura(10, 10, 0)))
    control.ir(DESTINO)
    assert control.estado()["activo"]


def test_rechazar_postura_antigua():
    simulador = Simulador()
    simulador.paso = PASOS_POR_SEGUNDO
    with pytest.raises(ViajeRechazado, match="reciente"):
        simulador.control.ir(DESTINO)


@pytest.mark.parametrize("casilla", CASILLAS_SALIDA)
@pytest.mark.parametrize("rumbo", RUMBOS_SALIDA)
def test_deposito_con_ruido_retardo_ocultacion_y_salida(casilla, rumbo):
    inicio = Postura(*malla_vista.centro_casilla(MALLA, casilla), rumbo)
    simulador = Simulador(inicio, caja=CAJA)
    simulador.control.ir("Depósito")
    tramos = _comprobar_recorrido(simulador)
    assert tramos == [
        modulo_viaje.APROXIMACION,
        modulo_viaje.GIRO,
        modulo_viaje.ENTRADA,
    ]
    assert simulador.ocultaciones > 0
    _comprobar_centrado(simulador)
    simulador.control.ir("11g")
    assert simulador.control.estado()["destino"] == "G11"
    assert _comprobar_recorrido(simulador) == [modulo_viaje.SALIDA, modulo_viaje.MARCHA]
    assert _distancia_real(simulador, CENTRO) <= 3


@pytest.mark.parametrize("casilla", ["L7", " 7l "])
def test_casilla_del_cartel_lleva_al_centro_medido(casilla):
    simulador = Simulador(caja=CAJA)
    simulador.control.ir(casilla)
    assert simulador.control.estado()["destino"] == "Depósito"
    assert simulador.terminar() == "Destino alcanzado."
    assert _distancia_real(simulador, CENTRO_CAJA) <= 3
    assert _distancia_real(simulador, malla_vista.centro_casilla(MALLA, "L7")) > 3


def test_recalibrar_encima_olvida_la_caja():
    simulador = Simulador(caja=CAJA)
    simulador.control.ir("Depósito")
    assert simulador.terminar() == "Destino alcanzado."
    simulador.malla = replace(MALLA)
    simulador.avanzar(2 * RETRASO_S)
    with pytest.raises(ViajeRechazado, match="No se conoce.*ArUco 4"):
        simulador.control.ir("Depósito")
    assert simulador.orden == PARADA


def test_ya_colocado_confirma_sin_mover():
    robot = Postura(*CENTRO_CAJA, RUMBO_CAJA)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    for indice in range(1, modulo_viaje.LECTURAS_LLEGADA + 1):
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO
        )
        control._paso(control._viaje)
        assert control.estado()["activo"] == (indice < modulo_viaje.LECTURAS_LLEGADA)
    assert control.estado()["mensaje"] == "Destino alcanzado."
    assert all(llamada.args == PARADA for llamada in motor.mover_base.call_args_list)


def test_mal_orientado_encima_sale_antes_de_girar():
    lectura = LecturaNavegacion(0, MALLA, Postura(*CENTRO_CAJA, 90), CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    assert control.estado()["mensaje"] == modulo_viaje.SALIDA
    tripode.lectura_navegacion.return_value = replace(lectura, instante=0.1)
    assert control._paso(control._viaje)
    avance, lateral, giro = motor.mover_base.call_args.args
    assert giro == 0 and math.hypot(avance, lateral) > 0


@pytest.mark.parametrize("destino", ["Depósito", DESTINO])
def test_caja_movida_se_compara_con_la_salida(destino):
    lectura = LecturaNavegacion(0, MALLA, INICIO, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir(destino)
    viaje = control._viaje
    for indice, desplazamiento in enumerate((0, 5, 6, 6, 6), start=1):
        caja = replace(CAJA, x=CAJA.x - desplazamiento)
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO, caja=caja
        )
        assert control._paso(viaje) == (indice < 5)
        if desplazamiento > 5:
            motor.mover_base.assert_called_with(*PARADA)
            assert control._paso(viaje) == (indice < 5)
    assert "posición de la caja" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


def test_mover_la_caja_durante_una_perdida_del_robot_cancela():
    simulador = Simulador(caja=CAJA)
    simulador.control.ir("Depósito")
    simulador.avanzar(1)
    simulador.visible = False
    simulador.caja = replace(CAJA, x=CAJA.x - 8)
    simulador.avanzar(3 * RETRASO_S)
    assert not simulador.control.estado()["activo"]
    assert "posición de la caja" in simulador.control.estado()["mensaje"]
    assert simulador.orden == PARADA


@pytest.mark.parametrize("dudosa", [True, False])
def test_perder_la_caja_lejos_cancela(dudosa):
    lectura = LecturaNavegacion(0, MALLA, INICIO, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    limite = (
        3 if dudosa else round(modulo_viaje.PERDIDA_MAXIMA_S * IMAGENES_POR_SEGUNDO)
    )
    for indice in range(1, limite + 1):
        tripode.lectura_navegacion.return_value = replace(
            lectura,
            instante=indice / IMAGENES_POR_SEGUNDO,
            caja=None,
            caja_dudosa=dudosa,
        )
        assert control._paso(control._viaje) == (indice < limite)
        motor.mover_base.assert_called_with(*PARADA)
    assert "ArUco 4" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


def test_en_l_rodea_el_aruco_4():
    simulador = Simulador(Postura(119, 35, 0), caja=CAJA)
    simulador.control.ir("J11")
    assert _comprobar_recorrido(simulador) == [modulo_viaje.CODO, modulo_viaje.MARCHA]
    assert _distancia_real(simulador, (95, 105)) <= 3


@pytest.mark.parametrize(
    "caja,codo",
    [
        (Postura(54, 75, 0), (105, 25)),
        (Postura(75, 54, 0), (25, 105)),
    ],
)
def test_dos_rutas_en_l_prefiere_la_de_mayor_margen(caja, codo):
    lectura = LecturaNavegacion(0, MALLA, Postura(25, 25, 0), caja)
    control, _, _ = _control_manual(lectura)
    control.ir("K11")
    assert control._viaje.tramo.centro == codo


def test_aproximacion_al_deposito_en_l():
    simulador = Simulador(Postura(100, 100, 0), caja=Postura(65, 65, 90))
    simulador.control.ir("Depósito")
    assert simulador.control.estado()["mensaje"] == modulo_viaje.CODO
    assert simulador.terminar() == "Destino alcanzado."
    assert _distancia_real(simulador, (65, 65)) <= 3


@pytest.mark.parametrize(
    "caja, motivo",
    [
        (Postura(12, 72, 90), "malla"),
        (Postura(125, 10, 90), "ArUco 2"),
        (Postura(37, 9, 90), "ArUco 3"),
    ],
)
def test_rechaza_deposito_sin_recorrido_seguro(caja, motivo):
    control, motor, _ = _control_manual(LecturaNavegacion(0, MALLA, INICIO, caja))
    with pytest.raises(ViajeRechazado, match=motivo):
        control.ir("Depósito")
    motor.mover_base.assert_not_called()


def test_giro_atascado_no_alarga_plazo_por_mejorar_solo_cuatro_grados():
    lectura = LecturaNavegacion(0, MALLA, ESPERA, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    intervalo = 0.25
    pasos = round(modulo_viaje.PLAZO_PROGRESO_S / intervalo)
    for indice in range(1, pasos + modulo_viaje.LECTURAS_LLEGADA + 1):
        robot = (
            ESPERA
            if indice <= modulo_viaje.LECTURAS_LLEGADA
            else replace(ESPERA, angulo=86)
        )
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice * intervalo, robot=robot
        )
        control._paso(control._viaje)
        assert control.estado()["activo"] == (
            indice < pasos + modulo_viaje.LECTURAS_LLEGADA
        )
    assert "progreso" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize(
    "desvio,motivo", [((0, 11), "deriva"), ((12, 0), "ArUco 4"), ((8, 0), "ArUco 4")]
)
def test_cancela_deriva_en_giro(desvio, motivo):
    simulador = Simulador(ESPERA, caja=CAJA)
    simulador.control.ir("Depósito")
    simulador.hasta_tramo(modulo_viaje.GIRO)
    simulador.robot = replace(ESPERA, x=ESPERA.x + desvio[0], y=ESPERA.y + desvio[1])
    assert motivo in simulador.terminar()
    assert simulador.orden == PARADA


def test_espera_y_giro_exigen_tres_lecturas_nuevas_cada_uno():
    robot = replace(ESPERA, angulo=RUMBO_CAJA + 3)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    tramos = [modulo_viaje.APROXIMACION, modulo_viaje.GIRO, modulo_viaje.ENTRADA]
    for indice in range(2 * modulo_viaje.LECTURAS_LLEGADA + 1):
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO
        )
        control._paso(control._viaje)
        control._paso(control._viaje)
        assert (
            control.estado()["mensaje"]
            == tramos[indice // modulo_viaje.LECTURAS_LLEGADA]
        )
    assert all(llamada.args == PARADA for llamada in motor.mover_base.call_args_list)


@pytest.mark.parametrize(
    "tramo",
    [
        modulo_viaje.APROXIMACION,
        modulo_viaje.GIRO,
        modulo_viaje.ENTRADA,
        modulo_viaje.SALIDA,
        modulo_viaje.CODO,
        modulo_viaje.MARCHA,
    ],
)
def test_parar_en_cada_tramo(tramo):
    inicio = (
        Postura(119, 35, 90)
        if tramo == modulo_viaje.CODO
        else replace(INICIO, angulo=90)
    )
    simulador = Simulador(inicio, caja=CAJA)
    simulador.control.ir("J11" if tramo == modulo_viaje.CODO else "Depósito")
    if tramo in (modulo_viaje.SALIDA, modulo_viaje.MARCHA):
        assert simulador.terminar() == "Destino alcanzado."
        simulador.control.ir(DESTINO)
    simulador.hasta_tramo(tramo)
    simulador.avanzar(2 * RETRASO_S)
    assert simulador.orden != PARADA
    viaje = simulador.control._viaje
    simulador.control.cancelar()
    assert simulador.orden == PARADA and not simulador.control.estado()["activo"]
    assert not simulador.control._paso(viaje)
    assert simulador.orden == PARADA


def test_entrada_promedia_el_centro_sin_perder_la_referencia_de_salida():
    robot = replace(ESPERA, angulo=RUMBO_CAJA)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    viaje = control._viaje
    for indice, desvio in enumerate([0, 0, 0, 0.1, 0.3, 0.5], start=1):
        caja = replace(CAJA, x=CAJA.x + desvio)
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO, caja=caja
        )
        assert control._paso(viaje)
    assert control.estado()["mensaje"] == modulo_viaje.ENTRADA
    assert viaje.tramo.centro == pytest.approx((CAJA.x + 0.3, CAJA.y))
    for indice in range(7, 10):
        tripode.lectura_navegacion.return_value = replace(
            lectura,
            instante=indice / IMAGENES_POR_SEGUNDO,
            caja=replace(CAJA, x=CAJA.x + 5.1),
        )
        assert control._paso(viaje) == (indice < 9)
    assert "posición de la caja" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


def test_sobrepasar_deposito_hacia_la_caja_cancela():
    robot = Postura(*CENTRO_CAJA, RUMBO_CAJA)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    tripode.lectura_navegacion.return_value = replace(
        lectura, instante=0.1, robot=replace(robot, x=CAJA.x + 4.1)
    )
    assert not control._paso(control._viaje)
    assert "sobrepasó" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


def test_codo_de_la_l_exige_tres_lecturas_nuevas():
    robot = Postura(25, 25, 0)
    lectura = LecturaNavegacion(0, MALLA, robot, Postura(54, 75, 0))
    control, motor, tripode = _control_manual(lectura)
    control.ir("K11")
    posiciones = [*range(35, 105, 10), 105, 105, 105]
    for indice, posicion in enumerate(posiciones, start=1):
        tripode.lectura_navegacion.return_value = replace(
            lectura,
            instante=indice / IMAGENES_POR_SEGUNDO,
            robot=replace(robot, x=posicion),
        )
        assert control._paso(control._viaje)
        assert control._paso(control._viaje)
        esperado = (
            modulo_viaje.CODO if indice < len(posiciones) else modulo_viaje.MARCHA
        )
        assert control.estado()["mensaje"] == esperado
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize("destino", ["Depósito", DESTINO])
@pytest.mark.parametrize("fallo", ["ausente", "dudosa", "desplazada"])
def test_parpadeos_cada_25_imagenes(destino, fallo):
    simulador = Simulador(caja=CAJA)
    capturar = simulador._captura
    fallos = []

    def parpadear(instante):
        lectura = capturar(instante)
        if lectura.caja is None or round(instante * IMAGENES_POR_SEGUNDO) % 25:
            return lectura
        fallos.append(lectura.instante)
        if fallo == "desplazada":
            return replace(lectura, caja=replace(CAJA, y=CAJA.y + 8))
        return replace(lectura, caja=None, caja_dudosa=fallo == "dudosa")

    simulador._captura = parpadear
    simulador.control.ir(destino)
    assert simulador.terminar() == "Destino alcanzado."
    assert len(fallos) >= 3


def test_sin_caja_en_casilla_conserva_obstaculo_y_no_frena():
    simulador = Simulador(caja=CAJA)
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    simulador.caja = None
    simulador.avanzar(2 * RETRASO_S)
    obstaculos = simulador.control._viaje.ruta.obstaculos
    ultima = obstaculos[4]
    simulador.avanzar(modulo_viaje.PERDIDA_MAXIMA_S)
    assert obstaculos[4] == ultima
    assert simulador.orden != PARADA
    assert simulador.terminar() == "Destino alcanzado."


def test_margen_de_18_1_cm_tolera_ruido():
    caja = Postura(83.1, 80, 90)
    simulador = Simulador(Postura(65, 45, 0), caja=caja)
    simulador.lectura = replace(simulador.lectura, caja=caja, robot=simulador.robot)
    simulador.control.ir(DESTINO)
    assert simulador.control.estado()["mensaje"] == modulo_viaje.MARCHA
    assert simulador.terminar() == "Destino alcanzado."


@pytest.mark.parametrize("destino", ["Depósito", "L7"])
@pytest.mark.parametrize("dudosa", [True, False])
def test_orden_durante_parpadeo_usa_ultima_caja(destino, dudosa):
    simulador = Simulador(caja=CAJA)
    simulador.lectura = simulador.memoria.actualizar(
        replace(simulador.lectura, instante=-0.1, caja=None, caja_dudosa=dudosa)
    )
    simulador.control.ir(destino)
    assert simulador.control.estado()["destino"] == "Depósito"
    assert simulador.orden == PARADA
    assert simulador.terminar() == "Destino alcanzado."


@pytest.mark.parametrize("destino", ["Depósito", DESTINO])
@pytest.mark.parametrize("fallo", ["ausente", "dudosa", "desplazada"])
def test_frena_segun_el_tipo_de_parpadeo_y_reanuda(destino, fallo):
    lectura = LecturaNavegacion(0, MALLA, INICIO, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir(destino)
    caja = replace(CAJA, x=CAJA.x - 6) if fallo == "desplazada" else None
    parpadeo = replace(lectura, caja=caja, caja_dudosa=fallo == "dudosa")
    debe_frenar = destino == "Depósito" or fallo != "ausente"
    for indice, actual in enumerate(
        [lectura, parpadeo, parpadeo, lectura, parpadeo, lectura], start=1
    ):
        tripode.lectura_navegacion.return_value = replace(
            actual, instante=indice / IMAGENES_POR_SEGUNDO
        )
        for _ in range(3):
            assert control._paso(control._viaje)
            frenado = motor.mover_base.call_args.args == PARADA
            assert frenado == (actual is parpadeo and debe_frenar)


@pytest.mark.parametrize("margen", [15.1, 14.9])
def test_vigilancia_del_recorrido_a_15_cm(margen):
    robot = Postura(65, 45, 0)
    caja = Postura(83.1, 80, 90)
    lectura = LecturaNavegacion(0, MALLA, robot, caja)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    desplazada = replace(caja, x=robot.x + margen)
    tripode.lectura_navegacion.return_value = replace(
        lectura, instante=0.1, caja=desplazada
    )
    assert control._paso(control._viaje) == (margen >= 15)
    assert (motor.mover_base.call_args.args == PARADA) == (margen < 15)


def test_giro_no_termina_con_cuatro_grados_y_medio():
    robot = replace(ESPERA, angulo=RUMBO_CAJA + 4.5)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    for indice in range(1, 2 * modulo_viaje.LECTURAS_LLEGADA + 1):
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=indice / IMAGENES_POR_SEGUNDO
        )
        assert control._paso(control._viaje)
    assert control.estado()["mensaje"] == modulo_viaje.GIRO
    avance, lateral, giro = motor.mover_base.call_args.args
    assert avance == lateral == 0 and giro < 0


@pytest.mark.parametrize("deriva", [0.07, 0.3])
def test_entrada_con_deriva_angular_llega_centrada(deriva):
    inicio = replace(ESPERA, angulo=RUMBO_CAJA + 4.5)
    simulador = Simulador(inicio, caja=CAJA)
    simulador.control.ir("Depósito")
    simulador.hasta_tramo(modulo_viaje.ENTRADA)
    simulador.deriva_angular_por_cm = deriva
    assert simulador.terminar() == "Destino alcanzado."
    _comprobar_centrado(simulador)


@pytest.mark.parametrize(
    "error, gira", [(9, True), (-9, True), (11, False), (-11, False)]
)
def test_sobre_la_hoja_solo_retoca_el_rumbo(error, gira):
    robot = Postura(*CENTRO_CAJA, RUMBO_CAJA)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    viaje = modulo_viaje.Viaje(lectura, modulo_viaje.Llegada("Depósito"), 0)
    giro = viaje._orden_tramo(replace(robot, angulo=RUMBO_CAJA + error))[2]
    assert (giro * error < 0) if gira else giro == 0


@pytest.mark.parametrize("falta, mensaje", [(2, "Destino alcanzado."), (6, "progreso")])
def test_si_las_ruedas_no_afinan_vale_la_llegada_de_antes(falta, mensaje):
    simulador = Simulador(replace(ESPERA, angulo=RUMBO_CAJA), caja=CAJA)
    simulador.control.ir("Depósito")
    simulador.hasta_tramo(modulo_viaje.ENTRADA)
    while _distancia_real(simulador, CENTRO_CAJA) > falta:
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
    simulador.traccion = simulador.traccion_giro = 0
    assert mensaje in simulador.terminar()


@pytest.mark.parametrize("lateral", [-8, 8])
def test_retrocede_con_desvio_lateral_en_el_pasillo(lateral):
    caja = Postura(90, 70, 90)
    robot = Postura(90, 70 + lateral, 0)
    lectura = LecturaNavegacion(0, MALLA, robot, caja)
    control, motor, tripode = _control_manual(lectura)
    control.ir(DESTINO)
    assert control.estado()["mensaje"] == modulo_viaje.SALIDA
    tripode.lectura_navegacion.return_value = replace(lectura, instante=0.1)
    assert control._paso(control._viaje)
    avance, _, giro = motor.mover_base.call_args.args
    assert avance < 0 and giro == 0


def test_salida_a_17_cm_de_lado_se_aleja_hasta_g11():
    simulador = Simulador(Postura(90, 87, 0), caja=Postura(90, 70, 90))
    simulador.control.ir(DESTINO)
    assert simulador.control.estado()["mensaje"] == modulo_viaje.MARCHA
    simulador.avanzar(1)
    assert simulador.robot.x < 90 and simulador.robot.y > 87
    assert simulador.terminar() == "Destino alcanzado."
    assert _distancia_real(simulador, CENTRO) <= 3


@pytest.mark.parametrize("destino", ["L9", "J6"])
def test_salida_lateral_rechaza_avanzar_hacia_caja_o_cruzar_hoja(destino):
    caja = Postura(90, 70, 90)
    robot = Postura(90, 80, 0)
    control, motor, _ = _control_manual(LecturaNavegacion(0, MALLA, robot, caja))
    with pytest.raises(ViajeRechazado, match="ArUco 4"):
        control.ir(destino)
    motor.mover_base.assert_not_called()


@pytest.mark.parametrize("alcance", [25, 40])
def test_ocultacion_oblicua_al_aproximarse_y_girar(alcance):
    simulador = Simulador(replace(INICIO, angulo=90), caja=CAJA)
    simulador.alcance_ocultacion = alcance
    simulador.control.ir("Depósito")
    simulador.hasta_tramo(modulo_viaje.GIRO)
    if alcance > modulo_viaje.ESPERA_CM:
        assert simulador.ocultaciones > 0
    simulador.hasta_tramo(modulo_viaje.ENTRADA)
    simulador.avanzar(1)
    assert simulador.ocultaciones > 0
    assert simulador.terminar() == "Destino alcanzado."
    assert _distancia_real(simulador, CENTRO_CAJA) <= 3
    simulador.control.ir(DESTINO)
    assert simulador.terminar() == "Destino alcanzado."


@pytest.mark.parametrize("distancia", [45, 45.1])
def test_sin_otra_deteccion_usa_solo_la_caja_confirmada_a_45_cm(distancia):
    robot = Postura(CAJA.x - distancia, CAJA.y, 0)
    lectura = LecturaNavegacion(0, MALLA, robot, CAJA)
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    tripode.lectura_navegacion.return_value = replace(lectura, caja=None, instante=0.1)
    assert control._paso(control._viaje)
    assert (motor.mover_base.call_args.args == PARADA) == (distancia > 45)


def test_aparece_caja_fuera_de_la_ruta_y_llega_sin_frenar():
    simulador = Simulador()
    simulador.control.ir(DESTINO)
    simulador.avanzar(1)
    simulador.caja = CAJA
    simulador.avanzar(2 * RETRASO_S)
    assert simulador.orden != PARADA
    assert 4 in simulador.control._viaje.ruta.obstaculos
    assert simulador.terminar() == "Destino alcanzado."


def test_aparece_caja_en_el_segundo_tramo_de_la_l_cancela_al_instante():
    calculada = replace(MALLA, centros={**MALLA.centros, 3: (65, 65)})
    lectura = LecturaNavegacion(0, calculada, Postura(25, 25, 0))
    control, motor, tripode = _control_manual(lectura)
    control.ir("K11")
    assert control.estado()["mensaje"] == modulo_viaje.CODO
    x, y = control._viaje.tramo.centro
    caja = Postura((x + 105) / 2, (y + 105) / 2, 90)
    tripode.lectura_navegacion.return_value = replace(lectura, instante=0.1, caja=caja)
    assert not control._paso(control._viaje)
    assert "ArUco 4" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize(
    "posiciones,cancela",
    [
        ((97, 97, 101.2), True),
        ((103, 103, 104.9), False),
        ((100, 96, 101.2), True),
    ],
)
def test_sobrepaso_respecto_al_objetivo_promediado_y_al_ultimo_centro(
    posiciones, cancela
):
    centro, medido, final = posiciones
    robot = Postura(75, 70, 0)
    lectura = LecturaNavegacion(0, MALLA, robot, Postura(100, 70, 90))
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    viaje = control._viaje
    for indice, posicion in enumerate([75] * 6 + [88, 98, final], start=1):
        caja = replace(lectura.caja, x=centro if indice <= 6 else medido)
        tripode.lectura_navegacion.return_value = replace(
            lectura,
            instante=indice / IMAGENES_POR_SEGUNDO,
            caja=caja,
            robot=replace(robot, x=posicion),
        )
        assert control._paso(viaje) == (indice < 9 or not cancela)
    assert ("sobrepasó" in control.estado()["mensaje"]) == cancela
    if cancela:
        motor.mover_base.assert_called_with(*PARADA)


def test_abandonar_zona_exige_haber_iniciado_ese_tramo_dentro():
    cerca = Postura(10, 10, 0)
    tramo = modulo_viaje.Tramo(modulo_viaje.MARCHA, CENTRO, 0)
    ruta = modulo_viaje._Ruta(LecturaNavegacion(0, MALLA, cerca))
    with pytest.raises(ViajeRechazado, match="ArUco 3"):
        ruta.validar_tramo((10, 10), tramo, inicio_tramo=(30, 30))
    otra = modulo_viaje._Ruta(LecturaNavegacion(0, MALLA, INICIO))
    otra.validar_tramo((10, 10), tramo, inicio_tramo=(10, 10))


def test_no_avanza_si_el_objetivo_supera_el_margen_de_la_ultima_medida():
    lectura = LecturaNavegacion(0, MALLA, Postura(75, 70, 0), Postura(100, 70, 90))
    control, motor, tripode = _control_manual(lectura)
    control.ir("Depósito")
    viaje = control._viaje
    for indice, centro in enumerate([103] * 6 + [97], start=1):
        tripode.lectura_navegacion.return_value = replace(
            lectura,
            instante=indice / IMAGENES_POR_SEGUNDO,
            caja=replace(lectura.caja, x=centro),
        )
        assert control._paso(viaje) == (indice < 7)
    assert "objetivo" in control.estado()["mensaje"]
    assert all(llamada.args == PARADA for llamada in motor.mover_base.call_args_list)


@pytest.mark.parametrize("caja_x", [118.5, 119.9, 120.2, 121.5])
def test_casillas_a_ambos_lados_de_la_raya_son_deposito(caja_x):
    lectura = LecturaNavegacion(0, MALLA, INICIO, Postura(caja_x, 69.6, 88))
    for casilla, destino in (("L7", "Depósito"), ("M7", "Depósito"), ("J7", "J7")):
        control, _, _ = _control_manual(lectura)
        control.ir(casilla)
        assert control.estado()["destino"] == destino


def test_deposito_centrado_en_su_casilla_no_incluye_las_vecinas():
    lectura = LecturaNavegacion(0, MALLA, INICIO, Postura(115, 65, 88))
    control, _, _ = _control_manual(lectura)
    control.ir("L7")
    assert control.estado()["destino"] == "Depósito"
    for vecina in ("K7", "M7", "L6", "L8"):
        control, _, _ = _control_manual(lectura)
        with pytest.raises(ViajeRechazado):
            control.ir(vecina)


@pytest.mark.parametrize("grados", [-180, -90, -5, 5, 90, 180])
def test_giro_sin_caja_junto_al_aruco_del_suelo_con_ruido_y_retardo(grados):
    simulador = Simulador(JUNTO_AL_ARUCO_SUELO)
    control = simulador.control
    sentido = "derecha" if grados < 0 else "izquierda"
    destino = f"Girar {abs(grados)}° a la {sentido}"
    assert modulo_viaje.nombre_giro(grados) == destino
    control.girar(grados)
    estado = {
        "activo": True,
        "destino": destino,
        "casilla": None,
        "distancia_cm": None,
        "mensaje": modulo_viaje.GIRO,
        "velocidad_maxima_cm_s": modulo_viaje.VELOCIDAD_BASE_CM_S,
        "paso": 1,
        "pasos": 1,
        "recogida": None,
        "puede_agarrar": False,
    }
    assert control.estado() == estado
    while control.estado()["activo"]:
        assert simulador.reloj() < LIMITE_SIMULACION_S
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
        avance, lateral, giro = simulador.orden
        assert avance == lateral == 0
        assert giro * grados >= 0
    assert control.estado() == dict(
        estado, activo=False, mensaje=GIRO_COMPLETADO, paso=0, pasos=0
    )
    assert simulador.orden == PARADA
    assert abs(simulador.robot.angulo - grados) <= modulo_viaje.TOLERANCIA_GIRO_GRADOS


@pytest.mark.parametrize("sentido", [-1, 1])
def test_media_vuelta_con_ruido_inicial_cruce_y_sobrepaso(sentido):
    rumbo = sentido * (MEDIA_VUELTA - RUIDO_GRADOS)
    robot = replace(INICIO, angulo=-rumbo)
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, robot, CAJA))
    control.girar(sentido * MEDIA_VUELTA)
    assert _leer_rumbo(control, tripode, rumbo)
    motor.mover_base.assert_called_with(*PARADA)
    assert _leer_rumbo(control, tripode, sentido * MEDIA_VUELTA)
    assert motor.mover_base.call_args.args[2] * sentido > 0
    assert _recorrer_giro(control, tripode, sentido * MEDIA_VUELTA)
    for llamada in motor.mover_base.call_args_list:
        avance, lateral, giro = llamada.args
        assert avance == lateral == 0 and giro * sentido >= 0
    motor.mover_base.assert_called_with(*PARADA)
    exceso = modulo_viaje.TOLERANCIA_GIRO_GRADOS + 1
    assert _recorrer_giro(control, tripode, sentido * exceso)
    avance, lateral, giro = motor.mover_base.call_args.args
    assert avance == lateral == 0 and giro * sentido < 0
    limite = sentido * modulo_viaje.TOLERANCIA_GIRO_GRADOS
    assert _leer_rumbo(control, tripode, limite)
    for indice in range(modulo_viaje.LECTURAS_LLEGADA):
        motor.mover_base.reset_mock()
        sigue = _leer_rumbo(control, tripode, limite)
        assert sigue == (indice + 1 < modulo_viaje.LECTURAS_LLEGADA)
        motor.mover_base.assert_called_once_with(*PARADA)
    assert control.estado()["mensaje"] == GIRO_COMPLETADO


@pytest.mark.parametrize("grados", [-180, -90, -5, 5, 90, 180])
def test_giro_con_ruido_y_velocidad_del_tripode(grados):
    azar = random.Random(SEMILLA)
    inicio = replace(INICIO, angulo=_ruido_rumbo(azar))
    lectura = LecturaNavegacion(0, MALLA, inicio)
    control, motor, tripode = _control_manual(lectura)
    control.girar(grados)
    viaje = control._viaje
    angulo = 0.0
    capturas = deque([angulo] * RETRASO_IMAGENES)
    for paso in range(1, LIMITE_SIMULACION_S * FRECUENCIA_MEDIDA_HZ):
        capturas.append(angulo)
        medida = capturas.popleft() + _ruido_rumbo(azar)
        robot = replace(
            INICIO, angulo=math.remainder(medida, modulo_viaje.VUELTA_GRADOS)
        )
        tripode.lectura_navegacion.return_value = replace(
            lectura, instante=paso / FRECUENCIA_MEDIDA_HZ, robot=robot
        )
        if not control._paso(viaje):
            break
        assert viaje.saltos == 0
        giro = motor.mover_base.call_args.args[2] / modulo_viaje.GIRO_MAXIMO
        angulo += giro * VELOCIDAD_MEDIDA_GRADOS_S / FRECUENCIA_MEDIDA_HZ
    assert control.estado()["mensaje"] == GIRO_COMPLETADO
    assert abs(angulo - grados) <= modulo_viaje.TOLERANCIA_GIRO_GRADOS
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize("sentido", [-1, 1])
@pytest.mark.parametrize("error", [-PICO_BAJO_MARGEN_GRADOS, PICO_BAJO_MARGEN_GRADOS])
def test_error_aislado_bajo_el_margen_no_desvia_el_giro_minimo(sentido, error):
    inicio = replace(INICIO, angulo=error)
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, inicio))
    grados = sentido * modulo_viaje.GIRO_MINIMO_GRADOS
    control.girar(grados)
    _confirmar_rumbo(control, tripode)
    assert control._viaje.giro.pendiente == grados
    assert motor.mover_base.call_args.args[2] * sentido > 0
    ruido_opuesto = -math.copysign(modulo_viaje.TOLERANCIA_GIRO_GRADOS, error)
    for rumbo in (error, ruido_opuesto, INICIO.angulo, INICIO.angulo):
        assert _leer_rumbo(control, tripode, rumbo)
        assert control._viaje.saltos == 0
        assert control._viaje.giro.pendiente == grados
        assert motor.mover_base.call_args.args[2] * sentido > 0
    assert _recorrer_giro(control, tripode, grados)
    _confirmar_llegada_giro(control, tripode, grados)
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize("sentido", [-1, 1])
@pytest.mark.parametrize("avance", [0, 45])
def test_giro_en_sentido_contrario_cancela(sentido, avance):
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    control.girar(sentido * MEDIA_VUELTA)
    _confirmar_rumbo(control, tripode)
    assert _recorrer_giro(control, tripode, sentido * avance)
    assert motor.mover_base.call_args.args[2] * sentido > 0
    retroceso = modulo_viaje.RETROCESO_GIRO_MAXIMO_GRADOS + 1
    assert not _recorrer_giro(control, tripode, -sentido * retroceso)
    assert "sentido contrario" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize("salto", SALTOS_RUMBO)
@pytest.mark.parametrize("grados", SALTOS_RUMBO)
def test_giro_no_arranca_si_el_rumbo_inicial_no_se_confirma(salto, grados):
    inicio = replace(INICIO, angulo=salto)
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, inicio))
    control.girar(grados)
    viaje = control._viaje
    for indice in range(modulo_viaje.SALTOS_CONSECUTIVOS):
        sigue = _leer_rumbo(control, tripode, INICIO.angulo)
        assert sigue == (indice + 1 < modulo_viaje.SALTOS_CONSECUTIVOS)
        assert viaje.giro.pendiente == grados
    assert "saltos de rumbo" in control.estado()["mensaje"]
    assert all(llamada.args == PARADA for llamada in motor.mover_base.call_args_list)


@pytest.mark.parametrize("sentido", [-1, 1])
def test_giro_minimo_no_confunde_ruido_de_salida_con_movimiento(sentido):
    inicio = replace(INICIO, angulo=-sentido * 2 * RUIDO_GRADOS)
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, inicio))
    control.girar(sentido * modulo_viaje.GIRO_MINIMO_GRADOS)
    assert _leer_rumbo(control, tripode, MEDIA_VUELTA)
    motor.mover_base.assert_called_with(*PARADA)
    _confirmar_rumbo(control, tripode)
    for _ in range(modulo_viaje.LECTURAS_LLEGADA):
        assert _leer_rumbo(control, tripode, INICIO.angulo)
        assert motor.mover_base.call_args.args[2] * sentido > 0


@pytest.mark.parametrize("salto", SALTOS_RUMBO)
@pytest.mark.parametrize("grados", [GIRO_DERECHA, GIRO_IZQUIERDA])
def test_salto_de_rumbo_aislado_frena_y_recupera_el_giro(salto, grados):
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    control.girar(grados)
    viaje = control._viaje
    _confirmar_rumbo(control, tripode)
    assert _recorrer_giro(control, tripode, grados / 2)
    anterior, instante = viaje.anterior, viaje.ultima_valida
    assert _leer_rumbo(control, tripode, anterior.angulo + salto)
    motor.mover_base.assert_called_with(*PARADA)
    assert viaje.anterior == anterior and viaje.ultima_valida == instante
    assert viaje.giro.pendiente == grados / 2
    assert _leer_rumbo(control, tripode, anterior.angulo)
    assert motor.mover_base.call_args.args[2] * grados > 0
    assert _recorrer_giro(control, tripode, grados / 2)
    _confirmar_llegada_giro(control, tripode, grados)
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize(
    "grados, salto",
    [
        (GIRO_DERECHA, GIRO_DERECHA),
        (modulo_viaje.GIRO_MINIMO_GRADOS, MEDIA_VUELTA),
    ],
)
def test_giro_cancela_saltos_de_rumbo_seguidos_tras_arrancar(grados, salto):
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    control.girar(grados)
    _confirmar_rumbo(control, tripode)
    assert motor.mover_base.call_args.args[2] * grados > 0
    for indice in range(modulo_viaje.SALTOS_CONSECUTIVOS):
        motor.mover_base.reset_mock()
        sigue = _leer_rumbo(control, tripode, salto)
        assert sigue == (indice + 1 < modulo_viaje.SALTOS_CONSECUTIVOS)
        motor.mover_base.assert_called_once_with(*PARADA)
    assert "saltos de rumbo" in control.estado()["mensaje"]


@pytest.mark.parametrize("sentido", [-1, 1])
@pytest.mark.parametrize("ruido", [2 * RUIDO_GRADOS, PICO_BAJO_MARGEN_GRADOS])
def test_giro_tras_perdida_breve_admite_el_avance_desde_la_ultima_imagen_valida(
    sentido, ruido
):
    lectura = LecturaNavegacion(0, MALLA, INICIO)
    control, motor, tripode = _control_manual(lectura)
    control.girar(sentido * MEDIA_VUELTA)
    _confirmar_rumbo(control, tripode)
    instante = control._viaje.ultima_valida
    intervalo = modulo_viaje.PERDIDA_MAXIMA_S - navegacion.PERIODO_CONTROL_S
    tripode.lectura_navegacion.return_value = replace(
        lectura, instante=instante + intervalo / 2, robot=None
    )
    assert control._paso(control._viaje)
    motor.mover_base.assert_called_with(*PARADA)
    cambio = sentido * VELOCIDAD_MEDIDA_GRADOS_S * intervalo
    medida = cambio + sentido * ruido
    tripode.lectura_navegacion.return_value = replace(
        lectura, instante=instante + intervalo, robot=replace(INICIO, angulo=medida)
    )
    assert control._paso(control._viaje)
    assert motor.mover_base.call_args.args[2] * sentido > 0
    assert _leer_rumbo(control, tripode, cambio)
    assert control._viaje.giro.pendiente == pytest.approx(
        sentido * MEDIA_VUELTA - cambio
    )


@pytest.mark.parametrize("recordada", [False, True])
def test_rechaza_giro_junto_a_la_caja(recordada):
    caja = replace(CAJA, x=INICIO.x + modulo_viaje.SEPARACION_MINIMA_CM - 1, y=INICIO.y)
    lectura = LecturaNavegacion(0, MALLA, INICIO, caja, caja_recordada=recordada)
    control, motor, _ = _control_manual(lectura)
    with pytest.raises(ViajeRechazado, match="ArUco 4.*golpear la caja"):
        control.girar(GIRO_DERECHA)
    motor.mover_base.assert_not_called()
    control._lanzar.assert_not_called()


@pytest.mark.parametrize("conocida", [False, True])
def test_giro_frena_si_la_caja_entra_en_el_margen(conocida):
    caja = replace(CAJA, x=INICIO.x + modulo_viaje.SEPARACION_MINIMA_CM, y=INICIO.y)
    lectura = LecturaNavegacion(0, MALLA, INICIO, caja if conocida else None)
    control, motor, tripode = _control_manual(lectura)
    control.girar(GIRO_DERECHA)
    _confirmar_rumbo(control, tripode)
    assert motor.mover_base.call_args.args[2] < 0
    tripode.lectura_navegacion.return_value = replace(
        lectura, instante=RETRASO_S, caja=replace(caja, x=caja.x - 1)
    )
    assert not control._paso(control._viaje)
    assert "ArUco 4" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize("grados", [True, False, None, "90", 90.0, 0, 4, -4, 181, -181])
def test_giro_rechaza_grados_invalidos(grados):
    control, motor, _ = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    with pytest.raises(ViajeRechazado, match="grados"):
        control.girar(grados)
    motor.mover_base.assert_not_called()
    control._lanzar.assert_not_called()


def test_giro_exige_fase_disponible_y_ningun_viaje_en_curso():
    control, motor, _ = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    motor.estado.return_value = {"fase": "grabando"}
    with pytest.raises(ViajeRechazado, match="grabando"):
        control.girar(GIRO_DERECHA)
    motor.mover_base.assert_not_called()
    motor.estado.return_value = {"fase": "listo"}
    control.ir(DESTINO)
    with pytest.raises(ViajeRechazado, match="en curso"):
        control.girar(GIRO_IZQUIERDA)
    assert control.estado()["destino"] == DESTINO
    control._lanzar.assert_called_once()


def test_cancelar_giro_a_mitad_impide_ordenes_del_hilo_anterior():
    control, motor, tripode = _control_manual(LecturaNavegacion(0, MALLA, INICIO))
    control.girar(GIRO_IZQUIERDA)
    viaje = control._viaje
    control._lanzar.assert_called_once_with(viaje)
    _confirmar_rumbo(control, tripode)
    assert _recorrer_giro(control, tripode, GIRO_IZQUIERDA / 2)
    assert motor.mover_base.call_args.args[2] > 0
    with pytest.raises(ViajeRechazado, match="en curso"):
        control.ir(DESTINO)
    control.cancelar()
    assert not control.estado()["activo"]
    assert "operador" in control.estado()["mensaje"]
    motor.mover_base.assert_called_with(*PARADA)
    control.ir(DESTINO)
    motor.mover_base.reset_mock()
    assert not control._paso(viaje)
    motor.mover_base.assert_not_called()


@pytest.mark.parametrize("recupera", [False, True])
def test_giro_pausa_por_perdida_del_robot_y_reanuda_o_cancela(recupera):
    simulador = Simulador()
    simulador.control.girar(GIRO_DERECHA)
    simulador.avanzar(1)
    assert simulador.orden[2] < 0
    simulador.visible = False
    simulador.avanzar(2 * RETRASO_S)
    assert simulador.orden == PARADA
    assert simulador.control.estado()["activo"]
    assert modulo_viaje.PERDIDA_ROBOT in simulador.control.estado()["mensaje"]
    simulador.visible = recupera
    if recupera:
        assert simulador.terminar() == GIRO_COMPLETADO
        error = abs(simulador.robot.angulo - GIRO_DERECHA)
        assert error <= modulo_viaje.TOLERANCIA_GIRO_GRADOS
    else:
        assert modulo_viaje.PERDIDA_ROBOT in simulador.terminar()
    assert simulador.orden == PARADA


def _con_ruedas(inicio, escala=1.0, caja=None):
    simulador = Simulador(inicio, caja=caja)
    simulador.ruedas, simulador.escala_giro = Odometria(), escala
    simulador.avanzar(1)
    return simulador


def _error_rumbo(simulador, rumbo):
    return abs(math.remainder(simulador.robot.angulo - rumbo, 360))


def test_sin_contar_las_ruedas_se_quedaba_a_medio_giro():
    simulador = _con_ruedas(Postura(65, 65, 0))
    simulador.ruedas.estimar = Mock(return_value=None)
    simulador.control.girar(GIRO_DERECHA)
    assert modulo_viaje.PERDIDA_ROBOT in simulador.terminar()
    assert _error_rumbo(simulador, 270) > 30


@pytest.mark.parametrize("escala", [0.85, 1.0, 1.15])
@pytest.mark.parametrize("velocidad", [5, 10, 15])
@pytest.mark.parametrize("inicio, grados", [(0, -90), (180, 90), (-20, -90)])
def test_termina_el_giro_con_el_aruco_tapado(escala, velocidad, inicio, grados):
    simulador = _con_ruedas(Postura(65, 65, inicio), escala)
    simulador.control.fijar_velocidad(velocidad)
    simulador.control.girar(grados)
    assert simulador.terminar() == GIRO_COMPLETADO
    assert simulador.lectura.seguimiento.estimado
    assert _error_rumbo(simulador, inicio + grados) < 10


@pytest.mark.parametrize("escala", [0.85, 1.0, 1.15, 1.4])
@pytest.mark.parametrize("velocidad", [5, 10, 15])
@pytest.mark.parametrize("inicio, grados", [(0, 180), (0, -180), (-30, -150)])
def test_al_volver_a_ver_el_aruco_corrige_el_giro(escala, velocidad, inicio, grados):
    simulador = _con_ruedas(Postura(65, 65, inicio), escala)
    simulador.control.fijar_velocidad(velocidad)
    simulador.control.girar(grados)
    assert simulador.terminar() == GIRO_COMPLETADO
    assert not simulador.lectura.seguimiento.estimado
    assert (
        _error_rumbo(simulador, inicio + grados)
        <= modulo_viaje.TOLERANCIA_GIRO_GRADOS + 2
    )


def test_sigue_obedeciendo_despues_con_el_aruco_tapado():
    simulador = _con_ruedas(Postura(65, 65, 0), escala=1.15)
    simulador.control.girar(GIRO_DERECHA)
    simulador.avanzar(8)
    assert navegacion.A_CIEGAS in simulador.control.estado()["mensaje"]
    simulador.terminar()
    _ejecutar(simulador, {"accion": "mover", "hacia": "arriba", "cm": 20})
    assert _distancia_real(simulador, (65, 85)) < modulo_viaje.RADIO_LLEGADA_CM + 5
    _ejecutar(simulador, {"accion": "ir", "casilla": "D9", "rumbo": 90})
    assert not simulador.lectura.seguimiento.estimado
    _comprobar_postura(simulador, (35, 85), 90)


@pytest.mark.parametrize("escala", [0.85, 1.15])
def test_orientar_desde_tapado_termina_mirando_a_donde_se_pidio(escala):
    simulador = _con_ruedas(Postura(65, 65, 0), escala)
    simulador.control.girar(GIRO_DERECHA)
    simulador.terminar()
    _ejecutar(simulador, {"accion": "orientar", "rumbo": 90})
    assert _error_rumbo(simulador, 90) <= modulo_viaje.TOLERANCIA_GIRO_GRADOS + 2


@pytest.mark.parametrize("rumbo", [0, 270])
@pytest.mark.parametrize("empujon", [Postura(30, 0, 0), Postura(0, 0, 70)])
def test_si_lo_mueven_a_mano_se_cancela_se_vea_o_no(rumbo, empujon):
    simulador = _con_ruedas(Postura(65, 65, 0))
    simulador.control.girar(GIRO_DERECHA if rumbo else 5)
    simulador.terminar()
    simulador.control.ejecutar([{"accion": "ir", "casilla": "G11", "rumbo": 0}])
    simulador.avanzar(1)
    assert simulador.lectura.seguimiento.estimado == bool(rumbo)
    robot = simulador.robot
    simulador.robot = Postura(
        robot.x + empujon.x, robot.y, robot.angulo + empujon.angulo
    )
    assert "no está donde dicen las ruedas" in simulador.terminar()


@pytest.mark.parametrize("salto", [90, 180, -90])
def test_una_lectura_mala_suelta_no_cambia_el_viaje(salto):
    simulador = _con_ruedas(Postura(65, 65, 0))
    medir = simulador._medir

    def medir_mal(postura, error_rumbo=0):
        mala = salto if simulador.paso % (4 * PASOS_POR_IMAGEN) == 0 else 0
        return medir(postura, error_rumbo + mala)

    simulador._medir = medir_mal
    _ejecutar(simulador, {"accion": "ir", "casilla": "G11", "rumbo": 90})
    _comprobar_postura(simulador, CENTRO, 90)


def _parpadear(simulador):
    """Se ve una imagen de cada diez, mire donde mire."""
    ciclo = 10 * PASOS_POR_IMAGEN
    simulador._tapado = lambda: simulador.paso % ciclo >= PASOS_POR_IMAGEN


@pytest.mark.parametrize(
    "paso, traccion",
    [
        ({"accion": "ir", "casilla": "G11"}, {"traccion": 0}),
        ({"accion": "ir", "casilla": "G11"}, {"traccion": -0.3}),
        ({"accion": "ir", "casilla": "G7", "rumbo": 180}, {"traccion_giro": 0}),
        ({"accion": "girar", "grados": 120}, {"traccion_giro": 0}),
        ({"accion": "girar", "grados": 120}, {"traccion_giro": -1}),
    ],
)
def test_si_las_ruedas_patinan_se_cancela_aunque_parpadee(paso, traccion):
    simulador = _con_ruedas(Postura(65, 65, 0))
    simulador.control.ejecutar([paso])
    simulador.avanzar(1)
    _parpadear(simulador)
    for nombre, valor in traccion.items():
        setattr(simulador, nombre, valor)
    inicio = simulador.reloj()
    assert "cancelado" in simulador.terminar()
    assert simulador.reloj() - inicio < 2 * modulo_viaje.PLAZO_PROGRESO_S


def test_atascado_cerca_del_destino_no_va_y_viene_sin_fin():
    simulador = _con_ruedas(Postura(65, 65, 0))
    simulador.control.ejecutar([{"accion": "ir", "casilla": "G11", "rumbo": 180}])
    while simulador.robot.y < 99:
        simulador.avanzar(0.1)
    _parpadear(simulador)
    simulador.traccion = 0
    inicio = simulador.reloj()
    simulador.terminar()
    assert simulador.reloj() - inicio < 25


@pytest.mark.parametrize("segundos", [0.9, 1.2])
def test_sin_ruedas_y_sin_verse_no_se_cree_una_lectura_mala(segundos):
    simulador = _con_ruedas(Postura(65, 65, 0))
    simulador.control.girar(-180)
    simulador.avanzar(8)
    assert simulador.lectura.seguimiento.estimado
    simulador.ruedas.anotar = Mock()
    simulador.avanzar(segundos)
    assert simulador.lectura.robot is None
    mala = replace(simulador.lectura, robot=Postura(20, 30, 80))
    simulador.lectura = replace(mala, instante=simulador.reloj())
    simulador.control._paso(simulador.control._viaje)
    assert simulador.orden == PARADA
    assert "cancelado" in simulador.terminar()


@pytest.mark.parametrize("error", [-15, 15])
def test_una_lectura_torcida_al_reaparecer_no_cancela_el_giro(error):
    simulador = _con_ruedas(Postura(65, 65, 0))
    simulador.control.girar(-180)
    while not simulador.lectura.seguimiento.estimado:
        simulador.avanzar(0.1)
    simulador.avanzar(0.6)
    destapado, medir = simulador._tapado, simulador._medir
    simulador._tapado = lambda: False
    simulador._medir = lambda postura, *_: replace(
        medir(postura), angulo=postura.angulo + error
    )
    while simulador.lectura.seguimiento.estimado:
        simulador.avanzar(0.05)
    simulador._tapado, simulador._medir = destapado, medir
    assert simulador.terminar() == "Giro completado."


def test_corregir_antes_de_empezar_a_girar():
    robot = Postura(65, 65, 240)
    relativo = modulo_viaje.GiroRelativo(-90)
    relativo.corregir(30)
    assert relativo.pendiente == -90
    fijo = modulo_viaje.GiroHasta(robot, 0, "Mirar a la derecha")
    pendiente = fijo.pendiente
    fijo.corregir(30)
    assert fijo.pendiente == pendiente - 30


def test_a_ciegas_no_corre_ni_se_acerca_a_la_caja():
    simulador = _con_ruedas(Postura(85, 69, 260), caja=CAJA)
    simulador.ruedas.situar = Mock()
    seguimiento = Seguimiento(estimado=True)
    lectura = replace(simulador.lectura, robot=simulador.robot, seguimiento=seguimiento)
    simulador.ruedas.estimar = Mock(side_effect=lambda *_: simulador.robot)
    simulador.lectura = lectura
    simulador.control.fijar_velocidad(navegacion.VELOCIDAD_RAPIDA_CM_S)
    simulador.control.ejecutar([{"accion": "mover", "hacia": "derecha", "cm": 15}])
    assert modulo_viaje.PERDIDA_ROBOT in simulador.terminar()
    distancia = _distancia_real(simulador, CENTRO_CAJA)
    assert distancia > modulo_viaje.SEPARACION_RAPIDA_CM - 5


def _tapado_ante_la_caja(distancia, lateral=0.0):
    x = CAJA.x - distancia * EJE_CAJA[0] - lateral * EJE_CAJA[1]
    y = CAJA.y - distancia * EJE_CAJA[1] + lateral * EJE_CAJA[0]
    # Encima de la caja el trípode ya no la ve: la recuerda de cuando el robot llegaba.
    simulador = _con_ruedas(ESPERA, caja=CAJA)
    simulador.robot, simulador.ruedas = Postura(x, y, RUMBO_CAJA), Odometria()
    simulador.avanzar(1)
    simulador._tapado = lambda: True
    while not simulador.lectura.seguimiento.estimado:
        simulador.avanzar(0.1)
    return simulador


@pytest.mark.parametrize("distancia", [2, 8, 22, 27])
@pytest.mark.parametrize("destino", ["H7", "H3", "I10", "K3"])
def test_a_ciegas_sale_de_la_caja_sin_acercarse(distancia, destino):
    simulador = _tapado_ante_la_caja(distancia)
    simulador.control.ir(destino)
    cerca = math.inf
    while simulador.control.estado()["activo"]:
        simulador.avanzar(0.1)
        cerca = min(cerca, _distancia_real(simulador, CENTRO_CAJA))
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."
    assert cerca > distancia - modulo_viaje.RADIO_LLEGADA_CM - 1


def _comprobar_sin_giros_junto_a_la_caja(simulador):
    """A ciegas: ni gira a menos de 30 cm de la caja ni se le acerca más que al empezar."""
    antes = _distancia_real(simulador, CENTRO_CAJA)
    while simulador.control.estado()["activo"]:
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
        separacion = _distancia_real(simulador, CENTRO_CAJA)
        if not simulador.lectura.seguimiento.estimado:
            continue
        assert separacion > min(antes, modulo_viaje.SEPARACION_MINIMA_CM) - 1
        if separacion < modulo_viaje.SEPARACION_RAPIDA_CM - 1:
            assert simulador.orden[2] == 0


@pytest.mark.parametrize("distancia", [2, 12, 22])
@pytest.mark.parametrize(
    "paso",
    [
        {"accion": "ir", "casilla": "H7", "giro": 90},
        {"accion": "acercarse", "tamano": "2x4", "color": "verde"},
    ],
)
def test_a_ciegas_no_gira_hasta_estar_lejos_de_la_caja(distancia, paso):
    simulador = _tapado_ante_la_caja(distancia)
    centro = malla_vista.centro_casilla(MALLA, "H3")
    simulador.vistas = (PiezaSituada("2x4 verde", "H3", *centro, 1),)
    simulador.control.ejecutar([paso])
    _comprobar_sin_giros_junto_a_la_caja(simulador)
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."


@pytest.mark.parametrize("distancia", [2, 12, 22])
@pytest.mark.parametrize("casilla", ["L12", "K3", "G11"])
def test_tapado_de_cara_a_la_caja_llega_a_una_pieza_cercana(distancia, casilla):
    simulador = _tapado_ante_la_caja(distancia)
    # Al girarse, el brazo deja de tapar el ArUco.
    simulador._tapado = lambda: (
        abs(modulo_viaje._error_angular(simulador.robot, RUMBO_CAJA)) < 40
    )
    centro = malla_vista.centro_casilla(MALLA, casilla)
    simulador.vistas = (PiezaSituada("2x4 verde", casilla, *centro, 1),)
    simulador.control.ejecutar([{"accion": "acercarse", "color": "verde"}])
    _comprobar_sin_giros_junto_a_la_caja(simulador)
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."


@pytest.mark.parametrize(
    "caja, robot, tramos",
    [
        pytest.param((30, 69), (28, 69), ["SALIDA", "MARCHA", "GIRO"], id="borde"),
        pytest.param((30, 69), (9, 69), ["SALIDA", "MARCHA", "GIRO"], id="a-21-cm"),
        pytest.param((30, 69), (1, 69), ["MARCHA", "GIRO"], id="ya-fuera"),
        pytest.param((45, 5), (43, 5), ["SALIDA", "MARCHA", "GIRO"], id="aruco"),
        pytest.param(
            (60, 69), (58, 69), ["SALIDA", "GIRO", "MARCHA", "GIRO"], id="cabe"
        ),
    ],
)
def test_a_ciegas_si_no_cabe_la_salida_larga_usa_la_corta(caja, robot, tramos):
    lectura = LecturaNavegacion(
        0.0,
        MALLA,
        Postura(*robot, 0),
        Postura(*caja, 90),
        seguimiento=modulo_viaje.Seguimiento(estimado=True),
    )
    ruta = modulo_viaje._Ruta(lectura).hasta_punto(lectura.robot, (robot[0], 105), 90)
    sin_codo = [tramo for tramo in ruta if tramo.nombre != modulo_viaje.CODO]
    assert [tramo.nombre for tramo in sin_codo] == [
        getattr(modulo_viaje, nombre) for nombre in tramos
    ]


@pytest.mark.parametrize(
    "inicio, fin",
    [
        pytest.param((97, 69.8), (105, 85), id="se-arrima"),
        pytest.param((108, 88), (115, 95), id="hacia-el-plano-de-la-caja"),
        pytest.param((146, 80), (146, 58), id="por-detras"),
    ],
)
def test_a_ciegas_eso_no_es_apartarse_de_la_caja(inicio, fin):
    lectura = LecturaNavegacion(0.0, MALLA, Postura(*inicio, RUMBO_CAJA), CAJA)
    assert not modulo_viaje._Ruta(lectura).libra_la_caja(inicio, fin, 0)


@pytest.mark.parametrize(
    "ordenar",
    [
        lambda control: control.ir("Depósito"),
        lambda control: control.girar(GIRO_DERECHA),
    ],
)
def test_a_ciegas_junto_a_la_caja_ni_entra_ni_gira(ordenar):
    simulador = _tapado_ante_la_caja(22)
    with pytest.raises(ViajeRechazado, match="ver el ArUco"):
        ordenar(simulador.control)


@pytest.mark.parametrize("velocidad", [5, 10, 15])
def test_velocidad_acota_el_viaje_y_llega_igual(velocidad):
    simulador = Simulador(INICIO)
    control = simulador.control
    control.fijar_velocidad(velocidad)
    control.ir("G5")
    maxima = 0
    while control.estado()["activo"]:
        assert simulador.reloj() < LIMITE_SIMULACION_S
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
        maxima = max(maxima, math.hypot(*simulador.orden[:2]))
    assert control.estado()["mensaje"] == "Destino alcanzado."
    esperada = (
        modulo_viaje.VELOCIDAD_MAXIMA * velocidad / modulo_viaje.VELOCIDAD_BASE_CM_S
    )
    assert maxima == pytest.approx(esperada)


@pytest.mark.parametrize("velocidad", [5, 15])
def test_junto_a_la_caja_nunca_supera_la_velocidad_normal(velocidad):
    viaje = Mock(destino=modulo_viaje.DEPOSITO, marcha=velocidad / 10)
    assert modulo_viaje.Viaje._marcha_tramo(viaje) == min(1, velocidad / 10)


@pytest.mark.parametrize("distancia, limitada", [(17, True), (29, True), (31, False)])
def test_rapida_baja_a_normal_al_pasar_junto_a_la_caja(distancia, limitada):
    lectura = LecturaNavegacion(
        0, MALLA, Postura(90, 70 + distancia, 0), Postura(90, 70, 90)
    )
    viaje = modulo_viaje.Viaje(lectura, modulo_viaje.Llegada("G11"), 0)
    viaje.marcha = 1.5
    assert viaje.tramo.nombre != modulo_viaje.SALIDA
    assert viaje._marcha_tramo() == (1 if limitada else 1.5)


def test_velocidad_manual_y_fuera_de_rango():
    control, motor, _ = _control_manual(LecturaNavegacion(0, None, None))
    control.fijar_velocidad(15)
    control.movimiento_manual((1, 1, -1))
    avance, lateral, giro = motor.mover_base.call_args.args
    assert math.hypot(avance, lateral) == pytest.approx(1.5)
    assert giro == -1.5
    for velocidad in (0, 4, 16):
        with pytest.raises(ViajeRechazado):
            control.fijar_velocidad(velocidad)
    assert control.estado()["velocidad_maxima_cm_s"] == 15


def _ejecutar(simulador, *pasos):
    simulador.control.ejecutar(list(pasos))
    mensajes = []
    limite = simulador.reloj() + LIMITE_SIMULACION_S * len(pasos)
    while simulador.control.estado()["activo"]:
        assert simulador.reloj() < limite
        mensajes.append(simulador.control.estado()["destino"])
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
    return simulador.control.estado()["mensaje"], list(dict.fromkeys(mensajes))


def _comprobar_postura(simulador, punto, angulo, margen=1):
    assert _distancia_real(simulador, punto) <= modulo_viaje.RADIO_LLEGADA_CM + margen
    error = math.remainder(simulador.robot.angulo - angulo, 360)
    assert abs(error) <= modulo_viaje.TOLERANCIA_GIRO_GRADOS + 2


@pytest.mark.parametrize("rumbo", [0, 90, 180, 270])
def test_orientar_es_absoluto(rumbo):
    simulador = Simulador(Postura(65, 35, 30))
    assert _ejecutar(simulador, {"accion": "orientar", "rumbo": rumbo})[0] == (
        GIRO_COMPLETADO
    )
    _comprobar_postura(simulador, (65, 35), rumbo)


@pytest.mark.parametrize("extra, angulo", [({"giro": -90}, 0), ({"rumbo": 180}, 180)])
def test_ir_girando_llega_con_el_rumbo_pedido(extra, angulo):
    simulador = Simulador(Postura(65, 35, 90))
    _ejecutar(simulador, {"accion": "ir", "casilla": "H7", **extra})
    _comprobar_postura(simulador, (75, 65), angulo)


def test_plan_encadena_espera_y_vuelve():
    simulador = Simulador(Postura(65, 35, 90))
    inicio = simulador.reloj()
    mensaje, destinos = _ejecutar(
        simulador,
        {"accion": "velocidad", "cm_s": 15},
        {"accion": "ir", "casilla": "G8"},
        {"accion": "girar", "grados": 90},
        {"accion": "esperar", "segundos": 5},
        {"accion": "volver"},
    )
    assert mensaje == "Destino alcanzado."
    assert destinos == ["G8", "Girar 90° a la izquierda", "Esperar 5 s", "Volver"]
    assert simulador.reloj() - inicio > 5
    _comprobar_postura(simulador, (65, 35), 90)


def test_volver_deshace_el_ultimo_plan_e_inicio_va_al_primero():
    simulador = Simulador(Postura(65, 35, 90))
    _ejecutar(simulador, {"accion": "ir", "casilla": "G6"})
    _ejecutar(simulador, {"accion": "ir", "casilla": "G8"})
    _ejecutar(simulador, {"accion": "volver"})
    # Vuelve a donde paró de verdad, que ya estaba a unos 3 cm del centro.
    _comprobar_postura(simulador, (65, 55), 90, margen=4)
    _ejecutar(simulador, {"accion": "inicio"})
    _comprobar_postura(simulador, (65, 35), 90)
    _ejecutar(simulador, {"accion": "ir", "casilla": "G8"})
    simulador.control.ejecutar([{"accion": "guardar_inicio"}])
    assert not simulador.control.estado()["activo"]
    _ejecutar(simulador, {"accion": "ir", "casilla": "G5"})
    _ejecutar(simulador, {"accion": "inicio"})
    _comprobar_postura(simulador, (65, 75), 90, margen=4)


@pytest.mark.parametrize(
    "hacia, punto",
    [
        ("derecha", (85, 35)),
        ("izquierda", (45, 35)),
        ("arriba", (65, 55)),
        ("abajo", (65, 15)),
        ("arriba derecha", (79, 49)),
        ("delante", (45, 35)),
        ("atras", (85, 35)),
        ("tu derecha", (65, 55)),
        ("tu izquierda", (65, 15)),
    ],
)
def test_mover_distingue_la_pantalla_del_robot(hacia, punto):
    simulador = Simulador(Postura(65, 35, 180))
    _ejecutar(simulador, {"accion": "mover", "hacia": hacia, "cm": 20})
    _comprobar_postura(simulador, punto, 180)


def test_con_la_camara_al_otro_lado_la_pantalla_se_da_la_vuelta():
    simulador = Simulador(Postura(65, 55, 90))
    simulador.malla = _malla_real((50, 285, 134))
    simulador.avanzar(1)
    _ejecutar(simulador, {"accion": "mover", "hacia": "derecha", "cm": 20})
    _comprobar_postura(simulador, (45, 55), 90)
    _ejecutar(simulador, {"accion": "orientar", "hacia": "arriba"})
    _comprobar_postura(simulador, (45, 55), 270)


def test_mirar_a_una_casilla():
    simulador = Simulador(Postura(65, 35, 90))
    _ejecutar(simulador, {"accion": "mirar", "casilla": "K4"})
    _comprobar_postura(simulador, (65, 35), 0)


def test_cancelar_borra_los_pasos_que_faltan():
    simulador = Simulador(Postura(65, 35, 90))
    control = simulador.control
    control.ejecutar([{"accion": "ir", "casilla": "G8"}, {"accion": "volver"}])
    assert (control.estado()["paso"], control.estado()["pasos"]) == (1, 2)
    simulador.avanzar(1)
    control.cancelar()
    assert not control.estado()["activo"]
    assert simulador.orden == PARADA
    assert not control._pasos


def test_un_paso_imposible_detiene_el_plan():
    simulador = Simulador(Postura(65, 35, 90))
    mensaje, _ = _ejecutar(
        simulador,
        {"accion": "ir", "casilla": "G5"},
        {"accion": "mover", "hacia": "abajo", "cm": 100},
        {"accion": "ir", "casilla": "G8"},
    )
    assert "sale de la malla" in mensaje
    assert mensaje.startswith("Paso 2 de 3")
    assert not simulador.control._pasos
    with pytest.raises(ViajeRechazado):
        simulador.control.ejecutar([{"accion": "bailar"}])
    assert not simulador.control.estado()["activo"]


@pytest.mark.parametrize("giro", [-180, 180])
@pytest.mark.parametrize("desvio", [-2, 2])
def test_ir_con_media_vuelta_respeta_el_sentido(giro, desvio):
    simulador = Simulador(Postura(65, 35, 90))
    simulador.control.ejecutar([{"accion": "ir", "casilla": "G8", "giro": giro}])
    simulador.robot = Postura(65, 35, 90 + desvio)
    ordenes = []
    while simulador.control.estado()["activo"]:
        ordenes.append(simulador.orden[2])
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
    primero = next(orden for orden in ordenes if orden)
    assert primero * giro > 0
    _comprobar_postura(simulador, (65, 75), 90 + giro)


def test_no_gira_en_marcha_junto_a_la_caja():
    lectura = LecturaNavegacion(0, MALLA, Postura(65, 35, 90), Postura(119, 69, 88))
    viaje = modulo_viaje.Viaje(lectura, modulo_viaje.Llegada("G8", giro=-90), 0)
    centro = viaje.ruta.deposito.centro
    cerca = Postura(centro[0] - modulo_viaje.FIN_CORRECCION_CM + 0.5, centro[1], 90)
    lejos = Postura(centro[0] - modulo_viaje.FIN_CORRECCION_CM - 0.5, centro[1], 90)
    assert viaje._orden_tramo(cerca)[2] == 0
    assert viaje._orden_tramo(lejos)[2] < 0


def test_un_plan_rechazado_no_deja_cambios():
    simulador = Simulador(Postura(65, 35, 90))
    with pytest.raises(ViajeRechazado):
        simulador.control.ejecutar(
            [{"accion": "velocidad", "cm_s": 15}, {"accion": "ir", "casilla": "Z99"}]
        )
    assert simulador.control.estado()["velocidad_maxima_cm_s"] == 10
    assert simulador.control._inicio is None


def _con_piezas(inicio, *piezas, caja=None):
    simulador = Simulador(inicio, caja=caja)
    simulador.vistas = tuple(
        PiezaSituada(
            etiqueta, malla_vista.casilla_de_postura(MALLA, Postura(x, y, 0)), x, y
        )
        for etiqueta, x, y in piezas
    )
    return simulador


def _desvio_pinza(robot, punto):
    rumbo = math.degrees(math.atan2(punto[1] - robot.y, punto[0] - robot.x))
    return abs(math.remainder(rumbo - robot.angulo, 360))


def _comprobar_ante(simulador, punto):
    robot = simulador.robot
    distancia = math.dist((robot.x, robot.y), punto)
    assert distancia == pytest.approx(modulo_viaje.SEPARACION_PIEZA_CM, abs=4)
    assert _desvio_pinza(robot, punto) <= modulo_viaje.TOLERANCIA_GIRO_GRADOS + 1


MORADAS = (("2x4 morado", 65, 65), ("2x2 morado", 25, 105), ("2x4 verde", 25, 85))


@pytest.mark.parametrize(
    "pedida, punto",
    [
        ({"cual": "cercana", "color": "morado"}, (65, 65)),
        ({"cual": "lejana", "color": "morado"}, (25, 105)),
        ({"cual": "lejana", "tamano": "2x4"}, (25, 85)),
        ({"cual": "cercana", "respecto": "B11"}, (25, 105)),
    ],
)
def test_acercarse_queda_delante_de_la_pieza_pedida(pedida, punto):
    simulador = _con_piezas(Postura(95, 45, 90), *MORADAS)
    mensaje, _ = _ejecutar(simulador, {"accion": "acercarse", **pedida})
    assert mensaje == "Destino alcanzado."
    _comprobar_ante(simulador, punto)


@pytest.mark.parametrize(
    "lado, punto",
    [
        ("arriba derecha", (105, 95)),
        ("abajo derecha", (105, 25)),
        ("izquierda", (25, 45)),
        ("abajo", (105, 25)),
    ],
)
def test_acercarse_a_la_pieza_de_un_lado_de_la_pantalla(lado, punto):
    piezas = [("2x4 morado", *sitio) for sitio in ((105, 95), (105, 25), (25, 45))]
    simulador = _con_piezas(Postura(65, 55, 0), *piezas, ("2x2 azul", 125, 110))
    paso = {"accion": "acercarse", "lado": lado, "color": "morado"}
    mensaje, _ = _ejecutar(simulador, paso)
    assert mensaje == "Destino alcanzado."
    _comprobar_ante(simulador, punto)


@pytest.mark.parametrize("inicio", [Postura(65, 80, 0), Postura(65, 100, 180)])
def test_acercarse_desde_muy_cerca_retrocede(inicio):
    simulador = _con_piezas(inicio, ("2x2 azul", 65, 65))
    _ejecutar(simulador, {"accion": "acercarse", "cual": "cercana"})
    _comprobar_ante(simulador, (65, 65))


@pytest.mark.parametrize(
    "inicio, pieza, caja",
    [
        pytest.param(Postura(95, 95, 200), (45, 45), None, id="de-frente"),
        pytest.param(Postura(65, 8, 0), (65, 25), None, id="rodeandola"),
        pytest.param(Postura(125, 40, 0), (105, 35), CAJA, id="con-codo"),
    ],
)
def test_de_camino_lleva_la_pieza_delante_de_la_pinza(inicio, pieza, caja):
    simulador = _con_piezas(inicio, ("2x2 azul", *pieza), caja=caja)
    simulador.control.ejecutar([{"accion": "acercarse", "cual": "cercana"}])
    while _desvio_pinza(simulador.robot, pieza) > modulo_viaje.TOLERANCIA_GIRO_GRADOS:
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
        assert simulador.reloj() < LIMITE_SIMULACION_S
    peor = 0
    while simulador.control.estado()["activo"]:
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
        peor = max(peor, _desvio_pinza(simulador.robot, pieza))
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."
    assert peor <= 12


def test_acercarse_rodea_si_de_frente_no_cabe():
    # Entre el robot y el borde no hay 30 cm: hay que ponerse a un lado de la pieza.
    simulador = _con_piezas(Postura(65, 8, 90), ("2x2 azul", 65, 25))
    mensaje, _ = _ejecutar(simulador, {"accion": "acercarse", "cual": "cercana"})
    assert mensaje == "Destino alcanzado."
    _comprobar_ante(simulador, (65, 25))


def test_acercarse_a_una_pieza_junto_a_la_caja_no_la_toca():
    simulador = _con_piezas(Postura(75, 25, 0), ("2x2 azul", 105, 55), caja=CAJA)
    mensaje, _ = _ejecutar(simulador, {"accion": "acercarse", "cual": "cercana"})
    assert mensaje == "Destino alcanzado."
    _comprobar_ante(simulador, (105, 55))


@pytest.mark.parametrize("casilla", ["J9", "L9", "J8", "I7", "J6", "L6"])
def test_desde_la_caja_hay_viaje_a_las_piezas_de_delante(casilla):
    centro = malla_vista.centro_casilla(MALLA, casilla)
    lectura = LecturaNavegacion(0.0, MALLA, replace(CAJA, angulo=RUMBO_CAJA), CAJA)
    pieza = PiezaSituada("2x4 morado", casilla, *centro)
    viaje = modulo_viaje.Viaje(lectura, modulo_viaje.AntePieza(pieza), 0.0)
    assert viaje.tramo.nombre == modulo_viaje.SALIDA


def _hasta_la_pieza(simulador, punto):
    """Ejecuta la orden y devuelve lo más cerca que ha pasado de la pieza."""
    simulador.control.ejecutar([{"accion": "acercarse", "cual": "cercana"}])
    cerca = math.inf
    while simulador.control.estado()["activo"]:
        assert simulador.reloj() < LIMITE_SIMULACION_S
        simulador.avanzar(navegacion.PERIODO_CONTROL_S)
        assert malla_vista.dentro_malla(MALLA, simulador.robot)
        robot = simulador.robot
        cerca = min(cerca, math.dist((robot.x, robot.y), punto))
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."
    return cerca


@pytest.mark.parametrize("velocidad", [10, 15])
@pytest.mark.parametrize(
    "inicio, pieza, caja",
    [
        pytest.param(Postura(125, 40, 0), (105, 35), CAJA, id="codo"),
        pytest.param(Postura(115, 69, -2), (94, 70), CAJA, id="sale-del-deposito"),
        pytest.param(Postura(65, 5, -90), (65, 26), None, id="junto-al-borde"),
        pytest.param(Postura(103, 59.8, 0), (74.6, 43.4), CAJA, id="junto-a-la-caja"),
    ],
)
def test_acercarse_no_pisa_la_pieza_ni_sale_de_la_malla(inicio, pieza, caja, velocidad):
    simulador = _con_piezas(inicio, ("2x2 azul", *pieza), caja=caja)
    simulador.control.fijar_velocidad(velocidad)
    try:
        cerca = _hasta_la_pieza(simulador, pieza)
    except ViajeRechazado as rechazo:
        assert str(rechazo) == modulo_viaje.PIEZA_SIN_SITIO
        assert simulador.orden == PARADA
    else:
        assert cerca > malla_vista.DIAMETRO_BASE_CM / 2 + 2
        _comprobar_ante(simulador, pieza)


@pytest.mark.parametrize(
    "estorbos, desvio",
    [
        pytest.param([], 0, id="libre"),
        pytest.param([(65, 47)], 30, id="una-delante"),
        pytest.param([(65, 47), (73, 52)], -30, id="tambien-a-un-lado"),
        pytest.param([(65, 80), (90, 65)], 0, id="detras-y-al-lado"),
        pytest.param([(66, 64)], 0, id="la-misma-vista-dos-veces"),
    ],
)
def test_llega_a_la_pieza_por_donde_no_hay_otras(estorbos, desvio):
    pieza = PiezaSituada("2x4 morado", "G7", 65, 65)
    otras = tuple(PiezaSituada("2x2 azul", "G6", *punto) for punto in estorbos)
    lectura = LecturaNavegacion(0.0, MALLA, Postura(65, 10, 90), None)
    viaje = modulo_viaje.Viaje(lectura, modulo_viaje.AntePieza(pieza, otras), 0.0)
    rumbo = (viaje.tramos or [viaje.tramo])[-1].rumbo
    assert rumbo == pytest.approx(90 + desvio)


@pytest.mark.parametrize("estorbos, desvio", [([], 70), ([(82, 58)], -110)])
def test_va_a_la_punta_que_le_piden_o_a_la_otra(estorbos, desvio):
    pieza = PiezaSituada("2x4 blanco", "G7", 65, 65)
    otras = tuple(PiezaSituada("2x2 azul", "G6", *punto) for punto in estorbos)
    lectura = LecturaNavegacion(0.0, MALLA, Postura(65, 35, 90), None)
    objetivo = modulo_viaje.AntePieza(pieza, otras, (70, -110, 0))
    viaje = modulo_viaje.Viaje(lectura, objetivo, 0.0)
    rumbo = (viaje.tramos or [viaje.tramo])[-1].rumbo
    assert math.remainder(rumbo - 90 - desvio, 360) == pytest.approx(0)


def test_acercarse_cuenta_con_las_demas_piezas():
    simulador = _con_piezas(
        Postura(65, 10, 90), ("2x4 morado", 65, 65), ("2x2 azul", 65, 47), caja=CAJA
    )
    simulador.control.ejecutar([{"accion": "acercarse", "color": "morado"}])
    desvio = simulador.control._viaje.tramos[-1].rumbo - 90
    assert abs(desvio) == pytest.approx(30, abs=1)


def test_mirar_a_una_pieza_no_se_mueve_del_sitio():
    simulador = _con_piezas(Postura(95, 45, 90), *MORADAS)
    paso = {"accion": "mirar", "cual": "cercana", "color": "verde"}
    _ejecutar(simulador, paso)
    _comprobar_postura(simulador, (95, 45), 150)


@pytest.mark.parametrize(
    "vistas, motivo",
    [
        ((), "No veo ninguna pieza 2x4 morado en la malla."),
        (None, "La cámara no está dando datos de las piezas."),
    ],
)
def test_acercarse_sin_la_pieza_no_mueve_y_dice_por_que(vistas, motivo):
    simulador = Simulador(Postura(65, 35, 90))
    simulador.vistas = vistas
    paso = {
        "accion": "acercarse",
        "cual": "lejana",
        "color": "morado",
        "tamano": "2x4",
    }
    with pytest.raises(ViajeRechazado, match=motivo):
        simulador.control.ejecutar([paso])
    assert simulador.orden == PARADA


@pytest.mark.parametrize("separacion", [2, 6])
def test_encima_de_la_pieza_se_aparta_sin_cambiar_de_rumbo(separacion):
    simulador = Simulador(Postura(65, 65 + separacion, -90))
    viaje = modulo_viaje.Viaje(simulador.lectura, modulo_viaje.Llegada("G10"), 0)
    viaje.tramo = modulo_viaje.Tramo(modulo_viaje.MARCHA, (65, 95), 40, mira=(65, 65))
    assert viaje._rumbo_tramo(simulador.robot) == 40


def test_en_el_codo_junto_a_la_caja_no_gira_hacia_la_pieza():
    simulador = _con_ruedas(Postura(95, 98, 0), caja=CAJA)
    simulador.piezas = lambda: (PiezaSituada("2x2 rojo", "L1", 119, 5),)
    simulador.control.ejecutar([{"accion": "acercarse", "color": "rojo"}])
    assert simulador.control._viaje.tramo.nombre == modulo_viaje.CODO
    simulador.terminar()
    assert simulador.control.estado()["mensaje"] == "Destino alcanzado."
    _comprobar_ante(simulador, (119, 5))


class _Paso:
    """Un viaje con sus ruedas, lectura a lectura y sin control de por medio."""

    def __init__(self, objetivo):
        self.ahora = 0.0
        self.postura = Postura(65, 65, 0)
        self.ruedas = Odometria()
        for _ in range(5):
            self.leer(self.postura)
        self.viaje = modulo_viaje.Viaje(self.lectura, objetivo, self.ahora)
        for _ in range(3):
            self.avanzar(self.postura)

    def leer(self, vista, giro=0.0):
        self.ahora += PASO_LECTURA_S
        velocidad = {"x.vel": 0, "y.vel": 0, "theta.vel": giro / PASO_LECTURA_S}
        self.ruedas.anotar(velocidad, self.ahora)
        robot, seguimiento = self.ruedas.elegir(vista, self.ahora, MALLA)
        self.lectura = LecturaNavegacion(
            self.ahora, MALLA, robot, seguimiento=seguimiento
        )

    def avanzar(self, vista, giro=0.0):
        self.leer(vista, giro)
        return self.viaje.actualizar(self.lectura, self.ahora)

    def girar(self, grados, visto):
        self.postura = replace(self.postura, angulo=self.postura.angulo + grados)
        return self.avanzar(self.postura if visto else None, grados)


@pytest.mark.parametrize("cada_cuantas", [None, 10])
def test_girar_al_reves_se_corta_pronto_aunque_parpadee(cada_cuantas):
    paso = _Paso(modulo_viaje.GiroRelativo(-90))
    paso.avanzar(replace(paso.postura, angulo=45))
    with pytest.raises(modulo_viaje.FinViaje, match="sentido contrario"):
        for lectura in range(100):
            paso.girar(1, visto=not cada_cuantas or lectura % cada_cuantas == 0)
    assert paso.postura.angulo <= 1.5 * modulo_viaje.RETROCESO_GIRO_MAXIMO_GRADOS


def test_lo_pausado_sin_verlo_no_cuenta_como_falta_de_progreso():
    paso = _Paso(modulo_viaje.Llegada("K7"))
    paso.avanzar(None)
    congelada = paso.lectura
    for _ in range(10):
        paso.leer(None)
        paso.viaje.actualizar(congelada, paso.ahora)
    paso.avanzar(None)
    pausado = paso.viaje.pausa_acumulada
    paso.avanzar(paso.postura)
    assert paso.viaje.pausa_acumulada >= pausado > 0


@pytest.mark.parametrize(
    "pieza, vecina",
    [((25, 105), None), ((29.5, 109.5), ("2x2 azul", 30.5, 105))],
)
def test_ir_a_la_casilla_de_una_pieza_se_queda_delante(pieza, vecina):
    piezas = [("2x6 naranja", *pieza), *([vecina] if vecina else [])]
    simulador = _con_piezas(Postura(85, 55, 0), *piezas)
    _ejecutar(simulador, {"accion": "ir", "casilla": "C11"})
    _comprobar_ante(simulador, pieza)


@pytest.mark.parametrize(
    "paso",
    [
        {"accion": "ir", "casilla": "C11", "rumbo": 90},
        {"accion": "ir", "casilla": "D11"},
    ],
)
def test_ir_con_rumbo_o_a_otra_casilla_llega_al_sitio(paso):
    simulador = _con_piezas(Postura(85, 55, 0), ("2x6 naranja", 25, 105))
    _ejecutar(simulador, paso)
    centro = malla_vista.centro_casilla(MALLA, paso["casilla"])
    assert _distancia_real(simulador, centro) < modulo_viaje.RADIO_LLEGADA_CM + 1


def test_el_clic_va_a_la_casilla_aunque_haya_una_pieza():
    simulador = _con_piezas(Postura(85, 55, 0), ("2x6 naranja", 25, 105))
    simulador.control.ir("C11")
    simulador.terminar()
    assert _distancia_real(simulador, (25, 105)) < modulo_viaje.RADIO_LLEGADA_CM + 1


@pytest.mark.parametrize("casilla", ["L7", "M7"])
def test_una_pieza_en_la_caja_no_cambia_el_ir_al_deposito(casilla):
    caja = Postura(119.8, 65, 90)
    simulador = _con_piezas(Postura(85, 55, 0), ("2x4 morado", 122, 66), caja=caja)
    simulador.control.ejecutar([{"accion": "ir", "casilla": casilla}])
    assert simulador.control.estado()["destino"] == modulo_viaje.DEPOSITO
    simulador.control.cancelar()


CAMARAS_CARDINALES = (
    ((50, -165, 134), 0),
    ((295, 60, 134), 90),
    ((50, 285, 134), 180),
)


def _simulador_con_camara(inicio, camara, rumbo_esperado):
    simulador = Simulador(inicio)
    simulador.malla = _malla_real(camara)
    assert malla_vista.rumbo_derecha(simulador.malla) == rumbo_esperado
    simulador.avanzar(1)
    return simulador


@pytest.mark.parametrize(("camara", "rumbo_pantalla"), CAMARAS_CARDINALES)
@pytest.mark.parametrize(
    ("hacia", "casilla_esperada", "punto_esperado"),
    [
        ("norte", "G9", (65, 85)),
        ("este", "I7", (85, 65)),
    ],
)
def test_mover_en_puntos_cardinales_es_fijo_a_la_malla(
    camara, rumbo_pantalla, hacia, casilla_esperada, punto_esperado
):
    simulador = _simulador_con_camara(Postura(65, 65, 0), camara, rumbo_pantalla)
    _ejecutar(simulador, {"accion": "mover", "hacia": hacia, "cm": 20})
    _comprobar_postura(simulador, punto_esperado, 0)
    assert (
        malla_vista.casilla_de_postura(simulador.malla, simulador.robot)
        == casilla_esperada
    )


@pytest.mark.parametrize(("camara", "rumbo_pantalla"), CAMARAS_CARDINALES)
def test_orientar_hacia_sureste_acaba_en_315(camara, rumbo_pantalla):
    simulador = _simulador_con_camara(Postura(65, 65, 90), camara, rumbo_pantalla)
    _ejecutar(simulador, {"accion": "orientar", "hacia": "sureste"})
    _comprobar_postura(simulador, (65, 65), 315)


@pytest.mark.parametrize(("camara", "rumbo_pantalla"), CAMARAS_CARDINALES)
def test_pieza_mas_al_este_es_la_de_mayor_x(camara, rumbo_pantalla):
    simulador = _simulador_con_camara(Postura(45, 55, 90), camara, rumbo_pantalla)
    simulador.vistas = (
        PiezaSituada("2x4 morado", "C10", 25, 95, 1),
        PiezaSituada("2x4 morado", "G11", 65, 105, 2),
        PiezaSituada("2x4 morado", "K5", 105, 45, 3),
    )
    mensaje, _ = _ejecutar(simulador, {"accion": "acercarse", "lado": "este"})
    assert mensaje == "Destino alcanzado."
    _comprobar_ante(simulador, (105, 45))


def test_acercarse_por_numero_elige_esa_pieza_aunque_haya_otra_igual_mas_cerca():
    simulador = Simulador(Postura(65, 35, 90))
    simulador.vistas = (
        PiezaSituada("2x4 morado", "G7", 65, 65, 1),
        PiezaSituada("2x4 morado", "C10", 25, 95, 4),
    )
    mensaje, _ = _ejecutar(simulador, {"accion": "acercarse", "numero": 4})
    assert mensaje == "Destino alcanzado."
    _comprobar_ante(simulador, (25, 95))


def test_numero_inexistente_avisa_y_no_mueve_el_robot():
    inicio = Postura(65, 35, 90)
    simulador = Simulador(inicio)
    simulador.vistas = (PiezaSituada("2x4 morado", "G7", 65, 65, 1),)
    with pytest.raises(ViajeRechazado, match="No veo la pieza 9 en la malla"):
        simulador.control.ejecutar([{"accion": "acercarse", "numero": 9}])
    assert simulador.orden == PARADA
    assert not simulador.control.estado()["activo"]
    assert simulador.robot == inicio


def test_numero_duplicado_en_acercarse_avisa_y_no_mueve_el_robot():
    inicio = Postura(65, 35, 90)
    simulador = Simulador(inicio)
    simulador.vistas = (
        PiezaSituada("2x4 morado", "C10", 25, 95, 4),
        PiezaSituada("2x4 morado", "G7", 65, 65, 4),
    )
    with pytest.raises(ViajeRechazado, match="4"):
        simulador.control.ejecutar([{"accion": "acercarse", "numero": 4}])
    assert simulador.orden == PARADA
    assert not simulador.control.estado()["activo"]
    assert simulador.robot == inicio


def test_solo_toma_el_mando_al_ejecutar_una_salida_valida():
    lectura = LecturaNavegacion(0, MALLA, INICIO, version_malla="actual")
    control, motor, _ = _control_manual(lectura)
    motor.estado.return_value = {"fase": "pausado"}
    with pytest.raises(ViajeRechazado, match="malla"):
        control.ir(DESTINO, "antigua")
    with pytest.raises(ViajeRechazado):
        control.ir("Z99")
    motor.iniciar_viaje.assert_not_called()
    control.ir(DESTINO, "actual")
    motor.iniciar_viaje.assert_called_once_with()
    viaje = control._viaje
    control.cancelar()
    assert not control._paso(viaje)
    motor.terminar_viaje.assert_called_once_with()
    motor.mover_base.assert_called_with(*PARADA)


@pytest.mark.parametrize("duracion", [1.0, 3.0])
def test_wifi_detiene_viaje_y_exige_otra_lectura_antes_de_seguir(duracion):
    simulador = Simulador()
    simulador.fase = "pausado"
    control = simulador.control
    control.ir(DESTINO)
    simulador.avanzar(1)
    assert simulador.orden != PARADA
    viaje = control._viaje
    inicio = simulador.reloj()
    estado = {"fase": "listo", "espera_wifi": inicio}
    simulador.estado = lambda: estado
    lectura = simulador.lectura_navegacion
    simulador.lectura_navegacion = lambda: replace(
        lectura(), robot=Postura(10, 10, 180)
    )
    simulador.avanzar(duracion)
    assert simulador.orden == PARADA and viaje.saltos == 0
    assert control._viaje is viaje
    simulador.lectura_navegacion = lectura
    estado.update(espera_wifi=None, wifi_recuperada=simulador.reloj())
    simulador.avanzar(RETRASO_S)
    assert simulador.orden == PARADA
    assert simulador.terminar() == "Destino alcanzado."


def test_la_espera_wifi_no_cuenta_como_atasco_ni_borra_el_atasco_anterior():
    simulador = Simulador()
    simulador.traccion = 0
    simulador.control.ir(DESTINO)
    simulador.avanzar(3)
    estado = {"fase": "listo", "espera_wifi": simulador.reloj()}
    simulador.estado = lambda: estado
    simulador.avanzar(1)
    estado.update(espera_wifi=None, wifi_recuperada=simulador.reloj())
    assert "progreso" in simulador.terminar()
    limite = modulo_viaje.PLAZO_PROGRESO_S + 1
    assert simulador.reloj() == pytest.approx(limite, abs=0.1)


def test_solo_afina_la_colocacion_solicitada_con_robot_visible():
    lectura = LecturaNavegacion(0, MALLA, INICIO, CAJA)
    punto = (INICIO.x + 2, INICIO.y)
    normal = modulo_viaje.Colocacion("Posición", punto)
    precisa = replace(normal, radio_cm=modulo_viaje.RADIO_DEPOSITO_CM)
    siguiente = replace(lectura, instante=PASO_LECTURA_S)
    viaje = modulo_viaje.Viaje(lectura, normal, 0)
    assert viaje.actualizar(siguiente, PASO_LECTURA_S) == PARADA
    viaje = modulo_viaje.Viaje(lectura, precisa, 0)
    assert viaje.actualizar(siguiente, PASO_LECTURA_S)[0] > 0
    estimada = replace(siguiente, seguimiento=Seguimiento(estimado=True))
    viaje = modulo_viaje.Viaje(lectura, precisa, 0)
    assert viaje.actualizar(estimada, PASO_LECTURA_S) == PARADA


def test_si_las_ruedas_no_afinan_la_parada_de_lectura_acepta_el_radio_normal():
    lectura = LecturaNavegacion(0, MALLA, INICIO, CAJA)
    objetivo = modulo_viaje.Colocacion(
        "Leer la caja",
        (INICIO.x + 2, INICIO.y),
        radio_cm=modulo_viaje.RADIO_DEPOSITO_CM,
    )
    viaje = modulo_viaje.Viaje(lectura, objetivo, 0)
    pasos = round(modulo_viaje.PLAZO_AFINAR_S / PASO_LECTURA_S)
    with pytest.raises(modulo_viaje.Completado):
        for paso in range(1, pasos + modulo_viaje.LECTURAS_LLEGADA):
            ahora = paso * PASO_LECTURA_S
            orden = viaje.actualizar(replace(lectura, instante=ahora), ahora)
            assert (orden == PARADA) == (paso >= pasos)


def _ante_la_caja(distancia=2.5):
    """A falta de afinar, con las ruedas sin dar más de sí."""
    robot = Postura(CAJA.x - distancia, CAJA.y, RUMBO_CAJA)
    lectura = LecturaNavegacion(0.0, MALLA, robot, CAJA)
    viaje = modulo_viaje.Viaje(lectura, modulo_viaje.Llegada("Depósito"), 0.0)
    assert viaje.tramo.nombre == modulo_viaje.ENTRADA
    for paso in range(1, 10 * modulo_viaje.PLAZO_AFINAR_S):
        viaje.actualizar(replace(lectura, instante=paso / 10), paso / 10)
    return viaje, lectura


def _fin_ante_la_caja(cambios, distancia=2.5):
    viaje, lectura = _ante_la_caja(distancia)
    with pytest.raises((modulo_viaje.FinViaje, modulo_viaje.Completado)) as fin:
        for paso in range(10 * modulo_viaje.PLAZO_AFINAR_S, 80):
            nueva = replace(lectura, instante=paso / 10, **cambios)
            viaje.actualizar(nueva, paso / 10)
    return fin.value


@pytest.mark.parametrize("distancia", [2.5, 2.9])
def test_si_no_afina_mas_da_la_llegada_por_buena(distancia):
    assert isinstance(_fin_ante_la_caja({}, distancia), modulo_viaje.Completado)


@pytest.mark.parametrize(
    "cambios",
    [
        {"caja": replace(CAJA, x=CAJA.x - 30)},
        {"caja_dudosa": True},
        {"robot": Postura(CAJA.x + 6, CAJA.y, RUMBO_CAJA)},
        {"robot": Postura(CAJA.x - 25, CAJA.y, RUMBO_CAJA)},
        {"robot": Postura(-50, -50, RUMBO_CAJA)},
        {"robot": None},
    ],
)
def test_sin_afinar_no_vale_una_llegada_dudosa(cambios):
    assert isinstance(_fin_ante_la_caja(cambios), modulo_viaje.FinViaje)


def test_junto_a_la_caja_medida_no_gira_aunque_el_objetivo_este_mas_lejos():
    viaje, _ = _ante_la_caja()
    viaje.ruta.obstaculos[modulo_viaje.malla.ID_CAJA] = (CAJA.x - 4.5, CAJA.y)
    cerca = CAJA.x - modulo_viaje.FIN_CORRECCION_CM - 0.5
    viaje.distancia = CAJA.x - cerca
    assert viaje._orden_entrada(Postura(cerca, CAJA.y, RUMBO_CAJA + 30))[2] == 0


def test_una_espera_que_acaba_al_volver_la_wifi_no_corta_el_plan():
    simulador = Simulador()
    pasos = [{"accion": "esperar", "segundos": 1}, {"accion": "ir", "casilla": DESTINO}]
    simulador.control.ejecutar(pasos)
    simulador.avanzar(0.95)
    estado = {"fase": "listo", "espera_wifi": simulador.reloj()}
    simulador.estado = lambda: estado
    simulador.avanzar(0.5)
    estado.update(espera_wifi=None, wifi_recuperada=simulador.reloj())
    assert simulador.terminar() == "Destino alcanzado."
