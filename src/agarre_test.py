"""Pruebas del piloto sin robot, pesos ni red."""

import json
from contextlib import closing, contextmanager
from queue import SimpleQueue
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from lerobot.inference import ExecutionMode, PolicyCapabilities
from lerobot.remote_inference.codec import decode_message, encode_message
from lerobot.remote_inference.server import SessionWorker
from pyarrow import parquet

import agarre
import grabacion_motor as motor
from brazo import Brazo
from grabacion_motor_test import (
    COLORES_RGB,
    HOMBRO,
    PIEZA,
    PLAZO,
    TOLERANCIA_COLOR,
    _esperar,
)

# --- Constantes ---

ETIQUETA = "2x4 morado"
TAREA = "Pick up the purple 2x4 LEGO brick"
CAMARAS = {
    "pi05": ("left_wrist_0_rgb", "base_0_rgb"),
    "vla_jepa": ("exterior_1_left", "exterior_2_left"),
}
CANTIDADES = {"pi05": (50, 25), "vla_jepa": (15, 15)}
PLEGADO = dict(zip(motor.RANGO_BRAZO, (1.5, -102.5, 95.5, 72.2, 0.0, 1.5)))
DESPLEGADO = PLEGADO | {HOMBRO: -70.0}
IMAGENES = {
    nombre: np.full(agarre.FORMA_RGB, color, np.uint8)
    for nombre, color in COLORES_RGB.items()
}
DIRECCION = "tcp/127.0.0.1:7447"
PASO = 0.5
CODO = "arm_elbow_flex.pos"
ESPERA_SIMULADA_S = 1.5
RESPUESTA_BRAZO = 0.25
TOLERANCIA = 1e-9
PLAZO_SIMULADO_S = 180


# --- Internas ---


def _ajustes(carpeta, nombre="pi05"):
    ruta = carpeta / "agarre.json"
    ruta.write_text(json.dumps({"direccion": DIRECCION, "modelo": nombre}))
    return ruta


def _vista():
    base = dict.fromkeys(motor.BASE_QUIETA, 1.0)
    return monotonic(), PLEGADO | IMAGENES | base


def _tanda(nombre="pi05", postura=PLEGADO):
    cantidad, _ = CANTIDADES[nombre]
    fila = [*postura.values(), *([1.0] * len(motor.BASE_QUIETA))]
    valores = np.tile(np.array(fila, dtype=np.float32), (cantidad, 1))
    return SimpleNamespace(
        canonical_actions=valores,
        model_actions=None,
        execution_steps=cantidad,
        server_durations={},
    )


def _cliente():
    cliente = Mock(present=True, generation=0)
    cliente.capabilities.execution_steps = CANTIDADES["pi05"][0]
    cliente.infer.return_value = _tanda(postura=DESPLEGADO)
    return cliente


@contextmanager
def _conexion(ruta):
    conexion = agarre.Agarre(ruta)
    try:
        yield conexion
    finally:
        conexion.cerrar()


@contextmanager
def _conectado(ruta, cliente):
    with (
        patch.object(agarre.RemoteClient, "connect", return_value=cliente),
        _conexion(ruta) as conexion,
    ):
        _esperar(lambda: conexion.disponible() is None)
        yield conexion
    cliente.close.assert_called_once()


def _transporte(servidor):
    """Solo se sustituye Zenoh. Los sobres, el JPEG y la sesión son de LeRobot."""
    transporte = Mock()
    canal = Mock(dropped=0, oversized=0)
    respuestas = SimpleQueue()
    canal.get = respuestas.get
    transporte.subscribe.return_value = canal
    transporte.subscribe_liveliness.return_value = Mock(
        dropped=0, get=SimpleQueue().get
    )

    def intercambio(datos):
        respuesta = servidor.submit(decode_message(datos)).result(timeout=PLAZO)
        return encode_message(respuesta)

    transporte.query.side_effect = lambda _, datos, *a, **k: [intercambio(datos)]
    transporte.publish.side_effect = lambda _, datos: respuestas.put(intercambio(datos))
    return transporte


