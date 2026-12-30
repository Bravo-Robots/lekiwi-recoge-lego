"""El gesto de soltar la pieza: el leader lo enseña una vez y el robot lo repite despacio."""

import json
import math
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cached_property
from itertools import chain
from pathlib import Path

import numpy as np

from grabacion_dataset import FPS
from grabacion_motor import (
    CAIDA_BRAZO,
    LEJOS_DE_NATURAL,
    NOMBRES_BRAZO,
    PINZA,
    POSTURA_NATURAL,
    RANGO_BRAZO,
    VELOCIDAD_BRAZO,
    FalloBrazo,
)

# --- Constantes ---

VERSION = 1
ARTICULACIONES = tuple(RANGO_BRAZO)
BRAZO = tuple(clave for clave in ARTICULACIONES if clave != PINZA)
MINIMOS, MAXIMOS = np.array(tuple(RANGO_BRAZO.values()), dtype=float).T
NATURAL = np.array(tuple(POSTURA_NATURAL.values()))
# Sin compensar el peso, la pinza pasaría hasta 1 cm más baja que al enseñar.
CAIDA = np.array([CAIDA_BRAZO.get(clave, 0) for clave in ARTICULACIONES])
HOMBRO, CODO = 1, 2
EXTENSION_MINIMA = 40
CERRADA = 8
# Una pieza cogida deja la pinza en 8,7 como mucho: por debajo de 15 podría no caer.
ABIERTA = 15
# Sin nada dentro, la pinza queda a menos de 0,5 de su orden.
HOLGURA_ABIERTA = 2
IMAGENES_ABIERTA = 5
CICLOS_PARA_ABRIR = 60
CAMBIO_MINIMO = 1.0
# De una imagen a la siguiente, en las demos el brazo cambió 6,6 como mucho.
SALTO_MAXIMO = 10
DURACION_MAXIMA_S = 30
# Con cambios de al menos CAMBIO_MINIMO, 30 segundos no dan para más de 720.
PUNTOS_MAXIMOS = 1000
BYTES_MAXIMOS = 200_000
DECIMALES = 2
DANADO = "El gesto de soltar guardado está dañado. Enséñamelo otra vez."

# --- Tipos ---


@dataclass(frozen=True, eq=False)
class Gesto:
    """Entre los puntos `suelta` y `abierta`, la pinza se abre del todo."""

    puntos: np.ndarray
    suelta: int
    abierta: int

    @cached_property
    def segundos(self) -> float:
        return sum(map(len, self._tramos(a_postura(NATURAL)))) / FPS

    def trayectoria(
        self, partida: dict, ver: Callable[[], dict], *, con_leader=True
    ) -> Iterator[dict]:
        """Una postura por ciclo desde `partida`, la última orden que recibió el brazo.

        Hasta el punto de soltar, la pinza sigue como estaba: aprieta una pieza. El brazo
        no se retira hasta que `ver` enseña la pinza abierta; si no se abre, FalloBrazo.
        """
        ida, vuelta = self._tramos(partida, con_leader)
        return chain(ida, _esperar_abierta(ida[-1], ver), vuelta)

    def _tramos(self, partida, con_leader=True):
        origen = np.array([partida[clave] for clave in ARTICULACIONES])
        if _lejos_de_natural(origen):
            ayuda = (
                "Pliégalo con el leader y repite."
                if con_leader
                else "Pulsa «Llevar a reposo» y repite."
            )
            raise ValueError(f"El brazo está lejos de la postura natural. {ayuda}")
        plegado = np.append(NATURAL[:-1], origen[-1])
        puntos = self.puntos - CAIDA
        puntos[: self.suelta + 1, -1] = origen[-1]
        # Los rebotes del gatillo no deben provocar aperturas adicionales.
        apertura = puntos[self.suelta + 1 : self.abierta + 1, -1]
        apertura[:] = np.maximum.accumulate(apertura)
        cierre = puntos[self.abierta :, -1]
        cierre[:] = np.maximum(NATURAL[-1], np.minimum.accumulate(cierre))
        ida = np.vstack([origen, plegado, puntos[: self.abierta + 1]])
        vuelta = np.vstack([puntos[self.abierta :], NATURAL])
        return [list(map(a_postura, despacio(tramo))) for tramo in (ida, vuelta)]


