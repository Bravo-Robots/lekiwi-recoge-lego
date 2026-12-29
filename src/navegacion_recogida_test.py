"""Recoger y depositar de punta a punta: motor, trípode y brazo simulados."""

import itertools
import json
import math
import random
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

import ajuste_caja
import malla_vista
from ajuste_caja_test import CAJA as CAJA_FRONTAL
from ajuste_caja_test import DISTANCIA_CM as DISTANCIA_LECTURA_CM
from ajuste_caja_test import ROBOT as ANTE_MARCADOR
from ajuste_caja_test import imagen_frontal
from malla import Postura
from navegacion_test import CAJA, CENTRO_CAJA, MALLA, OrdenNoPermitida, Simulador
from numeros_pieza import MISMA_PIEZA_CM
from odometria import Odometria
from piezas_malla import MemoriaPiezas, PiezaSituada
from plan_ordenes import validar_plan
from recogida import PLAZO_TAPADO_S, SIN_SITUAR
from seleccion_piezas import ALTURA_ROBOT_CM
from viaje import (
    PARADA,
    RADIO_LLEGADA_CM,
    SALIDA,
    SEPARACION_PIEZA_CM,
    SEPARACION_RAPIDA_CM,
    SEPARACION_VIGILANCIA_CM,
    TOLERANCIA_GIRO_GRADOS,
    ViajeRechazado,
    desplazado,
)

# --- Constantes ---

CORPUS = Path(__file__).with_name("datos_prueba") / "frases_ordenes.json"
FRASE = "recoge y deposita una por una las piezas moradas"
CICLO_S = 0.05
LIMITE_S = 600
DURACION_GESTO_S = 6
RUIDO_PIEZA_CM = 0.4
INICIO = Postura(85, 35, 90)
MORADAS = (("2x4 morado", 65, 65), ("2x2 morado", 35, 95), ("2x4 morado", 85, 105))
AZUL = ("2x2 azul", 25, 35)
BLANCA = ("2x4 blanco", 25, 65)
TODAS = {"accion": "recoger", "cuantas": "todas"}
UNA = {"accion": "recoger"}
SIN_SABER = "Todavía no sé agarrarlas."
FASES = ("yendo", "cogiendo", "llevando", "soltando")
SEMILLA = 24
SECUENCIAS = 12
AVISO_CAJA = "No he podido leer el ArUco 4 con la cámara de abajo."
GIRO_INICIAL = -20
RUMBO_MEDIDO = 1


# --- Tipos ---


@dataclass
class _Estado:
    fase: str = "quieto"
    motivo: str = ""
    lleva_pieza: bool = False
    recuperable: bool = False


class _Brazo:
    """Como `Brazo`: al terminar bien queda sostenido y al fallar pausa el motor."""

    def __init__(self, mundo):
        self.mundo = mundo
        self.entrenado = False
        self.aprendido = True
        self.fallan = ()
        self.actual = _Estado()
        self.ordenes = []

    def disponible(self):
        return None if self.entrenado else "Falta entrenar el agarre."

    def panel(self):
        return {"aprendido": self.aprendido}

    def vista_frontal(self):
        return None

    def estado(self):
        return replace(self.actual)

    def _empezar(self, orden):
        assert self.mundo.fase == "listo" and self.actual.fase != "moviendo"
        assert self.mundo.orden == PARADA
        self.ordenes.append(orden)
        self.actual.fase = "moviendo"
        self.fin = self.mundo.reloj() + DURACION_GESTO_S

    def coger(self, etiqueta):
        assert self.entrenado and not self.actual.lleva_pieza
        self._empezar("coger")

    def soltar(self):
        if not self.aprendido:
            raise OrdenNoPermitida("Todavía no sé soltar.")
        self._empezar("soltar")
        assert (
            self.mundo.distancia((self.mundo.caja.x, self.mundo.caja.y))
            <= RADIO_LLEGADA_CM + 1
        )

    def cancelar(self):
        if self.actual.fase == "moviendo":
            self.actual.fase = "quieto"
            self.mundo.fase = "pausado"

    def avanzar(self):
        if self.actual.fase != "moviendo" or self.mundo.reloj() < self.fin:
            return
        if self.ordenes[-1] in self.fallan:
            self.actual.fase, self.actual.motivo = "fallo", "Se ha atascado el codo."
            self.mundo.fase = "pausado"
            return
        self.actual.fase = "hecho"
        if self.ordenes[-1] == "coger":
            self.actual.lleva_pieza = self.mundo.quitar_la_pedida()
        else:
            self.actual.lleva_pieza = False


