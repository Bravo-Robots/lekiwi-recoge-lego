"""Lo que sabe hacer el brazo solo: la única puerta para el servidor, el panel y la recogida."""

import threading
import time
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np

from agarre import PINZA_CON_PIEZA, PLEGADO_S, SALIDA_GRADOS, Agarre
from gesto_soltar import (
    ARTICULACIONES,
    DANADO,
    NATURAL,
    Ensenanza,
    a_postura,
    despacio,
    escribir_gesto,
    leer_gesto,
)
from grabacion_motor import (
    PINZA,
    PLEGADO,
    SOSTENIDO,
    FalloAgarre,
    OrdenNoPermitida,
    esta_plegado,
)

# --- Constantes ---

RUTA = Path.home() / ".config" / "lekiwi" / "soltar.json"
# Con el leader flojo, vacía también llega a 4,6, pero entonces está donde se le ordena.
HOLGURA_CON_PIEZA = 2.0
SIN_GESTO = "Todavía no sé soltar la pieza. Enséñame el gesto con el leader."
ENSENANDO = (
    "Haz el gesto con el leader y, con el brazo otra vez plegado, pulsa Guardar."
)
CORTADO = "La enseñanza se ha cortado a mitad. Repite el gesto entero sin pausas."
ESPERANDO = "El brazo mantiene la postura. Puedes dar otra orden."

# --- Tipos ---


@dataclass(frozen=True)
class EstadoBrazo:
    """`recuperable`: ha fallado, pero sigue sano y obedeciendo; no hace falta el leader."""

    fase: str
    motivo: str = ""
    lleva_pieza: bool = False
    recuperable: bool = False


# --- Internas ---


def _lleva_pieza(lectura):
    return (
        lectura.pinza is not None
        and lectura.pinza_ordenada is not None
        and lectura.pinza >= PINZA_CON_PIEZA
        and lectura.pinza - lectura.pinza_ordenada >= HOLGURA_CON_PIEZA
    )


def _comprobar_agarre(lectura):
    if not _lleva_pieza(lectura):
        raise FalloAgarre("No he podido coger la pieza.")


def _piloto_recuperable(planificar):
    # Cada piloto nuevo pierde la salida del plegado. Si el corte fue de vuelta,
    # hay que reconocer el final sin pedirle al modelo que agarre otra vez.
    salio = False

    def conducir(orden, ver):
        nonlocal salio
        volviendo = salio
        desde = None
        with closing(planificar(orden, ver)) as piloto:
            while True:
                instante, postura = ver()
                salio |= any(
                    abs(postura[clave] - valor) >= SALIDA_GRADOS
                    for clave, valor in PLEGADO.items()
                )
                if volviendo and esta_plegado(postura):
                    desde = instante if desde is None else desde
                    if instante - desde >= PLEGADO_S:
                        return
                    yield orden
                    continue
                desde = None
                orden = next(piloto, None)
                if orden is None:
                    return
                yield orden

    return conducir


def _volver_a_reposo(orden, ver):
    """Desde donde lo paren, todas las articulaciones a la vez.

    Así, desde cualquier postura de las 119 demos, la pinza no baja más que al empezar
    ni pasa a más de 2 cm de por donde ya pasó en ellas. Con el hombro primero, 30 cm.
    """
    origen = np.array([orden[clave] for clave in ARTICULACIONES])
    plegado = np.append(NATURAL[:-1], origen[-1])
    yield from map(a_postura, despacio(np.vstack([origen, plegado])))
    if ver()[PINZA] - origen[-1] < HOLGURA_CON_PIEZA:
        yield from map(a_postura, despacio(np.vstack([plegado, NATURAL])))


# --- API pública ---