@contextmanager
def _servidor(nombre):
    cantidad, ejecutar = CANTIDADES[nombre]
    politica = Mock()
    politica.capabilities = PolicyCapabilities(
        (ExecutionMode.CHUNK,),
        cantidad,
        cantidad,
        motor.PERIODO,
        agarre._entradas(agarre.MODELOS[nombre]),
        agarre._vector("action"),
    )
    tanda = _tanda(nombre)
    tanda.canonical_actions[:, 0] += PASO * np.arange(1, cantidad + 1)
    tanda.canonical_actions[ejecutar:, 0] = -100
    politica.predict.return_value = tanda
    servidor = SessionWorker(
        politica,
        deployment=f"lekiwi_{nombre}",
        artifact_identity="prueba",
        semantics="lekiwi-grados-pinza-porcentaje",
    )
    with (
        closing(servidor),
        patch(
            "lerobot.remote_inference.client.ZenohTransport",
            return_value=_transporte(servidor),
        ),
    ):
        yield politica
        assert servidor.session_id is None


def _verificar_muestra(nombre, muestra):
    assert muestra.task == TAREA
    primera, segunda = (f"observation.images.{camara}" for camara in CAMARAS[nombre])
    assert tuple(muestra.features) == ("observation.state", primera, segunda)
    estado = muestra.features["observation.state"]
    assert estado.dtype == np.float32
    np.testing.assert_allclose(estado, [*PLEGADO.values(), 0, 0, 0])
    orden = ("wrist", "front") if nombre == "pi05" else ("front", "wrist")
    for clave, camara in zip((primera, segunda), orden):
        imagen = muestra.features[clave]
        assert imagen.shape == (480, 640, 3) and imagen.dtype == np.uint8
        np.testing.assert_allclose(
            imagen[0, 0], COLORES_RGB[camara], atol=TOLERANCIA_COLOR
        )


def _consumir_tanda(piloto, nombre):
    giro = "arm_shoulder_pan.pos"
    _esperar(lambda: next(piloto)[giro] == PLEGADO[giro] + PASO)
    _, ejecutar = CANTIDADES[nombre]
    for ciclo in range(2, ejecutar + 1):
        orden = next(piloto)
        assert orden.keys() == motor.RANGO_BRAZO.keys()
        assert orden[giro] == PLEGADO[giro] + PASO * ciclo
    return orden


# --- Pruebas ---


@pytest.mark.parametrize("nombre", CAMARAS)
def test_ida_y_vuelta_solo_la_primera_parte_y_otra_vista(tmp_path, nombre):
    ruta = _ajustes(tmp_path, nombre)
    with _servidor(nombre) as politica, _conexion(ruta) as conexion:
        _esperar(lambda: conexion.disponible() is None)
        assert conexion._conexion._config.encoding == "jpeg"
        vista = _vista()
        piloto = conexion.piloto(ETIQUETA)(PLEGADO, lambda: vista)
        assert next(piloto) == PLEGADO
        ultima = _consumir_tanda(piloto, nombre)
        muestra = politica.predict.call_args.args[0]
        _verificar_muestra(nombre, muestra)
        assert muestra.capture_time == vista[0]
        assert next(piloto) == ultima
        assert politica.predict.call_count == 1
        vista = monotonic(), DESPLEGADO | IMAGENES
        assert next(piloto) == ultima
        _esperar(lambda: politica.predict.call_count == 2)
        nueva = politica.predict.call_args.args[0]
        assert nueva.observation_id != muestra.observation_id
        assert nueva.capture_time == vista[0]
        assert nueva.features[agarre.ESTADO][1] == DESPLEGADO[HOMBRO]
        piloto.close()


@pytest.mark.parametrize(
    "etiqueta, motivo", [("2x8 azul", "tamaño"), ("2x4 rojo", "color")]
)
def test_etiqueta_desconocida(tmp_path, etiqueta, motivo):
    with (
        _conectado(_ajustes(tmp_path), _cliente()) as conexion,
        pytest.raises(motor.OrdenNoPermitida, match=motivo),
    ):
        conexion.piloto(etiqueta)