class _Mundo(Simulador):
    """El simulador de la base con piezas en el suelo que el robot puede tapar."""

    def __init__(self, inicio=INICIO, piezas=MORADAS, caja=CAJA):
        self.suelo = [_pieza(*pieza) for pieza in piezas]
        self.memoria_piezas = MemoriaPiezas()
        self.brazo = _Brazo(self)
        self.camara_viva = True
        super().__init__(inicio, caja=caja)
        self.control._brazo = self.brazo
        self.visitas = []
        self.ruedas = Odometria()
        self.avanzar(1)

    def distancia(self, punto):
        return math.dist((self.robot.x, self.robot.y), punto)

    def _se_ve(self, pieza):
        base = malla_vista._base_robot(self.robot)
        cilindro = np.vstack((base, base + (0, 0, ALTURA_ROBOT_CM)))
        zona = cv2.convexHull(MALLA.a_pixel(cilindro).astype(np.float32))
        pixel = MALLA.a_pixel([(*pieza.punto, 1)])[0]
        return cv2.pointPolygonTest(zona, pixel.tolist(), False) < 0

    def _captura(self, instante):
        lectura = super()._captura(instante)
        if lectura is None or not self.camara_viva:
            return lectura
        ruido = random.Random(instante).uniform
        vistas = tuple(
            replace(pieza, x=pieza.x + ruido(-RUIDO_PIEZA_CM, RUIDO_PIEZA_CM))
            for pieza in self.suelo
            if self._se_ve(pieza)
        )
        return replace(lectura, piezas_nuevas=vistas)

    def _completar(self, lectura):
        if lectura is not None:
            self.memoria_piezas.anotar(lectura)
        return super()._completar(lectura)

    def piezas(self):
        return self.memoria_piezas.confirmadas(self.reloj())

    def mover_base(self, avance, lateral, giro, *, instante=None):
        orden = avance, lateral, giro
        assert orden == PARADA or self.brazo.actual.fase != "moviendo"
        # El motor de verdad admite la parada aunque esté en pausa.
        if orden != PARADA or self.fase == "listo":
            super().mover_base(*orden)

    def _pedida(self):
        punto = self.control._viaje._pieza.punto
        cerca = (p for p in self.suelo if math.dist(p.punto, punto) <= MISMA_PIEZA_CM)
        return next(cerca, None)

    def quitar_la_pedida(self):
        pieza = self._pedida()
        if pieza:
            self.suelo.remove(pieza)
        return pieza is not None

    def fase_recogida(self):
        return (self.control.estado()["recogida"] or {}).get("fase")

    def _anotar_visita(self, antes):
        if self.fase_recogida() != "cogiendo" or antes == "cogiendo":
            return
        pieza = self._pedida()
        if pieza is None:
            return
        self.visitas.append(pieza)
        assert abs(self.distancia(pieza.punto) - SEPARACION_PIEZA_CM) <= 4
        assert self._desvio(pieza.punto) <= TOLERANCIA_GIRO_GRADOS + 2

    def _desvio(self, punto):
        rumbo = math.degrees(
            math.atan2(punto[1] - self.robot.y, punto[0] - self.robot.x)
        )
        return abs(math.remainder(rumbo - self.robot.angulo, 360))

    def _comprobar_sitio(self):
        assert malla_vista.dentro_malla(MALLA, self.robot, -1)
        rumbo = math.radians(self.caja.angulo - 90)
        fondo = (self.robot.x - self.caja.x) * math.cos(rumbo) + (
            self.robot.y - self.caja.y
        ) * math.sin(rumbo)
        lateral = (self.robot.y - self.caja.y) * math.cos(rumbo) - (
            self.robot.x - self.caja.x
        ) * math.sin(rumbo)
        if abs(lateral) < SEPARACION_VIGILANCIA_CM:
            assert fondo <= RADIO_LLEGADA_CM + 2

    def ciclo(self):
        antes = self.fase_recogida()
        self.avanzar(CICLO_S)
        self.brazo.avanzar()
        self._anotar_visita(antes)
        self._comprobar_sitio()

    def hasta(self, condicion):
        limite = self.reloj() + LIMITE_S
        while not condicion():
            assert self.control.estado()["activo"], self.control.estado()["mensaje"]
            assert self.reloj() < limite, self.control.estado()
            self.ciclo()

    def terminar(self):
        limite = self.reloj() + LIMITE_S
        while self.control.estado()["activo"]:
            assert self.reloj() < limite, self.control.estado()
            self.ciclo()
        assert self.orden == PARADA
        return self.control.estado()["mensaje"]

    def ejecutar(self, *pasos):
        self.control.ejecutar(validar_plan(list(pasos)))
        return self


