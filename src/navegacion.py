"""Lleva la base por los pasos de una orden con realimentación del trípode."""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Any

import malla_vista
from piezas_malla import PiezaNoVista, elegir_pieza
from plan_ordenes import LADOS_PANTALLA, LADOS_ROBOT, PUNTOS_CARDINALES
from recogida import IR_A_CAJA, MIRAR_A_CAJA, Recogida
from seleccion_piezas import MemoriaSuelo, con_tapadas, en_suelo
from viaje import (
    DEPOSITO,
    DESFASE_CAJA_GRADOS,
    EDAD_MAXIMA_S,
    PARADA,
    VELOCIDAD_BASE_CM_S,
    VUELTA_GRADOS,
    AntePieza,
    Colocacion,
    Completado,
    Espera,
    FinViaje,
    GiroHasta,
    GiroRelativo,
    Llegada,
    Viaje,
    ViajeRechazado,
    desplazado,
    destino_de_casilla,
    nombre_pieza,
    punto_de,
    rumbo_hacia,
    validar_salida,
)
from viaje import centro_de_casilla as _centro

# --- Constantes ---

PERIODO_CONTROL_S = 0.05
# La pieza más cercana a un punto así de lejos es la que está más hacia ese lado.
MUY_LEJOS_CM = 1e6
VELOCIDAD_LENTA_CM_S = 5
VELOCIDAD_RAPIDA_CM_S = 15
A_CIEGAS = " (sin ver el ArUco, con las ruedas)"
PASOS_CON_BRAZO = ("recoger", "depositar")
SOLO_LISTO = "La base solo se mueve en fase listo."
BRAZO_EN_MARCHA = "El brazo se está moviendo. Espera a que termine o pulsa Parar."


# --- Tipos ---


@dataclass(frozen=True)
class _Mundo:
    """Lo que `Recogida` puede pedir a la navegación."""

    brazo: Any
    piezas: Callable
    tapadas: tuple
    olvidar: Callable
    anotar: Callable
    reloj: Callable

    def viajar(self, objetivo, lectura, ahora):
        if objetivo == IR_A_CAJA:
            objetivo = Llegada(DEPOSITO)
        elif objetivo == MIRAR_A_CAJA:
            rumbo = lectura.caja.angulo + DESFASE_CAJA_GRADOS
            objetivo = GiroHasta(lectura.robot, rumbo, "Girar hacia la caja")
        elif isinstance(objetivo, AntePieza):
            otras = con_tapadas(self.piezas() or (), self.tapadas)
            objetivo = replace(objetivo, otras=otras)
        return Viaje(lectura, objetivo, ahora)


# --- Internas ---


def _centro_destino(lectura, casilla):
    destino = destino_de_casilla(lectura, casilla)
    if destino == DEPOSITO:
        return punto_de(lectura.caja)
    return _centro(lectura.calculada, destino)


def _rumbo_dicho(direccion, lectura):
    """«derecha» es la de la pantalla, «tu derecha» la del robot y los cardinales de la malla."""
    if direccion in LADOS_ROBOT:
        return lectura.robot.angulo + LADOS_ROBOT[direccion]
    if direccion in PUNTOS_CARDINALES:
        return PUNTOS_CARDINALES[direccion]
    return malla_vista.rumbo_derecha(lectura.calculada) + LADOS_PANTALLA[direccion]


def _narrar(viaje):
    if viaje.perdida:
        return f"{viaje.perdida} En espera."
    nombre = viaje.tramo.nombre
    if viaje.seguimiento.estimado:
        return nombre.removesuffix(".") + A_CIEGAS
    return nombre


# --- API pública ---


