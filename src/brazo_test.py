"""Pruebas del brazo solo. La de punta a punta habla con el host ZMQ simulado."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pytest

import agarre
import gesto_soltar
import grabacion_motor
from agarre_test import (
    DESPLEGADO,
    ETIQUETA,
    PLEGADO,
    _a_medio_coger,
    _ajustes,
    _cliente,
    _postura,
    _Simulacion,
    _tanda,
)
from brazo import CORTADO, ENSENANDO, ESPERANDO, SIN_GESTO, Brazo, _piloto_recuperable
from gesto_soltar import crear_gesto, escribir_gesto
from gesto_soltar_test import APERTURA, SOBRE_LA_CAJA, _con, _ensenanza
from grabacion_motor import PINZA, LecturaBrazo, OrdenNoPermitida
from grabacion_motor_test import (
    ARTICULACIONES,
    BASE,
    COLORES_RGB,
    HOMBRO,
    PIEZA,
    TOLERANCIA_COLOR,
    HostConBrazo,
    _esperar,
    _espiar_envios,
    _fase,
    _sesion,
)
from grabacion_servidor import ConfiguracionServidor, ContextoServidor
from recogida import Recogida

# --- Constantes ---

GIRO_MUNECA = "arm_wrist_roll.pos"
NATURAL = dict(zip(ARTICULACIONES, map(float, gesto_soltar.NATURAL)))
CERRADA = 1.2
PASO_LEADER = 4.0

# --- Tipos ---


class MotorFalso:
    leader_pedido = True

    def __init__(self):
        self.lectura = LecturaBrazo()
        self.oyente = None
        self.paradas = 0
        self.planificar = None

    def al_cerrar(self, cerrar):
        self.cerrar = cerrar

    def lectura_brazo(self):
        return replace(self.lectura, escuchando=self.oyente is not None)

    def escuchar_brazo(self, oyente):
        self.oyente = oyente

    def dejar_de_escuchar(self):
        escuchando, self.oyente = self.oyente is not None, None
        return escuchando

    def conducir(self, planificar, *, probar=False):
        self.planificar = planificar
        self.lectura = LecturaBrazo("moviendo")

    def parar_movimiento(self):
        self.paradas += 1


class HostPlegado(HostConBrazo):
    """Arranca plegado y apretando una pieza hasta que la pinza se abre lo bastante."""

    def __init__(self):
        super().__init__()
        self.maestro.postura = NATURAL | {"gripper": CERRADA}
        self.postura = {f"arm_{nombre}.pos": valor for nombre, valor in NATURAL.items()}
        self.topes[PINZA] = (PIEZA, 100.0)

    def _mover(self, orden):
        super()._mover(orden)
        if self.postura[PINZA] > PIEZA + 2:
            self.topes.clear()


# --- Internas ---


@pytest.fixture
def motor_falso():
    return MotorFalso()


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "soltar.json"


@pytest.fixture
def aprendido(motor_falso, ruta):
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    return Brazo(motor_falso, ruta)


def _dar_ensenanza(motor_falso, puntos):
    for punto in puntos:
        postura = dict(zip(gesto_soltar.ARTICULACIONES, punto))
        motor_falso.oyente(postura, postura)


def _llevar_leader(host, destino):
    """Mueve el leader a mano, deprisa, y espera a que el robot llegue."""
    destino = dict(zip(ARTICULACIONES, destino))
    while host.maestro.postura != destino:
        siguiente = {}
        for nombre, valor in host.maestro.postura.items():
            falta = destino[nombre] - valor
            siguiente[nombre] = valor + max(-PASO_LEADER, min(PASO_LEADER, falta))
        host.maestro.postura = siguiente
        cantidad = len(host.ordenes)
        _esperar(lambda anterior=cantidad: len(host.ordenes) > anterior)
    _esperar(lambda: _cerca(host, destino))


def _cerca(host, destino):
    return all(
        abs(host.postura[f"arm_{nombre}.pos"] - valor) < 1
        for nombre, valor in destino.items()
        if nombre != "gripper"
    )


def _ensenar_con_el_leader(brazo, host):
    plegado = tuple((NATURAL | {"gripper": CERRADA}).values())
    caja = _con(SOBRE_LA_CAJA, hombro=-50.0, codo=60.0, pinza=CERRADA)
    abierta = _con(caja, pinza=APERTURA)
    brazo.ensenar()
    for destino in (caja, abierta, caja, plegado):
        _llevar_leader(host, destino)
    brazo.guardar()
    return caja


def _comprobar_camaras(muestra):
    camaras = (
        "observation.images.base_0_rgb",
        "observation.images.left_wrist_0_rgb",
    )
    for clave, color in zip(camaras, COLORES_RGB.values()):
        np.testing.assert_allclose(
            muestra.features[clave][0, 0], color, atol=TOLERANCIA_COLOR
        )


# --- Pruebas ---


def test_sin_ajustes_no_hay_agarre(motor_falso, ruta):
    brazo = Brazo(motor_falso, ruta)
    assert brazo.disponible() and not brazo.agarre_configurado
    with pytest.raises(OrdenNoPermitida, match="no sé agarrar"):
        brazo.coger("2x4 morado")


def test_ajustes_invalidos_no_impiden_usar_el_brazo(motor_falso, ruta):
    ruta.with_name("agarre.json").write_text("{")
    brazo = Brazo(motor_falso, ruta)
    assert brazo.agarre_configurado
    assert "agarre.json" in brazo.disponible()
    with pytest.raises(OrdenNoPermitida, match="agarre.json"):
        brazo.coger(ETIQUETA)
    brazo.ensenar()
    assert brazo.panel()["ensenando"]


def test_selector_del_brazo_rechaza_cambio_en_movimiento(
    motor_falso, ruta, monkeypatch
):
    _ajustes(ruta.parent)
    monkeypatch.setattr(agarre.RemoteClient, "connect", lambda _: _cliente())
    brazo = Brazo(motor_falso, ruta)
    try:
        _esperar(lambda: brazo.disponible() is None)
        assert brazo.panel()["agarre"] == {"modelo": "pi05", "motivo": None}
        motor_falso.lectura = LecturaBrazo("moviendo")
        with pytest.raises(OrdenNoPermitida, match="moviendo"):
            brazo.cambiar_modelo("vla_jepa")
        assert brazo.panel()["agarre"]["modelo"] == "pi05"
        motor_falso.lectura = LecturaBrazo()
        brazo.cambiar_modelo("vla_jepa")
        _esperar(lambda: brazo.disponible() == agarre.INCOMPATIBLE)
        assert brazo.panel()["agarre"] == {
            "modelo": "vla_jepa",
            "motivo": agarre.INCOMPATIBLE,
        }
    finally:
        motor_falso.cerrar()


def test_servidor_caido_a_mitad_del_agarre(tmp_path, monkeypatch):
    cliente = _cliente()
    cliente.infer.side_effect = [_tanda(postura=DESPLEGADO), TimeoutError()]
    monkeypatch.setattr(agarre.RemoteClient, "connect", lambda _: cliente)
    _ajustes(tmp_path)
    with _sesion(tmp_path / "dataset", HostPlegado) as (motor, host):
        host.topes.clear()
        enviadas = _espiar_envios(motor)
        brazo = Brazo(motor, tmp_path / "soltar.json")
        motor.activar_seguimiento()
        _esperar(lambda: enviadas and brazo.disponible() is None)
        brazo.ensenar()
        with pytest.raises(OrdenNoPermitida, match="Guarda o descarta"):
            brazo.coger(ETIQUETA)
        brazo.descartar()
        brazo.coger(ETIQUETA)
        _esperar(lambda: brazo.estado().fase == "fallo")
        assert "no responde" in brazo.estado().motivo
        assert motor.lectura_brazo().mando == "sostenido"
        assert enviadas[-1][HOMBRO] == DESPLEGADO[HOMBRO]
        assert all(orden[clave] == 0 for orden in enviadas for clave in BASE)
        _comprobar_camaras(cliente.infer.call_args.args[0].observation)
    cliente.close.assert_called_once()


@pytest.mark.parametrize(
    "caso",
    [
        (None, None, False),
        (8.5, None, False),
        (3.6, 3.3, False),
        (4.6, 4.4, False),
        (19.1, 19.7, False),
        (2.5, 0.0, False),
        (5.0, 1.3, True),
        (8.5, 1.1, True),
        (35.0, 35.0, False),
    ],
)
def test_sabe_si_lleva_pieza(motor_falso, ruta, caso):
    pinza, ordenada, lleva = caso
    motor_falso.lectura = LecturaBrazo(pinza=pinza, pinza_ordenada=ordenada)
    assert Brazo(motor_falso, ruta).estado().lleva_pieza is lleva


def test_sin_gesto_no_suelta(motor_falso, ruta):
    brazo = Brazo(motor_falso, ruta)
    assert brazo.panel() == {
        "agarre": None,
        "aprendido": False,
        "ensenando": False,
        "moviendo": False,
        "segundos": 0.0,
        "mensaje": SIN_GESTO,
    }
    with pytest.raises(OrdenNoPermitida, match="Enséñame"):
        brazo.soltar()


def test_sin_admin_no_pide_ensenar_ni_plegar_a_mano(motor_falso, ruta):
    motor_falso.leader_pedido = False
    brazo = Brazo(motor_falso, ruta)
    assert "administrador" in brazo.panel()["mensaje"]
    with pytest.raises(OrdenNoPermitida, match="administrador"):
        brazo.soltar()
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    brazo = Brazo(motor_falso, ruta)
    motor_falso.conducir = lambda planificar, **_: planificar(DESPLEGADO, dict)
    with pytest.raises(OrdenNoPermitida, match="Llevar a reposo"):
        brazo.soltar()
    motor_falso.leader_pedido = True
    with pytest.raises(OrdenNoPermitida, match="leader"):
        brazo.soltar()


def test_un_archivo_danado_no_rompe_la_app(motor_falso, ruta):
    ruta.write_text("{")
    brazo = Brazo(motor_falso, ruta)
    assert not brazo.panel()["aprendido"]
    assert "dañado" in brazo.panel()["mensaje"]
    with pytest.raises(OrdenNoPermitida):
        brazo.soltar()
    motor_falso.leader_pedido = False
    assert "administrador" in brazo.panel()["mensaje"]


def test_soltar_empieza_moviendo_y_cancelar_llega_al_motor(motor_falso, aprendido):
    aprendido.soltar()
    assert aprendido.estado().fase == "moviendo"
    assert aprendido.panel()["moviendo"]
    aprendido.cancelar()
    aprendido.cancelar()
    assert motor_falso.paradas == 2


def test_lejos_de_la_natural_es_una_orden_no_permitida(motor_falso, aprendido):
    lejos = dict.fromkeys(gesto_soltar.ARTICULACIONES, 0.0)
    motor_falso.conducir = lambda planificar, **_: planificar(lejos, dict)
    with pytest.raises(OrdenNoPermitida, match="lejos"):
        aprendido.soltar()


def test_ensenar_guardar_y_recordar_al_reabrir(motor_falso, ruta):
    brazo = Brazo(motor_falso, ruta)
    brazo.ensenar()
    assert brazo.panel()["mensaje"] == ENSENANDO
    with pytest.raises(OrdenNoPermitida, match="Ya me"):
        brazo.ensenar()
    _dar_ensenanza(motor_falso, _ensenanza())
    brazo.guardar()
    assert motor_falso.oyente is None
    for conocido in (brazo, Brazo(motor_falso, ruta)):
        panel = conocido.panel()
        assert panel["aprendido"] and not panel["ensenando"]
        assert 10 < panel["segundos"] < 30
        assert "no sé soltar" not in panel["mensaje"]


def test_un_gesto_malo_no_borra_el_bueno(motor_falso, aprendido, ruta):
    antes = ruta.read_bytes()
    aprendido.ensenar()
    with pytest.raises(OrdenNoPermitida, match="Guarda o descarta"):
        aprendido.soltar()
    _dar_ensenanza(motor_falso, _ensenanza()[:40])
    with pytest.raises(ValueError, match="Acaba"):
        aprendido.guardar()
    panel = aprendido.panel()
    assert panel["aprendido"] and not panel["ensenando"]
    assert "Acaba" in panel["mensaje"]
    assert ruta.read_bytes() == antes
    aprendido.soltar()


def test_sin_disco_se_dice_y_queda_el_anterior(motor_falso, aprendido, monkeypatch):
    anterior = aprendido._gesto
    aprendido.ensenar()
    _dar_ensenanza(motor_falso, _ensenanza())

    def _sin_disco(*_):
        raise OSError("disco lleno")

    monkeypatch.setattr("brazo.escribir_gesto", _sin_disco)
    with pytest.raises(ValueError, match="disco lleno"):
        aprendido.guardar()
    assert aprendido._gesto is anterior


def test_descartar_y_guardar_sin_ensenar(motor_falso, ruta):
    brazo = Brazo(motor_falso, ruta)
    brazo.descartar()
    with pytest.raises(OrdenNoPermitida, match="no me estás"):
        brazo.guardar()
    brazo.ensenar()
    brazo.descartar()
    assert motor_falso.oyente is None
    assert not ruta.exists()


def test_una_pausa_descarta_la_ensenanza_y_pide_repetirla(motor_falso, aprendido, ruta):
    antes = ruta.read_bytes()
    aprendido.ensenar()
    _dar_ensenanza(motor_falso, _ensenanza())
    motor_falso.oyente = None
    with pytest.raises(ValueError, match="Repite el gesto entero"):
        aprendido.guardar()
    panel = aprendido.panel()
    assert (panel["ensenando"], panel["mensaje"]) == (False, CORTADO)
    assert ruta.read_bytes() == antes
    aprendido.ensenar()
    motor_falso.oyente = None
    assert not aprendido.panel()["ensenando"]
    aprendido.ensenar()
    assert aprendido.panel()["mensaje"] == ENSENANDO


def test_corte_al_retirar_el_oyente_no_guarda(motor_falso, aprendido, ruta):
    antes = ruta.read_bytes()
    aprendido.ensenar()
    _dar_ensenanza(motor_falso, _ensenanza())
    motor_falso.dejar_de_escuchar = lambda: False
    with pytest.raises(ValueError, match="Repite el gesto entero"):
        aprendido.guardar()
    assert ruta.read_bytes() == antes


def test_el_panel_cuenta_como_acabo(motor_falso, aprendido):
    motor_falso.lectura = LecturaBrazo("fallo", "Ha chocado.")
    assert aprendido.panel()["mensaje"] == "Ha chocado."
    motor_falso.lectura = LecturaBrazo("hecho", mando="sostenido")
    assert aprendido.panel()["mensaje"] == ESPERANDO


def test_de_punta_a_punta(tmp_path):
    """Enseñar con el leader, guardar, repetir con una pieza, sostener y mover la base."""
    with _sesion(tmp_path / "dataset", HostPlegado) as (motor, host):
        ruta = tmp_path / "soltar.json"
        enviadas = _espiar_envios(motor)
        motor.activar_seguimiento()
        _esperar(lambda: enviadas)
        caja = _ensenar_con_el_leader(Brazo(motor, ruta), host)
        host.topes[PINZA] = (PIEZA, 100.0)

        brazo = Brazo(motor, ruta)
        _esperar(lambda: brazo.estado().lleva_pieza)
        cantidad = len(enviadas)
        host.maestro.falla = True
        brazo.soltar()
        assert brazo.estado().fase == "moviendo"
        _esperar_gesto(brazo)
        _comprobar_repeticion(enviadas[cantidad:], caja)

        assert brazo.estado().fase == "hecho"
        assert not brazo.estado().lleva_pieza
        estado = motor.estado()
        assert (estado["fase"], estado["brazo"]) == ("listo", "sostenido")
        motor.mover_base(1, 0, 0)
        _esperar(lambda: enviadas[-1]["x.vel"] > 0)
        assert _posturas(enviadas[-1:]) == [tuple(NATURAL.values())]


def _esperar_gesto(brazo):
    for _ in range(3):
        try:
            _esperar(lambda: brazo.estado().fase != "moviendo")
        except TimeoutError:
            continue
        return
    raise TimeoutError(brazo.panel())


def _posturas(ordenes):
    return [
        tuple(orden[f"arm_{nombre}.pos"] for nombre in ARTICULACIONES)
        for orden in ordenes
    ]


def _comprobar_repeticion(ordenes, caja):
    assert all(orden[clave] == 0 for orden in ordenes for clave in BASE)
    posturas = _posturas(ordenes)
    abiertas = [postura for postura in posturas if postura[-1] > CERRADA + 0.01]
    assert abs(abiertas[0][1] - (caja[1] - gesto_soltar.CAIDA[1])) < 2
    assert max(postura[-1] for postura in posturas) == pytest.approx(APERTURA, abs=1)
    assert max(postura[1] for postura in posturas) < caja[1] + 1
    assert posturas[-1] == tuple(NATURAL.values())


def test_parar_a_mitad_del_gesto_no_suelta_la_pieza(tmp_path):
    ruta = tmp_path / "soltar.json"
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    with _sesion(tmp_path / "dataset", HostPlegado) as (motor, host):
        enviadas = _espiar_envios(motor)
        motor.activar_seguimiento()
        _esperar(lambda: enviadas)
        brazo = Brazo(motor, Path(ruta))
        _esperar(lambda: brazo.estado().lleva_pieza)
        brazo.soltar()
        _esperar(lambda: host.postura["arm_shoulder_lift.pos"] > -95)
        brazo.cancelar()
        brazo.cancelar()
        _fase(motor, "pausado")
        assert brazo.estado().fase == "quieto"
        assert "parado" in brazo.panel()["mensaje"]
        assert enviadas[-1][PINZA] == CERRADA
        assert brazo.estado().lleva_pieza
        with pytest.raises(OrdenNoPermitida):
            brazo.soltar()


def test_probar_en_pausa_sin_leader_y_escape(tmp_path):
    ruta = tmp_path / "soltar.json"
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    with _sesion(tmp_path / "dataset", HostPlegado) as (motor, host):
        host.maestro.falla = True
        _esperar(lambda: "leader" in motor.estado()["mensaje"])
        brazo = Brazo(motor, ruta)
        brazo.soltar(probar=True)
        _esperar(lambda: host.ordenes)
        for nombre, valor in NATURAL.items():
            assert host.ordenes[0][f"arm_{nombre}.pos"] == valor
        brazo.cancelar()
        _fase(motor, "pausado")
        assert brazo.estado().fase == "quieto"


def _cortar_wifi(simulacion):
    motor = simulacion.motor
    motor._ultima_lectura[grabacion_motor.IMAGEN] = simulacion.ahora
    simulacion.ahora += 0.6
    motor._postura_nueva = False
    motor._detectar_cortes(simulacion.ahora)
    motor._dirigir(None, simulacion.ahora)
    assert motor.estado()["mensaje"] == "Wifi floja, espero…"
    simulacion.ahora += 0.4
    simulacion._observar()
    motor._recibir(grabacion_motor.IMAGEN, simulacion.ahora)
    motor._dirigir(None, simulacion.ahora)
    assert motor.estado()["espera_wifi"] is None


@pytest.fixture
def agarre_simulado(tmp_path):
    simulacion = _Simulacion(tmp_path)

    def reloj():
        return simulacion.ahora

    with (
        patch.object(grabacion_motor.time, "monotonic", reloj),
        patch.object(agarre, "monotonic", reloj),
    ):
        yield simulacion


@pytest.mark.parametrize("escape", [False, True])
def test_parar_recogida_activa_pliega_pero_no_reinicia(
    agarre_simulado, tmp_path, escape
):
    simulacion = _a_medio_coger(lambda: agarre_simulado)
    motor, brazo = simulacion.motor, simulacion.brazo
    ajustes = ConfiguracionServidor(
        crear_brazo=lambda _: brazo, ruta_admin=tmp_path / "admin.json"
    )
    contexto = ContextoServidor(motor, ajustes)
    recogida = Mock(spec=Recogida)
    recogida.cancelar.side_effect = brazo.cancelar
    contexto.navegacion._viaje = recogida
    motor._viajando = True
    if escape:
        contexto.parar_viaje()
    else:
        contexto.parar_y_plegar()
        assert brazo.volviendo()
        simulacion.ciclo()
        contexto.parar_y_plegar()
    motor._cliente = Mock()
    simulacion.ciclo()
    assert motor.estado()["fase"] == "pausado"
    assert motor.estado()["necesita_reposo"]
    contexto.parar_y_plegar()
    assert motor.estado()["fase"] == "pausado"
    assert not brazo.plegar()


@pytest.mark.parametrize("de_vuelta", [False, True])
def test_un_segundo_de_corte_en_agarre_con_peticion_pendiente(
    agarre_simulado, de_vuelta
):
    simulacion = agarre_simulado
    motor = simulacion.motor
    simulacion.iniciar()
    primera = simulacion.hasta_peticion()
    primera.respuesta = [_postura(DESPLEGADO)]
    simulacion.pieza = PIEZA
    if de_vuelta:
        primera.respuesta.append(_postura(PLEGADO))
    anterior = simulacion.hasta_peticion()
    orden = dict(motor._orden)
    limite = motor._limite_piloto
    anterior.respuesta = [_postura(DESPLEGADO | {HOMBRO: -40})]
    _cortar_wifi(simulacion)
    assert anterior.anulada and motor._orden == orden
    assert motor._limite_piloto == pytest.approx(limite + 1)
    if not de_vuelta:
        nueva = simulacion.hasta_peticion()
        assert nueva.vista[0] > anterior.vista[0]
        assert nueva.vista[1] is not anterior.vista[1]
        assert motor._orden == orden
        nueva.respuesta = [_postura(PLEGADO)]
    while peticion := simulacion.hasta_peticion():
        peticion.respuesta = [_postura(PLEGADO)]
    assert simulacion.brazo.estado().fase == "hecho"
    assert simulacion.brazo.estado().lleva_pieza


def test_a_la_vuelta_no_acaba_con_la_muneca_girada():
    plegado = grabacion_motor.PLEGADO | {"arm_shoulder_pan.pos": 0, GIRO_MUNECA: 0}
    girada = plegado | {GIRO_MUNECA: grabacion_motor.GIRO_PLEGADO + 15}
    vista = [0.0, plegado | {"arm_shoulder_lift.pos": -50}]

    def enderezar(orden, _):
        while orden[GIRO_MUNECA] > 0:
            orden = orden | {GIRO_MUNECA: orden[GIRO_MUNECA] - 1}
            yield orden

    conducir = _piloto_recuperable(enderezar)
    next(conducir(girada, lambda: vista))
    vista[1] = girada
    for orden in conducir(girada, lambda: vista):
        vista[:] = vista[0] + grabacion_motor.PERIODO, orden
    assert grabacion_motor.esta_plegado(vista[1])


def _recoger_y_soltar(motor, brazo, cliente):
    abajo, arriba = _tanda(postura=DESPLEGADO), _tanda()
    cliente.infer.side_effect = [abajo, arriba, arriba, arriba]
    motor.iniciar_viaje()
    _esperar(lambda: motor._partida is None and brazo.disponible() is None)
    brazo.coger(ETIQUETA)
    _esperar_gesto(brazo)
    assert brazo.estado().fase == "hecho" and brazo.estado().lleva_pieza
    brazo.soltar()
    _esperar_gesto(brazo)
    assert brazo.estado().fase == "hecho" and not brazo.estado().lleva_pieza
    motor.terminar_viaje()


def _cortar_y_reconectar(motor, host, brazo):
    motor.iniciar_viaje()
    brazo.coger(ETIQUETA)
    _esperar(
        lambda: (
            host.postura[HOMBRO]
            > DESPLEGADO[HOMBRO] - grabacion_motor.TOLERANCIA_PLEGADO
        )
    )
    host.activo = False
    _fase(motor, "pausado")
    motor.terminar_viaje()
    assert brazo.estado().fase == "fallo"
    anterior = motor._cliente
    motor.reconectar()
    _esperar(lambda: not anterior.is_connected)
    host.activo = True
    _esperar(lambda: motor.estado()["necesita_reposo"])
    enviadas = _espiar_envios(motor)
    _esperar(lambda: motor._estables >= grabacion_motor.IMAGENES_QUIETAS)
    assert motor.estado()["fase"] == "pausado" and not enviadas
    assert motor.estado()["mensaje"] == "Reconectado."
    return enviadas


def _comprobar_vuelta(enviadas, partida):
    assert enviadas[0] == pytest.approx(partida | grabacion_motor.BASE_QUIETA)
    assert all(orden[clave] == 0 for orden in enviadas for clave in BASE)
    paso = np.abs(np.diff(_posturas(enviadas), axis=0)).max()
    limite = grabacion_motor.VELOCIDAD_BRAZO
    assert paso <= limite or paso == pytest.approx(limite)


def test_recogida_sin_admin_corte_reposo_y_siguiente_orden(tmp_path, monkeypatch):
    cliente = _cliente()
    monkeypatch.setattr(agarre.RemoteClient, "connect", lambda _: cliente)
    _ajustes(tmp_path)
    ruta = tmp_path / "soltar.json"
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    with _sesion(tmp_path / "datos", HostPlegado, admin=False) as (motor, host):
        assert not motor.estado()["mensaje"]
        assert not motor.estado()["reconexion"]["disponible"]
        assert not host.ordenes
        brazo = Brazo(motor, ruta)
        _recoger_y_soltar(motor, brazo, cliente)
        cliente.infer.side_effect = None
        enviadas = _cortar_y_reconectar(motor, host, brazo)
        partida = dict(host.postura)
        brazo.llevar_a_reposo()
        _esperar_gesto(brazo)
        _comprobar_vuelta(enviadas, partida)
        assert brazo.estado().fase == "hecho"
        assert grabacion_motor.esta_plegado(host.postura)
        motor.iniciar_viaje()
        motor.mover_base(1, 0, 0)
        _esperar(lambda: enviadas[-1]["x.vel"] > 0)
        motor.terminar_viaje()
