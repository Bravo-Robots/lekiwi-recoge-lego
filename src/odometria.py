"""Postura del robot contando el giro de las ruedas, para cuando el brazo tapa su ArUco."""

import math
import threading
from collections import deque
from dataclasses import dataclass, replace

from malla import Malla, Postura

# --- Constantes ---

VUELTA_GRADOS = 360
CM_POR_METRO = 100
EJES = ("x.vel", "y.vel", "theta.vel")
MEMORIA_S = 2
# Sin datos de las ruedas durante más tiempo no se sabe qué ha hecho la base.
HUECO_MAXIMO_S = 0.5

# Sin ver el ArUco se sigue mientras el error posible no pase de aquí.
ERROR_MAXIMO_CM = 20
ERROR_MAXIMO_GRADOS = 40
# Y nunca más de una vuelta, por muy bien que parezcan contar las ruedas.
GIRO_MAXIMO_GRADOS = 360
# El avance de las ruedas aún no se ha comparado con el real.
DUDA_AVANCE = 0.15
DUDA_RUMBO_GRADOS = 3
# Parte del giro que puede fallar: baja según se compara con la cámara.
DUDA_GIRO = 0.3
DUDA_GIRO_MINIMA = 0.05
GIRO_PARA_FIARSE_GRADOS = 45
# El camino se mide a pasos, para que no lo alargue el temblor de las ruedas paradas.
PASO_CAMINO_CM = 2
PASO_CAMINO_GRADOS = 5

# El ángulo del ArUco tiembla varios grados: una imagen suelta no basta para corregir la cuenta.
COHERENCIA_CM = 10
COHERENCIA_GRADOS = 20
CONFIRMACIONES = 3
PESO_CAMARA = 0.25
# Más desvío que este, por cm o grado recorrido, no es de las ruedas: lo han movido.
DESVIO_RUEDAS = 0.5

# Lo que cuentan las ruedas no es el giro real: la escala se aprende viendo el ArUco.
GIRO_APRENDIZAJE_GRADOS = 20
DURACION_APRENDIZAJE_S = 6
ESCALA_MINIMA = 0.6
ESCALA_MAXIMA = 1.6

AUSENCIA_S = 0.5
GIRO_ANOTABLE_GRADOS = 10
RECORRIDO_ANOTABLE_CM = 10


# --- Tipos ---


@dataclass(frozen=True)
class _Marca:
    """Lo acumulado por las ruedas; `giro` va sin corregir y `angulo`, corregido."""

    instante: float
    x: float = 0.0
    y: float = 0.0
    angulo: float = 0.0
    giro: float = 0.0


@dataclass(frozen=True)
class _Vista:
    """La misma postura según la cámara y según las ruedas."""

    calculada: Malla
    postura: Postura
    marca: _Marca


@dataclass(frozen=True)
class Seguimiento:
    """Cómo se sabe dónde está el robot."""

    estimado: bool = False
    # Lo que puede fallar la posición contada con las ruedas.
    error_cm: float = 0.0
    # Veces que la cámara ha corregido esa cuenta.
    correcciones: int = 0
    # Veces que ha aparecido donde no pudo llegar rodando.
    recolocaciones: int = 0


# --- Internas ---


def _velocidades(observacion):
    """None si falta algo: una excepción aquí pararía el bucle del motor."""
    try:
        valores = [float(observacion[eje]) for eje in EJES]
    except (KeyError, TypeError, ValueError):
        return None
    return valores if all(map(math.isfinite, valores)) else None


def _llevar(vista, marca):
    """Postura en la malla cuando las ruedas han llegado a `marca`."""
    desfase = vista.postura.angulo - vista.marca.angulo
    coseno, seno = math.cos(math.radians(desfase)), math.sin(math.radians(desfase))
    avance_x, avance_y = marca.x - vista.marca.x, marca.y - vista.marca.y
    return Postura(
        vista.postura.x + avance_x * coseno - avance_y * seno,
        vista.postura.y + avance_x * seno + avance_y * coseno,
        math.remainder(marca.angulo + desfase, VUELTA_GRADOS),
    )


def _distancia(una, otra):
    return math.dist((una.x, una.y), (otra.x, otra.y))


def _giro(desde, hasta):
    return math.remainder(hasta.angulo - desde.angulo, VUELTA_GRADOS)


def _coinciden(anterior, vista):
    if anterior is None or anterior.calculada is not vista.calculada:
        return False
    prevista = _llevar(anterior, vista.marca)
    return (
        _distancia(prevista, vista.postura) <= COHERENCIA_CM
        and abs(_giro(prevista, vista.postura)) <= COHERENCIA_GRADOS
    )