def test_caido_al_empezar_reintenta_sin_bloquear(tmp_path, monkeypatch):
    reintento = Event()
    cliente = _cliente()

    def conectar(_):
        if not reintento.is_set():
            raise ConnectionError
        return cliente

    monkeypatch.setattr(agarre, "REINTENTO_S", motor.PERIODO)
    monkeypatch.setattr(agarre.RemoteClient, "connect", conectar)
    with _conexion(_ajustes(tmp_path)) as conexion:
        _esperar(lambda: conexion.disponible() == agarre.SIN_SERVIDOR)
        with pytest.raises(motor.OrdenNoPermitida, match="no responde"):
            conexion.piloto(ETIQUETA)
        reintento.set()
        _esperar(lambda: conexion.disponible() is None)
        cliente.present = False
        _esperar(lambda: conexion.disponible() == agarre.SIN_SERVIDOR)


def test_cambio_descarta_respuesta_sin_esperar_al_cliente_anterior(tmp_path):
    liberar = Event()
    anterior, nuevo = _cliente(), _cliente()
    nuevo.capabilities.execution_steps = CANTIDADES["vla_jepa"][0]
    nuevo.infer.return_value = _tanda("vla_jepa", PLEGADO | {HOMBRO: -104.0})

    def responder(solicitud, cancelled):
        liberar.wait(PLAZO)
        return _tanda(postura=DESPLEGADO)

    anterior.infer.side_effect = responder
    with (
        patch.object(agarre.RemoteClient, "connect", side_effect=[anterior, nuevo]),
        _conexion(_ajustes(tmp_path)) as conexion,
    ):
        _esperar(lambda: conexion.disponible() is None)
        piloto = conexion.piloto(ETIQUETA)(PLEGADO, _vista)
        assert next(piloto) == PLEGADO
        _esperar(lambda: anterior.infer.called)
        conexion.cambiar_modelo("vla_jepa")
        _esperar(lambda: conexion.disponible() is None)
        anterior.close.assert_not_called()
        liberar.set()
        _esperar(lambda: anterior.close.called)
        with pytest.raises(motor.FalloAgarre):
            next(piloto)
        actual = conexion.piloto(ETIQUETA)(PLEGADO, _vista)
        _esperar(lambda: next(actual)[HOMBRO] == -104.0)
        actual.close()
    nuevo.close.assert_called_once()


def test_cambio_conserva_ajustes_y_permite_volver_si_no_responde(tmp_path):
    ruta = _ajustes(tmp_path)
    ajustes = json.loads(ruta.read_text()) | {"otros": {"clave": "ñ"}}
    ruta.write_text(json.dumps(ajustes))
    conexiones = [_cliente(), ConnectionError(), _cliente()]
    with (
        patch.object(
            agarre.RemoteClient, "connect", side_effect=conexiones
        ) as conectar,
        _conexion(ruta) as conexion,
    ):
        _esperar(lambda: conexion.disponible() is None)
        conexion.cambiar_modelo("vla_jepa")
        _esperar(lambda: conexion.disponible() == agarre.SIN_SERVIDOR)
        assert conexion.modelo == "vla_jepa"
        assert json.loads(ruta.read_text()) == ajustes | {"modelo": "vla_jepa"}
        conexion.cambiar_modelo("pi05")
        _esperar(lambda: conexion.disponible() is None)
        assert json.loads(ruta.read_text()) == ajustes
        assert [llamada.args[0].endpoint for llamada in conectar.call_args_list] == [
            DIRECCION,
            "tcp/127.0.0.1:7448",
            DIRECCION,
        ]


def test_fallo_al_reemplazar_conserva_modelo_y_archivo(tmp_path):
    ruta = _ajustes(tmp_path)
    original = ruta.read_bytes()
    with _conectado(ruta, _cliente()) as conexion:
        with (
            patch.object(agarre.Path, "replace", side_effect=OSError),
            pytest.raises(motor.OrdenNoPermitida, match="guardar"),
        ):
            conexion.cambiar_modelo("vla_jepa")
        assert conexion.modelo == "pi05" and conexion.disponible() is None
        assert ruta.read_bytes() == original
        assert list(tmp_path.iterdir()) == [ruta]


