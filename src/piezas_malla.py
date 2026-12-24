"""Qué piezas hay sobre la malla, dónde están y cuál pide una orden."""

import math
from collections import Counter, deque
from dataclasses import dataclass, replace
from statistics import median

# --- Constantes ---

MEMORIA_S = 1.5
# Media pieza 2x6: lo que se mueve su centro si solo se ve un trozo.
MISMA_PIEZA_CM = 2.5
# Dos piezas pegadas distan 1,6 cm: más cerca, es la misma con el color confundido.
MISMO_SITIO_CM = 1.2
RESULTADOS_MAXIMOS = 100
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

    @property
    def punto(self):
        return self.x, self.y

    @property
    def color(self):
        return self.etiqueta.partition(" ")[2]

    def cumple(self, pedida):
        tamano = self.etiqueta.partition(" ")[0]
        return pedida.get("tamano", tamano) == tamano and (
            pedida.get("color", self.color) == self.color
        )


# --- Internas ---


def _representante(grupo):
    etiquetas = Counter(pieza.etiqueta for pieza in grupo)
    centro = median(pieza.x for pieza in grupo), median(pieza.y for pieza in grupo)
    central = min(grupo, key=lambda pieza: math.dist(pieza.punto, centro))
    return replace(central, etiqueta=etiquetas.most_common(1)[0][0])


def _emparejar(grupos, piezas):
    """Cada pieza con su grupo: dos de una misma imagen nunca son la misma."""
    centros = [_representante(grupo) for grupo in grupos]
    # Primero las del mismo color y, entre ellas, las más cercanas.
    candidatas = sorted(
        (centro.color != pieza.color, math.dist(centro.punto, pieza.punto), numero, i)
        for numero, centro in enumerate(centros)
        for i, pieza in enumerate(piezas)
    )
    parejas = {}
    for otro_color, distancia, numero, indice in candidatas:
        libres = indice not in parejas and numero not in parejas.values()
        if libres and distancia <= (MISMO_SITIO_CM if otro_color else MISMA_PIEZA_CM):
            parejas[indice] = numero
    return parejas


def _agrupar(resultados):
    grupos = []
    for piezas in resultados:
        parejas = _emparejar(grupos, piezas)
        for indice, pieza in enumerate(piezas):
            if indice in parejas:
                grupos[parejas[indice]].append(pieza)
            else:
                grupos.append([pieza])
    return grupos


# --- API pública ---


class MemoriaPiezas:
    """YOLO parpadea: una pieza cuenta si sale en la mayoría de los últimos resultados."""

    def __init__(self):
        self._malla = None
        self._resultados = deque(maxlen=RESULTADOS_MAXIMOS)

    def anotar(self, lectura):
        if lectura.version_malla != self._malla:
            self._malla = lectura.version_malla
            self._resultados.clear()
        if lectura.piezas_nuevas is not None:
            self._resultados.append((lectura.instante, lectura.piezas_nuevas))

    def confirmadas(self, ahora):
        """None si no hay resultados recientes: no es lo mismo que no ver ninguna pieza."""
        while self._resultados and ahora - self._resultados[0][0] > MEMORIA_S:
            self._resultados.popleft()
        if not self._resultados:
            return None
        minimo = PRESENCIA_MINIMA * len(self._resultados)
        grupos = _agrupar(piezas for _, piezas in self._resultados)
        return tuple(_representante(grupo) for grupo in grupos if len(grupo) >= minimo)


def ordenar_por_distancia(piezas, origen):
    return sorted(piezas, key=lambda pieza: math.dist(pieza.punto, origen))


def elegir_pieza(piezas, pedida, origen):
    """La más cercana o la más lejana a `origen` con el color y el tamaño pedidos, si los hay."""
    candidatas = [pieza for pieza in piezas if pieza.cumple(pedida)]
    if not candidatas:
        rasgos = " ".join(filter(None, (pedida.get("tamano"), pedida.get("color"))))
        raise PiezaNoVista(f"No veo ninguna pieza {rasgos}".rstrip() + " en la malla.")
    ordenadas = ordenar_por_distancia(candidatas, origen)
    return ordenadas[-1 if pedida.get("cual") == LEJANA else 0]
