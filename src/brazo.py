"""Lo que sabe hacer el brazo solo: la única puerta para el servidor, el panel y la recogida."""

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from gesto_soltar import Ensenanza, escribir_gesto, leer_gesto
from grabacion_motor import SOSTENIDO, OrdenNoPermitida

# --- Constantes ---

RUTA = Path.home() / ".config" / "lekiwi" / "soltar.json"
# Con el brazo plegado, en las 119 demos: vacía hasta 3,6 y con pieza desde 5,0.
PINZA_CON_PIEZA = 4.3
# Con el leader flojo, vacía también llega a 4,6, pero entonces está donde se le ordena.
HOLGURA_CON_PIEZA = 2.0
SIN_AGARRE = "Todavía no sé agarrar piezas."
SIN_GESTO = "Todavía no sé soltar la pieza. Enséñame el gesto con el leader."
ENSENANDO = (
    "Haz el gesto con el leader y, con el brazo otra vez plegado, pulsa Guardar."
)
CORTADO = "La enseñanza se ha cortado a mitad. Repite el gesto entero sin pausas."
ESPERANDO = "El brazo espera plegado. Pulsa P para volver a moverlo con el leader."

# --- Tipos ---


@dataclass(frozen=True)
class EstadoBrazo:
    fase: str
    motivo: str = ""
    lleva_pieza: bool = False


# --- API pública ---


class Brazo:
    def __init__(self, motor, ruta: Path = RUTA) -> None:
        self._motor = motor
        self._ruta = Path(ruta)
        self._cerrojo = threading.RLock()
        self._ensenanza = None
        self._desde = 0.0
        self._gesto = None
        try:
            self._gesto = leer_gesto(self._ruta)
            self._mensaje = "" if self._gesto else SIN_GESTO
        except ValueError as error:
            self._mensaje = str(error)

    def disponible(self) -> str | None:
        return SIN_AGARRE

    def coger(self, etiqueta: str) -> None:
        raise OrdenNoPermitida(self.disponible())

    def soltar(self) -> None:
        with self._cerrojo:
            self._olvidar_ensenanza_cortada()
            if self._ensenanza:
                raise OrdenNoPermitida("Guarda o descarta antes el gesto que enseñas.")
            if self._gesto is None:
                raise OrdenNoPermitida(SIN_GESTO)
            try:
                self._motor.conducir(self._gesto.trayectoria)
            except ValueError as error:
                raise OrdenNoPermitida(str(error)) from error

    def cancelar(self) -> None:
        self._motor.parar_movimiento()

    def estado(self) -> EstadoBrazo:
        lectura = self._motor.lectura_brazo()
        lleva = (
            lectura.pinza is not None
            and lectura.pinza_ordenada is not None
            and lectura.pinza >= PINZA_CON_PIEZA
            and lectura.pinza - lectura.pinza_ordenada >= HOLGURA_CON_PIEZA
        )
        return EstadoBrazo(lectura.fase, lectura.motivo, lleva)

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

    def panel(self) -> dict:
        """`segundos`: lo que se lleva enseñando o, si no, lo que dura el gesto al repetirlo."""
        with self._cerrojo:
            self._olvidar_ensenanza_cortada()
            lectura = self._motor.lectura_brazo()
            segundos = self._gesto.segundos if self._gesto else 0.0
            if self._ensenanza:
                segundos = time.monotonic() - self._desde
            return {
                "aprendido": self._gesto is not None,
                "ensenando": self._ensenanza is not None,
                "moviendo": lectura.fase == "moviendo",
                "segundos": segundos,
                "mensaje": self._mensaje_actual(lectura),
            }

    def _olvidar_ensenanza_cortada(self):
        """Tras una pausa o un corte, el motor deja de pasar lo que hace el leader."""
        if self._ensenanza and not self._motor.lectura_brazo().escuchando:
            self._ensenanza = None
            self._mensaje = CORTADO

    def _mensaje_actual(self, lectura):
        if self._ensenanza:
            return ENSENANDO
        if lectura.fase == "moviendo":
            return "Soltando la pieza."
        if lectura.motivo:
            return lectura.motivo
        if lectura.mando == SOSTENIDO:
            return ESPERANDO
        return self._mensaje