def test_respuesta_tardia_tras_cancelar(tmp_path):
    liberar = Event()
    cliente = _cliente()

    def responder(solicitud, cancelled):
        if cliente.infer.call_count == 1:
            assert liberar.wait(PLAZO)
            assert cancelled()
            return _tanda(postura=DESPLEGADO)
        return _tanda(postura=PLEGADO | {HOMBRO: -104.0})

    cliente.infer.side_effect = responder
    with _conectado(_ajustes(tmp_path), cliente) as conexion:
        planificar = conexion.piloto(ETIQUETA)
        anterior = planificar(PLEGADO, _vista)
        assert next(anterior) == PLEGADO
        _esperar(lambda: cliente.infer.called)
        assert next(anterior) == PLEGADO
        anterior.close()
        nuevo = planificar(PLEGADO, _vista)
        assert next(nuevo) == PLEGADO
        liberar.set()
        _esperar(lambda: next(nuevo)[HOMBRO] != PLEGADO[HOMBRO])
        assert next(nuevo)[HOMBRO] == -104.0
        assert cliente.control.call_count == 2
        nuevo.close()


def test_una_peticion_anulada_no_tira_la_conexion_al_caducar():
    conexion = agarre._Conexion()
    conexion._modelo = agarre.MODELOS["pi05"]
    cliente = Mock(present=True)
    cliente.capabilities.execution_steps = conexion._modelo.cantidad
    vieja = (monotonic() - 2 * agarre.PLAZO_S, {})

    def anular(cliente, peticion):
        peticion.anulada = True
        conexion.parar()

    conexion._inferir = anular
    with patch.object(agarre, "SimpleQueue") as cola:
        cola.return_value.get.return_value = agarre._Peticion(vieja, TAREA, True)
        conexion._sesion(cliente)


@pytest.mark.parametrize("valor", [np.nan, np.inf, -np.inf, None])
def test_tanda_invalida_incluso_en_la_parte_descartada(tmp_path, valor):
    cliente = _cliente()
    tanda = cliente.infer.return_value
    if valor is None:
        tanda.canonical_actions = tanda.canonical_actions[:, :-1]
    else:
        tanda.canonical_actions[-1, -1] = valor
    with _conectado(_ajustes(tmp_path), cliente) as conexion:
        piloto = conexion.piloto(ETIQUETA)(PLEGADO, _vista)
        assert next(piloto) == PLEGADO
        _esperar(lambda: conexion.disponible() == agarre.TANDA_INVALIDA)
        with pytest.raises(motor.FalloAgarre, match="inválido"):
            next(piloto)


def test_tras_reconectar_no_continua_la_tanda_anterior(tmp_path):
    with _conectado(_ajustes(tmp_path), _cliente()) as conexion:
        piloto = conexion.piloto(ETIQUETA)(PLEGADO, _vista)
        _esperar(lambda: next(piloto)[HOMBRO] > PLEGADO[HOMBRO])
        conexion._conexion.estado = SimpleQueue()
        with pytest.raises(motor.FalloAgarre, match="no responde"):
            next(piloto)


def test_recorta_y_limita_cada_paso():
    tanda = _tanda()
    tanda.canonical_actions[0, :] = np.finfo(np.float32).max
    tanda.canonical_actions[1, :] = np.finfo(np.float32).min
    acciones = agarre._acciones(agarre.MODELOS["pi05"], tanda)
    minimos, maximos = zip(*motor.RANGO_BRAZO.values())
    assert acciones[:2] == [list(maximos), list(minimos)]
    anterior = PLEGADO
    for orden in agarre._pasos(anterior, acciones):
        motor._exigir_orden_segura(orden, anterior)
        assert motor._cambio(orden, anterior) <= motor.VELOCIDAD_BRAZO + TOLERANCIA
        anterior = orden


# --- Motor y brazo simulados ---