# --- Internas ---


def _pieza(etiqueta, x, y):
    casilla = malla_vista.casilla_de_postura(MALLA, Postura(x, y, 0))
    return PiezaSituada(etiqueta, casilla, x, y)


def _entrenado(**opciones):
    mundo = _Mundo(**opciones)
    mundo.brazo.entrenado = True
    return mundo


def _con_hoja_combada(giro=GIRO_INICIAL):
    inicio = replace(ANTE_MARCADOR, angulo=giro)
    mundo = _entrenado(inicio=inicio, caja=CAJA_FRONTAL, piezas=[])

    def medir(postura, error_rumbo=0):
        if postura is not mundo.robot:
            return postura
        rumbo = postura.angulo + error_rumbo
        desvio = malla_vista.DESVIO_CENTRO_CM["robot"]
        hoja = desplazado((postura.x, postura.y), postura.angulo, -desvio)
        return Postura(*desplazado(hoja, rumbo, desvio), rumbo)

    mundo.error_rumbo = RUMBO_MEDIDO - giro
    mundo._medir = medir
    mundo.brazo.actual.lleva_pieza = True
    mundo.brazo.vista_frontal = lambda: (mundo.reloj(), imagen_frontal(mundo.robot))
    mundo.avanzar(1)
    return mundo


# --- Pruebas ---


@pytest.mark.parametrize("giro", [GIRO_INICIAL, -10, -5, 5, 10, 20])
def test_hoja_dice_un_grado_pero_va_torcido(giro):
    mundo = _con_hoja_combada(giro)
    assert mundo.lectura.robot.angulo == pytest.approx(RUMBO_MEDIDO)
    mundo.control.anotar_intento = Mock()
    mundo.ejecutar({"accion": "depositar"})
    assert mundo.terminar() == "He dejado 1 pieza en la caja."
    assert abs(mundo.robot.angulo) <= TOLERANCIA_GIRO_GRADOS
    assert mundo.distancia((CAJA_FRONTAL.x, CAJA_FRONTAL.y)) <= 1.5
    vista, datos = mundo.control.anotar_intento.call_args.args
    assert vista and datos["momento"] == "ante la caja"
    assert datos["correccion_grados"] == pytest.approx(-mundo.error_rumbo, abs=1)


@pytest.mark.parametrize("giro", [GIRO_INICIAL, -GIRO_INICIAL])
def test_barrido_recupera_el_cuatro_fuera_de_imagen_sin_trasladar_la_base(giro):
    mundo = _con_hoja_combada(giro)
    assert ajuste_caja.leer_caja(imagen_frontal(mundo.robot)) is None
    mundo.ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    assert ajuste_caja.leer_caja(imagen_frontal(mundo.robot)) is None
    inicio = mundo.robot.x, mundo.robot.y
    mundo.hasta(lambda: mundo.orden[2] != 0)
    mundo.hasta(lambda: ajuste_caja.leer_caja(imagen_frontal(mundo.robot)) is not None)
    assert mundo.distancia(inicio) == 0
    assert mundo.terminar() == "He dejado 1 pieza en la caja."
    assert abs(mundo.robot.angulo) <= TOLERANCIA_GIRO_GRADOS


@pytest.mark.parametrize("pausa", [1.6, 4])
@pytest.mark.parametrize("congelada", [False, True])
def test_al_recuperar_el_diez_no_repite_el_giro_ni_aborta(pausa, congelada):
    mundo = _con_hoja_combada().ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    mundo.hasta(lambda: mundo.orden[2] != 0)
    frontal = mundo.brazo.vista_frontal
    if congelada:
        mundo.brazo.vista_frontal = Mock(return_value=frontal())
    mundo.visible = False
    mundo.hasta(lambda: mundo.orden == PARADA)
    mundo.avanzar(pausa)
    assert mundo.orden == PARADA and mundo.brazo.actual.lleva_pieza
    mundo.visible = True
    mundo.hasta(lambda: mundo.lectura.robot and not mundo.lectura.seguimiento.estimado)
    assert mundo.orden == PARADA
    mundo.brazo.vista_frontal = frontal
    assert mundo.terminar() == "He dejado 1 pieza en la caja."


