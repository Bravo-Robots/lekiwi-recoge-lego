"""Las piezas que el robot tapa al trípode: ni duplicadas, ni fantasma."""

import time
from itertools import chain, repeat
from unittest.mock import Mock

import pytest

from malla import Postura
from navegacion import Navegacion
from navegacion_recogida_test import UNA, _entrenado
from navegacion_test import CAJA, MALLA, Simulador
from piezas_malla import PiezaSituada
from plan_ordenes import validar_plan
from seleccion_piezas import MemoriaSuelo
from situacion_ia import describir_situacion
from tripode import LecturaNavegacion

# --- Constantes ---

PIEZA_OCULTA = PiezaSituada("2x4 morado", "G8", 65, 80, 1)
PIEZA_MOVIDA = PiezaSituada("2x4 morado", "I8", 85, 80, 1)
PIEZA_EN_CAJA = PiezaSituada("2x4 morado", "M7", 135, 69, 1)
ROBOT_TAPANDO = Postura(72, 47, 90)
ROBOT_LEJOS = Postura(25, 25, 0)
ROBOT_TAPA_CAJA = Postura(128, 56, 90)


# --- Internas ---


def _lectura(robot, caja=CAJA, instante=None):
    return LecturaNavegacion(
        time.monotonic() if instante is None else instante, MALLA, robot, caja
    )


def _navegacion_real(tripode, ahora=None):
    motor = Mock()
    motor.estado.return_value = {"fase": "listo"}
    reloj = time.monotonic if ahora is None else (lambda: ahora)
    return Navegacion(motor, tripode, reloj=reloj)


# --- Pruebas ---


@pytest.mark.parametrize("metodo", ["lectura_navegacion", "piezas"])
def test_memoria_no_rompe_describir_situacion_si_falla_tripode(metodo):
    tripode = Mock()
    tripode.lectura_navegacion.return_value = _lectura(ROBOT_LEJOS)
    tripode.piezas.return_value = ()
    getattr(tripode, metodo).side_effect = RuntimeError("cámara")
    situacion = describir_situacion(tripode, _navegacion_real(tripode))
    assert situacion["velocidad_cm_s"] == 10
    assert situacion["piezas"] is None


def test_paso_de_giro_no_se_cancela_si_fallan_piezas():
    simulador = Simulador(ROBOT_LEJOS)
    simulador.piezas = Mock(side_effect=RuntimeError("yolo"))
    simulador.control.girar(90)
    simulador.avanzar(1)
    assert "Viaje cancelado por error" not in simulador.control.estado()["mensaje"]


def test_sin_numero_duplicado_si_el_numerador_reutiliza_numero_de_tapada():
    memoria = MemoriaSuelo((PIEZA_OCULTA,))
    resultado = memoria.completar([PIEZA_MOVIDA], _lectura(ROBOT_TAPANDO), 11.0)
    numeros = [pieza.numero for pieza in resultado]
    assert numeros.count(1) == 1


def test_sin_duplicado_si_pieza_en_caja_entro_sin_caja_y_luego_se_tapa():
    tripode = Mock()
    tripode.piezas.return_value = (PIEZA_EN_CAJA,)
    navegacion = _navegacion_real(tripode)
    tripode.lectura_navegacion.return_value = _lectura(ROBOT_LEJOS, caja=None)
    navegacion.memoria()
    tripode.lectura_navegacion.return_value = _lectura(ROBOT_TAPA_CAJA, caja=CAJA)
    situacion = describir_situacion(tripode, navegacion)
    numeros = [pieza["numero"] for pieza in situacion["piezas"]]
    assert numeros.count(1) == 1


def test_sin_duplicado_en_acercarse_si_pieza_desaparece_entre_lecturas():
    tripode = Mock()
    tripode.lectura_navegacion.return_value = _lectura(ROBOT_TAPANDO, instante=10.0)
    tripode.piezas.side_effect = chain([(PIEZA_OCULTA,)] * 2, repeat(()))
    navegacion = _navegacion_real(tripode, ahora=10.0)
    navegacion.memoria()
    navegacion.ejecutar(validar_plan([{"accion": "acercarse", "numero": 1}]))
    assert navegacion.estado()["activo"]


def test_pieza_retirada_mientras_estaba_tapada_se_olvida_tras_fallar_agarre():
    mundo = _entrenado(inicio=Postura(75, 20, 90), piezas=[("2x4 morado", 65, 80)])
    mundo.ejecutar({"accion": "acercarse"}).terminar()
    mundo.suelo.clear()
    mundo.ejecutar(UNA).terminar()
    assert not mundo.control.memoria()["tapadas"]


def test_pieza_cogida_visible_no_reaparece_como_tapada_tras_cogerla():
    mundo = _entrenado(inicio=Postura(25, 80, 0), piezas=[("2x4 morado", 65, 80)])
    assert mundo.ejecutar(UNA | {"depositar": False}).terminar() == "He cogido 1 pieza."
    assert mundo.brazo.actual.lleva_pieza
    mundo.control.memoria()
    mundo.robot = ROBOT_TAPANDO
    mundo.avanzar(1.2)
    assert not mundo.control.memoria()["tapadas"]


@pytest.mark.parametrize(
    ("fase", "lleva", "recordada"),
    [("quieto", False, True), ("moviendo", False, False), ("quieto", True, False)],
)
def test_con_una_pieza_en_alto_no_se_apunta_nada_en_el_suelo(fase, lleva, recordada):
    tripode, brazo = Mock(), Mock()
    brazo.estado.return_value = Mock(fase=fase, lleva_pieza=lleva)
    tripode.lectura_navegacion.return_value = _lectura(ROBOT_TAPANDO)
    navegacion = _navegacion_real(tripode)
    navegacion._brazo = brazo
    tripode.piezas.return_value = (PIEZA_OCULTA,)
    navegacion.memoria()
    brazo.estado.return_value = Mock(fase="quieto", lleva_pieza=False)
    tripode.piezas.return_value = ()
    assert bool(navegacion.memoria()["tapadas"]) is recordada