def _suavizar(anterior, vista):
    prevista = _llevar(anterior, vista.marca)
    postura = Postura(
        prevista.x + PESO_CAMARA * (vista.postura.x - prevista.x),
        prevista.y + PESO_CAMARA * (vista.postura.y - prevista.y),
        prevista.angulo + PESO_CAMARA * _giro(prevista, vista.postura),
    )
    return replace(vista, postura=postura)


# --- API pública ---


class Odometria:
    """El motor anota las ruedas y el trípode, lo que ve; cada uno desde su hilo."""

    def __init__(self, escala_giro=1.0):
        self._cerrojo = threading.Lock()
        self._marcas = deque()
        self._ultima = None
        self._candidata = None
        self._confirmaciones = 0
        self._aprendizaje = None
        self._giro_ruedas = GIRO_APRENDIZAJE_GRADOS
        self._giro_camara = escala_giro * GIRO_APRENDIZAJE_GRADOS
        self._ultimo_tramo = None
        self._estimando = False
        self._correcciones = self._recolocaciones = 0
        self._empezar_camino(_Marca(0.0))

    def _escala(self):
        return self._giro_camara / self._giro_ruedas

    def _duda_giro(self):
        comparado = self._giro_ruedas - GIRO_APRENDIZAJE_GRADOS
        confianza = GIRO_PARA_FIARSE_GRADOS / (GIRO_PARA_FIARSE_GRADOS + comparado)
        return max(DUDA_GIRO_MINIMA, DUDA_GIRO * confianza)

    def _empezar_camino(self, marca):
        self._hito = marca
        self._recorrido = self._girado = 0.0
        self._error_cm, self._error_grados = 0.0, DUDA_RUMBO_GRADOS

    def _medir_camino(self, marca):
        recorrido = _distancia(self._hito, marca)
        girado = abs(marca.angulo - self._hito.angulo)
        if recorrido >= PASO_CAMINO_CM or girado >= PASO_CAMINO_GRADOS:
            self._recorrido += recorrido
            self._girado += girado
            self._error_grados += girado * self._duda_giro()
            desvio = DUDA_AVANCE + math.radians(self._error_grados)
            self._error_cm += recorrido * desvio
            self._hito = marca

    def _reiniciar(self, instante):
        self._marcas = deque([_Marca(instante)])
        self._empezar_camino(self._marcas[0])
        self._ultima = self._candidata = self._aprendizaje = None
        self._confirmaciones = 0
        self._estimando = False

    def _avanzar(self, velocidades, instante):
        anterior = self._marcas[-1]
        segundos = instante - anterior.instante
        avance, lateral, giro = (valor * segundos for valor in velocidades)
        angulo = anterior.angulo + giro * self._escala()
        medio = math.radians((anterior.angulo + angulo) / 2)
        hacia_x = avance * math.cos(medio) - lateral * math.sin(medio)
        hacia_y = avance * math.sin(medio) + lateral * math.cos(medio)
        return _Marca(
            instante,
            anterior.x + hacia_x * CM_POR_METRO,
            anterior.y + hacia_y * CM_POR_METRO,
            angulo,
            anterior.giro + giro,
        )

    def _marca_en(self, instante):
        for marca in reversed(self._marcas):
            if marca.instante <= instante:
                vigente = instante - marca.instante <= HUECO_MAXIMO_S
                return marca if vigente else None
        return None

    def _aprender(self, vista):
        inicio = self._aprendizaje
        if inicio is None or inicio.calculada is not vista.calculada:
            self._aprendizaje = vista
            return
        giro = vista.marca.giro - inicio.marca.giro
        if abs(giro) < GIRO_APRENDIZAJE_GRADOS:
            segundos = vista.marca.instante - inicio.marca.instante
            if segundos > DURACION_APRENDIZAJE_S:
                self._aprendizaje = vista
            return
        previsto = giro * self._escala()
        desvio = _giro(inicio.postura, vista.postura) - previsto
        real = previsto + math.remainder(desvio, VUELTA_GRADOS)
        if ESCALA_MINIMA <= real / giro <= ESCALA_MAXIMA:
            self._giro_camara += abs(real)
            self._giro_ruedas += abs(giro)
        self._aprendizaje = vista

    def _pudo_llegar(self, vista):
        prevista = _llevar(self._ultima, vista.marca)
        margen_cm = COHERENCIA_CM + DESVIO_RUEDAS * self._recorrido
        margen_grados = COHERENCIA_GRADOS + DESVIO_RUEDAS * self._girado
        return (
            _distancia(prevista, vista.postura) <= margen_cm
            and abs(_giro(prevista, vista.postura)) <= margen_grados
        )

    def _se_ha_movido(self):
        return (
            self._girado >= GIRO_ANOTABLE_GRADOS
            or self._recorrido >= RECORRIDO_ANOTABLE_CM
        )

    def _anotar_tramo(self, vista):
        """Cuánto se desviaron las ruedas mientras no se veía el ArUco."""
        prevista = _llevar(self._ultima, vista.marca)
        self._ultimo_tramo = {
            "giro_grados": round(self._girado),
            "recorrido_cm": round(self._recorrido),
            "error_grados": round(_giro(prevista, vista.postura), 1),
            "error_cm": round(_distancia(prevista, vista.postura), 1),
        }

    def _aceptar(self, vista):
        anterior, seguida = self._ultima, _coinciden(self._ultima, vista)
        if anterior is not None and anterior.calculada is vista.calculada:
            self._correcciones += self._estimando
            if not self._pudo_llegar(vista):
                self._recolocaciones += 1
                self._aprendizaje = None
                self._anotar_tramo(vista)
            elif vista.marca.instante - anterior.marca.instante > AUSENCIA_S:
                if self._se_ha_movido():
                    self._anotar_tramo(vista)
            elif seguida:
                vista = _suavizar(anterior, vista)
        self._ultima = vista
        self._estimando = False
        self._empezar_camino(vista.marca)
        self._candidata, self._confirmaciones = None, 0
        self._aprender(vista)
        if not seguida:
            # Quizá lo han movido a mano: eso no es girar.
            self._aprendizaje = vista

    def anotar(self, observacion, instante):
        """Una vez por observación nueva: `x.vel` e `y.vel` en m/s y `theta.vel` en °/s."""
        velocidades = _velocidades(observacion)
        with self._cerrojo:
            seguido = (
                self._marcas and instante - self._marcas[-1].instante <= HUECO_MAXIMO_S
            )
            if not seguido or velocidades is None:
                self._reiniciar(instante)
                return
            self._marcas.append(self._avanzar(velocidades, instante))
            self._medir_camino(self._marcas[-1])
            while instante - self._marcas[0].instante > MEMORIA_S:
                self._marcas.popleft()

    def situar(self, postura, instante, calculada):
        """La cámara ve el ArUco: se cuenta desde ahí si cuadra o si se repite."""
        with self._cerrojo:
            marca = self._marca_en(instante)
            if marca is None:
                return False
            vista = _Vista(calculada, postura, marca)
            if not _coinciden(self._ultima, vista):
                repetida = _coinciden(self._candidata, vista)
                self._confirmaciones = self._confirmaciones + 1 if repetida else 1
                self._candidata = vista
                if self._confirmaciones < CONFIRMACIONES:
                    return False
            self._aceptar(vista)
            return True

    def estimar(self, instante, calculada):
        """Dónde está el robot sin ver su ArUco, o None si la cuenta ya no es de fiar."""
        with self._cerrojo:
            ultima, marca = self._ultima, self._marca_en(instante)
            if ultima is None or marca is None or ultima.calculada is not calculada:
                return None
            if (
                self._error_cm > ERROR_MAXIMO_CM
                or self._error_grados > ERROR_MAXIMO_GRADOS
                or self._girado > GIRO_MAXIMO_GRADOS
            ):
                return None
            return _llevar(ultima, marca)

    def elegir(self, vista, instante, calculada):
        """La postura que conviene usar y su `Seguimiento`.

        Una lectura suelta que no cuadra con las ruedas es un error del ArUco.
        """
        estimada = self.estimar(instante, calculada)
        situada = vista is not None and self.situar(vista, instante, calculada)
        estimado = estimada is not None and not situada
        with self._cerrojo:
            self._estimando = self._estimando or estimado
            seguimiento = Seguimiento(
                estimado,
                self._error_cm if estimado else 0.0,
                self._correcciones,
                self._recolocaciones,
            )
        return estimada if estimado else vista, seguimiento

    def resumen(self):
        """Para el registro de órdenes: así se ajusta con lo que pasa de verdad."""
        with self._cerrojo:
            return {
                "escala_giro": round(self._escala(), 3),
                "ultimo_tramo_sin_ver": self._ultimo_tramo,
            }