class Brazo:
    def __init__(self, motor, ruta: Path = RUTA) -> None:
        self._motor = motor
        self._ruta = Path(ruta)
        self._cerrojo = threading.RLock()
        self._ensenanza = None
        self._desde = 0.0
        self._gesto = None
        self._cogiendo = self._recogiendo = False
        self._agarre = Agarre(self._ruta.with_name("agarre.json"))
        if self._agarre.configurado:
            motor.al_cerrar(self._agarre.cerrar)
        try:
            self._gesto = leer_gesto(self._ruta)
            self._mensaje = "" if self._gesto else SIN_GESTO
        except ValueError as error:
            self._mensaje = str(error)

    @property
    def agarre_configurado(self) -> bool:
        return self._agarre.configurado

    def disponible(self) -> str | None:
        return self._agarre.disponible()

    def cambiar_modelo(self, nombre: str) -> None:
        with self._cerrojo:
            if self._motor.lectura_brazo().fase == "moviendo":
                raise OrdenNoPermitida("El brazo se está moviendo.")
            self._agarre.cambiar_modelo(nombre)

    def coger(self, etiqueta: str) -> None:
        with self._cerrojo:
            self._exigir_sin_ensenanza()
            piloto = _piloto_recuperable(self._agarre.piloto(etiqueta))
            self._motor.conducir(piloto, comprobar_agarre=_comprobar_agarre)
            self._cogiendo, self._recogiendo = True, False

    def _sin_gesto(self):
        if self._motor.leader_pedido:
            return SIN_GESTO
        if self._mensaje == DANADO:
            return (
                "El gesto guardado está dañado. Pide al administrador que lo configure."
            )
        return "Falta el gesto de soltar. Pide al administrador que lo configure."

    def llevar_a_reposo(self) -> None:
        with self._cerrojo:
            self._exigir_sin_ensenanza()
            self._motor.llevar_a_reposo(_volver_a_reposo)
            self._cogiendo, self._recogiendo = False, True

    def soltar(self, *, probar=False) -> None:
        with self._cerrojo:
            self._exigir_sin_ensenanza()
            if self._gesto is None:
                raise OrdenNoPermitida(self._sin_gesto())
            try:
                trayectoria = partial(
                    self._gesto.trayectoria,
                    con_leader=self._motor.leader_pedido,
                )
                self._motor.conducir(trayectoria, probar=probar)
                self._cogiendo = self._recogiendo = False
            except ValueError as error:
                raise OrdenNoPermitida(str(error)) from error

    def cancelar(self) -> None:
        """Corta lo que se le había pedido, pero no la vuelta a reposo."""
        with self._cerrojo:
            if not self._recogiendo:
                self._motor.parar_movimiento()

    def parar(self) -> None:
        """Lo deja donde esté, también si volvía a reposo."""
        self._motor.parar_movimiento()

    def volviendo(self) -> bool:
        with self._cerrojo:
            moviendo = self._motor.lectura_brazo().fase == "moviendo"
            return self._recogiendo and moviendo

    def plegar(self) -> bool:
        """Desvía el gesto o recupera un fallo. Tras una parada hace falta llevar_a_reposo."""
        with self._cerrojo:
            fase = self._motor.lectura_brazo().fase
            if fase == "quieto" or (fase == "moviendo" and self._recogiendo):
                return False
            self._recogiendo = self._motor.desviar(_volver_a_reposo)
            return self._recogiendo

    def estado(self) -> EstadoBrazo:
        lectura = self._motor.lectura_brazo()
        recuperable = lectura.fase == "fallo" and lectura.mando == SOSTENIDO
        return EstadoBrazo(
            lectura.fase, lectura.motivo, _lleva_pieza(lectura), recuperable
        )

    def ensenar(self) -> None:
        with self._cerrojo:
            self._olvidar_ensenanza_cortada()
            if self._ensenanza:
                raise OrdenNoPermitida("Ya me estás enseñando el gesto.")
            ensenanza = Ensenanza()
            self._motor.escuchar_brazo(ensenanza.anotar)
            self._ensenanza = ensenanza
            self._desde = time.monotonic()

    def guardar(self) -> None:
        with self._cerrojo:
            if self._ensenanza is None:
                raise OrdenNoPermitida("Ahora no me estás enseñando ningún gesto.")
            ensenanza, self._ensenanza = self._ensenanza, None
            if not self._motor.dejar_de_escuchar():
                self._mensaje = CORTADO
                raise ValueError(CORTADO)
            try:
                gesto = ensenanza.terminar()
                escribir_gesto(gesto, self._ruta)
            except OSError as error:
                self._mensaje = f"No he podido guardar el gesto. {error}"
                raise ValueError(self._mensaje) from error
            except ValueError as error:
                self._mensaje = str(error)
                raise
            self._gesto = gesto
            self._mensaje = "Gesto guardado."

    def descartar(self) -> None:
        with self._cerrojo:
            self._motor.dejar_de_escuchar()
            self._ensenanza = None
            self._mensaje = "" if self._gesto else SIN_GESTO

    def vista_frontal(self):
        return self._motor.vista_frontal()

    def panel(self) -> dict:
        """`segundos`: lo que se lleva enseñando o, si no, lo que dura el gesto al repetirlo."""
        with self._cerrojo:
            self._olvidar_ensenanza_cortada()
            lectura = self._motor.lectura_brazo()
            segundos = self._gesto.segundos if self._gesto else 0.0
            if self._ensenanza:
                segundos = time.monotonic() - self._desde
            return {
                "agarre": {"modelo": self._agarre.modelo, "motivo": self.disponible()}
                if self.agarre_configurado
                else None,
                "aprendido": self._gesto is not None,
                "ensenando": self._ensenanza is not None,
                "moviendo": lectura.fase == "moviendo",
                "segundos": segundos,
                "mensaje": self._mensaje_actual(lectura),
            }

    def _exigir_sin_ensenanza(self):
        self._olvidar_ensenanza_cortada()
        if self._ensenanza:
            raise OrdenNoPermitida("Guarda o descarta antes el gesto que enseñas.")

    def _olvidar_ensenanza_cortada(self):
        """Tras una pausa o un corte, el motor deja de pasar lo que hace el leader."""
        if self._ensenanza and not self._motor.lectura_brazo().escuchando:
            self._ensenanza = None
            self._mensaje = CORTADO

    def _mensaje_actual(self, lectura):
        if self._ensenanza:
            return ENSENANDO
        if lectura.fase == "moviendo" and self._recogiendo:
            return "Volviendo a la posición de reposo."
        if lectura.fase == "moviendo":
            return "Cogiendo la pieza." if self._cogiendo else "Soltando la pieza."
        if lectura.motivo:
            return lectura.motivo
        if lectura.mando == SOSTENIDO:
            return ESPERANDO
        if self._gesto is None and not self._motor.leader_pedido:
            return self._sin_gesto()
        return self._mensaje
