"""Simulación de un paso de recogida sin dispositivos ni esperas reales."""

import random
from collections import deque
from dataclasses import dataclass, replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

import ajuste_caja
import ajuste_frontal
import centrado_pieza
import recogida
import seleccion_piezas
from malla import Postura
from malla_test import _malla_real
from odometria import Seguimiento
from piezas_malla import PiezaSituada
from recogida import (
    MAXIMO_FALLOS_SEGUIDOS,
    MAXIMO_INTENTOS,
    PLAZO_DATOS_S,
    Recogida,
)
from tripode import LecturaNavegacion
from viaje import (
    DESFASE_CAJA_GRADOS,
    DESVIOS_PIEZA_GRADOS,
    Colocacion,
    Completado,
    FinViaje,
    RobotSinSituar,
    ViajeRechazado,
)

# --- Constantes ---

CICLO_S = 0.05
LIMITE_CICLOS = 1500
VISTA_CENTRADA = centrado_pieza.VistaPieza(
    centrado_pieza.OBJETIVO_U, centrado_pieza.OBJETIVO_V, (0, 0, 1, 1), 1, ""
)
SEMILLA = 2412
# Giro que dan los ajustes de mentira cuando no la han visto.
SIN_VERLA = 0
SECUENCIAS = 3000
RUIDO_CM = 1
RUIDO_INDEPENDIENTE_CM = 0.4
PROBABILIDAD_PARPADEO = 0.1
PROBABILIDAD_IMPOSIBLE = 0.2
CICLOS_CON_FALLOS = 15
DURACION_LENTA_S = 4
PARADA = (0, 0, 0)
MALLA = _malla_real()
ROBOT = Postura(10, 55, 0)
CAJA = Postura(105, 55, 90)
CERCA = PiezaSituada("2x4 morado", "D6", 35, 55)
LEJOS = PiezaSituada("2x4 morado", "I6", 85, 55)
ARRIBA = PiezaSituada("2x2 morado", "E9", 45, 85)
AZUL = PiezaSituada("2x2 azul", "C6", 25, 55)
DENTRO = PiezaSituada("2x4 morado", "M6", 125, 55)
BLANCA = PiezaSituada("2x6 blanco", "A8", 5, 75)
FUERA = PiezaSituada("2x4 blanco", "fuera", 145, 25)
JUNTO_A_CAJA = PiezaSituada("2x4 blanco", "M3", 125, 25)
UNA_BLANCA = {"accion": "recoger", "color": "blanco"}
TODAS_BLANCAS = dict(UNA_BLANCA, cuantas="todas")
OTRA_BLANCA = replace(ARRIBA, etiqueta=BLANCA.etiqueta)
CAIDA_TAPADA = replace(JUNTO_A_CAJA, y=80, casilla="M9")
CAIDA_BLANCA = "La blanca se me ha caído fuera de la caja."
ENTREGA_BLANCA = "He dejado 1 pieza blanca en la caja."
ENTREGA_MORADA = "He dejado 1 pieza morada en la caja."
CONTIGUA = replace(CERCA, x=36.6)
IMAGEN = np.zeros((480, 640, 3), np.uint8)
TERCERA = replace(CERCA, y=56.6)
SUELO = (CERCA, LEJOS, ARRIBA, AZUL)
DEPOSITO = {"accion": "ir", "casilla": "Depósito"}
MIRAR_CAJA = {"accion": "mirar", "casilla": "Depósito"}
TODAS = {"accion": "recoger", "color": "morado", "cuantas": "todas", "depositar": True}
SOLO_COGER = dict(TODAS, cuantas=1, depositar=False)
SOLO_DEPOSITAR = {"accion": "depositar"}
NINGUNA = "No veo ninguna pieza morada."


# --- Tipos ---


@dataclass
class _Estado:
    fase: str = "quieto"
    motivo: str = ""
    lleva_pieza: bool = False
    recuperable: bool = False


class _Brazo:
    def __init__(self, mundo):
        self.mundo = mundo
        self.entrenado = True
        self.aprendido = True
        self.actual = _Estado()
        self.ordenes = []
        self.resultados = deque()
        self.empuje = 3
        self.cancelado = False
        self.extendido = False
        self.duracion = 3 * CICLO_S

    def disponible(self):
        return None if self.entrenado else "Sin agarre."

    def estado(self):
        return self.actual

    def panel(self):
        return {"aprendido": self.aprendido}

    def vista_frontal(self):
        if self.mundo.paso.tramo.nombre == "Leyendo el ArUco 4":
            return self.mundo.ahora, IMAGEN
        return None

    def _pedir(self, orden):
        assert not self.cancelado and self.actual.fase != "moviendo"
        assert self.mundo.ultima_orden == PARADA
        self.ordenes.append(orden)
        self.actual.fase = "moviendo"
        self.fin = self.mundo.ahora + self.duracion

    def coger(self, etiqueta):
        assert self.entrenado and not self.actual.lleva_pieza
        assert not self.extendido
        assert etiqueta == self.mundo.objetivo.etiqueta
        self._pedir("coger")

    def soltar(self):
        if not self.aprendido:
            raise RuntimeError("No sé soltar.")
        assert self.actual.lleva_pieza or not self.entrenado
        self._pedir("soltar")

    def plegar(self):
        if not self.extendido:
            return False
        self._pedir("plegar")
        return True

    def cancelar(self):
        self.cancelado = True
        self.actual.fase = "quieto"

    def avanzar(self):
        if self.actual.fase != "moviendo" or self.mundo.ahora < self.fin:
            return
        if self.ordenes[-1] == "plegar":
            self.extendido = False
            self.actual = _Estado("hecho", lleva_pieza=self.actual.lleva_pieza)
            return
        resultado = self.resultados.popleft() if self.resultados else "bien"
        if resultado == "fallo":
            self.actual = _Estado("fallo", "Motor bloqueado.", self.actual.lleva_pieza)
            return
        if self.ordenes[-1] == "soltar":
            self.actual = _Estado("hecho", lleva_pieza=resultado == "atascada")
            return
        if resultado == "empujar":
            (pieza,) = self.mundo.visibles
            self.mundo.visibles = (replace(pieza, x=pieza.x + self.empuje),)
            resultado = "vacía"
        if resultado in ("vacía", "extendido", "extendido con pieza"):
            self.extendido = resultado != "vacía"
            lleva = resultado == "extendido con pieza"
            self.actual = _Estado("fallo", "No he podido.", lleva, True)
            if lleva:
                self.mundo.retirar_pieza()
            return
        self.actual = _Estado("hecho", lleva_pieza=True)
        if resultado == "bien":
            self.mundo.retirar_pieza()


class _Viaje:
    distancia = 12
    perdida = None
    seguimiento = Seguimiento()
    tramo = SimpleNamespace(nombre="girando")

    def __init__(self, mundo, objetivo):
        self.mundo = mundo
        self.colocacion = objetivo if isinstance(objetivo, Colocacion) else None
        self.casilla = getattr(objetivo, "casilla", "K6")
        self.gira = objetivo == MIRAR_CAJA
        self.destino = self.casilla
        self.llegada = mundo.ahora + 3 * CICLO_S

    def actualizar(self, lectura, ahora):
        assert self.marcha == self.mundo.paso.marcha
        if self.mundo.perdido:
            raise FinViaje("Se perdió el robot.")
        if ahora >= self.llegada:
            raise Completado("Llegada.")
        if self.colocacion:
            self.mundo.robot = Postura(*self.colocacion.punto, self.colocacion.rumbo)
        elif self.casilla == "K6" and not self.gira:
            caja = self.mundo.caja
            self.mundo.robot = replace(caja, angulo=caja.angulo + DESFASE_CAJA_GRADOS)
        return self.marcha, 0, 0


class _Mundo:
    tapadas = ()

    def __init__(self, piezas=SUELO):
        self.visibles = piezas
        self.robot = ROBOT
        self.caja = CAJA
        self.brazo = _Brazo(self)
        self.ahora = 0
        self.ultima_orden = PARADA
        self.viajes = []
        self.desvios = []
        self.anotados = []
        self.entradas = []
        self.giros = 0
        self.imposibles = set()
        self.retiradas = set()
        self.perdido = False

    def reloj(self):
        return self.ahora

    def _lectura(self):
        return LecturaNavegacion(self.ahora, MALLA, self.robot, self.caja)

    def iniciar(self, orden=TODAS):
        self.paso = Recogida(orden, self._lectura(), self.ahora, self)
        self.paso.marcha = 0.5
        return self

    def piezas(self):
        return self.visibles

    def olvidar(self, pieza):
        pass

    def anotar(self, vista, datos):
        if datos["momento"] == "ante la caja":
            self.entradas.append((vista, datos))
            return
        self.anotados.append((datos["momento"], datos["intento"]))

    def viajar(self, objetivo, lectura, ahora):
        assert not self.brazo.cancelado
        assert self.brazo.actual.fase != "moviendo"
        if isinstance(objetivo, Colocacion):
            if "apartarse" in self.imposibles and not self.brazo.actual.lleva_pieza:
                raise ViajeRechazado("No hay sitio detrás.")
            return _Viaje(self, objetivo)
        if objetivo == MIRAR_CAJA:
            self.giros += 1
            if "giro" in self.imposibles:
                raise ViajeRechazado("Demasiado cerca de la caja.")
            return _Viaje(self, objetivo)
        if objetivo != DEPOSITO:
            self.desvios.append(objetivo.desvios)
            objetivo = objetivo.pieza
        self.viajes.append(objetivo)
        if objetivo != DEPOSITO:
            assert objetivo not in self.retiradas
            self.objetivo = objetivo
            if objetivo.casilla in self.imposibles:
                raise ViajeRechazado("No cabe.")
        elif "Depósito" in self.imposibles:
            raise ViajeRechazado("Caja inaccesible.")
        elif self.brazo.entrenado:
            assert self.brazo.actual.lleva_pieza
        return _Viaje(self, objetivo)

    def retirar_pieza(self):
        elegida = min(
            self.visibles,
            key=lambda pieza: (
                abs(pieza.x - self.objetivo.x) + abs(pieza.y - self.objetivo.y)
            ),
        )
        self.retiradas.add(elegida)
        self.visibles = tuple(pieza for pieza in self.visibles if pieza != elegida)

    def ciclo(self):
        self.ahora += CICLO_S
        self.brazo.avanzar()
        self.ultima_orden = self.paso.actualizar(self._lectura(), self.ahora)
        if self.brazo.actual.fase == "moviendo":
            assert self.ultima_orden == PARADA

    def hasta(self, condicion):
        for _ in range(LIMITE_CICLOS):
            if condicion():
                return
            self.ciclo()
        pytest.fail("La secuencia no termina.")

    def terminar(self):
        with pytest.raises(Completado) as fin:
            self.hasta(lambda: False)
        return str(fin.value)