class _Simulacion:
    def __init__(self, carpeta):
        self.ahora = 0.0
        self.pieza = 0.0
        self.maximo_paso = 0.0
        self.retraso = 0.0
        self.sin_avance = 0.0
        self.peticiones = SimpleQueue()
        self.motor = motor.MotorGrabacion(motor.ConfigGrabacion("simulado", carpeta))
        self.motor._hilo = SimpleNamespace(ident=None)
        self.motor._cliente = self
        self.motor._articulaciones = tuple(motor.RANGO_BRAZO)
        self.motor._fase = "listo"
        self.brazo = Brazo(self.motor, carpeta / "soltar.json")
        self.brazo._agarre._conexion.estado = self.peticiones

    def _observar(self):
        self.motor._observacion = self.postura | IMAGENES
        self.motor._anotar_postura(self.ahora)

    def iniciar(self, orden=PLEGADO):
        self.motor._orden = orden
        self.postura = dict(orden)
        self._observar()
        self.motor.mover_base(1, 0, 0)
        self.brazo.coger(ETIQUETA)
        assert self.brazo.panel()["mensaje"] == "Cogiendo la pieza."
        self.ciclo()

    def send_action(self, accion):
        assert all(accion[clave] == 0 for clave in motor.BASE_QUIETA)
        orden = {clave: accion[clave] for clave in motor.RANGO_BRAZO}
        cambio = motor._cambio(orden, self.motor._orden)
        self.maximo_paso = max(self.maximo_paso, cambio)
        assert cambio <= motor.VELOCIDAD_BRAZO + TOLERANCIA
        assert motor._en_rango(orden)
        for clave, valor in orden.items():
            self.postura[clave] += RESPUESTA_BRAZO * (valor - self.postura[clave])
        self.postura[motor.PINZA] = max(self.pieza, self.postura[motor.PINZA])
        return accion

    def ciclo(self):
        self.ahora += motor.PERIODO
        self._observar()
        retraso, _ = self.motor._retraso(self.postura, self.motor._orden)
        self.retraso = max(self.retraso, retraso)
        restante = self.motor._limite_piloto - self.ahora
        self.sin_avance = max(self.sin_avance, motor.SIN_AVANCE_MAXIMO_S - restante)
        self.motor._llevar_brazo(self.ahora)
        assert self.ahora < PLAZO_SIMULADO_S

    def hasta_peticion(self):
        while self.peticiones.empty() and self.brazo.estado().fase == "moviendo":
            self.ciclo()
        if not self.peticiones.empty():
            return self.peticiones.get_nowait()

    def reproducir(self, modelo, acciones):
        inicio, self.pieza = 0, 0
        # Se grabaron con el leader, que puede salir algo lejos del reposo.
        self.motor.leader_pedido = True
        self.iniciar(dict(zip(motor.RANGO_BRAZO, acciones[0].tolist())))
        while peticion := self.hasta_peticion():
            indices = np.arange(inicio, inicio + modelo.cantidad)
            tanda = np.take(acciones, indices, axis=0, mode="clip")
            for _ in range(round(ESPERA_SIMULADA_S * motor.FPS)):
                self.ciclo()
            hechas = [dict(zip(motor.RANGO_BRAZO, fila)) for fila in acciones[:inicio]]
            # La pieza está entre los dedos desde que baja con la pinza abierta.
            if any(
                accion[HOMBRO] > agarre.HOMBRO_BAJADO
                and accion[motor.PINZA] > agarre.PINZA_ABIERTA
                for accion in hechas
            ):
                self.pieza = PIEZA
            peticion.respuesta = agarre._acciones(
                modelo, SimpleNamespace(canonical_actions=tanda)
            )
            inicio += modelo.ejecutar
        estado = self.brazo.estado()
        assert estado.fase == "hecho" and estado.lleva_pieza, estado
        assert self.motor.lectura_brazo().mando == motor.SOSTENIDO
        return self.ahora, self.maximo_paso, self.retraso, self.sin_avance


@pytest.fixture
def simular(tmp_path, monkeypatch):
    def crear():
        simulacion = _Simulacion(tmp_path)

        def reloj():
            return simulacion.ahora

        monkeypatch.setattr(motor, "time", SimpleNamespace(monotonic=reloj))
        monkeypatch.setattr(agarre, "monotonic", reloj)
        return simulacion

    return crear


def _postura(postura):
    return [postura[clave] for clave in motor.RANGO_BRAZO]