class Navegacion:
    def __init__(self, motor, tripode, reloj=time.monotonic, brazo=None):
        self._motor = motor
        self._tripode = tripode
        self._reloj = reloj
        self._brazo = brazo
        self._cerrojo = threading.Lock()
        self._viaje = None
        self._destino = None
        self._distancia = None
        self._mensaje = ""
        self._resumenes = []
        self._velocidad = VELOCIDAD_BASE_CM_S
        self._pasos = deque()
        self._total_pasos = 0
        self._exacta = False
        self._plan_movido = False
        self._salida = None
        self._inicio = None
        self._ultimo_plan = None
        self._pausa_wifi = 0.0
        self._ultimo_ciclo = None
        self._suelo = MemoriaSuelo()
        self.anotar_intento = lambda vista, datos: None

    def _finalizar(self, mensaje):
        viaje, self._viaje = self._viaje, None
        if self._total_pasos > 1 and self._pasos:
            hechos = self._total_pasos - len(self._pasos)
            mensaje = f"Paso {hechos} de {self._total_pasos}: {mensaje}"
        self._pasos.clear()
        self._mensaje = " ".join([*self._resumenes, mensaje])
        self._resumenes.clear()
        try:
            self._motor.mover_base(*PARADA)
        except Exception as error:  # noqa: BLE001
            self._mensaje += f" No se pudo enviar la parada: {error}"
        if viaje is not None:
            self._motor.terminar_viaje()
        if isinstance(viaje, Recogida):
            self._parar_brazo(viaje)

    def _exigir_brazo_quieto(self):
        if self._brazo is None:
            return
        try:
            fase = self._brazo.estado().fase
        except Exception as error:
            raise ViajeRechazado(f"No sé cómo está el brazo. {error}") from error
        if fase == "moviendo":
            raise ViajeRechazado(BRAZO_EN_MARCHA)

    def _puede_agarrar(self):
        # De `estado` dependen el panel y el vigilante del latido: no puede fallar.
        with suppress(Exception):
            return self._brazo is not None and self._brazo.disponible() is None
        return False

    def _lleva_pieza(self):
        with suppress(Exception):
            return self._brazo is not None and self._brazo.estado().lleva_pieza
        return False

    def _mueve_pieza(self):
        with suppress(Exception):
            estado = self._brazo and self._brazo.estado()
            return bool(estado) and (estado.lleva_pieza or estado.fase == "moviendo")
        return False

    def _parar_brazo(self, recogida):
        try:
            recogida.cancelar()
        except Exception as error:  # noqa: BLE001
            self._mensaje += f" No se pudo parar el brazo: {error}"

    def _ahora(self):
        return self._reloj() - self._pausa_wifi

    def _falta_vista(self, lectura, recuperada):
        """Recién vuelta la wifi, el trípode aún no ha mirado dónde quedó el robot."""
        if recuperada is None or self._reloj() - recuperada >= EDAD_MAXIMA_S:
            return False
        return lectura is None or lectura.instante <= recuperada

    def _lectura_tras_corte(self, lectura, recuperada):
        # Viaje y Recogida comparan sus plazos con las marcas del trípode.
        if recuperada is not None and recuperada > self._ultimo_ciclo:
            self._pausa_wifi += recuperada - self._ultimo_ciclo
        self._ultimo_ciclo = self._reloj()
        if lectura is None or (
            recuperada is not None and lectura.instante <= recuperada
        ):
            return None
        if not self._pausa_wifi:
            return lectura
        return replace(lectura, instante=lectura.instante - self._pausa_wifi)

    def _tapadas(self, lectura):
        """Al ponerse delante de una pieza, el robot se la tapa al trípode."""
        piezas = None
        # Girar o parar no necesitan las piezas: que un fallo ahí no los corte.
        with suppress(Exception):
            piezas = self._tripode.piezas()
        if piezas is None or lectura is None or lectura.robot is None:
            return ()
        visibles = en_suelo(piezas, lectura.caja)
        self._suelo.congelada = self._mueve_pieza()
        recordadas = self._suelo.completar(visibles, lectura, self._ahora())
        return tuple(pieza for pieza in recordadas if pieza not in visibles)

    def _mover_hacia(self, viaje, lectura):
        viaje.marcha = self._velocidad / VELOCIDAD_BASE_CM_S
        orden = viaje.actualizar(lectura, self._ahora())
        if orden == PARADA:
            self._motor.mover_base(*PARADA)
        else:
            self._motor.mover_base(*orden, instante=lectura.instante + self._pausa_wifi)
        # Una parada se admite siempre, así que no avisa de que hay pausa.
        if self._motor.estado()["fase"] != "listo":
            raise FinViaje(f"Viaje cancelado. {SOLO_LISTO}")
        self._destino = viaje.destino
        self._distancia = viaje.distancia
        self._mensaje = _narrar(viaje)

    def _continuar_plan(self, viaje, lectura, mensaje):
        with self._cerrojo:
            if self._viaje is not viaje or not self._pasos:
                return False
            if isinstance(viaje, Recogida):
                self._resumenes.append(mensaje)
            self._continuar(lectura)
            return True

    def _paso(self, viaje):
        try:
            lectura = self._tripode.lectura_navegacion()
            with self._cerrojo:
                if self._viaje is not viaje:
                    return False
                estado = self._motor.estado()
                recuperada = estado.get("wifi_recuperada")
                esperando = estado.get("espera_wifi") is not None
                if esperando or self._falta_vista(lectura, recuperada):
                    self._motor.mover_base(*PARADA)
                    return True
                lectura = self._lectura_tras_corte(lectura, recuperada)
                self._tapadas(lectura)
                self._mover_hacia(viaje, lectura)
                return True
        except Completado as fin:
            mensaje = str(fin)
            if self._continuar_plan(viaje, lectura, mensaje):
                return False
        except FinViaje as fin:
            mensaje = str(fin)
        except Exception as error:  # noqa: BLE001
            mensaje = f"Viaje cancelado por error: {error}"
        with self._cerrojo:
            if self._viaje is viaje:
                self._distancia = viaje.distancia
                self._finalizar(mensaje)
        return False

    def _bucle(self, viaje):
        while self._paso(viaje):
            time.sleep(PERIODO_CONTROL_S)

    def _lanzar(self, viaje):
        threading.Thread(
            target=self._bucle, args=(viaje,), name="navegacion", daemon=True
        ).start()

    def _continuar(self, lectura):
        try:
            self._motor.mover_base(*PARADA)
            self._empezar_paso(lectura)
        except Exception as error:  # noqa: BLE001
            self._finalizar(f"Plan cancelado. {error}")

    def _colocar_en(self, nombre, postura):
        if postura is None:
            raise ViajeRechazado(
                "Todavía no hay una posición guardada a la que volver."
            )
        return Colocacion(nombre, punto_de(postura), postura.angulo)

    def _pieza(self, paso, lectura):
        piezas = self._tripode.piezas()
        if piezas is None:
            raise ViajeRechazado("La cámara no está dando datos de las piezas.")
        origen = punto_de(lectura.robot)
        if "lado" in paso:
            rumbo = _rumbo_dicho(paso["lado"], lectura)
            origen = desplazado(origen, rumbo, MUY_LEJOS_CM)
        elif "respecto" in paso:
            origen = _centro_destino(lectura, paso["respecto"])
        try:
            todas = con_tapadas(piezas, self._tapadas(lectura))
            return elegir_pieza(todas, paso, origen)
        except PiezaNoVista as error:
            raise ViajeRechazado(str(error)) from error

    def _ante(self, pieza, lectura):
        piezas = self._tripode.piezas() or ()
        return AntePieza(pieza, con_tapadas(piezas, self._tapadas(lectura)))

    def _pieza_en(self, paso, lectura):
        """La pieza que se pisaría al ir a esa casilla sin pedir cómo llegar."""
        destino = destino_de_casilla(lectura, paso["casilla"])
        con_rumbo = paso.get("giro") or paso.get("rumbo") is not None
        if self._exacta or con_rumbo or destino == DEPOSITO:
            return None
        piezas = con_tapadas(self._tripode.piezas() or (), self._tapadas(lectura))
        dentro = [pieza for pieza in piezas if pieza.casilla == destino]
        centro = _centro(lectura.calculada, destino)
        return min(
            dentro, key=lambda pieza: math.dist(pieza.punto, centro), default=None
        )

    def _punto_mirado(self, paso, lectura):
        if "casilla" in paso:
            return paso["casilla"], _centro_destino(lectura, paso["casilla"])
        pieza = self._pieza(paso, lectura)
        return nombre_pieza(pieza).lower(), pieza.punto

    def _objetivo(self, paso, lectura):
        robot = lectura.robot
        match paso["accion"]:
            case "ir":
                if pieza := self._pieza_en(paso, lectura):
                    return self._ante(pieza, lectura)
                giro = paso.get("giro") or 0
                return Llegada(paso["casilla"], giro, paso.get("rumbo"))
            case "girar":
                return GiroRelativo(paso["grados"])
            case "orientar":
                rumbo = paso.get("rumbo")
                if rumbo is None:
                    rumbo = _rumbo_dicho(paso["hacia"], lectura) % VUELTA_GRADOS
                return GiroHasta(robot, rumbo, f"Orientarse a {rumbo}°")
            case "mirar":
                nombre, punto = self._punto_mirado(paso, lectura)
                return GiroHasta(robot, rumbo_hacia(robot, punto), f"Mirar a {nombre}")
            case "acercarse":
                return self._ante(self._pieza(paso, lectura), lectura)
            case "mover":
                rumbo = _rumbo_dicho(paso["hacia"], lectura)
                punto = desplazado(punto_de(robot), rumbo, paso["cm"])
                return Colocacion("Desplazamiento", punto)
            case "volver":
                return self._colocar_en("Volver", self._salida)
            case "inicio":
                return self._colocar_en("Posición inicial", self._inicio)
        raise ViajeRechazado(f"Acción desconocida: {paso['accion']}.")

    def _crear_viaje(self, paso, lectura):
        ahora = self._ahora()
        if paso["accion"] == "esperar":
            return Espera(paso["segundos"], ahora)
        validar_salida(lectura, ahora)
        self._inicio = self._inicio or lectura.robot
        if paso["accion"] in PASOS_CON_BRAZO:
            viaje = self._crear_recogida(paso, lectura, ahora)
        else:
            viaje = Viaje(lectura, self._objetivo(paso, lectura), ahora)
        if not self._plan_movido:
            self._salida = lectura.robot
            self._plan_movido = True
        return viaje

    def _crear_recogida(self, paso, lectura, ahora):
        if self._brazo is None:
            raise ViajeRechazado("Sin el brazo no puedo recoger ni depositar.")
        mundo = _Mundo(
            self._brazo,
            self._tripode.piezas,
            self._tapadas(lectura),
            self._suelo.olvidar,
            self.anotar_intento,
            self._reloj,
        )
        return Recogida(paso, lectura, ahora, mundo)

    def _aplicar_ajuste(self, paso, lectura):
        if paso["accion"] == "velocidad":
            self._fijar_velocidad(paso["cm_s"])
        elif paso["accion"] == "guardar_inicio":
            validar_salida(lectura, self._ahora())
            self._inicio = lectura.robot
        else:
            return False
        return True

    def _iniciar_viaje(self):
        try:
            self._motor.iniciar_viaje()
        except Exception as error:
            raise ViajeRechazado(str(error)) from error
        self._ultimo_ciclo = self._reloj()

    def _empezar_paso(self, lectura):
        while self._pasos:
            paso = self._pasos.popleft()
            if self._aplicar_ajuste(paso, lectura):
                continue
            viaje = self._crear_viaje(paso, lectura)
            if self._viaje is None:
                self._iniciar_viaje()
            self._viaje = viaje
            self._motor.mover_base(*PARADA)
            self._destino = viaje.destino
            self._mensaje = viaje.tramo.nombre
            self._distancia = viaje.distancia
            self._lanzar(viaje)
            return
        self._destino = None
        self._finalizar("Hecho.")

    def ejecutar(self, pasos, version_malla=None, exacta=False):
        """Hace los pasos en orden; si uno falla o se cancela, no sigue con los demás.

        Al ir a una casilla con una pieza se queda delante, salvo si es `exacta`.
        """
        with self._cerrojo:
            if self._viaje is not None:
                raise ViajeRechazado(
                    "Hay un viaje en curso. Pulsa Parar antes de iniciar otro."
                )
            if self._tripode is None:
                raise ViajeRechazado("Trípode no disponible.")
            fase = self._motor.estado()["fase"]
            if fase not in ("pausado", "listo"):
                raise ViajeRechazado(f"Orden no disponible en fase {fase}.")
            self._exigir_brazo_quieto()
            lectura = self._tripode.lectura_navegacion()
            if version_malla is not None and (
                lectura is None or lectura.version_malla != version_malla
            ):
                raise ViajeRechazado("Cambió la malla. Vuelve a elegir la casilla.")
            self._pasos, self._exacta = deque(pasos), exacta
            self._total_pasos = len(pasos)
            self._plan_movido = False
            self._pausa_wifi = 0.0
            previo = self._velocidad, self._inicio, self._salida
            try:
                self._empezar_paso(lectura)
            except ViajeRechazado:
                self._pasos.clear()
                self._velocidad, self._inicio, self._salida = previo
                raise
            except Exception as error:
                self._velocidad, self._inicio, self._salida = previo
                self._finalizar(f"No se pudo iniciar el viaje: {error}")
                raise ViajeRechazado(self._mensaje) from error
            self._ultimo_plan = list(pasos)

    def ir(self, casilla, version_malla=None):
        self.ejecutar(
            [{"accion": "ir", "casilla": casilla}], version_malla, exacta=True
        )

    def girar(self, grados: int) -> None:
        self.ejecutar([{"accion": "girar", "grados": grados}])

    def cancelar(self, mensaje="Viaje detenido por el operador."):
        with self._cerrojo:
            if self._viaje is not None:
                self._finalizar(mensaje)

    def movimiento_manual(self, velocidades):
        with self._cerrojo:
            if self._viaje is not None:
                if velocidades == PARADA:
                    return
                self._finalizar("Viaje cancelado por control manual.")
            avance, lateral, giro = velocidades
            marcha = self._velocidad / VELOCIDAD_BASE_CM_S
            escala = marcha / max(1.0, math.hypot(avance, lateral))
            self._motor.mover_base(avance * escala, lateral * escala, giro * marcha)

    def _fijar_velocidad(self, centimetros_s):
        if not VELOCIDAD_LENTA_CM_S <= centimetros_s <= VELOCIDAD_RAPIDA_CM_S:
            raise ViajeRechazado(
                f"La velocidad debe ser de {VELOCIDAD_LENTA_CM_S} a "
                f"{VELOCIDAD_RAPIDA_CM_S} cm/s."
            )
        self._velocidad = centimetros_s

    def fijar_velocidad(self, centimetros_s: int) -> None:
        with self._cerrojo:
            self._fijar_velocidad(centimetros_s)

    def memoria(self):
        """Lo que hace falta para entender «repítelo», «vuelve al inicio» o «cógela»."""
        with self._cerrojo:
            lectura = None
            with suppress(Exception):
                lectura = self._tripode.lectura_navegacion()
            return {
                "ultimo_plan": self._ultimo_plan,
                "inicio": self._inicio,
                "lleva_pieza": self._lleva_pieza(),
                "tapadas": self._tapadas(lectura),
            }

    def estado(self):
        with self._cerrojo:
            viaje = self._viaje
            return {
                "activo": self._viaje is not None,
                "destino": self._destino,
                "casilla": viaje.casilla if viaje else None,
                "distancia_cm": self._distancia,
                "mensaje": self._mensaje,
                "velocidad_maxima_cm_s": self._velocidad,
                "paso": self._total_pasos - len(self._pasos) if self._viaje else 0,
                "pasos": self._total_pasos if self._viaje else 0,
                "recogida": viaje.progreso if isinstance(viaje, Recogida) else None,
                "puede_agarrar": self._puede_agarrar(),
            }