@dataclass(frozen=True)
class _LecturaConExterior(LecturaNavegacion):
    piezas_fuera: tuple[PiezaSituada, ...] | None = None


class _MundoEntrega(_Mundo):
    fuera = ()

    def _lectura(self):
        return _LecturaConExterior(
            self.ahora,
            MALLA,
            self.robot,
            self.caja,
            piezas_nuevas=self.visibles,
            piezas_fuera=self.fuera,
        )

    def hasta_comprobar(self):
        self.hasta(lambda: self.paso.tramo.nombre == "Comprobando la entrega")


class _MundoConRuido(_Mundo):
    def __init__(self, piezas, azar):
        super().__init__(piezas)
        self.independiente = False
        self.caducadas = azar.randrange(CICLOS_CON_FALLOS)
        self.azar = azar
        self.fallos = azar.choices([None, ()], k=azar.randrange(CICLOS_CON_FALLOS))

    def viajar(self, objetivo, lectura, ahora):
        if objetivo not in (DEPOSITO, MIRAR_CAJA) and not isinstance(
            objetivo, Colocacion
        ):
            assert self.identidades[objetivo.pieza] not in self.retiradas
        return super().viajar(objetivo, lectura, ahora)

    def _lectura(self):
        lectura = super()._lectura()
        if self.ahora and self.caducadas:
            self.caducadas -= 1
            return replace(lectura, instante=self.ahora - 1)
        return lectura

    def piezas(self):
        if self.fallos:
            return self.fallos.pop()
        if self.azar.random() < PROBABILIDAD_PARPADEO:
            return ()
        ruido = self.azar.uniform(-RUIDO_CM, RUIDO_CM)
        self.identidades = {}
        for pieza in self.visibles:
            if self.independiente:
                ruido = self.azar.uniform(
                    -RUIDO_INDEPENDIENTE_CM, RUIDO_INDEPENDIENTE_CM
                )
            self.identidades[replace(pieza, x=pieza.x + ruido)] = pieza
        return tuple(self.identidades)


# --- Pruebas ---


@pytest.fixture(autouse=True)
def _marca_frontal(monkeypatch):
    marca = ajuste_caja.VistaCaja(-1.2, 19.5, 0)
    monkeypatch.setattr(ajuste_caja, "leer_caja", lambda imagen: marca)


@pytest.mark.parametrize(
    ("criterio", "primera"),
    [
        ({}, CERCA),
        ({"cual": "lejana"}, LEJOS),
        ({"respecto": "Depósito"}, LEJOS),
        ({"respecto": "E9"}, ARRIBA),
        ({"lado": "arriba"}, ARRIBA),
        ({"lado": "izquierda"}, CERCA),
        ({"tamano": "2x2"}, ARRIBA),
    ],
)
def test_criterio(criterio, primera):
    mundo = _Mundo().iniciar(TODAS | criterio)
    mundo.ciclo()
    assert mundo.viajes == [primera]


def test_vuelve_a_elegir_desde_la_caja_y_refleja_el_viaje():
    mundo = _Mundo().iniciar()
    mundo.ciclo()
    paso = mundo.paso
    assert paso.progreso == {
        "hechas": 0,
        "total": None,
        "pieza": "2x4 morada",
        "casilla": "D6",
        "fase": "yendo",
    }
    assert paso.tramo.nombre == "girando"
    assert paso.destino == paso.casilla == "D6"
    assert paso.distancia == 12 and paso.perdida is None
    assert paso.seguimiento is _Viaje.seguimiento
    mundo.hasta(lambda: paso.progreso["hechas"] == 1)
    assert mundo.terminar() == "He dejado 3 piezas moradas en la caja."
    assert mundo.viajes == [CERCA, DEPOSITO, LEJOS, DEPOSITO, ARRIBA, DEPOSITO]


def test_servidor_no_disponible_impide_salir_a_recorrer():
    mundo = _Mundo()
    mundo.brazo.agarre_configurado = True
    mundo.brazo.disponible = lambda: "El servidor de agarre no responde."
    with pytest.raises(ViajeRechazado, match="servidor de agarre no responde"):
        mundo.iniciar()
    assert not mundo.viajes and not mundo.brazo.ordenes


def test_sin_agarre_con_ruido_y_piezas_que_se_mueven():
    mundo = _Mundo((CERCA, LEJOS, DENTRO))
    mundo.brazo.entrenado = False
    mundo.iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["hechas"] == 1)
    movida = replace(LEJOS, x=65, casilla="G6")
    mundo.visibles = (replace(CERCA, x=37), movida, ARRIBA, DENTRO)
    assert (
        mundo.terminar() == "He pasado por 3 piezas moradas. Todavía no sé agarrarlas."
    )
    assert mundo.viajes == [CERCA, DEPOSITO, movida, DEPOSITO, ARRIBA, DEPOSITO]
    assert mundo.brazo.ordenes == ["soltar"] * 3


def test_caja_girada():
    mundo = _Mundo((CERCA, ARRIBA, LEJOS))
    mundo.caja = Postura(45, 55, 180)
    mundo.iniciar()
    mundo.terminar()
    assert mundo.viajes == [CERCA, DEPOSITO, LEJOS, DEPOSITO]


@pytest.mark.parametrize("entrenado", [True, False])
def test_solo_coger(entrenado):
    mundo = _Mundo()
    mundo.brazo.entrenado = entrenado
    mundo.iniciar(SOLO_COGER)
    esperado = (
        "He cogido 1 pieza morada."
        if entrenado
        else "He pasado por 1 pieza morada. Todavía no sé agarrarla."
    )
    assert mundo.terminar() == esperado
    assert mundo.viajes == [CERCA]
    assert mundo.brazo.actual.lleva_pieza == entrenado


def test_depositar_lo_que_lleva():
    mundo = _Mundo()
    with pytest.raises(ViajeRechazado):
        mundo.iniciar(SOLO_DEPOSITAR)
    mundo.brazo.actual.lleva_pieza = True
    with pytest.raises(ViajeRechazado):
        mundo.iniciar()
    assert mundo.iniciar(SOLO_DEPOSITAR).terminar() == "He dejado 1 pieza en la caja."
    assert mundo.viajes == [DEPOSITO]
    assert mundo.brazo.ordenes == ["soltar"]


def test_un_corte_breve_del_diez_descarta_la_orden_aun_con_foto_reciente(monkeypatch):
    marca = ajuste_caja.VistaCaja(-1.2, 19.5, 10)
    monkeypatch.setattr(ajuste_caja, "leer_caja", lambda imagen: marca)
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta(lambda: mundo.ultima_orden[2] != 0)
    mundo.brazo.vista_frontal = Mock(return_value=mundo.brazo.vista_frontal())
    mundo.ahora += CICLO_S
    tapado = replace(mundo._lectura(), robot=None)
    assert mundo.paso.actualizar(tapado, mundo.ahora) == PARADA
    mundo.ciclo()
    assert mundo.ultima_orden == PARADA


def test_la_correccion_solo_dura_hasta_soltar_y_se_registra_con_la_foto():
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Leyendo el ArUco 4")
    mundo.robot = replace(mundo.robot, angulo=21)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Ante la caja")
    assert mundo.paso._correccion == -21
    (entrada,) = mundo.entradas
    vista, datos = entrada
    assert vista[1] is IMAGEN and datos["correccion_grados"] == -21
    mundo.hasta_comprobar()
    assert mundo.paso._correccion is None
    assert mundo.terminar() == ENTREGA_BLANCA


@pytest.mark.parametrize("resultado", ["vacía", "sigue"])
@pytest.mark.parametrize("ultimo", ["bien", "vacía"])
def test_intentos_como_maximo(resultado, ultimo):
    mundo = _Mundo((CERCA,)).iniciar()
    fallos = MAXIMO_INTENTOS - 1
    fallo = [resultado] + (["bien"] if resultado == "sigue" else [])
    mundo.brazo.resultados.extend(fallo * fallos + [ultimo])
    mensaje = mundo.terminar()
    assert mundo.brazo.ordenes.count("coger") == MAXIMO_INTENTOS
    entregas = fallos * (resultado == "sigue") + (ultimo == "bien")
    assert mundo.viajes.count(DEPOSITO) == entregas
    if ultimo == "bien":
        assert mensaje == ENTREGA_MORADA
    else:
        assert "0 piezas" in mensaje and "1 (D6)" in mensaje


def test_si_falla_con_el_brazo_extendido_lo_pliega_y_reintenta():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append("extendido")
    assert mundo.terminar() == ENTREGA_MORADA
    assert mundo.brazo.ordenes == ["coger", "plegar", "coger", "soltar"]


def test_si_falla_con_la_pieza_cogida_la_pliega_y_la_lleva():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append("extendido con pieza")
    assert mundo.terminar() == ENTREGA_MORADA
    assert mundo.brazo.ordenes == ["coger", "plegar", "soltar"]


def test_agotados_los_intentos_sigue_con_la_siguiente_pieza():
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    mundo.brazo.resultados.extend(["extendido"] + ["vacía"] * (MAXIMO_INTENTOS - 1))
    assert mundo.terminar() == (f"{ENTREGA_MORADA} No he podido con 1 (D6).")
    assert mundo.brazo.ordenes == ["coger", "plegar"] + ["coger"] * MAXIMO_INTENTOS + [
        "soltar"
    ]


def test_sin_servidor_pliega_y_dice_por_que_en_vez_de_reintentar():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append("extendido")
    mundo.hasta(lambda: bool(mundo.brazo.ordenes))
    mundo.brazo.disponible = lambda: "El servidor de agarre no responde."
    with pytest.raises(FinViaje, match="no responde"):
        mundo.terminar()
    assert mundo.brazo.ordenes == ["coger", "plegar"]


def test_desaparece_por_el_camino_y_aparece_otra():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.ciclo()
    mundo.visibles = (LEJOS,)
    mensaje = mundo.terminar()
    assert mundo.viajes == [CERCA, LEJOS, DEPOSITO]
    assert mundo.brazo.ordenes == ["coger", "soltar"]
    assert "1 pieza" in mensaje and "1 (D6)" in mensaje


@pytest.mark.parametrize("ausencia", [None, ()])
def test_parpadeo_al_buscar_y_delante_de_la_pieza(ausencia):
    mundo = _Mundo(ausencia).iniciar()
    mundo.hasta(lambda: mundo.ahora >= 0.5)
    mundo.visibles = (CERCA,)
    mundo.ciclo()
    mundo.visibles = ausencia
    mundo.hasta(lambda: mundo.ahora >= 1)
    mundo.visibles = (CERCA,)
    assert mundo.terminar() == ENTREGA_MORADA