@pytest.mark.parametrize("pieza", [0.0, PIEZA])
def test_final_tras_salir_y_volver_plegado(simular, pieza):
    simulacion = simular()
    simulacion.iniciar()
    peticion = simulacion.hasta_peticion()
    simulacion.ahora += agarre.PLEGADO_S
    simulacion.ciclo()
    assert simulacion.brazo.estado().fase == "moviendo"
    peticion.respuesta = [_postura(DESPLEGADO), _postura(PLEGADO)]
    simulacion.pieza = pieza
    while peticion := simulacion.hasta_peticion():
        peticion.respuesta = [_postura(PLEGADO)] * CANTIDADES["pi05"][1]
    estado = simulacion.brazo.estado()
    assert estado.lleva_pieza == bool(pieza)
    assert estado.fase == ("hecho" if pieza else "fallo")
    assert estado.motivo == ("" if pieza else "No he podido coger la pieza.")
    assert estado.recuperable == (not pieza)
    assert not simulacion.brazo.plegar()
    assert simulacion.motor.lectura_brazo().mando == motor.SOSTENIDO


def test_sin_avance_con_modelo_que_sigue_respondiendo(simular):
    simulacion = simular()
    simulacion.iniciar()
    while peticion := simulacion.hasta_peticion():
        peticion.respuesta = [_postura(PLEGADO)]
    assert "sin avanzar" in simulacion.brazo.estado().motivo
    assert simulacion.ahora == pytest.approx(
        motor.SIN_AVANCE_MAXIMO_S, abs=motor.PERIODO
    )


def _cerrar_abajo(simulacion, pieza):
    """Baja abierta, cierra, y a partir de ahí el modelo volvería a abrir."""
    abajo = PLEGADO | {HOMBRO: 40.0, "arm_elbow_flex.pos": 0.0}
    abierta = abajo | {motor.PINZA: 25.0}
    simulacion.iniciar()
    simulacion.hasta_peticion().respuesta = [_postura(abierta), _postura(abierta)]
    simulacion.pieza = pieza
    cerrada = [_postura(abajo)] * motor.FPS
    simulacion.hasta_peticion().respuesta = cerrada + [_postura(abierta)]
    return simulacion.hasta_peticion()


def test_si_cierra_en_vacio_no_sigue_tanteando(simular):
    simulacion = simular()
    assert _cerrar_abajo(simulacion, 0.0) is None
    estado = simulacion.brazo.estado()
    assert estado.motivo == agarre.CERRADA_EN_VACIO
    assert estado.recuperable and not estado.lleva_pieza
    assert simulacion.brazo.plegar()
    _hasta_parar(simulacion)
    assert motor.esta_plegado(simulacion.postura)
    assert simulacion.motor._fase == "listo"


def test_cerrar_sobre_la_pieza_no_es_cerrar_en_vacio(simular):
    simulacion = simular()
    assert _cerrar_abajo(simulacion, PIEZA) is not None
    assert simulacion.brazo.estado().fase == "moviendo"


def test_tanteando_sin_cogerla_acaba_rindiendose(simular):
    simulacion = simular()
    simulacion.iniciar()
    cerca = DESPLEGADO | {"arm_elbow_flex.pos": DESPLEGADO["arm_elbow_flex.pos"] - 8}
    while peticion := simulacion.hasta_peticion():
        peticion.respuesta = [_postura(DESPLEGADO), _postura(cerca)]
    assert simulacion.brazo.estado().recuperable
    assert "intentando coger" in simulacion.brazo.estado().motivo
    assert simulacion.motor._ciclos_intento == pytest.approx(
        motor.MOVIMIENTO_INTENTO_MAXIMO_S * motor.FPS, abs=1
    )
    assert simulacion.brazo.plegar()


@pytest.mark.parametrize("tardia", [True, False])
def test_servidor_sin_responder_a_mitad_sostiene_la_ultima_orden(simular, tardia):
    simulacion = simular()
    simulacion.iniciar()
    primera = simulacion.hasta_peticion()
    extendido = DESPLEGADO | {motor.PINZA: 20.0}
    primera.respuesta = [_postura(extendido)]
    segunda = simulacion.hasta_peticion()
    assert simulacion.motor._orden == extendido
    if tardia:
        segunda.respuesta = [_postura(PLEGADO)]
    simulacion.ahora += agarre.PLAZO_S
    simulacion.ciclo()
    simulacion.ciclo()
    assert simulacion.motor._orden == extendido
    assert segunda.anulada
    lectura = simulacion.motor.lectura_brazo()
    assert lectura.fase == "fallo" and lectura.mando == motor.SOSTENIDO
    assert "no responde" in lectura.motivo


