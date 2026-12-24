"""Identidad de las piezas en coordenadas del suelo, incluso bajo oclusión."""

import math
from collections import Counter, deque
from dataclasses import replace
from statistics import median

# --- Constantes ---

CAMBIO_SITIO_S = 5.0
# Dos piezas pegadas distan 1,6 cm. El centro de YOLO oscila ±0,4 cm por eje.
MISMO_SITIO_CM = 1.2
MISMA_PIEZA_CM = 2.5
PENALIZACION_COLOR_CM = 0.5
PESO_OBSERVACION = 0.25


# --- Internas ---


def _representante(muestras):
    piezas = [pieza for _, pieza in muestras]
    etiquetas = Counter(pieza.etiqueta for pieza in piezas)
    centro = median(pieza.x for pieza in piezas), median(pieza.y for pieza in piezas)
    central = min(piezas, key=lambda pieza: math.dist(pieza.punto, centro))
    ultima = piezas[-1]
    if math.dist(central.punto, ultima.punto) > MISMO_SITIO_CM:
        central = ultima
    return replace(central, etiqueta=etiquetas.most_common(1)[0][0])


class _Rastro:
    def __init__(self, pieza, instante):
        self.centro = pieza.punto
        self.ultimo_punto = pieza.punto
        self.pieza = pieza
        self.primer_punto = pieza.punto
        self.inicio = instante
        self.instante = instante
        self.muestras = deque()

    @property
    def aparicion(self):
        return self.muestras[0][0], self.pieza.punto

    def recortar(self, primero):
        while self.muestras and self.muestras[0][0] < primero:
            self.muestras.popleft()

    def observar(self, pieza, turno, instante):
        if math.dist(self.centro, pieza.punto) > MISMO_SITIO_CM:
            self.centro = self.ultimo_punto
        else:
            self.centro = tuple(
                anterior + PESO_OBSERVACION * (actual - anterior)
                for anterior, actual in zip(self.centro, pieza.punto, strict=True)
            )
        self.ultimo_punto = pieza.punto
        self.muestras.append((turno, pieza))
        self.instante = instante
        self.pieza = replace(_representante(self.muestras), numero=self.pieza.numero)

    def prioridad(self, pieza, instante, tapada):
        distancia = math.dist(self.centro, pieza.punto)
        if distancia <= MISMO_SITIO_CM:
            return (
                False,
                distancia
                + (PENALIZACION_COLOR_CM if self.pieza.color != pieza.color else 0),
            )
        paso = math.dist(self.ultimo_punto, pieza.punto)
        if paso <= MISMO_SITIO_CM:
            return True, paso
        if instante - self.instante >= CAMBIO_SITIO_S:
            return None
        if (
            min(paso, distancia) <= MISMA_PIEZA_CM
            and self.pieza.color == pieza.color
            and not (tapada and tapada(self.pieza))
        ):
            return True, min(paso, distancia)
        return None


def _parejas(rastros, lectura, tapada):
    # Reservar primero los sitios ocupados, incluso si cambia la etiqueta.
    candidatas = sorted(
        (prioridad, indice, posicion)
        for indice, rastro in enumerate(rastros)
        for posicion, pieza in enumerate(lectura.piezas_nuevas)
        if (prioridad := rastro.prioridad(pieza, lectura.instante, tapada)) is not None
    )
    parejas = {}
    usados = set()
    for _, indice, posicion in candidatas:
        if indice not in usados and posicion not in parejas:
            parejas[posicion] = rastros[indice]
            usados.add(indice)
    return parejas


# --- API pública ---


class Numerador:
    def __init__(self):
        self._rastros = []
        self._siguiente = 1
        self._turno = 0

    def _numerar(self, nueva, tapada):
        candidatas = (
            anterior
            for anterior in self._rastros
            if anterior.pieza.numero is not None
            and anterior.pieza.etiqueta == nueva.pieza.etiqueta
            and 0 < nueva.inicio - anterior.instante < CAMBIO_SITIO_S
            and not (tapada and tapada(anterior.pieza))
        )
        origen = min(
            candidatas,
            default=None,
            key=lambda anterior: math.dist(anterior.ultimo_punto, nueva.primer_punto),
        )
        if origen is None:
            numero = self._siguiente
            self._siguiente += 1
        else:
            numero = origen.pieza.numero
            self._rastros.remove(origen)
        nueva.pieza = replace(nueva.pieza, numero=numero)

    def recortar(self, cantidad):
        primero = self._turno - cantidad + 1
        for rastro in self._rastros:
            rastro.recortar(primero)
        self._rastros = [
            rastro
            for rastro in self._rastros
            if rastro.muestras or rastro.pieza.numero is not None
        ]

    def anotar(self, lectura, minimo, tapada):
        piezas, instante = lectura.piezas_nuevas, lectura.instante
        self._turno += 1
        parejas = _parejas(self._rastros, lectura, tapada)
        nuevas = []
        for posicion, pieza in enumerate(piezas):
            rastro = parejas.get(posicion)
            if rastro is None:
                rastro = _Rastro(pieza, instante)
                self._rastros.append(rastro)
                parejas[posicion] = rastro
            rastro.observar(pieza, self._turno, instante)
            if rastro.pieza.numero is None and len(rastro.muestras) >= minimo:
                nuevas.append(rastro)
        for rastro in sorted(nuevas, key=lambda rastro: rastro.aparicion):
            self._numerar(rastro, tapada)
        return tuple(parejas[i].pieza.numero for i in range(len(piezas)))

    def confirmadas(self, minimo):
        return tuple(
            rastro.pieza
            for rastro in self._rastros
            if rastro.pieza.numero is not None and len(rastro.muestras) >= minimo
        )