def test_sin_datos_corta_el_plan():
    mundo = _Mundo(None).iniciar()
    with pytest.raises(FinViaje, match="cámara"):
        mundo.terminar()
    assert not mundo.viajes


@pytest.mark.parametrize("piezas", [(), (CERCA,)])
def test_pide_mas_de_las_que_hay(piezas):
    mundo = _Mundo(piezas).iniciar(dict(TODAS, cuantas=4))
    assert mundo.terminar() == (
        f"{ENTREGA_MORADA} No veo más de las que me has pedido." if piezas else NINGUNA
    )


@pytest.mark.parametrize("posibles", [(), (ARRIBA,)])
def test_imposibles(posibles):
    mundo = _Mundo((CERCA, LEJOS) + posibles).iniciar()
    mundo.imposibles = {"D6", "I6"}
    mensaje = mundo.terminar()
    assert f"He dejado {len(posibles)} " in mensaje and "2 (D6, I6)" in mensaje
    assert mundo.viajes.count(DEPOSITO) == len(posibles)


@pytest.mark.parametrize(
    "resultados", [["fallo"], ["bien", "fallo"], ["bien", "atascada"]]
)
def test_fallo_del_brazo_detiene_el_plan(resultados):
    mundo = _Mundo().iniciar()
    mundo.brazo.resultados.extend(resultados)
    with pytest.raises(FinViaje, match="Motor|soltar"):
        mundo.terminar()
    assert mundo.brazo.cancelado
    assert len(mundo.viajes) == len(resultados)


@pytest.mark.parametrize("fase", ["yendo", "llevando"])
def test_fin_viaje_corta_el_plan(fase):
    mundo = _Mundo().iniciar()
    mundo.hasta(
        lambda: mundo.paso.progreso["fase"] == fase and mundo.ultima_orden != PARADA
    )
    mundo.perdido = True
    with pytest.raises(FinViaje, match="perdió"):
        mundo.ciclo()
    assert mundo.brazo.cancelado


@pytest.mark.parametrize(
    "nombre",
    [
        "Buscando",
        "girando",
        "Comprobando que",
        "Cogiendo",
        "Delante",
        "Llevando",
        "Ante la caja",
        "Soltando",
        "Comprobando la",
    ],
)
def test_cancelar_en_cada_fase(nombre):
    mundo = _Mundo()
    mundo.brazo.entrenado = nombre != "Delante"
    mundo.iniciar()
    if nombre == "Llevando":
        mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    else:
        mundo.hasta(lambda: mundo.paso.tramo.nombre.startswith(nombre))
    ordenes = mundo.brazo.ordenes.copy()
    viajes = mundo.viajes.copy()
    mundo.paso.cancelar()
    assert mundo.brazo.cancelado
    for _ in range(100):
        mundo.ciclo()
        assert mundo.ultima_orden == PARADA
    assert mundo.brazo.ordenes == ordenes and mundo.viajes == viajes


def _alcanzables(mundo):
    return [
        pieza
        for pieza in mundo.visibles
        if pieza.color == "morado"
        and pieza != DENTRO
        and pieza.casilla not in mundo.imposibles
    ]


def _escenario(azar, independiente):
    piezas = azar.sample(SUELO, azar.randrange(len(SUELO) + 1))
    if CERCA in piezas and azar.choice([True, False]):
        piezas.append(CONTIGUA)
    mundo = _MundoConRuido(tuple(piezas) + (DENTRO,), azar)
    mundo.imposibles = {
        pieza.casilla for pieza in piezas if azar.random() < PROBABILIDAD_IMPOSIBLE
    }
    mundo.brazo.entrenado = azar.choice([True, False])
    mundo.brazo.duracion = azar.choice([3 * CICLO_S, DURACION_LENTA_S])
    mundo.independiente = independiente
    if independiente or CONTIGUA not in piezas:
        mundo.brazo.resultados.append(azar.choice(["bien", "vacía", "sigue"]))
    return mundo


def test_secuencias_al_azar():
    _simular_secuencias(False)


def test_ruido_independiente_al_azar():
    _simular_secuencias(True)


def _simular_secuencias(independiente):
    azar = random.Random(SEMILLA)
    for _ in range(SECUENCIAS):
        mundo = _escenario(azar, independiente)
        cantidad = azar.choice([1, 2, 5, "todas"])
        posibles = _alcanzables(mundo)
        esperadas = (
            min(len(posibles), cantidad) if cantidad != "todas" else len(posibles)
        )
        mundo.iniciar(dict(TODAS, cuantas=cantidad))
        mensaje = mundo.terminar()
        assert f" {esperadas} pieza" in mensaje or mensaje == NINGUNA, mundo.viajes
        assert mundo.paso.progreso["hechas"] == esperadas
        assert mundo.viajes.count(DEPOSITO) == mundo.brazo.ordenes.count("soltar")
        assert len(mundo.retiradas) == (esperadas if mundo.brazo.entrenado else 0)
        assert all(pieza in posibles for pieza in mundo.retiradas)
        assert DENTRO.casilla not in [
            pieza.casilla for pieza in mundo.viajes if pieza != DEPOSITO
        ]


def _dejar_caer(mundo, *caida):
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    mundo.brazo.actual.lleva_pieza = False
    mundo.visibles += caida
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "yendo")


CAIDA = replace(CERCA, casilla="F9", x=55, y=85, numero=23)


def test_si_se_le_cae_por_el_camino_vuelve_a_por_ella():
    mundo = _Mundo((CERCA,)).iniciar()
    _dejar_caer(mundo, CAIDA)
    assert mundo.terminar() == ENTREGA_MORADA
    assert mundo.brazo.ordenes == ["coger", "coger", "soltar"]


def test_blanca_de_a8_caida_fuera_de_la_malla_al_soltar():
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta_comprobar()
    mundo.fuera = (FUERA,)
    with pytest.raises(FinViaje, match=CAIDA_BLANCA):
        mundo.hasta(lambda: False)
    assert mundo.paso.progreso["hechas"] == 0
    assert mundo.viajes == [BLANCA, DEPOSITO]


@pytest.mark.parametrize(
    ("caja", "caida"),
    [
        (Postura(115, 65, 88), replace(FUERA, x=144.4, y=44.8)),
        (CAJA, replace(JUNTO_A_CAJA, casilla="M5", x=130, y=43)),
    ],
)
def test_caida_en_zona_protegida_no_se_cuenta_ni_se_intenta_recoger(caja, caida):
    mundo = _MundoEntrega((BLANCA,))
    mundo.caja = caja
    mundo.iniciar(UNA_BLANCA)
    mundo.hasta_comprobar()
    assert seleccion_piezas.en_suelo([caida], caja) == []
    if caida.casilla == "fuera":
        mundo.fuera = (caida,)
    else:
        mundo.visibles = (caida,)
    with pytest.raises(FinViaje, match=CAIDA_BLANCA):
        mundo.hasta(lambda: False)
    assert mundo.paso.progreso["hechas"] == 0
    assert mundo.viajes == [BLANCA, DEPOSITO]


def test_caida_en_la_malla_recuperada_aunque_cambie_el_tamano():
    orden = dict(UNA_BLANCA, tamano="2x6", excepto=[7])
    mundo = _MundoEntrega((BLANCA,)).iniciar(orden)
    mundo.hasta_comprobar()
    mundo.paso._visitadas.append(JUNTO_A_CAJA)
    mundo.paso._apartadas.append(JUNTO_A_CAJA)
    mundo.visibles = (replace(JUNTO_A_CAJA, numero=7),)
    assert mundo.terminar() == ENTREGA_BLANCA
    assert [pieza.casilla for pieza in mundo.viajes if pieza != DEPOSITO] == [
        "A8",
        "M3",
    ]
    assert mundo.brazo.ordenes == ["coger", "soltar"] * 2
    assert not mundo.paso._caidas


def test_caida_al_soltar_por_numero_no_busca_otra():
    numerada = replace(BLANCA, numero=7)
    mundo = _MundoEntrega((numerada,)).iniciar({"accion": "recoger", "numero": 7})
    mundo.hasta_comprobar()
    mundo.visibles = (replace(JUNTO_A_CAJA, numero=8),)
    with pytest.raises(FinViaje, match=CAIDA_BLANCA):
        mundo.hasta(lambda: False)
    assert mundo.paso.progreso["hechas"] == 0
    assert mundo.viajes == [numerada, DEPOSITO]


def test_si_vuelve_a_caer_al_soltar_no_hay_segunda_recuperacion():
    mundo = _MundoEntrega((BLANCA,)).iniciar(TODAS_BLANCAS)
    for intento in range(2):
        mundo.hasta_comprobar()
        mundo.visibles = (replace(JUNTO_A_CAJA, x=JUNTO_A_CAJA.x - intento),)
        mundo.hasta(lambda: mundo.paso.tramo.nombre != "Comprobando la entrega")
    assert mundo.terminar() == CAIDA_BLANCA
    assert mundo.paso.progreso["hechas"] == 0
    assert mundo.brazo.ordenes.count("coger") == 2


@pytest.mark.parametrize("fallo", ["parpadeo", "inaccesible", "vacía"])
def test_una_recuperacion_por_orden_aunque_cambie_tamano_numero_y_posicion(fallo):
    mundo = _MundoEntrega((BLANCA,)).iniciar(TODAS_BLANCAS)
    mundo.hasta_comprobar()
    mundo.visibles = (JUNTO_A_CAJA,)
    mundo.hasta(lambda: mundo.paso._recuperar is not None)
    if fallo == "parpadeo":
        mundo.visibles = ()
    elif fallo == "inaccesible":
        mundo.imposibles.add(JUNTO_A_CAJA.casilla)
    else:
        mundo.brazo.resultados.append("vacía")
    mundo.hasta(lambda: mundo.paso._recuperar is None)
    mundo.imposibles.clear()
    movida = replace(
        JUNTO_A_CAJA, x=JUNTO_A_CAJA.x + seleccion_piezas.MISMA_PIEZA_CM, numero=8
    )
    mundo.visibles = (movida,)
    assert mundo.terminar() == CAIDA_BLANCA
    assert mundo.paso.progreso["hechas"] == 0
    assert mundo.brazo.ordenes.count("coger") == (2 if fallo == "vacía" else 1)