class Ensenanza:
    def __init__(self) -> None:
        self._puntos = []
        self._ultimo = None

    def anotar(self, observacion: dict, orden: dict) -> None:
        """Del brazo guarda dónde ha estado, no lo que pedía el leader.

        Al enseñar deprisa el robot no llega a lo que pide el leader: repetirlo
        despacio llevaría la pinza hasta 20 cm fuera de donde se la vio pasar al enseñarlo.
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


def a_postura(fila):
    return dict(zip(ARTICULACIONES, map(float, fila)))


def _cambio(punto, otro):
    return max(abs(valor - anterior) for valor, anterior in zip(punto, otro))


def _lejos_de_natural(punto):
    return not np.abs(punto - NATURAL)[:-1].max() <= LEJOS_DE_NATURAL


def _esperar_abierta(orden, ver):
    """Repite `orden` hasta ver la pinza abierta en varias imágenes seguidas."""
    seguidas, anterior = 0, None
    for _ in range(CICLOS_PARA_ABRIR):
        yield orden
        postura = ver()
        if postura is anterior:
            continue
        anterior = postura
        abierta = postura[PINZA] >= orden[PINZA] - HOLGURA_ABIERTA
        seguidas = seguidas + 1 if abierta else 0
        if seguidas == IMAGENES_ABIERTA:
            return
    raise FalloBrazo("La pinza no se ha abierto del todo. Mira si la pieza la frena.")


def despacio(camino):
    """El mismo camino sin esperas ni pasar de VELOCIDAD_BRAZO en ninguna articulación."""
    cambios = np.abs(np.diff(camino, axis=0)).max(1)
    tiempos = np.append(0, np.cumsum(cambios / VELOCIDAD_BRAZO))
    ciclos = math.ceil(tiempos[-1])
    instantes = np.linspace(0, tiempos[-1], ciclos + 1)[1:]
    return np.column_stack([np.interp(instantes, tiempos, c) for c in camino.T])


def _exigir_puntos_validos(puntos):
    if puntos.ndim != 2 or puntos.shape[1] != len(ARTICULACIONES) or not len(puntos):
        raise ValueError(DANADO)
    if len(puntos) > PUNTOS_MAXIMOS:
        raise ValueError("El gesto es muy largo. Hazlo más directo.")
    fuera = ~((puntos >= MINIMOS + CAIDA) & (puntos <= MAXIMOS)).all(axis=0)
    if fuera.any():
        cual = NOMBRES_BRAZO[ARTICULACIONES[fuera.argmax()]]
        raise ValueError(f"El brazo ha llegado a su tope ({cual}). Repítelo más corto.")
    if (np.abs(np.diff(puntos[:, :-1], axis=0)) > SALTO_MAXIMO).any():
        raise ValueError("Me he perdido parte del gesto. Repítelo más despacio.")


def _exigir_plegado(punto, momento, instruccion):
    if _lejos_de_natural(punto):
        raise ValueError(f"{momento} con el brazo en la postura natural, plegado.")
    if punto[-1] > CERRADA:
        raise ValueError(instruccion)


def _tramo_de_apertura(puntos):
    pinza = puntos[:, -1]
    if pinza.max() < ABIERTA:
        raise ValueError("No has abierto bastante la pinza. Ábrela más para soltar.")
    abierta = int(pinza.argmax())
    suelta = int(np.flatnonzero(pinza[:abierta] <= CERRADA)[-1])
    abiertas = np.flatnonzero(pinza > CERRADA)
    reabre = (np.diff(abiertas) > 1).any()
    if reabre:
        raise ValueError(
            "Has abierto la pinza más de una vez. Ábrela una sola vez, sobre la caja."
        )
    apertura = np.abs(puntos[suelta : abierta + 1] - NATURAL)
    if apertura[:, [HOMBRO, CODO]].max(axis=1).min() < EXTENSION_MINIMA:
        raise ValueError(
            "Has abierto la pinza con el brazo casi plegado. Extiéndelo sobre la caja "
            "y ábrela allí."
        )
    return suelta, abierta


def _exigir_datos_validos(datos):
    """JSON admite `true` y "1", que numpy convertiría en números sin avisar."""
    numeros = [valor for punto in datos["puntos"] for valor in punto]
    if not all(type(valor) in (int, float) for valor in [datos["version"], *numeros]):
        raise ValueError(DANADO)
    if (datos["version"], datos["articulaciones"]) != (VERSION, list(ARTICULACIONES)):
        raise ValueError(DANADO)


# --- API pública ---


def crear_gesto(puntos) -> Gesto:
    """Lanza ValueError diciendo en llano qué hay que repetir."""
    puntos = np.asarray(puntos, dtype=float)
    _exigir_puntos_validos(puntos)
    _exigir_plegado(puntos[0], "Empieza", "Empieza con la pinza cerrada.")
    _exigir_plegado(
        puntos[-1], "Acaba", "Cierra la pinza al volver a la postura natural."
    )
    gesto = Gesto(puntos, *_tramo_de_apertura(puntos))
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
        if ruta.stat().st_size > BYTES_MAXIMOS:
            raise ValueError(DANADO)
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        _exigir_datos_validos(datos)
        return crear_gesto(datos["puntos"])
    except FileNotFoundError:
        return None
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        RecursionError,
    ) as error:
        raise ValueError(DANADO) from error