def test_una_imagen_vieja_no_deja_empezar_la_tanda(simular):
    simulacion = simular()
    simulacion.iniciar()
    peticion = simulacion.hasta_peticion()
    peticion.respuesta = [_postura(DESPLEGADO)]
    simulacion.ahora += motor.SIN_IMAGEN_MAXIMO + motor.PERIODO
    simulacion.motor._postura_nueva = False
    simulacion.motor._llevar_brazo(simulacion.ahora)
    assert simulacion.motor._orden == PLEGADO
    simulacion.ciclo()
    assert simulacion.motor._orden[HOMBRO] > PLEGADO[HOMBRO]


def test_cancelar_anula_la_peticion_en_el_motor(simular):
    simulacion = simular()
    simulacion.iniciar()
    peticion = simulacion.hasta_peticion()
    simulacion.brazo.cancelar()
    assert peticion.anulada
    assert simulacion.brazo.estado().fase == "quieto"


def _a_medio_coger(simular, pieza=0.0):
    simulacion = simular()
    simulacion.iniciar()
    peticion = simulacion.hasta_peticion()
    simulacion.pieza = pieza
    peticion.respuesta = [_postura(DESPLEGADO)]
    while not simulacion.hasta_peticion():
        pass
    assert not motor.esta_plegado(simulacion.postura)
    return simulacion


def _hasta_parar(simulacion):
    while simulacion.brazo.estado().fase == "moviendo":
        simulacion.ciclo()


@pytest.mark.parametrize("pieza", [0.0, PIEZA])
def test_plegar_a_medio_coger_vuelve_a_reposo_y_admite_otra_orden(simular, pieza):
    simulacion = _a_medio_coger(simular, pieza)
    assert simulacion.brazo.plegar()
    simulacion.brazo.cancelar()
    assert "reposo" in simulacion.brazo.panel()["mensaje"]
    _hasta_parar(simulacion)
    assert simulacion.brazo.estado().fase == "hecho"
    assert motor.esta_plegado(simulacion.postura)
    assert simulacion.brazo.estado().lleva_pieza == bool(pieza)
    assert not simulacion.brazo.plegar()
    simulacion.brazo.coger(ETIQUETA)
    assert simulacion.brazo.estado().fase == "moviendo"


def test_plegar_otra_vez_no_reinicia_y_parar_lo_deja_ahi(simular):
    simulacion = _a_medio_coger(simular)
    assert simulacion.brazo.plegar()
    simulacion.ciclo()
    assert not simulacion.brazo.plegar()
    assert simulacion.brazo.estado().fase == "moviendo"
    simulacion.brazo.parar()
    assert simulacion.brazo.estado().fase == "quieto"
    simulacion.motor._cliente = Mock()
    simulacion.ciclo()
    assert simulacion.motor._fase == "pausado"
    simulacion.motor._cliente = simulacion
    assert not simulacion.brazo.plegar()
    assert simulacion.motor._fase == "pausado"


def test_tras_coger_sale_aunque_el_brazo_no_alcance_su_orden(simular):
    simulacion = _a_medio_coger(simular, PIEZA)
    assert simulacion.brazo.plegar()
    _hasta_parar(simulacion)
    # Los dos son del brazo real: se para a 3 de la natural y a otros 3 de su orden.
    simulacion.postura[CODO] = motor.PLEGADO[CODO] - 3
    simulacion.motor._orden = motor.POSTURA_NATURAL | {CODO: motor.PLEGADO[CODO] - 6}
    simulacion._observar()
    assert motor.esta_plegado(simulacion.postura)
    simulacion.motor.mover_base(1, 0, 0)