def test_tras_corte_wifi_no_mide_con_fotos_de_dos_segundos():
    mundo = _con_hoja_combada(RUMBO_MEDIDO).ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    estado = {"fase": "listo", "espera_wifi": mundo.reloj()}
    mundo.estado = lambda: estado
    mundo.avanzar(3)
    estado.update(espera_wifi=None, wifi_recuperada=mundo.reloj())
    imagen = imagen_frontal(mundo.robot)
    mundo.brazo.vista_frontal = lambda: (mundo.reloj() - 2, imagen)
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"


def test_se_detiene_a_34_cm_para_leer_aunque_venga_de_lejos():
    mundo = _con_hoja_combada(RUMBO_MEDIDO)
    mundo.robot = replace(mundo.robot, x=40)
    mundo.avanzar(1)
    mundo.ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    assert mundo.orden == PARADA
    distancia = mundo.distancia((CAJA_FRONTAL.x, CAJA_FRONTAL.y))
    assert distancia == pytest.approx(DISTANCIA_LECTURA_CM, abs=1)
    assert mundo.terminar() == "He dejado 1 pieza en la caja."


def test_perder_el_aruco_del_robot_en_la_entrada_corregida_para_la_base():
    mundo = _con_hoja_combada().ejecutar({"accion": "depositar"})
    centro = CAJA_FRONTAL.x, CAJA_FRONTAL.y
    mundo.hasta(lambda: mundo.distancia(centro) < SEPARACION_VIGILANCIA_CM)
    mundo.visible = False
    assert "Se perdió el ArUco del robot" in mundo.terminar()
    assert mundo.brazo.actual.lleva_pieza and not mundo.brazo.ordenes
    assert mundo.distancia(centro) > RADIO_LLEGADA_CM


def test_parar_durante_el_giro_de_ajuste():
    mundo = _con_hoja_combada().ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    mundo.hasta(lambda: mundo.orden[2] != 0)
    mundo.control.cancelar()
    robot = mundo.robot
    mundo.avanzar(1)
    assert mundo.robot == robot and mundo.orden == PARADA
    assert not mundo.brazo.ordenes


def test_corte_wifi_durante_el_ajuste():
    mundo = _con_hoja_combada().ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    mundo.hasta(lambda: mundo.orden[2] != 0)
    estado = {"fase": "listo", "espera_wifi": mundo.reloj()}
    mundo.estado = lambda: estado
    mundo.avanzar(1)
    assert mundo.orden == PARADA and not mundo.brazo.ordenes
    estado.update(espera_wifi=None, wifi_recuperada=mundo.reloj())
    assert mundo.terminar() == "He dejado 1 pieza en la caja."
    assert abs(mundo.robot.angulo) <= TOLERANCIA_GIRO_GRADOS


def test_sin_marca_barre_ambos_lados_y_entra_con_el_tripode():
    mundo = _con_hoja_combada(RUMBO_MEDIDO)
    blanco = np.full((480, 640, 3), 255, np.uint8)
    mundo.brazo.vista_frontal = lambda: (mundo.reloj(), blanco)
    mundo.ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.robot.angulo > 20)
    mundo.hasta(lambda: mundo.robot.angulo < -20)
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"
    assert abs(mundo.robot.angulo) <= TOLERANCIA_GIRO_GRADOS


def test_deposito_sin_imagen_frontal_avisa_al_acabar():
    mundo = _entrenado()
    mundo.brazo.actual.lleva_pieza = True
    mundo.ejecutar({"accion": "depositar"})
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"


def test_la_frase_de_dox_recorre_las_moradas_una_por_una():
    casos = json.loads(CORPUS.read_text())
    (pasos,) = (caso["pasos"] for caso in casos if caso["frase"] == FRASE)
    mundo = _Mundo(piezas=(*MORADAS, AZUL)).ejecutar(*pasos)
    assert (
        mundo.terminar() == f"He pasado por 3 piezas moradas. {SIN_SABER} {AVISO_CAJA}"
    )
    assert sorted(pieza.casilla for pieza in mundo.visitas) == ["D10", "G7", "I11"]
    assert mundo.brazo.ordenes == ["soltar"] * 3
    assert mundo.fase == "listo"


def test_todas_con_agarre_vacia_el_suelo():
    mundo = _entrenado(piezas=(*MORADAS, AZUL)).ejecutar(TODAS)
    assert mundo.terminar() == f"He dejado 4 piezas en la caja. {AVISO_CAJA}"
    assert not mundo.suelo
    assert mundo.brazo.ordenes == ["coger", "soltar"] * 4


