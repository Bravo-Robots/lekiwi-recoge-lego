"""Orientación de entrada al depósito a partir del ArUco 4 visto de frente."""

import math
from collections import deque
from dataclasses import dataclass, replace
from statistics import median

import cv2
import numpy as np

import malla
import malla_vista
from ajuste_frontal import ASENTAR_S, SIN_VERLA_S, _sin_sitio
from viaje import (
    DESFASE_CAJA_GRADOS,
    EDAD_MAXIMA_S,
    PARADA,
    RADIO_DEPOSITO_CM,
    TOLERANCIA_GIRO_GRADOS,
    VUELTA_GRADOS,
    Colocacion,
    Completado,
    GiroHasta,
    Viaje,
    desplazado,
    punto_de,
)

# --- Constantes ---

FOCAL = 363
ALTURA_CM = 5.98
HORIZONTE_V = 293.2
CENTRO_U = 344
PIXELES_CM = 12
ANCHO_CM = 32
DESDE_CM = 10
HASTA_CM = 40
TOLERANCIA_LADO_CM = 1.5
CAMARA_ADELANTADA_CM = 14.5
CAMARA_DERECHA_CM = 1.2
DISTANCIA_LECTURA_CM = 34
TOLERANCIA_DISTANCIA_CM = 6
RUMBOS_BUSQUEDA = (12, -12, 24, -24, 0)
MAXIMO_AJUSTES = 2
LECTURAS = 3
DISPERSION_CM = 2
DISPERSION_GRADOS = 3
SIN_LECTURA = "No he podido leer el ArUco 4 con la cámara de abajo."


# --- Tipos ---


@dataclass(frozen=True)
class VistaCaja:
    derecha: float
    distancia: float
    giro: float

    @property
    def distancia_centro(self):
        return math.hypot(
            self.derecha + CAMARA_DERECHA_CM, self.distancia + CAMARA_ADELANTADA_CM
        )


# --- Internas ---


def _cenital(imagen):
    # De píxeles de la vista cenital a (u, v) de la cámara frontal.
    escala = PIXELES_CM
    matriz = np.array(
        [
            [
                FOCAL / escala,
                -CENTRO_U / escala,
                CENTRO_U * HASTA_CM - FOCAL * ANCHO_CM / 2,
            ],
            [0, -HORIZONTE_V / escala, HORIZONTE_V * HASTA_CM + FOCAL * ALTURA_CM],
            [0, -1 / escala, HASTA_CM],
        ]
    )
    medidas = ANCHO_CM * escala, (HASTA_CM - DESDE_CM) * escala
    gris = cv2.cvtColor(imagen, cv2.COLOR_RGB2GRAY)
    return cv2.warpPerspective(
        gris, matriz, medidas, flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR
    )


def _grados(angulo):
    return math.remainder(angulo, VUELTA_GRADOS)


# --- API pública ---


def leer_caja(imagen):
    """Centro desde la cámara, en cm, y giro del robot a la izquierda de la entrada."""
    esquinas = malla.detectar(_cenital(imagen)).get(malla.ID_CAJA)
    if esquinas is None:
        return None
    suelo = esquinas / PIXELES_CM
    lados = np.linalg.norm(suelo - np.roll(suelo, 1, axis=0), axis=1)
    if not np.all(np.abs(lados - malla.LADO_SUELO_CM) <= TOLERANCIA_LADO_CM):
        return None
    horizontal, vertical = suelo.mean(0)
    # El eje de izquierda a derecha del 4 apunta en el sentido de entrada.
    derecha, abajo = suelo[[1, 2]].mean(0) - suelo[[0, 3]].mean(0)
    giro = math.degrees(math.atan2(derecha, -abajo))
    return VistaCaja(float(horizontal - ANCHO_CM / 2), float(HASTA_CM - vertical), giro)


def aproximacion(caja):
    rumbo = caja.angulo + DESFASE_CAJA_GRADOS
    punto = desplazado(punto_de(caja), rumbo, -DISTANCIA_LECTURA_CM)
    return Colocacion("Leer el ArUco 4", punto, rumbo, radio_cm=RADIO_DEPOSITO_CM)


def corregir(lectura, grados):
    if not grados or lectura is None or lectura.robot is None:
        return lectura
    robot = lectura.robot
    distancia = malla_vista.DESVIO_CENTRO_CM["robot"]
    hoja = desplazado(punto_de(robot), robot.angulo, -distancia)
    rumbo = robot.angulo + grados
    centro = desplazado(hoja, rumbo, distancia)
    corregido = malla.Postura(*centro, rumbo)
    if not malla_vista.dentro_malla(lectura.calculada, corregido):
        return lectura
    return replace(lectura, robot=corregido)