def test_una_orden_desplegada_con_el_brazo_plegado_se_puede_recuperar(simular):
    simulacion = _a_medio_coger(simular)
    assert simulacion.brazo.plegar()
    _hasta_parar(simulacion)
    lejos = motor.PLEGADO[CODO] - motor.TOLERANCIA_EN_VIAJE - 1
    simulacion.motor._orden = motor.POSTURA_NATURAL | {CODO: lejos}
    with pytest.raises(motor.OrdenNoPermitida, match="desplegado"):
        simulacion.motor.mover_base(1, 0, 0)
    assert simulacion.brazo.plegar()
    _hasta_parar(simulacion)
    simulacion.motor.mover_base(1, 0, 0)


def test_plegar_tras_un_agarre_fallido(simular):
    simulacion = _a_medio_coger(simular)
    simulacion.brazo._agarre._conexion.estado = "Sin servidor."
    _hasta_parar(simulacion)
    assert simulacion.brazo.estado().recuperable
    assert simulacion.brazo.plegar()
    _hasta_parar(simulacion)
    assert motor.esta_plegado(simulacion.postura)


def test_plegar_choca_y_se_queda_en_pausa(simular):
    simulacion = _a_medio_coger(simular)
    assert simulacion.brazo.plegar()
    simulacion.motor._cliente = Mock()
    _hasta_parar(simulacion)
    assert simulacion.brazo.estado().fase == "fallo"
    assert not simulacion.brazo.estado().recuperable
    assert simulacion.motor._fase == "pausado"
    simulacion.motor._cliente = simulacion
    simulacion._observar()
    assert simulacion.brazo.plegar()
    _hasta_parar(simulacion)
    assert motor.esta_plegado(simulacion.postura)


@pytest.mark.parametrize("impedimento", ["corte", "sin lecturas", "empujado"])
def test_en_pausa_no_se_pliega_sin_saber_donde_esta(simular, impedimento):
    simulacion = _a_medio_coger(simular)
    simulacion.brazo.parar()
    simulacion.motor._cliente = Mock()
    simulacion.ciclo()
    assert simulacion.motor._fase == "pausado"
    if impedimento == "corte":
        simulacion.motor._cortes[motor.IMAGEN] = simulacion.ahora
    elif impedimento == "sin lecturas":
        simulacion.ahora += motor.CADUCIDAD_DATOS + motor.PERIODO
    else:
        simulacion.postura["arm_elbow_flex.pos"] += 2 * motor.RETRASO_MAXIMO
        simulacion._observar()
    assert not simulacion.brazo.plegar()
    assert simulacion.motor._fase == "pausado"


def test_ninguna_demo_parece_un_cierre_en_vacio():
    """Con lo que midió el brazo de verdad, no con lo que se le ordenó."""
    archivos = sorted(motor.CARPETA.glob("data/*/*.parquet"))
    if not archivos:
        pytest.skip("No hay demos locales de agarre.")
    for archivo in archivos:
        columnas = ["timestamp", "observation.state"]
        datos = parquet.read_table(archivo, columns=columnas).to_pydict()
        intento = agarre._Intento(None, None)
        for instante, medido in zip(*(datos[columna] for columna in columnas)):
            postura = dict(zip(motor.RANGO_BRAZO, medido))
            assert not intento.cerrada_en_vacio(instante, postura), archivo.name
        assert intento._abierta, archivo.name


@pytest.mark.parametrize("nombre", CAMARAS)
def test_medir_demos(simular, nombre):
    archivos = sorted(motor.CARPETA.glob("data/*/*.parquet"))
    if not archivos:
        pytest.skip("No hay demos locales de agarre.")
    resultados = []
    for archivo in archivos:
        datos = parquet.read_table(archivo, columns=["action"])
        acciones = np.array(datos["action"].to_pylist(), dtype=np.float32)
        resultados.append(simular().reproducir(agarre.MODELOS[nombre], acciones))
    tiempos, pasos, retrasos, esperas = zip(*resultados)
    print(
        f"{nombre}, {len(resultados)} demos, {min(tiempos):.2f}–{max(tiempos):.2f} s, "
        f"paso máximo {max(pasos):.3f}, retraso máximo {max(retrasos):.3f}, "
        f"sin avance hasta {max(esperas):.2f} s"
    )
