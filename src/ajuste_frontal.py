"""Retoque final de la base ante la pieza, con la cámara frontal del robot."""

import math
from collections import deque

import centrado_pieza
import malla_vista
from viaje import (
    FIN_CORRECCION_CM,
    PARADA,
    SEPARACION_MINIMA_CM,
    SEPARACION_PIEZA_CM,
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
# Girando, una imagen suelta puede engañar.
IMAGENES_SEGURA = 3
# Más lejos no es la que se busca: la base ya viene colocada con el trípode.
DESVIO_MAXIMO_CM = 10
RECORRIDO_MAXIMO_CM = 15
# Hasta dónde puede dar con otra pieza girando, aunque ya haya llegado torcido.
ALCANCE_BARRIDO_CM = SEPARACION_PIEZA_CM + DESVIO_MAXIMO_CM
MARGEN_FRENADO_CM = 2
# Girando sin ver su ArUco, la base ha llegado a quedar 31° torcida.
RUMBOS_BARRIDO_GRADOS = (40, -40, 0)
TOLERANCIA_BARRIDO_GRADOS = 5
GIRO_BARRIDO = 0.4
PLAZO_BARRIDO_S = 30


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


def _buscar_cerca(imagen, color, tamano):
    vista = centrado_pieza.buscar(imagen, color, tamano)
    if not vista or math.hypot(*centrado_pieza.desvio(vista)) > DESVIO_MAXIMO_CM:
        return None
    return vista


# --- API pública ---


def la_ve(vista, etiqueta):
    """Si la cámara frontal ve esa pieza donde el brazo la puede coger."""
    if vista is None:
        return False
    tamano, color = etiqueta.split()
    return _buscar_cerca(vista[1], color, tamano) is not None


class AjusteFrontal:
    """Siempre acaba: con la pieza centrada o, si no puede, donde haya quedado."""

    def __init__(self, etiqueta, ahora, barrer=False):
        """`barrer`: girar buscándola si no la ve; solo sin otra parecida cerca."""
        self._tamano, self._color = etiqueta.split()
        self._inicio = self._ultima = self._anterior = ahora
        self._instante = self._vista_en = -math.inf
        self._orden = PARADA
        self._recorrido = 0.0
        self._centradas = 0
        self._vistas = 0
        self._quieta_desde = None
        self._barrer_pendiente = barrer
        self._rumbos = deque()
        self._fin_barrido = 0.0
        self._imagen = None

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
        vista = _buscar_cerca(imagen, self._color, self._tamano)
        if vista is None:
            self._centradas = 0
            # El reloj de la imagen, no `ahora`: ese no cuenta los cortes de wifi.
            if self._instante - self._vista_en >= CICLO_MAXIMO_S:
                self._orden = PARADA
                self._vistas = 0
            return
        self._ultima = ahora
        self._vista_en = self._instante
        self._vistas += 1
        if self._vistas >= IMAGENES_SEGURA:
            self._imagen = imagen
        desvio = centrado_pieza.desvio(vista)
        centrada = centrado_pieza.centrada(desvio)
        self._centradas = self._centradas + 1 if centrada else 0
        self._orden = PARADA if centrada else centrado_pieza.orden(desvio)

    def _toca_barrer(self, lectura, ahora):
        if self._vistas or _sin_sitio(lectura):
            return False
        if self._rumbos:
            return True
        espera = ahora - self._ultima
        sin_ver = self._imagen is None and espera >= SIN_VERLA_S
        return self._barrer_pendiente and sin_ver

    def _barrer(self, robot, ahora):
        """Gira a los lados hasta verla o hasta que no queda dónde mirar."""
        if self._barrer_pendiente:
            self._barrer_pendiente = False
            self._rumbos.extend(robot.angulo + giro for giro in RUMBOS_BARRIDO_GRADOS)
            self._fin_barrido = ahora + PLAZO_BARRIDO_S
        self._inicio = self._ultima = ahora
        # Si la había visto y la ha perdido, no era: donde está ahora no vale para coger.
        self._imagen = None
        faltan = [math.remainder(r - robot.angulo, 360) for r in self._rumbos]
        while faltan and abs(faltan[0]) <= TOLERANCIA_BARRIDO_GRADOS:
            del faltan[0], self._rumbos[0]
        if not faltan or ahora >= self._fin_barrido:
            self._rumbos.clear()
            self._orden = PARADA
            return
        self._orden = 0.0, 0.0, math.copysign(GIRO_BARRIDO, faltan[0])

    def _debe_acabar(self, lectura, ahora):
        confirmandola = 0 < self._vistas < IMAGENES_SEGURA
        return (
            self._centradas >= IMAGENES_CENTRADA
            or self._recorrido >= RECORRIDO_MAXIMO_CM
            or ahora - self._ultima >= SIN_VERLA_S
            or ahora - self._inicio >= PLAZO_S
            or (_sin_sitio(lectura) and not confirmandola)
        )

    def no_la_ha_visto(self):
        """Han llegado imágenes y en ninguna estaba donde debía."""
        return self._imagen is None and math.isfinite(self._instante)

    def orientacion(self):
        """Grados que está girada la pieza respecto al robot, o None si no se sabe."""
        if self._imagen is None:
            return None
        return centrado_pieza.orientacion(self._imagen, self._color, self._tamano)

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
        if vista is not None and self._toca_barrer(lectura, ahora):
            self._barrer(lectura.robot, ahora)
        if self._debe_acabar(lectura, ahora):
            self._quieta_desde = ahora
            return PARADA
        return PARADA if _sin_sitio(lectura) else self._orden