def test_no_atribuye_cero_entregas_al_resumir_dos_caidas_distintas():
    mundo = _MundoEntrega((BLANCA, AZUL))
    mundo.robot = Postura(15, 75, 0)
    mundo.iniciar({"accion": "recoger", "cuantas": "todas"})
    mundo.hasta_comprobar()
    mundo.fuera = (FUERA,)
    _dejar_caer(mundo)
    assert mundo.terminar() == f"{CAIDA_BLANCA} Se me ha caído la 2x2 azul y no la veo."


def test_si_no_se_puede_apartar_no_afirma_que_la_blanca_esta_dentro():
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.imposibles.add("apartarse")
    mundo.hasta_comprobar()
    assert mundo.robot == Postura(105, 55, 0)
    assert seleccion_piezas._tapada(CAIDA_TAPADA, mundo._lectura())
    assert mundo.terminar() == (
        "He soltado 1 pieza blanca. No puedo confirmar si cayó dentro de la caja."
    )
    assert mundo.viajes == [BLANCA, DEPOSITO]


@pytest.mark.parametrize("recuperable", [True, False])
def test_se_aparta_y_ve_la_caida_que_tapaba_antes_de_ir_a_por_otra(recuperable):
    mundo = _MundoEntrega((BLANCA, OTRA_BLANCA)).iniciar(TODAS_BLANCAS)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Soltando la pieza")
    assert seleccion_piezas._tapada(CAIDA_TAPADA, mundo._lectura())
    mundo.hasta_comprobar()
    assert not seleccion_piezas._tapada(CAIDA_TAPADA, mundo._lectura())
    if recuperable:
        mundo.visibles += (CAIDA_TAPADA,)
    else:
        mundo.fuera = (replace(CAIDA_TAPADA, casilla="fuera", x=135),)
    mensaje = mundo.terminar()
    assert mundo.paso.progreso["hechas"] == (2 if recuperable else 1)
    assert (CAIDA_BLANCA in mensaje) != recuperable
    assert mundo.brazo.ordenes.count("coger") == (3 if recuperable else 2)
    assert mundo.viajes[-2:] == [OTRA_BLANCA, DEPOSITO]


def test_otra_caida_en_el_sitio_de_una_recuperada_tambien_cuenta():
    mundo = _MundoEntrega((BLANCA, OTRA_BLANCA)).iniciar(TODAS_BLANCAS)
    mundo.hasta_comprobar()
    mundo.visibles += (JUNTO_A_CAJA,)
    mundo.hasta(lambda: mundo.brazo.ordenes.count("soltar") == 3)
    mundo.hasta_comprobar()
    mundo.fuera = (replace(JUNTO_A_CAJA, casilla="fuera"),)
    assert mundo.terminar() == f"{ENTREGA_BLANCA} {CAIDA_BLANCA}"


def test_caida_fuera_de_malla_sigue_con_las_demas_y_cuenta_solo_entregadas():
    otra = replace(ARRIBA, etiqueta=BLANCA.etiqueta)
    mundo = _MundoEntrega((BLANCA, otra)).iniciar(dict(UNA_BLANCA, cuantas="todas"))
    mundo.hasta_comprobar()
    mundo.fuera = (FUERA,)
    assert mundo.terminar() == f"{ENTREGA_BLANCA} {CAIDA_BLANCA}"
    assert mundo.paso.progreso["hechas"] == 1
    assert mundo.viajes == [BLANCA, DEPOSITO, otra, DEPOSITO]


def test_dos_caidas_fuera_de_la_malla_no_suman_ninguna_entrega():
    otra = replace(ARRIBA, etiqueta=BLANCA.etiqueta)
    mundo = _MundoEntrega((BLANCA, otra)).iniciar(dict(UNA_BLANCA, cuantas="todas"))
    mundo.hasta_comprobar()
    mundo.fuera = (FUERA,)
    mundo.hasta(lambda: mundo.brazo.ordenes.count("soltar") == 2)
    mundo.hasta_comprobar()
    mundo.fuera += (replace(FUERA, x=140),)
    assert mundo.terminar() == "Se me han caído 2 piezas fuera de la caja."
    assert mundo.paso.progreso["hechas"] == 0


def test_caida_dentro_de_malla_inaccesible_no_impide_recoger_las_demas():
    otra = replace(ARRIBA, etiqueta=BLANCA.etiqueta)
    mundo = _MundoEntrega((BLANCA, otra)).iniciar(dict(UNA_BLANCA, cuantas="todas"))
    mundo.hasta_comprobar()
    mundo.imposibles.add(JUNTO_A_CAJA.casilla)
    mundo.visibles += (JUNTO_A_CAJA,)
    assert mundo.terminar() == f"{ENTREGA_BLANCA} {CAIDA_BLANCA}"
    assert mundo.paso.progreso["hechas"] == 1
    assert mundo.visibles == (JUNTO_A_CAJA,)


def test_una_blanca_vista_de_camino_no_es_caida_si_parpadea_antes_de_soltar():
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    mundo.fuera = (FUERA,)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Ante la caja")
    mundo.fuera = None
    mundo.hasta_comprobar()
    mundo.fuera = (FUERA,)
    assert mundo.terminar() == ENTREGA_BLANCA


@pytest.mark.parametrize("fuera", [False, True])
def test_una_blanca_junto_a_la_caja_antes_de_soltar_no_es_caida(fuera):
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Leyendo el ArUco 4")
    mundo.fuera = (FUERA,) if fuera else ()
    mundo.visibles = () if fuera else (JUNTO_A_CAJA,)
    mundo.hasta_comprobar()
    if fuera:
        mundo.fuera = (replace(FUERA, x=146, etiqueta=BLANCA.etiqueta),)
    else:
        mundo.visibles = (replace(JUNTO_A_CAJA, numero=8),)
    assert mundo.terminar() == ENTREGA_BLANCA
    assert mundo.viajes == [BLANCA, DEPOSITO]


@pytest.mark.parametrize(
    "vista",
    [
        replace(DENTRO, etiqueta=BLANCA.etiqueta),
        replace(JUNTO_A_CAJA, etiqueta="2x6 azul"),
        replace(JUNTO_A_CAJA, casilla="K7", x=104, y=66),
    ],
)
def test_dentro_de_caja_otro_color_o_tapada_no_son_caidas(vista):
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta_comprobar()
    mundo.visibles = (vista,)
    assert mundo.terminar() == ENTREGA_BLANCA
    assert mundo.viajes == [BLANCA, DEPOSITO]


def test_una_lectura_repetida_no_basta_para_declarar_caida():
    mundo = _MundoEntrega((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta_comprobar()
    mundo.fuera = (FUERA,)
    mundo.ahora += CICLO_S
    lectura = mundo._lectura()
    for _ in range(3):
        mundo.paso.actualizar(lectura, mundo.ahora)
        mundo.ahora += CICLO_S
    mundo.fuera = None
    assert mundo.terminar() == ENTREGA_BLANCA


def test_sin_lecturas_nuevas_ni_confirmadas_ni_tapadas_demuestran_caida():
    mundo = _Mundo((BLANCA,)).iniciar(UNA_BLANCA)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Comprobando la entrega")
    tapada = replace(JUNTO_A_CAJA, casilla="K7", x=104, y=66)
    mundo.paso._suelo = seleccion_piezas.MemoriaSuelo((tapada,))
    mundo.visibles = (JUNTO_A_CAJA,)
    assert mundo.terminar() == ENTREGA_BLANCA
    assert mundo.viajes == [BLANCA, DEPOSITO]


@pytest.mark.parametrize("orden", [UNA_BLANCA, SOLO_DEPOSITAR])
def test_sin_agarre_o_deposito_suelto_no_atribuye_caidas(orden):
    mundo = _MundoEntrega((BLANCA,))
    mundo.brazo.actual.lleva_pieza = orden == SOLO_DEPOSITAR
    mundo.brazo.entrenado = orden == SOLO_DEPOSITAR
    mundo.iniciar(orden)
    mundo.hasta(lambda: "soltar" in mundo.brazo.ordenes)
    mundo.fuera = (FUERA,)
    if orden == SOLO_DEPOSITAR:
        assert mundo.terminar() == "He dejado 1 pieza en la caja."
    else:
        assert (
            mundo.terminar() == "He pasado por 1 pieza blanca. Todavía no sé agarrarla."
        )
    assert mundo.brazo.ordenes == ["soltar"]


def test_si_se_le_cae_y_no_la_ve_sigue_con_las_demas_y_lo_dice():
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    _dejar_caer(mundo)
    _dejar_caer(mundo)
    assert mundo.terminar() == "Se me ha caído la 2x4 morada y no la veo."


def test_si_se_le_cae_la_segunda_cuenta_la_que_ya_ha_dejado():
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["hechas"] == 1)
    _dejar_caer(mundo)
    assert mundo.terminar() == (
        f"{ENTREGA_MORADA} Se me ha caído la 2x4 morada y no la veo."
    )


@pytest.mark.parametrize("segundos", [0.55, 1.5])
def test_una_mala_lectura_de_la_pinza_no_la_lleva_a_por_otra(segundos):
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    mundo.brazo.actual.lleva_pieza = False
    fin = mundo.ahora + segundos
    mundo.hasta(lambda: mundo.ahora >= fin)
    mundo.brazo.actual.lleva_pieza = True
    assert mundo.terminar() == "He dejado 2 piezas moradas en la caja."
    assert mundo.brazo.ordenes == ["coger", "soltar"] * 2


def test_si_se_le_cae_una_y_otra_vez_se_rinde():
    mundo = _Mundo((CERCA,)).iniciar()
    for _ in range(recogida.MAXIMO_CAIDAS):
        _dejar_caer(mundo, CAIDA)
    with pytest.raises(FinViaje, match="Se me ha caído"):
        _dejar_caer(mundo, CAIDA)


@pytest.mark.parametrize("orden", [SOLO_DEPOSITAR, {"accion": "recoger", "numero": 7}])
def test_si_se_cae_la_pedida_por_numero_o_solo_deposita_lo_dice(orden):
    mundo = _Mundo((replace(CERCA, numero=7),))
    mundo.brazo.actual.lleva_pieza = orden == SOLO_DEPOSITAR
    mundo.iniciar(orden)
    with pytest.raises(FinViaje, match="Se me ha caído") as fin:
        _dejar_caer(mundo, CAIDA)
    assert not isinstance(fin.value, Completado)


def test_una_lectura_suelta_de_la_pinza_no_da_la_pieza_por_perdida():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    for lleva in (False, True) * 3:
        mundo.brazo.actual.lleva_pieza = lleva
        mundo.ciclo()
    assert mundo.terminar() == ENTREGA_MORADA


def test_mala_lectura_de_la_pinza_y_a_la_otra_no_se_puede_ir():
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    mundo.imposibles.add(LEJOS.casilla)
    mundo.brazo.actual.lleva_pieza = False
    fin = mundo.ahora + 0.6
    mundo.hasta(lambda: mundo.ahora >= fin)
    mundo.brazo.actual.lleva_pieza = True
    assert ENTREGA_MORADA in mundo.terminar()
    assert mundo.brazo.ordenes == ["coger", "soltar"]


def test_ante_la_caja_no_suelta_si_la_pinza_no_nota_la_pieza():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Ante la caja")
    mundo.brazo.actual.lleva_pieza = False
    assert "Se me ha caído la 2x4 morada" in mundo.terminar()
    assert mundo.brazo.ordenes == ["coger"]


def test_si_no_se_pudo_parar_el_brazo_se_puede_repetir():
    mundo = _Mundo().iniciar()
    intentos = Mock(side_effect=[OSError("Sin conexión."), None])
    mundo.brazo.cancelar = intentos
    with pytest.raises(OSError):
        mundo.paso.cancelar()
    mundo.paso.cancelar()
    mundo.paso.cancelar()
    assert intentos.call_count == 2


@pytest.mark.parametrize("orden", [TODAS, SOLO_DEPOSITAR])
@pytest.mark.parametrize("cabe", [True, False])
def test_gira_hacia_la_caja_antes_de_ir_si_cabe(orden, cabe):
    mundo = _Mundo((CERCA,))
    mundo.brazo.actual.lleva_pieza = orden is SOLO_DEPOSITAR
    if not cabe:
        mundo.imposibles.add("giro")
    mundo.iniciar(orden)
    mundo.hasta(lambda: mundo.giros == 1)
    assert DEPOSITO not in mundo.viajes
    assert bool(mundo.paso._viaje.colocacion) == (not cabe)
    assert mundo.paso.progreso["fase"] == "llevando"
    assert "He dejado 1 pieza" in mundo.terminar()
    assert mundo.giros == mundo.viajes.count(DEPOSITO) == 1


def test_se_mueve_la_caja_justo_antes_de_soltar():
    mundo = _Mundo().iniciar()
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Ante la caja")
    mundo.caja = replace(CAJA, y=85)
    mundo.ciclo()
    mundo.ciclo()
    with pytest.raises(FinViaje, match="Cambió"):
        mundo.ciclo()
    assert mundo.brazo.ordenes == ["coger"]


def test_pieza_nueva_junto_a_la_ya_entregada():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["hechas"] == 1)
    mundo.visibles = (CONTIGUA, DENTRO, LEJOS)
    assert mundo.terminar() == "He dejado 3 piezas moradas en la caja."
    assert mundo.viajes == [CERCA, DEPOSITO, LEJOS, DEPOSITO, CONTIGUA, DEPOSITO]


