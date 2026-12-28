"""Simulación de un paso de recogida sin dispositivos ni esperas reales."""

import random
from collections import deque
from dataclasses import dataclass, replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import recogida
from malla import Postura
from malla_test import _malla_real
from odometria import Seguimiento
from piezas_malla import PiezaSituada
from recogida import MAXIMO_FALLOS_SEGUIDOS, PLAZO_DATOS_S, Recogida
from tripode import LecturaNavegacion
from viaje import Completado, FinViaje, RobotSinSituar, ViajeRechazado

# --- Constantes ---

CICLO_S = 0.05
LIMITE_CICLOS = 1500
SEMILLA = 2412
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
CONTIGUA = replace(CERCA, x=36.6)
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
        self.duracion = 3 * CICLO_S

    def disponible(self):
        return None if self.entrenado else "Sin agarre."

    def estado(self):
        return self.actual

    def panel(self):
        return {"aprendido": self.aprendido}

    def vista_frontal(self):
        return None

    def _pedir(self, orden):
        assert not self.cancelado and self.actual.fase != "moviendo"
        assert self.mundo.ultima_orden == PARADA
        self.ordenes.append(orden)
        self.actual.fase = "moviendo"
        self.fin = self.mundo.ahora + self.duracion

    def coger(self, etiqueta):
        assert self.entrenado and not self.actual.lleva_pieza
        assert etiqueta == self.mundo.objetivo.etiqueta
        self._pedir("coger")

    def soltar(self):
        if not self.aprendido:
            raise RuntimeError("No sé soltar.")
        assert self.actual.lleva_pieza or not self.entrenado
        self._pedir("soltar")

    def cancelar(self):
        self.cancelado = True
        self.actual.fase = "quieto"

    def avanzar(self):
        if self.actual.fase != "moviendo" or self.mundo.ahora < self.fin:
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
        self.actual = _Estado("hecho", lleva_pieza=resultado != "vacía")
        if resultado == "bien":
            self.mundo.retirar_pieza()


class _Viaje:
    distancia = 12
    perdida = None
    seguimiento = Seguimiento()
    tramo = SimpleNamespace(nombre="girando")

    def __init__(self, mundo, objetivo):
        self.mundo = mundo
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
        if self.casilla == "K6" and not self.gira:
            self.mundo.robot = self.mundo.caja
        return self.marcha, 0, 0


class _Mundo:
    def __init__(self, piezas=SUELO):
        self.visibles = piezas
        self.robot = ROBOT
        self.caja = CAJA
        self.brazo = _Brazo(self)
        self.ahora = 0
        self.ultima_orden = PARADA
        self.viajes = []
        self.giros = 0
        self.imposibles = set()
        self.retiradas = set()
        self.perdido = False

    def _lectura(self):
        return LecturaNavegacion(self.ahora, MALLA, self.robot, self.caja)

    def iniciar(self, orden=TODAS):
        self.paso = Recogida(orden, self._lectura(), self.ahora, self)
        self.paso.marcha = 0.5
        return self

    def piezas(self):
        return self.visibles

    def viajar(self, objetivo, lectura, ahora):
        assert not self.brazo.cancelado
        assert self.brazo.actual.fase != "moviendo"
        if objetivo == MIRAR_CAJA:
            self.giros += 1
            if "giro" in self.imposibles:
                raise ViajeRechazado("Demasiado cerca de la caja.")
            return _Viaje(self, objetivo)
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


class _MundoConRuido(_Mundo):
    def __init__(self, piezas, azar):
        super().__init__(piezas)
        self.independiente = False
        self.caducadas = azar.randrange(CICLOS_CON_FALLOS)
        self.azar = azar
        self.fallos = azar.choices([None, ()], k=azar.randrange(CICLOS_CON_FALLOS))

    def viajar(self, objetivo, lectura, ahora):
        if objetivo not in (DEPOSITO, MIRAR_CAJA):
            assert self.identidades[objetivo] not in self.retiradas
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


@pytest.mark.parametrize("resultado", ["vacía", "sigue"])
@pytest.mark.parametrize("segundo", ["bien", "vacía"])
def test_dos_intentos_como_maximo(resultado, segundo):
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.extend(
        [resultado] + (["bien"] if resultado == "sigue" else []) + [segundo]
    )
    mensaje = mundo.terminar()
    assert mundo.brazo.ordenes.count("coger") == 2
    assert mundo.viajes.count(DEPOSITO) == (resultado == "sigue") + (segundo == "bien")
    if segundo == "bien":
        assert mensaje == "He dejado 1 pieza morada en la caja."
    else:
        assert "0 piezas" in mensaje and "1 (D6)" in mensaje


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
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."