def test_sin_el_gesto_ensenado_hace_el_recorrido_entero():
    mundo = _Mundo()
    mundo.brazo.aprendido = False
    mensaje = mundo.ejecutar(TODAS).terminar()
    assert mensaje.startswith(f"He pasado por 3 piezas. {SIN_SABER}")
    assert "Todavía no sé soltar." in mensaje
    assert len(mundo.visitas) == 3 and not mundo.brazo.ordenes


def test_una_pieza_que_desaparece_por_el_camino():
    mundo = _entrenado().ejecutar(TODAS)
    mundo.avanzar(1)
    mundo.suelo.pop(0)
    assert mundo.terminar() == (
        f"He dejado 2 piezas en la caja. No he podido con 1 (G7). {AVISO_CAJA}"
    )


@pytest.mark.parametrize("entrenado", [True, False])
def test_una_pieza_que_tapa_el_robot(entrenado):
    # Mira hacia el fondo: el propio robot queda entre la cámara y la pieza.
    mundo = _Mundo(Postura(75, 20, 90), piezas=[("2x4 morado", 65, 80)])
    mundo.brazo.entrenado = entrenado
    mundo.ejecutar(UNA)
    mundo.hasta(lambda: mundo.fase_recogida() == "cogiendo")
    assert not mundo._se_ve(mundo.suelo[0])
    mensaje = mundo.terminar()
    assert ("He dejado" if entrenado else "He pasado por") + " 1 pieza" in mensaje
    assert mensaje.endswith(AVISO_CAJA)
    assert "No he podido" not in mensaje.removesuffix(AVISO_CAJA)


@pytest.mark.parametrize(
    "previo", [{"accion": "acercarse"}, {"accion": "ir", "casilla": "G8"}]
)
@pytest.mark.parametrize("numero", [None, 1])
@pytest.mark.parametrize("junta", [True, False])
def test_recoge_la_que_dejo_tapada_al_ponerse_delante(previo, numero, junta):
    mundo = _entrenado(inicio=Postura(75, 20, 90), piezas=[("2x4 morado", 65, 80)])
    (pieza,) = mundo.piezas()
    recoger = UNA if numero is None else UNA | {"numero": pieza.numero}
    if junta:
        mundo.ejecutar({"accion": "esperar", "segundos": 1}, previo, recoger)
    else:
        mundo.ejecutar(previo).terminar()
        mundo.avanzar(10)
        assert not mundo.piezas()
        assert [p.numero for p in mundo.control.memoria()["tapadas"]] == [pieza.numero]
        mundo.ejecutar(recoger)
    assert mundo.terminar().endswith(f"He dejado 1 pieza en la caja. {AVISO_CAJA}")
    assert not mundo.suelo and not mundo.control.memoria()["tapadas"]


def test_no_recuerda_la_que_ya_ha_cogido_ni_la_que_han_quitado():
    mundo = _entrenado(inicio=Postura(75, 20, 90), piezas=[("2x4 morado", 65, 80)])
    mundo.ejecutar(UNA | {"depositar": False})
    assert mundo.terminar() == "He cogido 1 pieza."
    assert not mundo.control.memoria()["tapadas"]


def test_junto_a_la_caja_vuelve_a_por_la_que_tapaba():
    escondida = ("2x4 morado", 119, 100)
    mundo = _entrenado(
        piezas=[("2x2 morado", 85, 35), escondida], inicio=Postura(65, 65, 0)
    )
    mundo.ejecutar(TODAS)
    mundo.hasta(lambda: mundo.fase_recogida() == "soltando")
    assert not mundo._se_ve(mundo.suelo[0])
    assert mundo.terminar() == f"He dejado 2 piezas en la caja. {AVISO_CAJA}"


@pytest.mark.parametrize("inicio", [Postura(65, 100, 180), Postura(35, 90, 180)])
def test_de_cara_a_la_camara_gira_antes_de_ir_a_la_caja(inicio):
    # Ahí el brazo tapa el ArUco, y junto a la caja no se sigue sin verlo.
    pieza = "2x4 morado", inicio.x, inicio.y - 55
    mundo = _entrenado(inicio=inicio, piezas=[pieza]).ejecutar(UNA)
    mundo.hasta(lambda: mundo.fase_recogida() == "cogiendo")
    assert mundo.lectura.seguimiento.estimado
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"