def test_entregas_aparentes_y_la_pieza_sigue_en_el_suelo():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.extend(["sigue", "bien"] * MAXIMO_INTENTOS)
    assert (
        mundo.terminar()
        == "He dejado 0 piezas moradas en la caja. No he podido con 1 (D6)."
    )
    assert mundo.viajes == [CERCA, DEPOSITO] * MAXIMO_INTENTOS


def test_sin_agarre_con_dos_piezas_adyacentes():
    contigua = replace(CERCA, x=CERCA.x + 1.6)
    mundo = _Mundo((CERCA, contigua))
    mundo.brazo.entrenado = False
    mundo.iniciar()
    mundo.terminar()
    assert mundo.viajes == [CERCA, DEPOSITO, contigua, DEPOSITO]


@pytest.mark.parametrize(("cantidad", "esperadas"), [(1, 1), (2, 2), ("todas", 3)])
def test_contiguas_con_agarre(cantidad, esperadas):
    mundo = _Mundo((CERCA, CONTIGUA, TERCERA)).iniciar(dict(TODAS, cuantas=cantidad))
    mensaje = mundo.terminar()
    assert len(mundo.retiradas) == esperadas
    assert mundo.brazo.ordenes == ["coger", "soltar"] * esperadas
    assert f"He dejado {esperadas} pieza" in mensaje and "No he podido" not in mensaje


@pytest.mark.parametrize("accion", ["coger", "soltar"])
def test_ocultacion_al_acabar_brazo_lento(accion):
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.duracion = DURACION_LENTA_S
    mundo.hasta(
        lambda: (
            accion in mundo.brazo.ordenes and mundo.ahora + CICLO_S >= mundo.brazo.fin
        )
    )
    mundo.ahora += CICLO_S
    mundo.brazo.avanzar()
    lectura = (
        replace(mundo._lectura(), robot=None)
        if accion == "coger"
        else replace(mundo._lectura(), caja_dudosa=True)
    )
    assert mundo.paso.actualizar(lectura, mundo.ahora) == PARADA
    assert mundo.terminar() == ENTREGA_MORADA


def test_salto_aislado_repetido_en_varios_ciclos():
    mundo = _Mundo((CERCA,)).iniciar()
    salto = replace(mundo._lectura(), instante=CICLO_S, caja=replace(CAJA, y=65))
    for ciclo in range(1, 5):
        mundo.ahora = ciclo * CICLO_S
        assert mundo.paso.actualizar(salto, mundo.ahora) == PARADA
    assert not mundo.viajes
    assert mundo.terminar() == ENTREGA_MORADA


@pytest.mark.parametrize(
    "cambios",
    [
        None,
        {"robot": None},
        {"caja_dudosa": True},
        {"instante": -1},
        {"caja": replace(CAJA, x=float("nan"))},
        {"robot": replace(ROBOT, angulo=float("inf"))},
    ],
)
def test_lectura_inicial_invalida(cambios):
    mundo = _Mundo()
    lectura = replace(mundo._lectura(), **cambios) if cambios else None
    with pytest.raises(ViajeRechazado):
        Recogida(TODAS, lectura, 0, mundo)
    assert not mundo.viajes


def test_un_fallo_del_brazo_ya_resuelto_no_bloquea_la_orden():
    mundo = _Mundo()
    mundo.brazo.actual = _Estado("fallo", "Motor bloqueado.", True)
    assert mundo.iniciar(SOLO_DEPOSITAR).terminar() == "He dejado 1 pieza en la caja."


@pytest.mark.parametrize("orden", [TODAS, SOLO_DEPOSITAR])
def test_sin_ensenar_a_soltar_no_coge_ni_viaja(orden):
    mundo = _Mundo()
    mundo.brazo.aprendido = False
    mundo.brazo.actual.lleva_pieza = orden is SOLO_DEPOSITAR
    with pytest.raises(ViajeRechazado, match="enseñado a soltar"):
        mundo.iniciar(orden)
    assert not mundo.viajes and not mundo.brazo.ordenes


def test_sin_agarre_ni_gesto_hace_el_recorrido_y_lo_dice():
    mundo = _Mundo()
    mundo.brazo.entrenado = mundo.brazo.aprendido = False
    assert mundo.iniciar().terminar() == (
        "He pasado por 3 piezas moradas. Todavía no sé agarrarlas. "
        "En la caja no he hecho el gesto. No sé soltar."
    )
    assert mundo.viajes.count(DEPOSITO) == 3
    assert not mundo.brazo.cancelado


def test_dice_cuantos_gestos_han_faltado():
    mundo = _Mundo()
    mundo.brazo.entrenado = mundo.brazo.aprendido = False
    mundo.iniciar().hasta(lambda: mundo.viajes.count(DEPOSITO) == 2)
    mundo.brazo.aprendido = True
    assert "ha faltado el gesto 1 de 3 veces. No sé soltar." in mundo.terminar()


@pytest.mark.parametrize(
    "movido",
    [ROBOT, replace(CAJA, x=CAJA.x - 4), replace(CAJA, angulo=CAJA.angulo + 180)],
)
def test_si_mueven_el_robot_ante_la_caja_vuelve_antes_de_soltar(movido):
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "soltando")
    assert mundo.brazo.ordenes == ["coger"]
    mundo.robot = movido
    mundo.hasta(lambda: "soltar" in mundo.brazo.ordenes)
    assert mundo.robot == replace(CAJA, angulo=0)
    assert mundo.viajes.count(DEPOSITO) == 2


def test_si_no_dejan_de_moverlo_ante_la_caja_se_rinde():
    mundo = _Mundo((CERCA,)).iniciar()

    def _empujar():
        if mundo.paso.progreso["fase"] == "soltando":
            mundo.robot = ROBOT

    with pytest.raises(FinViaje, match="Algo me mueve"):
        mundo.hasta(_empujar)
    assert mundo.brazo.ordenes == ["coger"]
    assert mundo.viajes.count(DEPOSITO) == 3


def test_no_suelta_con_postura_estimada_y_acaba_si_no_vuelve_el_aruco():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "soltando")
    with pytest.raises(FinViaje, match="ArUco del robot"):
        for _ in range(int(PLAZO_DATOS_S / CICLO_S) + 5):
            mundo.ahora += CICLO_S
            lectura = replace(mundo._lectura(), seguimiento=Seguimiento(estimado=True))
            assert mundo.paso.actualizar(lectura, mundo.ahora) == PARADA
    assert mundo.brazo.ordenes == ["coger"]


@pytest.mark.parametrize("alternar", [False, True])
def test_el_parpadeo_de_pinza_y_aruco_no_prorroga_el_deposito(alternar):
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "soltando")
    inicio = mundo.ahora
    with pytest.raises(FinViaje, match="ArUco del robot"):
        for ciclo in range(int(PLAZO_DATOS_S / CICLO_S) + 2):
            mundo.ahora += CICLO_S
            pieza = ciclo % 8 != 0
            mundo.brazo.actual.lleva_pieza = pieza
            lectura = mundo._lectura()
            if pieza or not alternar:
                lectura = replace(lectura, seguimiento=Seguimiento(estimado=True))
            assert mundo.paso.actualizar(lectura, mundo.ahora) == PARADA
    assert mundo.ahora - inicio == pytest.approx(PLAZO_DATOS_S, abs=CICLO_S)
    assert mundo.brazo.ordenes == ["coger"]


def test_espera_a_ver_el_aruco_y_vuelve_si_se_movio_ante_la_caja():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "soltando")
    for _ in range(2):
        mundo.ahora += CICLO_S
        lectura = replace(mundo._lectura(), seguimiento=Seguimiento(estimado=True))
        assert mundo.paso.actualizar(lectura, mundo.ahora) == PARADA
    assert mundo.brazo.ordenes == ["coger"]
    mundo.robot = ROBOT
    mundo.hasta(lambda: "soltar" in mundo.brazo.ordenes)
    assert mundo.robot == replace(CAJA, angulo=0)
    assert mundo.viajes.count(DEPOSITO) == 2