def test_sin_datos_corta_el_plan():
    mundo = _Mundo(None).iniciar()
    with pytest.raises(FinViaje, match="cámara"):
        mundo.terminar()
    assert not mundo.viajes


@pytest.mark.parametrize("piezas", [(), (CERCA,)])
def test_pide_mas_de_las_que_hay(piezas):
    mundo = _Mundo(piezas).iniciar(dict(TODAS, cuantas=4))
    assert mundo.terminar() == (
        "He dejado 1 pieza morada en la caja. No veo más de las que me has pedido."
        if piezas
        else NINGUNA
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


def test_pierde_la_pieza_en_marcha():
    mundo = _Mundo().iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    mundo.brazo.actual.lleva_pieza = False
    with pytest.raises(FinViaje, match="Ya no llevo"):
        mundo.terminar()
    assert mundo.brazo.ordenes == ["coger"]


def test_una_lectura_suelta_de_la_pinza_no_da_la_pieza_por_perdida():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.progreso["fase"] == "llevando")
    for lleva in (False, True) * 3:
        mundo.brazo.actual.lleva_pieza = lleva
        mundo.ciclo()
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."


def test_ante_la_caja_no_suelta_si_la_pinza_no_nota_la_pieza():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.hasta(lambda: mundo.paso.tramo.nombre == "Ante la caja")
    mundo.brazo.actual.lleva_pieza = False
    with pytest.raises(FinViaje, match="Ya no llevo"):
        mundo.terminar()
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
    assert mundo.viajes.count(DEPOSITO) == (not cabe)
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


def test_dos_entregas_aparentes_y_la_pieza_sigue_en_el_suelo():
    mundo = _Mundo((CERCA,)).iniciar()
    mundo.brazo.resultados.extend(["sigue", "bien"] * 2)
    assert (
        mundo.terminar()
        == "He dejado 0 piezas moradas en la caja. No he podido con 1 (D6)."
    )
    assert mundo.viajes == [CERCA, DEPOSITO] * 2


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
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."


def test_salto_aislado_repetido_en_varios_ciclos():
    mundo = _Mundo((CERCA,)).iniciar()
    salto = replace(mundo._lectura(), instante=CICLO_S, caja=replace(CAJA, y=65))
    for ciclo in range(1, 5):
        mundo.ahora = ciclo * CICLO_S
        assert mundo.paso.actualizar(salto, mundo.ahora) == PARADA
    assert not mundo.viajes
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."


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
    assert mundo.robot == CAJA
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
    assert mundo.robot == CAJA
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
    assert mundo.brazo.ordenes == ["coger"] * 2
    assert mundo.viajes == [CERCA, replace(CERCA, x=38)]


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
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."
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
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."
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
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."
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
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."


def test_caja_recordada_no_acumula_alertas():
    mundo = _Mundo((CERCA,)).iniciar()
    for _ in range(5):
        mundo.ahora += CICLO_S
        lectura = replace(
            mundo._lectura(), caja_recordada=True, caja=replace(CAJA, x=120)
        )
        assert mundo.paso.actualizar(lectura, mundo.ahora) == PARADA
    assert not mundo.viajes
    assert mundo.terminar() == "He dejado 1 pieza morada en la caja."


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
    ajuste = SimpleNamespace(actualizar=lambda *_: ordenes.popleft())
    monkeypatch.setattr(recogida, "AjusteFrontal", lambda *_: ajuste)
    mundo = _Mundo().iniciar(SOLO_COGER)
    mundo.hasta(lambda: len(ordenes) == 3)
    assert mundo.ultima_orden == (0.2, 0, 0)
    mundo.ciclo()
    assert mundo.ultima_orden == (0, 0.1, 0)
    mundo.ciclo()
    assert mundo.ultima_orden == PARADA and not mundo.brazo.ordenes
    mundo.ciclo()
    assert mundo.brazo.ordenes == ["coger"]


def test_centrandose_recuerda_la_caja_que_deja_de_verse(monkeypatch):
    vistas = []
    ajuste = SimpleNamespace(actualizar=lambda *datos: vistas.append(datos) or PARADA)
    monkeypatch.setattr(recogida, "AjusteFrontal", lambda *_: ajuste)
    mundo = _Mundo().iniciar(SOLO_COGER)
    mundo.hasta(lambda: vistas)
    mundo.caja = None
    mundo.ciclo()
    assert vistas[-1][1].caja == CAJA