def test_junto_a_la_caja_elige_un_lado_en_el_que_se_le_vea():
    mundo = _entrenado(inicio=Postura(94, 69, 0), piezas=[("2x4 morado", 75, 45)])
    mundo.ejecutar(UNA)
    mundo.hasta(lambda: mundo.fase_recogida() == "cogiendo")
    assert not mundo._tapado() or mundo.distancia(CENTRO_CAJA) > SEPARACION_RAPIDA_CM
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"


@pytest.mark.parametrize("entrenado", [True, False])
@pytest.mark.parametrize("fase", FASES)
def test_parar_en_cada_fase(fase, entrenado):
    mundo = _Mundo()
    mundo.brazo.entrenado = entrenado
    mundo.ejecutar(TODAS, {"accion": "volver"})
    mundo.hasta(lambda: mundo.fase_recogida() == fase)
    for _ in range(4):
        mundo.ciclo()
    ordenes, moviendo = (
        mundo.brazo.ordenes.copy(),
        mundo.brazo.actual.fase == "moviendo",
    )
    mundo.control.cancelar()
    assert mundo.orden == PARADA and mundo.brazo.actual.fase != "moviendo"
    assert mundo.fase == ("pausado" if moviendo else "listo")
    estado = mundo.control.estado()
    assert not estado["activo"] and estado["recogida"] is None
    assert estado["mensaje"].endswith("Viaje detenido por el operador.")
    robot = mundo.robot
    for _ in range(100):
        mundo.ciclo()
    assert mundo.robot == robot and mundo.brazo.ordenes == ordenes


@pytest.mark.parametrize(
    ("falla", "entrenado"), [("coger", True), ("soltar", True), ("soltar", False)]
)
def test_si_falla_el_brazo_se_para_todo_y_dice_por_que(falla, entrenado):
    mundo = _Mundo()
    mundo.brazo.entrenado, mundo.brazo.fallan = entrenado, (falla,)
    mundo.ejecutar(TODAS, {"accion": "volver"})
    assert mundo.terminar() == "Paso 1 de 2: Se ha atascado el codo."
    robot, ordenes = mundo.robot, mundo.brazo.ordenes.copy()
    for _ in range(50):
        mundo.ciclo()
    assert mundo.robot == robot and mundo.brazo.ordenes == ordenes
    assert ordenes[-1] == falla


def test_perder_el_aruco_llevando_la_pieza_para_sin_soltarla():
    mundo = _entrenado().ejecutar(TODAS)
    mundo.hasta(lambda: mundo.fase_recogida() == "llevando")
    mundo.avanzar(1)
    mundo.visible = False
    assert "Se perdió el ArUco del robot" in mundo.terminar()
    assert mundo.brazo.ordenes == ["coger"] and mundo.brazo.actual.lleva_pieza
    mundo.visible = True
    mundo.avanzar(1)
    with pytest.raises(ViajeRechazado, match="Ya llevo una pieza"):
        mundo.ejecutar(TODAS)
    mundo.ejecutar({"accion": "depositar"})
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"


def test_si_el_motor_deja_de_estar_listo_se_para():
    mundo = _entrenado().ejecutar(TODAS)
    mundo.hasta(lambda: mundo.brazo.actual.fase == "moviendo")
    mundo.fase = "pausado"
    assert "La base solo se mueve en fase listo." in mundo.terminar()
    assert mundo.brazo.actual.fase == "quieto"