def test_sin_agarre_da_igual_como_este_la_pinza():
    mundo = _Mundo((CERCA,))
    mundo.brazo.entrenado = False
    mundo.brazo.actual.lleva_pieza = True
    mundo.brazo.resultados.append("atascada")
    assert mundo.iniciar().terminar().startswith("He pasado por 1 pieza morada.")


def _rechazar_viajes(mundo, segundos):
    viajar = mundo.viajar

    def rechazar(objetivo, lectura, ahora):
        if ahora < segundos:
            raise RobotSinSituar("Hay que ver el ArUco del robot.")
        return viajar(objetivo, lectura, ahora)

    mundo.viajar = rechazar


def test_no_verse_un_momento_al_salir_no_descarta_las_piezas():
    mundo = _Mundo().iniciar()
    _rechazar_viajes(mundo, segundos=1)
    assert mundo.terminar() == "He dejado 3 piezas moradas en la caja."


def test_no_verse_al_salir_corta_diciendo_como_arreglarlo():
    mundo = _Mundo().iniciar()
    _rechazar_viajes(mundo, segundos=100)
    with pytest.raises(FinViaje, match="Hay que ver el ArUco del robot"):
        mundo.terminar()
    assert mundo.ahora == pytest.approx(PLAZO_DATOS_S, abs=0.2)


# El robot queda delante de la pieza, entre ella y la cámara del trípode.
ORDEN_CUATRO = {"accion": "recoger", "numero": 4, "depositar": False}
PIEZA_CUATRO = replace(CERCA, numero=4)
PIEZA_CINCO_CERCA_TRAS_AVANCE = replace(CERCA, casilla="F6", x=57, numero=5)
PIEZA_CUATRO_MOVIDA = replace(CERCA, casilla="I6", x=80, numero=4)
ROBOT_TRAS_CENTRAR = Postura(20, 55, 0)
TAPANDO = Postura(CERCA.x, CERCA.y - 30, 90)


@pytest.mark.parametrize("entrenado", [True, False])
def test_la_pieza_que_tapa_el_robot_al_llegar_sigue_ahi(entrenado):
    mundo = _Mundo((CERCA,))
    mundo.brazo.entrenado = entrenado
    mundo.iniciar().ciclo()
    mundo.robot = TAPANDO
    mundo.piezas = lambda: () if mundo.robot == TAPANDO else mundo.visibles
    assert " 1 pieza morada" in mundo.terminar()
    assert mundo.viajes == [CERCA, DEPOSITO]


def test_reintenta_aunque_el_robot_tape_la_pieza():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append("vacía")
    mundo.ciclo()
    mundo.robot = TAPANDO
    mundo.piezas = lambda: ()
    mundo.hasta(lambda: mundo.brazo.ordenes.count("coger") == 2)
    assert mundo.viajes == [CERCA, CERCA]


def test_vuelve_a_por_la_que_tapaba_el_robot():
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["hechas"] == 1)
    mundo.robot, mundo.visibles = Postura(LEJOS.x, LEJOS.y - 25, 0), ()
    mundo.ciclo()
    assert mundo.viajes == [CERCA, DEPOSITO, LEJOS]


def test_confundir_el_tamano_no_la_convierte_en_otra_pieza():
    mundo = _Mundo((CERCA,))
    mundo.brazo.entrenado = False
    mundo.iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    mundo.visibles = (replace(CERCA, etiqueta="2x2 morado"),)
    assert mundo.terminar().startswith("He pasado por 1 pieza morada.")


def test_cambio_malla():
    mundo = _Mundo().iniciar()
    with pytest.raises(FinViaje, match="malla"):
        mundo.paso.actualizar(replace(mundo._lectura(), calculada=replace(MALLA)), 0)


def test_caja_inaccesible():
    mundo = _Mundo().iniciar()
    mundo.imposibles.add("Depósito")
    with pytest.raises(FinViaje, match="Caja inaccesible"):
        mundo.terminar()
    assert mundo.brazo.ordenes == ["coger"]


def test_empujada_en_cada_intento():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.extend(["empujar"] * 5)
    assert "1 (D6)" in mundo.terminar()
    assert mundo.brazo.ordenes == ["coger"] * MAXIMO_INTENTOS
    assert mundo.viajes == [CERCA, replace(CERCA, x=38), replace(CERCA, x=41)]


@pytest.mark.parametrize("resultado", ["vacía", "sigue"])
def test_reorienta_y_actualiza_posicion(resultado):
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append(resultado)
    mundo.hasta(lambda: bool(mundo.brazo.ordenes))
    movida = replace(CERCA, x=37)
    mundo.visibles = (movida,)
    mundo.hasta(
        lambda: movida in mundo.viajes or mundo.brazo.ordenes.count("coger") == 2
    )
    assert mundo.viajes[-1] == movida
    mundo.visibles = (replace(movida, x=37.7),)
    assert mundo.terminar() == ENTREGA_MORADA
    assert mundo.brazo.ordenes.count("coger") == 2


def test_fuera_del_ancho_de_caja():
    lateral = replace(DENTRO, y=80, casilla="M9")
    mundo = _Mundo((DENTRO, lateral)).iniciar()
    mundo.terminar()
    assert mundo.viajes == [lateral, DEPOSITO]


@pytest.mark.parametrize(
    ("lado", "orden"),
    [
        ("izquierda", [CERCA, ARRIBA]),
        ("derecha", [LEJOS]),
        ("arriba", [ARRIBA]),
        ("abajo", [CERCA, LEJOS]),
        ("arriba izquierda", [ARRIBA, CERCA]),
        ("abajo derecha", [LEJOS]),
        ("arriba derecha", [LEJOS]),
        ("abajo izquierda", [CERCA, ARRIBA]),
    ],
)
def test_todas_en_mitad_de_pantalla(lado, orden):
    mundo = _Mundo()
    mundo.robot = Postura(85, 55, 0)
    mundo.iniciar(dict(TODAS, lado=lado))
    mundo.terminar()
    assert [pieza for pieza in mundo.viajes if pieza != DEPOSITO] == orden


def test_dos_extremas_aunque_cruce_el_centro():
    mundo = _Mundo().iniciar(dict(TODAS, lado="derecha", cuantas=2))
    assert mundo.terminar() == "He dejado 2 piezas moradas en la caja."
    assert mundo.viajes == [LEJOS, DEPOSITO, ARRIBA, DEPOSITO]


def test_tope_si_se_desplaza_fuera_del_margen():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.empuje = 7
    mundo.brazo.resultados.extend(["empujar"] * (MAXIMO_FALLOS_SEGUIDOS + 1))
    with pytest.raises(FinViaje, match="Demasiados intentos"):
        mundo.terminar()
    assert mundo.brazo.ordenes == ["coger"] * MAXIMO_FALLOS_SEGUIDOS


def test_cancelar_antes_de_reintentar():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append("vacía")
    mundo.hasta(lambda: mundo.paso.tramo.nombre.startswith("Buscando la pieza"))
    mundo.paso.cancelar()
    for _ in range(100):
        mundo.ciclo()
    assert mundo.viajes == [CERCA]
    assert mundo.brazo.ordenes == ["coger"]


def test_imagen_anterior_al_agarre_durante_comprobacion():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Comprobando la entrega")
    mundo.visibles = (CERCA,)
    for _ in range(10):
        mundo.ciclo()
    mundo.visibles = ()
    assert mundo.terminar() == ENTREGA_MORADA
    assert mundo.viajes == [CERCA, DEPOSITO]


def test_caja_invalida_persistente():
    mundo = _Mundo().iniciar()
    mundo.caja = replace(CAJA, x=float("nan"))
    with pytest.raises(FinViaje, match="situar"):
        mundo.terminar()
    assert not mundo.viajes


@pytest.mark.parametrize("fase", ["buscar", "confirmar", "reintentar", "comprobar"])
def test_observacion_con_un_fotograma_invalido_por_segundo(fase):
    mundo = _Mundo(() if fase == "buscar" else (CERCA,)).iniciar()
    if fase == "confirmar":
        mundo.ciclo()
        mundo.visibles = ()
    if fase == "reintentar":
        mundo.brazo.resultados.append("vacía")
        mundo.hasta(lambda: mundo.paso.tramo.nombre.startswith("Buscando la pieza"))
        mundo.visibles = ()
    if fase == "comprobar":
        mundo.hasta(lambda: mundo.paso.tramo.nombre == "Comprobando la entrega")
    with pytest.raises(Completado) as fin:
        for ciclo in range(1, 101):
            mundo.ahora += CICLO_S
            lectura = mundo._lectura()
            if ciclo % 20 == 0:
                lectura = replace(lectura, caja_dudosa=True)
            mundo.paso.actualizar(lectura, mundo.ahora)
    esperado = {"buscar": NINGUNA, "comprobar": "He dejado 1 pieza"}
    assert esperado.get(fase, "He dejado 0 pieza") in str(fin.value)


@pytest.mark.parametrize(
    ("resultado", "antes", "despues"), [("bien", 40.2, 39.8), ("sigue", 39.8, 40.2)]
)
def test_vecina_cruza_los_cinco_centimetros(resultado, antes, despues):
    vecina = replace(CERCA, x=antes)
    mundo = _Mundo((CERCA, vecina)).iniciar(dict(TODAS, cuantas=1))
    mundo.brazo.resultados.append(resultado)
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Comprobando la entrega")
    movida = replace(vecina, x=despues)
    mundo.visibles = tuple(
        movida if pieza == vecina else pieza for pieza in mundo.visibles
    )
    assert mundo.terminar() == ENTREGA_MORADA
    assert mundo.retiradas == {CERCA}
    assert mundo.visibles == (movida,)


def test_sexto_fallo_no_inicia_otro_intento():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.empuje = 7
    mundo.brazo.resultados.extend(
        ["empujar"] * (MAXIMO_FALLOS_SEGUIDOS - 1) + ["vacía", "vacía"]
    )
    with pytest.raises(FinViaje, match="Demasiados intentos"):
        mundo.terminar()
    assert len(mundo.brazo.ordenes) == len(mundo.viajes) == MAXIMO_FALLOS_SEGUIDOS


def test_sin_datos_de_piezas_tiene_plazo_propio():
    mundo = _Mundo(()).iniciar()
    mundo.ahora = 4
    mundo.visibles = None
    mundo.ciclo()
    mundo.visibles = (CERCA,)
    assert mundo.terminar() == ENTREGA_MORADA


