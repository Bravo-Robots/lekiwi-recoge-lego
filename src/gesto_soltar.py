"""El gesto de soltar la pieza: el leader lo enseña una vez y el robot lo repite despacio."""

import json
import math
import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np

from grabacion_dataset import FPS
from grabacion_motor import NOMBRES_BRAZO, PINZA, RANGO_BRAZO

# --- Constantes ---

VERSION = 1
ARTICULACIONES = tuple(RANGO_BRAZO)
BRAZO = tuple(clave for clave in ARTICULACIONES if clave != PINZA)
MINIMOS, MAXIMOS = np.array(tuple(RANGO_BRAZO.values()), dtype=float).T
# Medianas de las 119 demos con el brazo plegado; la pinza, cerrada y vacía.
NATURAL = np.array([1.5, -102.5, 95.5, 72.0, 0.0, 1.5])
LEJOS_DE_NATURAL = 20
# Extendido y quieto, el peso deja el hombro y el codo esto por debajo de su orden.
# Sin compensarlo, la pinza pasaría hasta 1 cm más baja que al enseñar.
CAIDA = np.array([0, 1, 2, 0, 0, 0])
HOMBRO, CODO = 1, 2
EXTENSION_MINIMA = 40
CERRADA = 8
# Una pieza cogida deja la pinza en 8,7 como mucho: por debajo de 15 podría no caer.
ABIERTA = 15
CAMBIO_MINIMO = 1.0
# En unidades por ciclo: 24 por segundo. El motor corta por encima de CAMBIO_MAXIMO.
VELOCIDAD = 0.8
CICLOS_DE_REPOSO = 15
DURACION_MAXIMA_S = 30
DECIMALES = 2
DANADO = "El gesto de soltar guardado está dañado. Enséñamelo otra vez."

# --- Tipos ---


@dataclass(frozen=True, eq=False)
class Gesto:
    puntos: np.ndarray
    suelta: int

    @cached_property
    def segundos(self) -> float:
        return len(self.trayectoria(_a_postura(NATURAL))) / FPS

    def trayectoria(self, partida: dict) -> list[dict]:
        """Una postura por ciclo desde `partida`, la última orden que recibió el brazo.

        Hasta el punto de soltar, la pinza sigue como estaba: aprieta una pieza.
        """
        origen = np.array([partida[clave] for clave in ARTICULACIONES])
        if _lejos_de_natural(origen):
            raise ValueError(
                "El brazo está lejos de la postura natural. Pliégalo con el leader y repite."
            )
        plegado = np.append(NATURAL[:-1], origen[-1])
        puntos = self.puntos - CAIDA
        puntos[: self.suelta + 1, -1] = origen[-1]
        camino = np.vstack([origen, plegado, puntos, NATURAL])
        reposo = np.tile(NATURAL, (CICLOS_DE_REPOSO, 1))
        return [_a_postura(fila) for fila in np.vstack([_despacio(camino), reposo])]


class Ensenanza:
    def __init__(self) -> None:
        self._puntos = []
        self._ultimo = None

    def anotar(self, observacion: dict, orden: dict) -> None:
        """Del brazo guarda dónde ha estado, no lo que pedía el leader.

        Al enseñar deprisa el robot no llega a lo que pide el leader: repetirlo
        despacio llevaría la pinza hasta 20 cm fuera de donde Dox la ha visto pasar.
        """
        punto = [*(observacion[clave] for clave in BRAZO), orden[PINZA]]
        self._ultimo = punto
        if not self._puntos or _cambio(punto, self._puntos[-1]) >= CAMBIO_MINIMO:
            self._puntos.append(punto)

    def terminar(self) -> Gesto:
        if self._ultimo is None:
            raise ValueError("No he visto moverse el brazo. Repite el gesto.")
        return crear_gesto([*self._puntos, self._ultimo])


# --- Internas ---


def _a_postura(fila):
    return dict(zip(ARTICULACIONES, map(float, fila)))