@pytest.mark.parametrize("caida", [None, (125, 68), (125, 80)])
def test_vigila_la_ultima_entrega_durante_la_salida_de_volver(caida):
    mundo = _entrenado(piezas=[MORADAS[0]], caja=CAJA_FRONTAL)
    mundo.ejecutar(UNA, {"accion": "volver"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == SALIDA)
    if caida:
        mundo.suelo.append(_pieza(MORADAS[0][0], *caida))
    mensaje = mundo.terminar()
    if caida == (125, 68):
        assert "La morada se me ha caído fuera de la caja." in mensaje
        assert "He soltado" not in mensaje and "He dejado" not in mensaje
        assert mundo.brazo.ordenes == ["coger", "soltar"]
        return
    assert not mundo.suelo
    assert mundo.brazo.ordenes == ["coger", "soltar"] * (2 if caida else 1)
    assert mensaje == f"He dejado 1 pieza en la caja. {AVISO_CAJA} Destino alcanzado."
    assert mundo.distancia((INICIO.x, INICIO.y)) <= RADIO_LLEGADA_CM + 1


def test_recogidas_encadenadas_con_yolo_lento_ni_repiten_ni_dejan_dudas(monkeypatch):
    piezas = [BLANCA, *MORADAS]
    mundo = _entrenado(piezas=piezas, caja=CAJA_FRONTAL)
    captura, capturas = mundo._captura, itertools.count()

    def una_de_cada_cinco(instante):
        lectura = captura(instante)
        if lectura is None or next(capturas) % 5 == 0:
            return lectura
        return replace(lectura, piezas_nuevas=None)

    monkeypatch.setattr(mundo, "_captura", una_de_cada_cinco)
    mundo.ejecutar(
        dict(UNA, color="blanco"),
        dict(UNA, color="verde"),
        dict(UNA, color="morado", cuantas=2),
    )
    mensaje = mundo.terminar()
    assert "He dejado 1 pieza blanca en la caja." in mensaje
    assert "No veo ninguna pieza verde." in mensaje
    assert "He dejado 2 piezas moradas en la caja." in mensaje
    assert "confirmar" not in mensaje
    assert mundo.brazo.ordenes == ["coger", "soltar"] * 3
    assert len(mundo.suelo) == len(piezas) - 3


def test_si_el_brazo_no_deja_de_tapar_el_diez_acaba_y_lo_dice():
    mundo = _con_hoja_combada().ejecutar({"accion": "depositar"})
    mundo.hasta(lambda: mundo.control.estado()["mensaje"] == "Leyendo el ArUco 4")
    mundo.visible = False
    inicio = mundo.reloj()
    assert mundo.terminar() == SIN_SITUAR
    assert mundo.reloj() - inicio <= PLAZO_TAPADO_S + 2


def test_sigue_con_la_cola_y_cuenta_al_final_lo_que_ha_hecho():
    mundo = _Mundo().ejecutar(
        {"accion": "velocidad", "cm_s": 15},
        dict(TODAS, color="morado"),
        {"accion": "esperar", "segundos": 2},
        {"accion": "volver"},
    )
    pasos = set()
    while mundo.control.estado()["activo"]:
        mundo.ciclo()
        estado = mundo.control.estado()
        pasos.add((estado["paso"], estado["pasos"], estado["recogida"] is None))
    assert {(2, 4, False), (3, 4, True), (4, 4, True)} <= pasos
    assert mundo.control.estado()["mensaje"] == (
        f"He pasado por 3 piezas moradas. {SIN_SABER} {AVISO_CAJA} Destino alcanzado."
    )
    assert mundo.distancia((INICIO.x, INICIO.y)) <= RADIO_LLEGADA_CM + 1


def test_sin_piezas_sigue_con_la_cola():
    mundo = _Mundo(piezas=[AZUL])
    mundo.ejecutar(dict(TODAS, color="morado"), {"accion": "ir", "casilla": "G8"})
    assert mundo.terminar() == "No veo ninguna pieza morada. Destino alcanzado."
    assert not mundo.brazo.ordenes


def test_sin_camara_de_piezas_se_para():
    mundo = _Mundo()
    mundo.camara_viva = False
    mundo.avanzar(3)
    mensaje = mundo.ejecutar(TODAS).terminar()
    assert mensaje.startswith("La cámara no da datos de las piezas.")
    assert mundo.recorrido == 0


@pytest.mark.parametrize("accion", ["recoger", "depositar"])
def test_sin_brazo_se_rechaza_y_lo_demas_sigue_igual(accion):
    mundo = _Mundo()
    mundo.control._brazo = None
    with pytest.raises(ViajeRechazado, match="Sin el brazo"):
        mundo.ejecutar({"accion": accion})
    estado = mundo.control.estado()
    assert estado["recogida"] is None and estado["puede_agarrar"] is False
    assert mundo.ejecutar({"accion": "ir", "casilla": "G5"}).terminar() == (
        "Destino alcanzado."
    )


def test_la_memoria_dice_si_lleva_una_pieza():
    mundo = _entrenado()
    assert mundo.control.memoria()["lleva_pieza"] is False
    mundo.ejecutar(dict(UNA, color="morado"))
    mundo.hasta(lambda: mundo.fase_recogida() == "llevando")
    assert mundo.control.memoria()["lleva_pieza"] is True


def test_depositar_sin_pieza_no_mueve():
    mundo = _Mundo()
    with pytest.raises(ViajeRechazado, match="No llevo ninguna pieza"):
        mundo.ejecutar({"accion": "depositar"})
    assert mundo.recorrido == 0


def test_el_estado_dice_por_donde_va():
    mundo = _entrenado()
    assert mundo.control.estado()["puede_agarrar"] is True
    mundo.ejecutar(dict(UNA, color="morado"))
    mundo.hasta(lambda: mundo.fase_recogida() == "llevando")
    estado = mundo.control.estado()
    assert json.loads(json.dumps(estado["recogida"])) == {
        "hechas": 0,
        "total": 1,
        "pieza": "2x4 morada",
        "casilla": "G7",
        "fase": "llevando",
    }
    assert estado["destino"] == "Girar hacia la caja"
    mundo.hasta(lambda: mundo.control.estado()["destino"] == "Depósito")


def test_con_el_brazo_en_marcha_la_base_no_sale():
    mundo = _Mundo(replace(CAJA, angulo=CAJA.angulo - 90))
    mundo.brazo.soltar()
    with pytest.raises(ViajeRechazado, match="El brazo se está moviendo"):
        mundo.ejecutar({"accion": "ir", "casilla": "G5"})
    assert mundo.recorrido == 0


def test_un_fallo_al_consultar_el_brazo_no_tumba_el_estado():
    mundo = _entrenado().ejecutar(TODAS)
    averia = Mock(side_effect=OSError("Brazo sin respuesta."))
    mundo.brazo.disponible = mundo.brazo.estado = mundo.brazo.panel = averia
    estado = mundo.control.estado()
    assert estado["activo"] and estado["puede_agarrar"] is False
    assert estado["recogida"]["fase"] == "yendo"
    mundo.avanzar(CICLO_S)
    estado = mundo.control.estado()
    assert not estado["activo"] and "Brazo sin respuesta." in estado["mensaje"]
    assert mundo.orden == PARADA


def test_sin_saber_como_esta_el_brazo_la_base_no_sale():
    mundo = _Mundo()
    mundo.brazo.estado = Mock(side_effect=OSError("Brazo sin respuesta."))
    with pytest.raises(ViajeRechazado, match="No sé cómo está el brazo"):
        mundo.ejecutar({"accion": "ir", "casilla": "G5"})
    assert mundo.recorrido == 0


def test_mover_a_mano_corta_la_recogida_y_el_brazo():
    mundo = _entrenado().ejecutar(TODAS)
    mundo.hasta(lambda: mundo.brazo.actual.fase == "moviendo")
    mundo.control.movimiento_manual(PARADA)
    assert mundo.control.estado()["activo"]
    with pytest.raises(OrdenNoPermitida):
        mundo.control.movimiento_manual((1, 0, 0))
    assert mundo.brazo.actual.fase == "quieto"
    assert "control manual" in mundo.control.estado()["mensaje"]


def _mundo_al_azar(azar):
    sitios = [(x, y) for x in range(15, 106, 10) for y in range(15, 116, 10)]
    piezas = [
        (etiqueta, *sitio)
        for etiqueta, sitio in zip(
            azar.choices(["2x4 morado", "2x2 morado", "2x2 azul"], k=5),
            azar.sample(sitios, 5),
            strict=True,
        )
    ]
    inicio = Postura(
        azar.uniform(25, 90), azar.uniform(25, 105), azar.uniform(-30, 210)
    )
    mundo = _Mundo(inicio, piezas)
    mundo.azar = azar
    mundo.brazo.entrenado = azar.random() < 0.5
    mundo.control.fijar_velocidad(azar.choice([5, 10, 15]))
    mundo.avanzar(1)
    return mundo


def test_secuencias_al_azar_acaban_sin_salirse_ni_tocar_la_caja():
    azar = random.Random(SEMILLA)
    finales = []
    for _ in range(SECUENCIAS):
        mundo = _mundo_al_azar(azar)
        try:
            mundo.ejecutar(dict(TODAS, color="morado"), {"accion": "volver"})
        except ViajeRechazado:
            continue
        finales.append(mundo.terminar())
    assert sum("He " in final for final in finales) >= SECUENCIAS // 2, finales


@pytest.mark.parametrize("fase", ["cogiendo", "llevando"])
def test_corte_breve_conserva_la_recogida_hasta_depositar(fase):
    mundo = _entrenado().ejecutar(UNA)
    mundo.hasta(lambda: mundo.fase_recogida() == fase)
    estado = {"fase": "listo", "espera_wifi": mundo.reloj()}
    mundo.estado = lambda: estado
    mundo.avanzar(1)
    assert mundo.fase_recogida() == fase and mundo.orden == PARADA
    estado.update(espera_wifi=None, wifi_recuperada=mundo.reloj())
    assert mundo.terminar() == f"He dejado 1 pieza en la caja. {AVISO_CAJA}"
    assert mundo.brazo.ordenes == ["coger", "soltar"]