def test_caja_recordada_no_acumula_alertas():
    mundo = _Mundo((CERCA,)).iniciar()
    for _ in range(5):
        mundo.ahora += CICLO_S
        lectura = replace(
            mundo._lectura(), caja_recordada=True, caja=replace(CAJA, x=120)
        )
        assert mundo.paso.actualizar(lectura, mundo.ahora) == PARADA
    assert not mundo.viajes
    assert mundo.terminar() == ENTREGA_MORADA


def test_recoger_numero_no_agarra_vecina_contigua_si_desaparece():
    pieza_cuatro = replace(CERCA, numero=4)
    pieza_cinco = replace(CONTIGUA, numero=5)
    orden = {"accion": "recoger", "numero": 4, "color": "morado", "depositar": False}
    mundo = _Mundo((pieza_cuatro, pieza_cinco)).iniciar(orden)
    mundo.ciclo()
    assert mundo.viajes == [pieza_cuatro]
    mundo.visibles = (pieza_cinco,)
    mensaje = mundo.terminar()
    assert not mundo.brazo.ordenes
    assert not mundo.retiradas
    assert "4" in mensaje and "0 piezas" in mensaje


def _con_camara_frontal(monkeypatch, piezas, orden):
    mundo = _Mundo(piezas).iniciar(orden)
    mundo.brazo.vista_frontal = lambda: (mundo.ahora, IMAGEN)
    monkeypatch.setattr(recogida, "la_ve", lambda vista, _: vista is not None)
    monkeypatch.setattr(ajuste_frontal, "_buscar_cerca", lambda *_: VISTA_CENTRADA)
    mundo.ciclo()
    assert [viaje.punto for viaje in mundo.viajes] == [piezas[0].punto]
    return mundo


@pytest.mark.parametrize("numero", [{}, {"numero": 4}])
def test_si_el_tripode_la_pierde_basta_con_que_la_vea_el_robot(monkeypatch, numero):
    orden = {"accion": "recoger", "color": "morado", "depositar": False} | numero
    mundo = _con_camara_frontal(monkeypatch, (replace(CERCA, numero=4),), orden)
    escondida, mundo.visibles = mundo.visibles, ()
    mundo.hasta(lambda: mundo.brazo.ordenes)
    mundo.visibles = escondida
    assert mundo.terminar() == "He cogido 1 pieza morada."


def test_la_camara_del_robot_no_vale_si_puede_ser_otra_igual(monkeypatch):
    orden = {"accion": "recoger", "numero": 4, "depositar": False}
    piezas = replace(CERCA, numero=4), replace(CONTIGUA, numero=5)
    mundo = _con_camara_frontal(monkeypatch, piezas, orden)
    mundo.visibles = piezas[1:]
    assert "No he podido con la pieza 4" in mundo.terminar()
    assert not mundo.brazo.ordenes


def test_reintentar_con_camara_frontal_no_coge_otra_tras_desplazarse(monkeypatch):
    piezas = PIEZA_CUATRO, PIEZA_CINCO_CERCA_TRAS_AVANCE
    mundo = _con_camara_frontal(monkeypatch, piezas, ORDEN_CUATRO)
    mundo.brazo.resultados.append("vacía")
    mundo.hasta(lambda: mundo.brazo.ordenes == ["coger"])
    # Al centrarse ha avanzado 10 cm: la 5 le queda a 7 cm de la pinza.
    mundo.robot = ROBOT_TRAS_CENTRAR
    mundo.visibles = (PIEZA_CINCO_CERCA_TRAS_AVANCE,)
    mensaje = mundo.terminar()
    assert "No he podido con la pieza 4" in mensaje
    assert mundo.brazo.ordenes == ["coger"]


def test_tras_rendirse_con_una_va_a_por_la_que_tapaba_el_robot(monkeypatch):
    # 28-dic: ante la blanca de A9 tapaba la amarilla de B12 y dio la orden por acabada.
    blanca = PiezaSituada("2x4 blanco", "A9", 6, 83)
    amarilla = PiezaSituada("2x6 amarillo", "B12", 15, 115)
    mundo = _Mundo((blanca, amarilla)).iniciar(
        {"accion": "recoger", "cuantas": "todas"}
    )
    mundo.hasta(lambda: mundo.brazo.ordenes == ["coger"])
    mundo.brazo.resultados.extend(["vacía"] * MAXIMO_INTENTOS)
    mundo.robot, mundo.visibles = Postura(37, 104, -178), (blanca,)
    mundo.hasta(lambda: mundo.viajes[-1] == amarilla)
    mundo.visibles = (blanca, amarilla)
    assert "He dejado 1 pieza en la caja. No he podido con 1 (A9)." in mundo.terminar()


def test_por_numero_no_coge_la_de_al_lado_si_la_pedida_ya_no_esta():
    pedida = PiezaSituada("2x6 amarillo", "B12", 15, 115, 5)
    vecina = replace(pedida, y=107, numero=9)
    mundo = _Mundo((vecina,))
    mundo.tapadas = (pedida,)
    mundo.robot = Postura(37, 104, -178)
    mundo.iniciar({"accion": "recoger", "numero": 5})
    assert "No veo la pieza 5" in mundo.terminar()
    assert not mundo.brazo.ordenes


def test_camara_frontal_no_coge_si_el_numero_pedido_se_ve_en_otro_sitio(monkeypatch):
    mundo = _con_camara_frontal(monkeypatch, (PIEZA_CUATRO,), ORDEN_CUATRO)
    mundo.visibles = (PIEZA_CUATRO_MOVIDA,)
    mensaje = mundo.terminar()
    assert "No he podido con la pieza 4" in mensaje
    assert not mundo.brazo.ordenes
    assert not mundo.retiradas


def test_recoger_numero_no_agarra_si_cambia_de_numero():
    pieza_cuatro = replace(CERCA, numero=4)
    orden = {"accion": "recoger", "numero": 4, "color": "morado", "depositar": False}
    mundo = _Mundo((pieza_cuatro,)).iniciar(orden)
    mundo.ciclo()
    mundo.visibles = (replace(CERCA, numero=5),)
    mensaje = mundo.terminar()
    assert not mundo.brazo.ordenes
    assert "4" in mensaje and "0 piezas" in mensaje


def test_recoger_numero_no_agarra_si_aparece_duplicado_en_marcha():
    pieza_cuatro = replace(CERCA, numero=4)
    duplicada = replace(LEJOS, numero=4)
    orden = {"accion": "recoger", "numero": 4, "color": "morado", "depositar": False}
    mundo = _Mundo((pieza_cuatro,)).iniciar(orden)
    mundo.ciclo()
    mundo.visibles = (pieza_cuatro, duplicada)
    mensaje = mundo.terminar()
    assert not mundo.brazo.ordenes
    assert mundo.viajes == [pieza_cuatro]
    assert "4" in mensaje and "0 piezas" in mensaje


def test_recoger_numero_inexistente_o_color_distinto_dice_el_numero():
    pieza_cuatro = replace(CERCA, numero=4)
    mundo_ausente = _Mundo((pieza_cuatro,)).iniciar(
        {"accion": "recoger", "numero": 9, "color": "morado"}
    )
    assert "No veo la pieza 9" in mundo_ausente.terminar()
    assert not mundo_ausente.viajes
    mundo_color = _Mundo((pieza_cuatro,)).iniciar(
        {"accion": "recoger", "numero": 4, "color": "verde"}
    )
    assert mundo_color.terminar() == "La 4 es 2x4 morado."
    assert not mundo_color.viajes


def test_recoger_numero_duplicado_no_mueve_y_dice_el_numero():
    piezas = (replace(CERCA, numero=4), replace(LEJOS, numero=4))
    mundo = _Mundo(piezas).iniciar({"accion": "recoger", "numero": 4})
    mensaje = mundo.terminar()
    assert not mundo.viajes and not mundo.brazo.ordenes
    assert "4" in mensaje


@pytest.mark.parametrize("otra", [CONTIGUA, CERCA])
def test_recordar_la_pieza_tapada_no_vale_si_en_su_sitio_hay_otra(otra):
    pieza_cuatro = replace(CERCA, numero=4)
    orden = {"accion": "recoger", "numero": 4, "color": "morado", "depositar": False}
    mundo = _Mundo((pieza_cuatro,)).iniciar(orden)
    mundo.ciclo()
    mundo.robot = replace(ROBOT, x=pieza_cuatro.x, y=pieza_cuatro.y - 30)
    mundo.visibles = (replace(otra, numero=5),)
    mensaje = mundo.terminar()
    assert not mundo.brazo.ordenes
    assert "4" in mensaje and "0 piezas" in mensaje


def test_un_numero_duplicado_al_comprobar_no_cuenta_como_cogida():
    pieza_cuatro = replace(CERCA, numero=4)
    mundo = _Mundo((pieza_cuatro,)).iniciar({"accion": "recoger", "numero": 4})
    mundo.brazo.resultados.extend(["falsa"] * 3)
    mundo.hasta(lambda: mundo.brazo.ordenes)
    mundo.visibles = (pieza_cuatro, replace(LEJOS, numero=4))
    mensaje = mundo.terminar()
    assert "He dejado 0 piezas" in mensaje and "4" in mensaje
    assert not mundo.retiradas


def test_una_pieza_sustituida_no_se_recupera_de_la_memoria():
    pieza_cuatro = replace(CERCA, numero=4)
    orden = {"accion": "recoger", "numero": 4, "color": "morado", "depositar": False}
    mundo = _Mundo((pieza_cuatro,)).iniciar(orden)
    mundo.ciclo()
    mundo.robot = TAPANDO
    vistas = iter([(replace(CERCA, numero=5),)])
    mundo.piezas = lambda: next(vistas, ())
    mensaje = mundo.terminar()
    assert not mundo.brazo.ordenes
    assert "4" in mensaje and "0 piezas" in mensaje


def test_por_color_da_igual_que_cambie_el_numero():
    orden = {"accion": "recoger", "color": "morado", "depositar": False, "cuantas": 1}
    mundo = _Mundo((replace(CERCA, numero=4),)).iniciar(orden)
    mundo.ciclo()
    mundo.visibles = (replace(CERCA, numero=5),)
    assert mundo.terminar() == "He cogido 1 pieza morada."
    assert len(mundo.viajes) == 1


@pytest.mark.parametrize("numero", [{}, {"numero": 4}])
def test_coge_la_tapada_aunque_se_vea_su_vecina_pegada(numero):
    orden = {"accion": "recoger", "color": "morado", "depositar": False, "cuantas": 1}
    pegada = replace(CONTIGUA, numero=5)
    mundo = _Mundo((replace(CERCA, numero=4), pegada)).iniciar(orden | numero)
    mundo.ciclo()
    mundo.robot = TAPANDO
    mundo.piezas = lambda: (pegada,)
    mundo.hasta(lambda: mundo.brazo.ordenes)
    assert mundo.brazo.ordenes == ["coger"]