def _cambio(punto, otro):
    return max(abs(valor - anterior) for valor, anterior in zip(punto, otro))


def _lejos_de_natural(punto):
    return not np.abs(punto - NATURAL)[:-1].max() <= LEJOS_DE_NATURAL


def _despacio(camino):
    """Recorre el mismo camino sin esperas y sin pasar de VELOCIDAD en ninguna articulación."""
    tiempos = np.append(
        0, np.cumsum(np.abs(np.diff(camino, axis=0)).max(1) / VELOCIDAD)
    )
    ciclos = math.ceil(tiempos[-1])
    instantes = np.linspace(0, tiempos[-1], ciclos + 1)[1:]
    return np.column_stack([np.interp(instantes, tiempos, c) for c in camino.T])


def _exigir_puntos_validos(puntos):
    if puntos.ndim != 2 or puntos.shape[1] != len(ARTICULACIONES) or not len(puntos):
        raise ValueError(DANADO)
    fuera = ~((puntos >= MINIMOS + CAIDA) & (puntos <= MAXIMOS)).all(axis=0)
    if fuera.any():
        cual = NOMBRES_BRAZO[ARTICULACIONES[fuera.argmax()]]
        raise ValueError(f"El brazo ha llegado a su tope ({cual}). Repítelo más corto.")


def _exigir_plegado(punto, momento, instruccion):
    if _lejos_de_natural(punto):
        raise ValueError(f"{momento} con el brazo en la postura natural, plegado.")
    if punto[-1] > CERRADA:
        raise ValueError(instruccion)


def _punto_de_soltar(puntos):
    abiertas = np.flatnonzero(puntos[:, -1] >= ABIERTA)
    if not len(abiertas):
        raise ValueError("No has abierto bastante la pinza. Ábrela más para soltar.")
    suelta = np.flatnonzero(puntos[: abiertas[0], -1] <= CERRADA)[-1]
    apertura = np.abs(puntos[[suelta, abiertas[0]]] - NATURAL)
    if apertura[:, [HOMBRO, CODO]].max(axis=1).min() < EXTENSION_MINIMA:
        raise ValueError(
            "Has abierto la pinza con el brazo casi plegado. Extiéndelo sobre la caja "
            "y ábrela allí."
        )
    return int(suelta)


# --- API pública ---


def crear_gesto(puntos) -> Gesto:
    """Lanza ValueError diciendo en llano qué hay que repetir."""
    puntos = np.asarray(puntos, dtype=float)
    _exigir_puntos_validos(puntos)
    _exigir_plegado(puntos[0], "Empieza", "Empieza con la pinza cerrada.")
    _exigir_plegado(
        puntos[-1], "Acaba", "Cierra la pinza al volver a la postura natural."
    )
    gesto = Gesto(puntos, _punto_de_soltar(puntos))
    if gesto.segundos > DURACION_MAXIMA_S:
        raise ValueError(
            f"El gesto es muy largo: al repetirlo despacio tardaría {gesto.segundos:.0f} "
            f"segundos y el máximo son {DURACION_MAXIMA_S}. Hazlo más directo."
        )
    return gesto


def escribir_gesto(gesto: Gesto, ruta: Path) -> None:
    datos = {
        "version": VERSION,
        "articulaciones": ARTICULACIONES,
        "puntos": gesto.puntos.round(DECIMALES).tolist(),
    }
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f".{ruta.name}.temporal")
    with temporal.open("w", encoding="utf-8") as archivo:
        json.dump(datos, archivo)
        archivo.flush()
        os.fsync(archivo.fileno())
    temporal.replace(ruta)


def leer_gesto(ruta: Path) -> Gesto | None:
    """None si aún no hay ninguno; ValueError si el archivo no sirve."""
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        if (datos["version"], datos["articulaciones"]) != (
            VERSION,
            list(ARTICULACIONES),
        ):
            raise ValueError(DANADO)
        return crear_gesto(datos["puntos"])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(DANADO) from error
