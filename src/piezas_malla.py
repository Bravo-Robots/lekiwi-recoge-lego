"""Qué piezas hay sobre la malla, dónde están y cuál pide una orden."""

import math
from collections import deque
from dataclasses import dataclass

from numeros_pieza import Numerador

# --- Constantes ---

MEMORIA_S = 1.5
RESULTADOS_MAXIMOS = 100
VISTAS_MINIMAS = 2
PRESENCIA_MINIMA = 0.5
LEJANA = "lejana"


# --- Tipos ---


class PiezaNoVista(ValueError):
    pass


@dataclass(frozen=True)
class PiezaSituada:
    etiqueta: str
    casilla: str
    x: float
    y: float
    numero: int | None = None

    @property
    def punto(self):
        return self.x, self.y

    @property
    def color(self):
        return self.etiqueta.partition(" ")[2]

    def cumple(self, pedida):
        if pedida.get("numero", self.numero) != self.numero:
            return False
        tamano = self.etiqueta.partition(" ")[0]
        return pedida.get("tamano", tamano) == tamano and (
            pedida.get("color", self.color) == self.color
        )


# --- Internas ---


def _elegir_numero(piezas, pedida):
    numero = pedida["numero"]
    coincidencias = [pieza for pieza in piezas if pieza.numero == numero]
    if not coincidencias:
        raise PiezaNoVista(f"No veo la pieza {numero} en la malla.")
    if len(coincidencias) > 1:
        raise PiezaNoVista(f"Hay más de una pieza con el número {numero} en la malla.")
    pieza = coincidencias[0]
    if pieza.cumple(pedida):
        return pieza
    raise PiezaNoVista(f"La {numero} es {pieza.etiqueta}.")


# --- API pública ---


class MemoriaPiezas:
    """YOLO parpadea: una pieza cuenta si sale en la mayoría de los últimos resultados."""

    def __init__(self):
        self._malla = None
        self._instantes = deque(maxlen=RESULTADOS_MAXIMOS)
        self._numerador = Numerador()

    def _recortar(self, ahora):
        while self._instantes and ahora - self._instantes[0] > MEMORIA_S:
            self._instantes.popleft()
        self._numerador.recortar(len(self._instantes))

    def vaciar(self):
        self._instantes.clear()
        self._numerador.recortar(0)

    def anotar(self, lectura, tapada=None):
        """Devuelve los números en el orden de YOLO, con None para las pendientes."""
        if lectura.version_malla != self._malla:
            self._malla = lectura.version_malla
            self.vaciar()
        if lectura.piezas_nuevas is None:
            return
        self._recortar(lectura.instante)
        self._instantes.append(lectura.instante)
        cantidad = len(self._instantes)
        # Al arrancar, el primer resultado es toda la ventana disponible.
        minimo = max(min(VISTAS_MINIMAS, cantidad), PRESENCIA_MINIMA * cantidad)
        return self._numerador.anotar(lectura, minimo, tapada)

    def confirmadas(self, ahora):
        """None si no hay resultados recientes: no es lo mismo que no ver ninguna pieza."""
        self._recortar(ahora)
        if not self._instantes:
            return None
        return self._numerador.confirmadas(PRESENCIA_MINIMA * len(self._instantes))


def ordenar_por_distancia(piezas, origen):
    return sorted(piezas, key=lambda pieza: math.dist(pieza.punto, origen))


def elegir_pieza(piezas, pedida, origen):
    """Por número o por distancia a `origen` con el color y el tamaño pedidos, si los hay."""
    if "numero" in pedida:
        return _elegir_numero(piezas, pedida)
    candidatas = [pieza for pieza in piezas if pieza.cumple(pedida)]
    if not candidatas:
        rasgos = " ".join(filter(None, (pedida.get("tamano"), pedida.get("color"))))
        raise PiezaNoVista(f"No veo ninguna pieza {rasgos}".rstrip() + " en la malla.")
    ordenadas = ordenar_por_distancia(candidatas, origen)
    return ordenadas[-1 if pedida.get("cual") == LEJANA else 0]
