import math
from collections import deque

# --- Constantes ---

VENTANA_S = 0.8
MUESTRAS_MINIMAS = 4
MUESTRAS_MAXIMAS = 60
DURACION_MINIMA_S = 0.3
EDAD_MAXIMA_S = 0.5
VUELTA_GRADOS = 360
# El ArUco tiembla aunque la base esté quieta.
RUIDO_CM_S = 0.6
RUIDO_GRADOS_S = 4

# --- Internas ---


def _pendiente(instantes, valores):
    centro = sum(instantes) / len(instantes)
    media = sum(valores) / len(valores)
    dispersion = sum((instante - centro) ** 2 for instante in instantes)
    return (
        sum(
            (instante - centro) * (valor - media)
            for instante, valor in zip(instantes, valores, strict=True)
        )
        / dispersion
    )


# --- API pública ---


class Velocimetro:
    """Velocidad real de la base a partir de las últimas posturas de la cámara."""

    def __init__(self):
        self._muestras = deque(maxlen=MUESTRAS_MAXIMAS)
        self._version_malla = None

    def _anotar(self, lectura):
        robot = lectura.robot
        angulo = robot.angulo
        if not all(map(math.isfinite, (robot.x, robot.y, angulo))):
            return
        if lectura.version_malla != self._version_malla:
            self._version_malla = lectura.version_malla
            self._muestras.clear()
        if self._muestras:
            ultima = self._muestras[-1]
            if lectura.instante <= ultima[0]:
                return
            if lectura.instante - ultima[0] > EDAD_MAXIMA_S:
                self._muestras.clear()
            angulo = ultima[3] + math.remainder(angulo - ultima[3], VUELTA_GRADOS)
        self._muestras.append((lectura.instante, robot.x, robot.y, angulo))
        while lectura.instante - self._muestras[0][0] > VENTANA_S:
            self._muestras.popleft()

    def medir(self, lectura, ahora):
        if lectura is not None and lectura.robot is not None:
            self._anotar(lectura)
        muestras = self._muestras
        if (
            len(muestras) < MUESTRAS_MINIMAS
            or ahora - muestras[-1][0] > EDAD_MAXIMA_S
            or muestras[-1][0] - muestras[0][0] < DURACION_MINIMA_S
        ):
            return None
        instantes, *ejes = zip(*muestras, strict=True)
        avance_x, avance_y, giro = (_pendiente(instantes, eje) for eje in ejes)
        lineal, giro = math.hypot(avance_x, avance_y), abs(giro)
        return {
            "cm_s": round(lineal, 1) if lineal >= RUIDO_CM_S else 0.0,
            "grados_s": round(giro) if giro >= RUIDO_GRADOS_S else 0,
        }