class AjusteCaja:
    def __init__(self, lectura, ahora, reloj=None):
        self._reloj = reloj
        self._rumbos = deque(lectura.robot.angulo + giro for giro in RUMBOS_BUSQUEDA)
        self._giro = None
        self._ajustes = 0
        self._instante = self._tripode = -math.inf
        self._muestras = deque(maxlen=LECTURAS)
        self.correccion = None
        self.vista = None
        self._asentar(ahora)

    def _asentar(self, ahora):
        self._ultima = ahora
        self._muestras.clear()
        self._quieta = ahora + ASENTAR_S
        self._esperar_hasta = self._quieta + SIN_VERLA_S

    def _girar(self, rumbo, lectura, ahora):
        if _sin_sitio(lectura):
            return None
        objetivo = GiroHasta(lectura.robot, rumbo, "Orientando la base ante la caja")
        self._giro = Viaje(lectura, objetivo, ahora)
        return PARADA

    def _avanzar_giro(self, lectura, ahora):
        if _sin_sitio(lectura):
            return None
        try:
            return self._giro.actualizar(lectura, ahora)
        except Completado:
            self._giro = None
            self._asentar(ahora)
            return PARADA

    def _coinciden(self):
        if len(self._muestras) < LECTURAS:
            return False
        for valores, margen in zip(
            zip(*self._muestras, strict=True),
            (DISPERSION_CM, DISPERSION_CM, DISPERSION_GRADOS, DISPERSION_GRADOS),
            strict=True,
        ):
            if max(valores) - min(valores) > margen:
                return False
        return True

    def _medir(self, vista, lectura, ahora):
        marca = leer_caja(vista[1])
        if (
            marca is None
            or abs(marca.distancia_centro - DISTANCIA_LECTURA_CM)
            > TOLERANCIA_DISTANCIA_CM
        ):
            return False
        verdadero = lectura.caja.angulo + DESFASE_CAJA_GRADOS + marca.giro
        diferencia = _grados(verdadero - lectura.robot.angulo)
        self._muestras.append((marca.derecha, marca.distancia, marca.giro, diferencia))
        if len(self._muestras) < LECTURAS:
            self._esperar_hasta = ahora + SIN_VERLA_S
        return self._coinciden()

    def _orientar(self, vista, lectura, ahora):
        self.vista = vista
        self.correccion = median(muestra[3] for muestra in self._muestras)
        giro = median(muestra[2] for muestra in self._muestras)
        if abs(giro) <= TOLERANCIA_GIRO_GRADOS or self._ajustes >= MAXIMO_AJUSTES:
            return None
        self._ajustes += 1
        self._rumbos.clear()
        return self._girar(lectura.robot.angulo - giro, lectura, ahora)

    def _nueva(self, vista, lectura, ahora):
        if (
            vista is None
            or vista[0] <= self._instante
            or lectura.instante <= self._tripode
        ):
            return False
        # El reloj de navegación descuenta las pausas de wifi; el de la imagen no.
        captura = self._reloj() if self._reloj else ahora
        if not 0 <= captura - vista[0] <= EDAD_MAXIMA_S:
            return False
        self._instante, self._tripode = vista[0], lectura.instante
        self._ultima = ahora
        return True

    def interrumpir(self, ahora):
        self._giro = None
        self._asentar(ahora)

    def actualizar(self, vista, lectura, ahora):
        """El trípode guía el giro. La frontal mide con la base parada."""
        if (
            lectura.robot is None
            or lectura.seguimiento.estimado
            or not 0 <= ahora - lectura.instante <= EDAD_MAXIMA_S
        ):
            self.interrumpir(ahora)
            return PARADA
        if self._giro:
            return self._avanzar_giro(lectura, ahora)
        if not self._nueva(vista, lectura, ahora):
            return PARADA if ahora - self._ultima < SIN_VERLA_S else None
        if ahora < self._quieta:
            return PARADA
        if self._medir(vista, lectura, ahora):
            return self._orientar(vista, lectura, ahora)
        if self.correccion is None:
            self.vista = vista
        if ahora < self._esperar_hasta:
            return PARADA
        if not self._rumbos:
            return None
        return self._girar(self._rumbos.popleft(), lectura, ahora)
