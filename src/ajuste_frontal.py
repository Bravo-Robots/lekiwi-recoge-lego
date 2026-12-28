"""Retoque final de la base ante la pieza, con la cámara frontal del robot."""

import math

import centrado_pieza
import malla_vista
from viaje import (
    FIN_CORRECCION_CM,
    PARADA,
    SEPARACION_MINIMA_CM,
    SEPARACION_RAPIDA_CM,
    VELOCIDAD_BASE_CM_S,
)

# --- Constantes ---

PLAZO_S = 8
SIN_VERLA_S = 1
CICLO_MAXIMO_S = 0.2
# Lo que tarda en llegar una imagen tomada ya con la base quieta.
ASENTAR_S = 0.5
IMAGENES_CENTRADA = 3
# Más lejos no es la que se busca: la base ya viene colocada con el trípode.
DESVIO_MAXIMO_CM = 10
RECORRIDO_MAXIMO_CM = 15
MARGEN_FRENADO_CM = 2


# --- Internas ---


def _sin_sitio(lectura):
    """Sin margen con la caja, los ArUcos del suelo o el borde de la malla."""
    robot = lectura.robot
    limite = FIN_CORRECCION_CM
    if lectura.seguimiento.estimado:
        error = lectura.seguimiento.error_cm
        limite = max(SEPARACION_RAPIDA_CM, SEPARACION_MINIMA_CM + error)
    puntos = [
        (punto, SEPARACION_MINIMA_CM) for punto in lectura.calculada.centros.values()
    ]
    if lectura.caja:
        puntos.append(((lectura.caja.x, lectura.caja.y), limite))
    return not malla_vista.dentro_malla(
        lectura.calculada, robot, MARGEN_FRENADO_CM
    ) or any(math.dist((robot.x, robot.y), punto) < minimo for punto, minimo in puntos)


# --- API pública ---


class AjusteFrontal:
    """Siempre acaba: con la pieza centrada o, si no puede, donde haya quedado."""

    def __init__(self, etiqueta, ahora):
        self._tamano, self._color = etiqueta.split()
        self._inicio = self._ultima = self._anterior = ahora
        self._instante = self._vista_en = -math.inf
        self._orden = PARADA
        self._recorrido = 0.0
        self._centradas = 0
        self._quieta_desde = None

    def _anotar_marcha(self, ahora):
        ciclo = ahora - self._anterior
        self._anterior = ahora
        if ciclo >= CICLO_MAXIMO_S:
            # Mientras no se sabía dónde estaba el robot, la base ha estado parada.
            self._inicio += ciclo
            self._ultima += ciclo
            self._orden = PARADA
        avance, lateral, _ = self._orden
        self._recorrido += math.hypot(avance, lateral) * VELOCIDAD_BASE_CM_S * ciclo

    def _mirar(self, imagen, ahora):
        vista = centrado_pieza.buscar(imagen, self._color, self._tamano)
        desvio = centrado_pieza.desvio(vista) if vista else None
        if desvio is None or math.hypot(*desvio) > DESVIO_MAXIMO_CM:
            self._centradas = 0
            # El reloj de la imagen, no `ahora`: ese no cuenta los cortes de wifi.
            if self._instante - self._vista_en >= CICLO_MAXIMO_S:
                self._orden = PARADA
            return
        self._ultima = ahora
        self._vista_en = self._instante
        centrada = centrado_pieza.centrada(desvio)
        self._centradas = self._centradas + 1 if centrada else 0
        self._orden = PARADA if centrada else centrado_pieza.orden(desvio)

    def _debe_acabar(self, lectura, ahora):
        return (
            self._centradas >= IMAGENES_CENTRADA
            or self._recorrido >= RECORRIDO_MAXIMO_CM
            or ahora - self._ultima >= SIN_VERLA_S
            or ahora - self._inicio >= PLAZO_S
            or _sin_sitio(lectura)
        )

    def actualizar(self, vista, lectura, ahora):
        """La orden de la base, o None al acabar.

        `vista` es (instante, imagen RGB), o None si no hay una reciente.
        """
        self._anotar_marcha(ahora)
        if self._quieta_desde is not None:
            return None if ahora - self._quieta_desde >= ASENTAR_S else PARADA
        if vista is None:
            self._orden = PARADA
        elif vista[0] > self._instante:
            self._instante, imagen = vista
            self._mirar(imagen, ahora)
        if self._debe_acabar(lectura, ahora):
            self._quieta_desde = ahora
            return PARADA
        return self._orden