def test_se_centra_con_su_camara_antes_de_coger(monkeypatch):
    ordenes = deque([(0.2, 0, 0), (0, 0.1, 0), PARADA, None])
    ajuste = SimpleNamespace(
        actualizar=lambda *_: ordenes.popleft(),
        orientacion=lambda: None,
        no_la_ha_visto=lambda: False,
    )
    monkeypatch.setattr(recogida, "AjusteFrontal", lambda *_, **__: ajuste)
    mundo = _Mundo().iniciar(SOLO_COGER)
    mundo.hasta(lambda: len(ordenes) == 3)
    assert mundo.ultima_orden == (0.2, 0, 0)
    mundo.ciclo()
    assert mundo.ultima_orden == (0, 0.1, 0)
    mundo.ciclo()
    assert mundo.ultima_orden == PARADA and not mundo.brazo.ordenes
    mundo.ciclo()
    assert mundo.brazo.ordenes == ["coger"]


@pytest.mark.parametrize("excepto", [["blanco"], [5], ["2x6"]])
def test_no_toca_las_que_se_le_pide_dejar(excepto):
    dejada = replace(CERCA, etiqueta="2x6 blanco", numero=5)
    orden = {"accion": "recoger", "cuantas": "todas", "excepto": excepto}
    mundo = _Mundo((dejada, replace(LEJOS, numero=6))).iniciar(orden)
    assert "He dejado 1 pieza en la caja." in mundo.terminar()
    assert mundo.visibles == (dejada,)


def test_no_va_a_la_apartada_aunque_la_recuerde_de_otro_color():
    orden = {"accion": "recoger", "cuantas": "todas", "excepto": ["blanco"]}
    mundo = _Mundo((replace(CERCA, etiqueta="2x4 blanco"),))
    mundo.robot = Postura(*CERCA.punto, 0)
    mundo.iniciar(orden)
    recordada = replace(CERCA, etiqueta="2x4 amarillo")
    mundo.paso._suelo = seleccion_piezas.MemoriaSuelo((recordada,))
    assert mundo.terminar() == "Solo veo las que me has dicho que deje."
    assert not mundo.viajes


def test_las_que_ya_estan_en_la_caja_no_son_de_las_que_hay_que_dejar():
    orden = {"accion": "recoger", "cuantas": "todas", "excepto": ["morado"]}
    mundo = _Mundo((DENTRO,)).iniciar(orden)
    assert mundo.terminar() == "No veo ninguna pieza."


@pytest.mark.parametrize("separacion, busca", [(24, False), (39, False), (45, True)])
def test_no_la_busca_girando_si_puede_dar_con_otra_igual(
    monkeypatch, separacion, busca
):
    barridos = []

    def crear(_etiqueta, _ahora, barrer):
        barridos.append(barrer)
        return SimpleNamespace(actualizar=lambda *_: (0, 0, 0))

    monkeypatch.setattr(recogida, "AjusteFrontal", crear)
    dejada = replace(CERCA, y=CERCA.y + separacion, numero=9)
    orden = {"accion": "recoger", "cuantas": "todas", "excepto": [9]}
    mundo = _Mundo((CERCA, dejada)).iniciar(orden)
    mundo.hasta(lambda: barridos)
    assert barridos == [busca]


def test_un_fallo_del_registro_no_para_con_la_pieza_cogida():
    mundo = _Mundo((CERCA,))
    mundo.anotar = Mock(side_effect=TypeError("float32"))
    assert "He dejado 1 pieza" in mundo.iniciar().terminar()
    assert mundo.anotar.called


def test_si_no_hay_del_color_pedido_no_habla_de_las_que_deja():
    orden = {"accion": "recoger", "cuantas": "todas", "color": "azul"}
    mundo = _Mundo((replace(CERCA, etiqueta="2x6 naranja"),))
    mundo.iniciar(orden | {"excepto": ["2x6"]})
    assert "azul" in mundo.terminar()


def test_si_solo_quedan_las_que_hay_que_dejar_lo_dice():
    orden = {"accion": "recoger", "cuantas": "todas", "excepto": ["morado"]}
    mundo = _Mundo((CERCA,)).iniciar(orden)
    assert mundo.terminar() == "Solo veo las que me has dicho que deje."


def test_la_que_hay_que_dejar_no_vuelve_a_entrar_si_le_baila_el_numero():
    orden = {"accion": "recoger", "cuantas": "todas", "excepto": [5]}
    dejada = replace(CERCA, numero=5)
    mundo = _Mundo((dejada, replace(LEJOS, numero=6))).iniciar(orden)
    mundo.ciclo()
    mundo.visibles = (replace(dejada, numero=9), replace(LEJOS, numero=6))
    mundo.terminar()
    assert [viaje.punto for viaje in mundo.viajes[::2]] == [LEJOS.punto]


def _con_ajustes(monkeypatch, *giros):
    ajustes = deque(
        SimpleNamespace(
            actualizar=lambda *_: None,
            orientacion=lambda giro=giro: giro,
            no_la_ha_visto=lambda giro=giro: giro == SIN_VERLA,
        )
        for giro in giros
    )
    monkeypatch.setattr(recogida, "AjusteFrontal", lambda *_, **__: ajustes.popleft())


@pytest.mark.parametrize(
    "giros, desvios",
    [
        ([None, None], [0, 0, 90]),
        ([70, None], [0, 70, 0]),
        ([5, -10], [0, 0, 0]),
        ([80, 3], [0, 80, 0]),
        ([None, -45], [0, 0, -45]),
    ],
)
def test_si_falla_se_pone_enfrente_de_la_punta(monkeypatch, giros, desvios):
    _con_ajustes(monkeypatch, *giros, None)
    mundo = _Mundo((CERCA, LEJOS)).iniciar(SOLO_COGER)
    mundo.brazo.resultados.extend(["vacía", "vacía", "bien"])
    mundo.terminar()
    assert mundo.viajes == [CERCA] * MAXIMO_INTENTOS
    assert [preferidos[0] for preferidos in mundo.desvios] == desvios


def test_a_la_cuadrada_le_da_igual_el_lado(monkeypatch):
    _con_ajustes(monkeypatch, None, None, None)
    mundo = _Mundo((replace(CERCA, etiqueta="2x2 morado"),)).iniciar()
    mundo.brazo.resultados.extend(["vacía", "vacía"])
    mundo.terminar()
    assert mundo.desvios == [DESVIOS_PIEZA_GRADOS] * MAXIMO_INTENTOS


def test_si_no_cabe_por_una_punta_prueba_por_la_otra(monkeypatch):
    _con_ajustes(monkeypatch, -60, None)
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.append("vacía")
    mundo.terminar()
    assert mundo.desvios[1] == (-60, 120, *DESVIOS_PIEZA_GRADOS)


def test_si_no_la_ve_vuelve_a_colocarse_en_vez_de_cogerla_a_ciegas(monkeypatch):
    _con_ajustes(monkeypatch, SIN_VERLA, None)
    mundo = _Mundo((CERCA,)).iniciar(SOLO_COGER)
    mundo.terminar()
    assert mundo.brazo.ordenes.count("coger") == 1
    assert mundo.anotados == [("sin verla", 1), ("voy a coger", 2), ("cogida", 2)]


def test_en_el_ultimo_intento_prueba_aunque_no_la_vea(monkeypatch):
    _con_ajustes(monkeypatch, *[SIN_VERLA] * MAXIMO_INTENTOS)
    mundo = _Mundo((CERCA,)).iniciar(SOLO_COGER)
    mundo.terminar()
    assert mundo.brazo.ordenes.count("coger") == 1
    assert mundo.anotados[-1] == ("cogida", MAXIMO_INTENTOS)


# 28-dic: girado hacia otro sitio, lanzó el agarre sin tener la pieza delante.
@pytest.mark.parametrize(
    "robot, estimado",
    [
        (ROBOT, True),
        (replace(ROBOT, angulo=25), False),
        (replace(ROBOT, angulo=-25), False),
    ],
)
def test_ni_en_el_ultimo_intento_coge_a_ciegas_si_puede_estar_torcido(
    monkeypatch, robot, estimado
):
    _con_ajustes(monkeypatch, *[SIN_VERLA] * MAXIMO_INTENTOS, None)
    mundo = _Mundo((CERCA, LEJOS)).iniciar({**SOLO_COGER, "cuantas": "todas"})
    lectura = mundo._lectura
    seguimiento = Seguimiento(estimado=estimado, error_cm=4)
    mundo.robot = robot
    mundo._lectura = lambda: replace(lectura(), seguimiento=seguimiento)
    mundo.hasta(lambda: LEJOS in mundo.viajes)
    assert not mundo.brazo.ordenes
    assert mundo.anotados == [("sin verla", n + 1) for n in range(MAXIMO_INTENTOS)]
    assert "No he podido con 1 (D6)" in mundo.terminar()


def test_a_la_pieza_siguiente_va_de_frente(monkeypatch):
    _con_ajustes(monkeypatch, *[90] * MAXIMO_INTENTOS, None)
    mundo = _Mundo((CERCA, LEJOS)).iniciar()
    mundo.brazo.resultados.extend(["vacía"] * MAXIMO_INTENTOS)
    mundo.terminar()
    assert mundo.desvios[-1] == DESVIOS_PIEZA_GRADOS


def test_va_a_la_punta_aunque_solo_la_vea_el_robot(monkeypatch):
    _con_ajustes(monkeypatch, 70, None)
    orden = {"accion": "recoger", "color": "morado", "depositar": False}
    mundo = _con_camara_frontal(monkeypatch, (CERCA,), orden)
    mundo.brazo.resultados.append("vacía")
    escondida, mundo.visibles = mundo.visibles, ()
    mundo.hasta(lambda: mundo.brazo.ordenes.count("coger") == 2)
    mundo.visibles = escondida
    assert mundo.terminar() == "He cogido 1 pieza morada."
    assert mundo.desvios[1][0] == 70


def test_centrandose_recuerda_la_caja_que_deja_de_verse(monkeypatch):
    vistas = []
    ajuste = SimpleNamespace(actualizar=lambda *datos: vistas.append(datos) or PARADA)
    monkeypatch.setattr(recogida, "AjusteFrontal", lambda *_, **__: ajuste)
    mundo = _Mundo().iniciar(SOLO_COGER)
    mundo.hasta(lambda: vistas)
    mundo.caja = None
    mundo.ciclo()
    assert vistas[-1][1].caja == CAJA
