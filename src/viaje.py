"""Un viaje de la base: por dónde va, cómo se corrige y cuándo se cancela."""

import math
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, replace
from statistics import fmean, median

import malla
import malla_vista
from numeros_pieza import MISMA_PIEZA_CM
from odometria import Seguimiento
from piezas_malla import PiezaSituada
from tripode import (
    ALCANCE_OCULTACION_CM,
    DESPLAZAMIENTO_CAJA_MAXIMO_CM,
    LECTURAS_ALERTA_CAJA,
)

# --- Constantes ---

EDAD_MAXIMA_S = 0.4
PERDIDA_MAXIMA_S = 1.5
SALTO_MAXIMO_CM = 15
SALTOS_CONSECUTIVOS = 3
PROGRESO_MINIMO_CM = 2
PLAZO_PROGRESO_S = 4
PLAZO_AFINAR_S = 3
RETROCESO_MAXIMO_CM = 10
SEPARACION_MINIMA_CM = 18
SEPARACION_VIGILANCIA_CM = 15
SEPARACION_RAPIDA_CM = 30
PERDIDA_CAJA = "Se perdió el ArUco 4 de la caja."
CAJA_MOVIDA = "Cambió la posición de la caja."
RADIO_LLEGADA_CM = 3
LECTURAS_LLEGADA = 3
VELOCIDAD_MAXIMA = 0.8
GANANCIA_POR_CM = 0.08
GIRO_MAXIMO = 0.3
# Medidos 12,7°/s a velocidad normal (la rápida gira 1,5 veces más) y saltos de 6,8°.
VELOCIDAD_GIRO_MAXIMA_GRADOS_S = 13 * 1.5
MARGEN_RUMBO_GRADOS = 20
LECTURAS_RUMBO = 3
GANANCIA_POR_GRADO = 0.04
VUELTA_GRADOS = 360
GIRO_MINIMO_GRADOS = 5
GIRO_MAXIMO_GRADOS = VUELTA_GRADOS // 2
RETROCESO_GIRO_MAXIMO_GRADOS = 10
# En las demos la pinza cierra a unos 25 cm del hombro. Falta afinarlo con el robot delante.
SEPARACION_PIEZA_CM = 30
# Más de 90° obligaría a pasar por encima de la pieza.
DESVIOS_PIEZA_GRADOS = (0, 30, -30, 60, -60, 90, -90)
# shortcut: media pinza abierta y media pieza, a ojo; medirlo con el robot delante.
SEMIANCHO_PINZA_CM = 8
# De cara a la cámara el brazo tapa el ArUco, y junto a la caja no se sigue sin verlo.
SECTOR_TAPADO_GRADOS = 65
# Radio de la base (11), media pieza 2x6 (2,4) y error de posición.
SEPARACION_SIN_PISAR_CM = 16
# Se para hasta RADIO_LLEGADA_CM antes del punto y desde ahí gira.
SEPARACION_GIRO_CAJA_CM = SEPARACION_MINIMA_CM + 2 * RADIO_LLEGADA_CM
MARGEN_BORDE_CM = 5
PIEZA_SIN_SITIO = (
    "No hay sitio para ponerse delante de la pieza sin pisarla ni tocar la caja."
)
DESFASE_CAJA_GRADOS = -90
ESPERA_CM = 25
# Hasta aquí sale a ciegas: ya puede girar, aunque se pare RADIO_LLEGADA_CM antes.
ALEJADO_CM = 35
DERIVA_GIRO_MAXIMA_CM = 10
TOLERANCIA_GIRO_GRADOS = 3
TOLERANCIA_LLEGADA_GRADOS = 10
# La pinza suelta a unos 35 cm y la caja solo perdona unos 4: aquí se llega más fino.
RADIO_DEPOSITO_CM = 1
TOLERANCIA_DEPOSITO_GRADOS = 2
SEMIANCHO_ACCESO_CM = 8
VELOCIDAD_BASE_CM_S = 10
# La base sigue avanzando entre la captura y la última orden que usa esa imagen.
FIN_CORRECCION_CM = (
    SEPARACION_MINIMA_CM + VELOCIDAD_BASE_CM_S * VELOCIDAD_MAXIMA * EDAD_MAXIMA_S
)
PROGRESO_GIRO_GRADOS = 5
# La lectura que corrige la cuenta puede traer error, y el filtro tarda en quitarlo.
LECTURAS_ASENTAR = 10
# Cerca de la media vuelta, el ruido cambia el signo del error.
UMBRAL_SENTIDO_GRADOS = 150
GIRO_FORZADO_GRADOS = 179
LIMITE_ENTRADA_CM = 4
LIMITE_HACIA_CAJA_CM = 5
# El ArUco 4 puede caer en la raya entre dos casillas: valen las dos.
ALCANCE_CASILLA_DEPOSITO_CM = 8
DEPOSITO = "Depósito"
APROXIMACION = "hacia el punto de espera"
GIRO = "girando"
ENTRADA = "entrando"
SALIDA = "saliendo del depósito"
CODO = "hacia el punto intermedio"
MARCHA = "En marcha."
CAJA_DUDOSA = "No se puede situar con seguridad el ArUco 4 de la caja."
PARADA = (0.0, 0.0, 0.0)
PERDIDA_MALLA = "Se perdió la malla."
PERDIDA_ROBOT = "Se perdió el ArUco del robot."
HASTA_VERLO = "Gíralo con Z o X hasta que se vea."
IMAGEN_CONGELADA = "Imagen del trípode congelada."


# --- Tipos ---


class ViajeRechazado(ValueError):
    pass


class RobotSinSituar(ViajeRechazado):
    """No es culpa del destino: puede bastar con esperar a la siguiente imagen."""


class FinViaje(Exception):
    pass


class Completado(FinViaje):
    pass


@dataclass(frozen=True)
class Colocacion:
    """Punto y rumbo finales; sin rumbo conserva el que lleve."""

    nombre: str
    punto: tuple[float, float]
    rumbo: float | None = None
    radio_cm: float = RADIO_LLEGADA_CM


@dataclass(frozen=True)
class Llegada:
    casilla: str
    giro: float = 0
    rumbo: float | None = None


@dataclass(frozen=True)
class AntePieza:
    """Delante de una pieza, por donde menos de las `otras` queden en medio.

    `desvios`: desde dónde, por orden de preferencia, respecto a ir de frente.
    """

    pieza: PiezaSituada
    otras: tuple[PiezaSituada, ...] = ()
    desvios: tuple[int, ...] = DESVIOS_PIEZA_GRADOS


class GiroRelativo:
    def __init__(self, grados):
        if (
            type(grados) is not int
            or not GIRO_MINIMO_GRADOS <= abs(grados) <= GIRO_MAXIMO_GRADOS
        ):
            raise ViajeRechazado(
                f"El giro debe ser de {GIRO_MINIMO_GRADOS} a {GIRO_MAXIMO_GRADOS} grados enteros."
            )
        self._preparar(grados, nombre_giro(grados))

    def _preparar(self, grados, nombre):
        self.nombre = nombre
        self.grados = grados
        self.pendiente = grados
        self.rumbos = deque([0.0], maxlen=LECTURAS_RUMBO)
        self.rumbo_filtrado = 0.0
        self.origen = None

    def aceptar_incremento(self, incremento, intervalo):
        limite = MARGEN_RUMBO_GRADOS
        if self.origen is not None:
            limite += VELOCIDAD_GIRO_MAXIMA_GRADOS_S * intervalo
        # La mediana debe operar sobre el ángulo acumulado, sin el corte en ±180°.
        rumbo = self.rumbos[-1] + incremento
        # Un pico admitido en la imagen anterior no debe bloquear la vuelta al rumbo real.
        if abs(incremento) > limite and abs(rumbo - self.rumbo_filtrado) > limite:
            return False
        self.rumbos.append(rumbo)
        self._medir()
        return True

    def corregir(self, incremento):
        """La cámara vuelve a verlo: su rumbo sustituye al contado con las ruedas."""
        self.rumbos.extend([self.rumbos[-1] + incremento] * LECTURAS_RUMBO)
        self._medir()

    def _medir(self):
        if len(self.rumbos) == LECTURAS_RUMBO:
            self.rumbo_filtrado = median(self.rumbos)
            if self.origen is None:
                self.origen = self.rumbo_filtrado
            self.pendiente = self.grados - (self.rumbo_filtrado - self.origen)


class GiroHasta(GiroRelativo):
    def __init__(self, robot, rumbo, nombre):
        self._preparar(_error_angular(robot, rumbo), nombre)

    def corregir(self, incremento):
        # El destino es fijo: lo que se corrige antes de empezar también cuenta.
        if self.origen is None:
            self.origen = self.rumbo_filtrado
        super().corregir(incremento)


@dataclass(frozen=True)
class Tramo:
    nombre: str
    centro: tuple[float, float]
    rumbo: float
    # Lo que debe quedar delante de la pinza, se pare donde se pare.
    mira: tuple[float, float] | None = None
    radio_cm: float = RADIO_LLEGADA_CM

    def colocado(self, robot):
        return self._dentro(robot, self.radio_cm, TOLERANCIA_LLEGADA_GRADOS)

    def centrado(self, robot):
        return self._dentro(robot, RADIO_DEPOSITO_CM, TOLERANCIA_DEPOSITO_GRADOS)

    def _dentro(self, robot, radio, holgura):
        return (
            _distancia(robot, self.centro) <= radio
            and abs(_error_angular(robot, self.rumbo)) <= holgura
        )


# --- Internas ---


def _distancia(postura, punto):
    return math.hypot(punto[0] - postura.x, punto[1] - postura.y)


def _error_angular(robot, rumbo):
    return math.remainder(rumbo - robot.angulo, VUELTA_GRADOS)


def _giro(error, marcha):
    maximo = GIRO_MAXIMO * marcha
    return max(-maximo, min(maximo, GANANCIA_POR_GRADO * error))


def _caja_dudosa(lectura):
    caja = lectura.caja
    return lectura.caja_dudosa or (
        caja is not None and not all(map(math.isfinite, (caja.x, caja.y, caja.angulo)))
    )


class _Deposito:
    def __init__(self, caja):
        self.centro = punto_de(caja)
        self.rumbo = caja.angulo + DESFASE_CAJA_GRADOS
        angulo = math.radians(self.rumbo)
        self.coseno, self.seno = math.cos(angulo), math.sin(angulo)
        self.espera = self.delante(ESPERA_CM)

    def delante(self, distancia):
        x, y = self.centro
        return x - distancia * self.coseno, y - distancia * self.seno

    def profundidad(self, punto, centro=None):
        x, y = centro if centro is not None else self.centro
        return (punto[0] - x) * self.coseno + (punto[1] - y) * self.seno

    def en_acceso(self, robot):
        lateral = (robot.y - self.centro[1]) * self.coseno - (
            robot.x - self.centro[0]
        ) * self.seno
        return (
            abs(lateral) <= SEMIANCHO_ACCESO_CM
            and self.profundidad(punto_de(robot)) <= LIMITE_HACIA_CAJA_CM
        )

    def vigilar_entrada(self, punto, objetivo, medido):
        if self.profundidad(objetivo, medido) > LIMITE_HACIA_CAJA_CM:
            raise FinViaje(
                "Viaje cancelado. El objetivo está demasiado cerca de la caja."
            )
        if (
            self.profundidad(punto, objetivo) > LIMITE_ENTRADA_CM
            or self.profundidad(punto, medido) > LIMITE_HACIA_CAJA_CM
        ):
            raise FinViaje("Viaje cancelado. Se sobrepasó el depósito.")


def _abandona_zona(inicio, fin, punto):
    return math.dist(inicio, punto) < SEPARACION_MINIMA_CM <= math.dist(fin, punto)


class _Ruta:
    def __init__(self, lectura):
        self.calculada = lectura.calculada
        self.inicio = punto_de(lectura.robot)
        self.rumbo = lectura.robot.angulo
        self.a_ciegas = lectura.seguimiento.estimado
        self.deposito = _Deposito(lectura.caja) if lectura.caja else None
        self.obstaculos = dict(self.calculada.centros)
        if self.deposito:
            self.obstaculos[malla.ID_CAJA] = self.deposito.centro

    def cerca_de_caja(self, robot, limite=SEPARACION_MINIMA_CM):
        caja = self.obstaculos.get(malla.ID_CAJA)
        return caja is not None and _distancia(robot, caja) < limite

    def libra_la_caja(self, inicio, fin, error_cm):
        """Pasa de largo o, si ya está cerca, ni se arrima ni avanza hacia ella."""
        caja = self.obstaculos[malla.ID_CAJA]
        antes, despues = map(self.deposito.profundidad, (inicio, fin))
        if max(antes, despues) > LIMITE_HACIA_CAJA_CM:
            return False
        separacion, _ = separacion_al_tramo(inicio, fin, caja)
        if separacion >= SEPARACION_GIRO_CAJA_CM + error_cm:
            return True
        cerca = math.dist(inicio, caja) - RADIO_DEPOSITO_CM
        return separacion >= cerca and despues <= antes

    def validar_tramo(self, inicio, tramo, inicio_tramo=None):
        limite = (
            SEPARACION_MINIMA_CM if inicio_tramo is None else SEPARACION_VIGILANCIA_CM
        )
        origen = inicio if inicio_tramo is None else inicio_tramo
        fin = tramo.centro
        if not malla_vista.dentro_malla(
            self.calculada, malla.Postura(*fin, tramo.rumbo)
        ):
            raise ViajeRechazado("El recorrido sale de la malla.")
        margen = math.inf
        for identificador, punto in self.obstaculos.items():
            es_caja = identificador == malla.ID_CAJA
            if es_caja and tramo.nombre in (ENTRADA, SALIDA):
                continue
            separacion, se_aleja = separacion_al_tramo(inicio, fin, punto)
            margen = min(margen, separacion)
            if separacion >= limite:
                continue
            if es_caja and self.deposito.profundidad(fin, inicio) > 0:
                se_aleja = False
            if se_aleja and _abandona_zona(origen, fin, punto):
                continue
            raise ViajeRechazado(
                f"El recorrido pasa a menos de {limite} cm del ArUco {identificador}."
            )
        return margen

    def _alternativas(self, inicio, final):
        destino = final.centro
        codos = ((destino[0], inicio[1]), (inicio[0], destino[1]))
        rutas = []
        for punto in codos:
            codo = Tramo(CODO, punto, self.rumbo)
            try:
                margen = min(
                    self.validar_tramo(inicio, codo), self.validar_tramo(punto, final)
                )
            except ViajeRechazado:
                continue
            # Ambas L miden |dx| + |dy|.
            rutas.append((margen, [codo, final]))
        return max(rutas, key=lambda ruta: ruta[0])[1] if rutas else None

    def _hasta(self, inicio, final):
        try:
            self.validar_tramo(inicio, final)
        except ViajeRechazado:
            alternativa = self._alternativas(inicio, final)
            if alternativa is None:
                raise
            return alternativa
        return [final]

    def _salir_hasta(self, distancia, robot, limite):
        if not self.cerca_de_caja(robot, limite) or not self.deposito.en_acceso(robot):
            return []
        salida = Tramo(SALIDA, self.deposito.delante(distancia), self.rumbo)
        self.validar_tramo(self.inicio, salida)
        return [salida]

    def _salida(self, robot):
        if self.a_ciegas:
            with suppress(ViajeRechazado):
                return self._salir_hasta(ALEJADO_CM, robot, SEPARACION_RAPIDA_CM)
        limite = ESPERA_CM if self.a_ciegas else SEPARACION_MINIMA_CM
        return self._salir_hasta(ESPERA_CM, robot, limite)

    def _al_deposito(self, robot):
        deposito = self.deposito
        entrada = Tramo(ENTRADA, deposito.centro, deposito.rumbo)
        if entrada.colocado(robot):
            self.validar_tramo(self.inicio, entrada)
            return [entrada]
        aproximacion = self._salida(robot) or self._hasta(
            self.inicio, Tramo(APROXIMACION, deposito.espera, self.rumbo)
        )
        giro = Tramo(GIRO, deposito.espera, deposito.rumbo)
        self.validar_tramo(deposito.espera, giro)
        self.validar_tramo(deposito.espera, entrada)
        return [*aproximacion, giro, entrada]

    def planificar(self, robot, destino, rumbo=None):
        if destino == DEPOSITO:
            return self._al_deposito(robot)
        return self.hasta_punto(
            robot, centro_de_casilla(self.calculada, destino), rumbo
        )

    def hasta_punto(self, robot, centro, rumbo=None):
        salida = self._salida(robot)
        inicio = salida[0].centro if salida else self.inicio
        if rumbo is None:
            return salida + self._hasta(inicio, Tramo(MARCHA, centro, self.rumbo))
        # Gira durante el recorrido y termina de colocarse al llegar.
        marcha = self._hasta(inicio, Tramo(MARCHA, centro, rumbo))
        if salida and math.dist(inicio, self.deposito.centro) > SEPARACION_RAPIDA_CM:
            # Girado suele verse otra vez, y así no pasa junto a la caja sin verse.
            salida.append(Tramo(GIRO, inicio, rumbo))
        return [*salida, *marcha, Tramo(GIRO, centro, rumbo)]

    def _cabe_ante_pieza(self, frente):
        return malla_vista.dentro_malla(
            self.calculada, frente, MARGEN_BORDE_CM
        ) and not self.cerca_de_caja(frente, SEPARACION_GIRO_CAJA_CM)

    def _se_perderia(self, frente):
        camara = self.calculada.camara()[:2]
        de_cara = abs(_error_angular(frente, rumbo_hacia(frente, camara)))
        limite = SEPARACION_RAPIDA_CM + RADIO_LLEGADA_CM
        return de_cara < SECTOR_TAPADO_GRADOS and self.cerca_de_caja(frente, limite)

    def _pisa(self, tramos, pieza):
        inicio = self.inicio
        for tramo in tramos:
            separacion, se_aleja = separacion_al_tramo(inicio, tramo.centro, pieza)
            # De la caja solo se sale por un sitio, haya o no piezas delante.
            evitable = tramo.nombre != SALIDA
            if evitable and separacion < SEPARACION_SIN_PISAR_CM and not se_aleja:
                return True
            inicio = tramo.centro
        return False

    def _estorban(self, frente, pieza, otras):
        inicio = punto_de(frente)
        return sum(
            math.dist(inicio, otra) < SEPARACION_PIEZA_CM
            and math.dist(pieza, otra) > MISMA_PIEZA_CM
            and separacion_al_tramo(inicio, pieza, otra)[0] < SEMIANCHO_PINZA_CM
            for otra in otras
        )

    def ante_pieza(self, robot, objetivo):
        """Se queda cerca, mirándola; si de frente no cabe o hay otras, desde un lado."""
        pieza, otras = objetivo.pieza.punto, [otra.punto for otra in objetivo.otras]
        directo = rumbo_hacia(robot, pieza)
        frentes = [
            malla.Postura(*desplazado(pieza, rumbo, -SEPARACION_PIEZA_CM), rumbo)
            for rumbo in (directo + desvio for desvio in objetivo.desvios)
        ]
        for frente in sorted(
            filter(self._cabe_ante_pieza, frentes),
            key=lambda frente: (
                self._se_perderia(frente),
                self._estorban(frente, pieza, otras),
            ),
        ):
            with suppress(ViajeRechazado):
                tramos = self.hasta_punto(robot, punto_de(frente), frente.angulo)
                if not self._pisa(tramos, pieza):
                    # En el codo, girar puede tapar el ArUco junto a la caja.
                    return [
                        tramo if tramo.nombre == CODO else replace(tramo, mira=pieza)
                        for tramo in tramos
                    ]
        raise ViajeRechazado(PIEZA_SIN_SITIO)


def _motivo_perdida(lectura, ahora):
    if lectura is None:
        return PERDIDA_MALLA
    if not 0 <= ahora - lectura.instante <= EDAD_MAXIMA_S:
        return IMAGEN_CONGELADA
    if lectura.robot is None:
        return PERDIDA_ROBOT
    return None


# --- API pública ---


def punto_de(postura):
    return postura.x, postura.y


def separacion_al_tramo(inicio, fin, obstaculo):
    avance_x, avance_y = fin[0] - inicio[0], fin[1] - inicio[1]
    hacia_x, hacia_y = obstaculo[0] - inicio[0], obstaculo[1] - inicio[1]
    proyeccion = avance_x * hacia_x + avance_y * hacia_y
    longitud_cuadrada = avance_x**2 + avance_y**2
    fraccion = (
        min(1.0, max(0.0, proyeccion / longitud_cuadrada)) if longitud_cuadrada else 0
    )
    distancia = math.hypot(hacia_x - fraccion * avance_x, hacia_y - fraccion * avance_y)
    return distancia, proyeccion <= 0


def validar_salida(lectura, ahora):
    if lectura is None:
        raise RobotSinSituar("No hay malla vigente del trípode.")
    if not 0 <= ahora - lectura.instante <= EDAD_MAXIMA_S:
        raise RobotSinSituar("No hay una imagen reciente del trípode.")
    if lectura.robot is None:
        raise RobotSinSituar(f"No se ve el ArUco del robot. {HASTA_VERLO}")
    if not malla_vista.dentro_malla(lectura.calculada, lectura.robot):
        raise RobotSinSituar("El robot está fuera de la malla.")
    if not math.isfinite(lectura.robot.angulo):
        raise RobotSinSituar("Rumbo del robot inválido.")
    if _caja_dudosa(lectura) and not lectura.caja_recordada:
        raise RobotSinSituar(CAJA_DUDOSA)


def destino_de_casilla(lectura, casilla):
    nombre = malla_vista.normalizar_casilla(casilla)
    if nombre in (DEPOSITO.upper(), "DEPOSITO"):
        if lectura.caja is None:
            raise ViajeRechazado("No se conoce la posición del ArUco 4 del depósito.")
        return DEPOSITO
    if lectura.caja is None:
        return nombre
    try:
        centro = malla_vista.centro_casilla(lectura.calculada, nombre)
    except ValueError as error:
        raise ViajeRechazado(str(error)) from error
    if _distancia(lectura.caja, centro) <= ALCANCE_CASILLA_DEPOSITO_CM:
        return DEPOSITO
    return nombre


def centro_de_casilla(calculada, casilla):
    try:
        return malla_vista.centro_casilla(calculada, casilla)
    except ValueError as error:
        raise ViajeRechazado(str(error)) from error


def rumbo_hacia(robot, punto):
    if _distancia(robot, punto) <= RADIO_LLEGADA_CM:
        raise ViajeRechazado("El robot ya está ahí: no puede mirar hacia ese sitio.")
    return math.degrees(math.atan2(punto[1] - robot.y, punto[0] - robot.x))


def desplazado(punto, rumbo, distancia):
    angulo = math.radians(rumbo)
    return (
        punto[0] + distancia * math.cos(angulo),
        punto[1] + distancia * math.sin(angulo),
    )


def nombre_pieza(pieza):
    return f"Pieza {pieza.etiqueta} en {pieza.casilla}"


def nombre_giro(grados: int) -> str:
    sentido = "izquierda" if grados > 0 else "derecha"
    return f"Girar {abs(grados)}° a la {sentido}"


def _desplazamiento(robot, centro, marcha):
    distancia = _distancia(robot, centro)
    if not distancia:
        return 0.0, 0.0
    factor = min(GANANCIA_POR_CM, VELOCIDAD_MAXIMA * marcha / distancia)
    error_x, error_y = centro[0] - robot.x, centro[1] - robot.y
    angulo = math.radians(robot.angulo)
    avance = error_x * math.cos(angulo) + error_y * math.sin(angulo)
    lateral = -error_x * math.sin(angulo) + error_y * math.cos(angulo)
    return avance * factor, lateral * factor


def calcular_orden(robot, tramo, marcha=1.0):
    if _distancia(robot, tramo.centro) <= tramo.radio_cm:
        return PARADA
    giro = _giro(_error_angular(robot, tramo.rumbo), marcha)
    return *_desplazamiento(robot, tramo.centro, marcha), giro


class Viaje:
    def __init__(self, lectura, objetivo, ahora):
        validar_salida(lectura, ahora)
        self.ruta = _Ruta(lectura)
        self.giro = objetivo if isinstance(objetivo, GiroRelativo) else None
        self._radio_cm = RADIO_LLEGADA_CM
        self.sentido = 0
        self._planificar(lectura, objetivo)
        self.cajas_giro = deque(maxlen=LECTURAS_LLEGADA)
        self.anterior = lectura.robot
        self.ultima_valida = lectura.instante
        self.ultima_vista = lectura.instante
        self.saltos = 0
        self.alertas_caja = 0
        self.orden = PARADA
        self.marcha = 1.0
        self.seguimiento = lectura.seguimiento
        self.recolocado = False
        self._iniciar_tramo(ahora)
        if self._falta_verlo(lectura):
            raise RobotSinSituar(
                f"Tan cerca del depósito hay que ver el ArUco del robot. {HASTA_VERLO}"
            )

    def _planificar(self, lectura, objetivo):
        if self.giro:
            if self.ruta.cerca_de_caja(lectura.robot):
                raise ViajeRechazado(
                    "Demasiado cerca del ArUco 4. Al girar podría golpear la caja."
                )
            self.destino = self.giro.nombre
            self.casilla = None
            rumbo = self.ruta.rumbo + self.giro.grados
            self.tramos = [Tramo(GIRO, self.ruta.inicio, rumbo)]
            return
        if isinstance(objetivo, Colocacion):
            self.destino, self.casilla = objetivo.nombre, None
            self._radio_cm = objetivo.radio_cm
            self.tramos = self.ruta.hasta_punto(
                lectura.robot, objetivo.punto, objetivo.rumbo
            )
            return
        if isinstance(objetivo, AntePieza):
            self.destino = nombre_pieza(objetivo.pieza)
            self.casilla = objetivo.pieza.casilla
            self.tramos = self.ruta.ante_pieza(lectura.robot, objetivo)
            return
        self.destino = destino_de_casilla(lectura, objetivo.casilla)
        self.casilla = (
            malla_vista.casilla_de_postura(lectura.calculada, lectura.caja)
            if self.destino == DEPOSITO
            else self.destino
        )
        rumbo = objetivo.rumbo
        if objetivo.giro:
            rumbo = self.ruta.rumbo + objetivo.giro
            self.sentido = math.copysign(1, objetivo.giro)
        if self.destino == DEPOSITO and rumbo is not None:
            raise ViajeRechazado("En el depósito el robot siempre mira a la caja.")
        self.tramos = self.ruta.planificar(lectura.robot, self.destino, rumbo)

    def _iniciar_tramo(self, ahora):
        self.tramo = self.tramos.pop(0)
        if self.tramo.nombre == ENTRADA and self.cajas_giro:
            # El desplazamiento de la caja sigue referido a la medida al salir.
            centro = tuple(fmean(eje) for eje in zip(*self.cajas_giro, strict=True))
            self.tramo = Tramo(ENTRADA, centro, self.tramo.rumbo)
        self.inicio_tramo = punto_de(self.anterior)
        self.progreso_desde = ahora
        self.pausa_desde = None
        self.pausa_acumulada = 0.0
        self.perdida = None
        self.distancia = self._distancia_pendiente()
        self.referencia = self.mejor = self._error_pendiente()
        self.avance_visto = None
        self.por_asentar = 0
        self.llegadas = 0

    def _distancia_pendiente(self):
        return None if self.giro else _distancia(self.anterior, self.tramo.centro)

    def _error_giro(self):
        if self.giro:
            return self.giro.pendiente
        return _error_angular(self.anterior, self._rumbo_tramo(self.anterior))

    def _rumbo_tramo(self, robot):
        rumbo = self.tramo.rumbo
        mira = self.tramo.mira
        # Más cerca, un temblor de la lectura cambiaría el rumbo de golpe.
        if mira and _distancia(robot, mira) >= SEPARACION_SIN_PISAR_CM:
            rumbo = rumbo_hacia(robot, mira)
        error = _error_angular(robot, rumbo)
        if self.sentido * error < -UMBRAL_SENTIDO_GRADOS:
            return robot.angulo + self.sentido * GIRO_FORZADO_GRADOS
        return rumbo

    def _error_pendiente(self):
        if self.tramo.nombre == GIRO:
            return abs(self._error_giro())
        return self.distancia

    def _pausa_total(self, ahora):
        actual = 0.0 if self.pausa_desde is None else ahora - self.pausa_desde
        return min(PERDIDA_MAXIMA_S, self.pausa_acumulada + actual)

    def _comprobar_progreso(self, ahora):
        self.pausa_acumulada = self._pausa_total(ahora)
        self.pausa_desde = self.perdida = None
        error = self._error_pendiente()
        if self.por_asentar:
            self.por_asentar -= 1
        else:
            self.mejor = min(self.mejor, error)
        minimo = PROGRESO_MINIMO_CM
        if self.tramo.nombre == GIRO:
            minimo = PROGRESO_GIRO_GRADOS
            if self.giro and error > self.mejor + RETROCESO_GIRO_MAXIMO_GRADOS:
                raise FinViaje("Giro cancelado. La base gira en sentido contrario.")
        elif error > self.mejor + RETROCESO_MAXIMO_CM:
            raise FinViaje("Viaje cancelado. El robot se aleja del destino.")
        if error <= self.referencia - minimo:
            self.progreso_desde = ahora
            self.pausa_acumulada = 0.0
            self.referencia = error

    def _incorporar_caja(self, lectura):
        deposito = _Deposito(lectura.caja)
        inicio = punto_de(lectura.robot or self.anterior)
        for tramo in (self.tramo, *self.tramos):
            separacion, _ = separacion_al_tramo(inicio, tramo.centro, deposito.centro)
            if separacion < SEPARACION_MINIMA_CM:
                raise FinViaje("Viaje cancelado. Apareció el ArUco 4 en el recorrido.")
            inicio = tramo.centro
        self.ruta.deposito = deposito

    def _vigilar_caja(self, lectura):
        alerta = None
        if _caja_dudosa(lectura):
            alerta = CAJA_DUDOSA
        elif lectura.caja is not None and not lectura.caja_recordada:
            if self.ruta.deposito is None:
                self._incorporar_caja(lectura)
            distancia = _distancia(lectura.caja, self.ruta.deposito.centro)
            if distancia > DESPLAZAMIENTO_CAJA_MAXIMO_CM:
                alerta = CAJA_MOVIDA
            else:
                self.ruta.obstaculos[malla.ID_CAJA] = punto_de(lectura.caja)
        elif self.destino == DEPOSITO and lectura.robot is not None:
            centro = self.ruta.obstaculos[malla.ID_CAJA]
            if _distancia(lectura.robot, centro) > ALCANCE_OCULTACION_CM:
                self.alertas_caja = 0
                return PERDIDA_CAJA
        self.alertas_caja = self.alertas_caja + 1 if alerta else 0
        if self.alertas_caja >= LECTURAS_ALERTA_CAJA:
            raise FinViaje(f"Viaje cancelado. {alerta}")
        return alerta

    def _lo_han_movido(self, lectura):
        antes = self.seguimiento.recolocaciones
        return lectura is not None and lectura.seguimiento.recolocaciones != antes

    def _libra_la_caja(self, error_cm):
        if self.destino == DEPOSITO or self.tramo.nombre == GIRO:
            return False
        return self.ruta.libra_la_caja(self.inicio_tramo, self.tramo.centro, error_cm)

    def _a_ciegas_junto_a_la_caja(self, robot, seguimiento):
        limite = SEPARACION_GIRO_CAJA_CM if self.giro else SEPARACION_RAPIDA_CM
        limite = max(limite, SEPARACION_MINIMA_CM + seguimiento.error_cm)
        return seguimiento.estimado and self.ruta.cerca_de_caja(robot, limite)

    def _falta_verlo(self, lectura):
        """Junto a la caja no basta con contar las ruedas, salvo para apartarse de ella."""
        cerca = self._a_ciegas_junto_a_la_caja(lectura.robot, lectura.seguimiento)
        if not cerca or self._libra_la_caja(lectura.seguimiento.error_cm):
            return None
        return PERDIDA_ROBOT

    def _pausar(self, motivo, ahora):
        if self.pausa_desde is None:
            self.pausa_desde = ahora
        self.perdida = motivo
        self.llegadas = 0
        self.orden = PARADA

    def _vigilar_tramo(self, robot):
        if not self.giro:
            try:
                self.ruta.validar_tramo(punto_de(robot), self.tramo, self.inicio_tramo)
            except ViajeRechazado as error:
                raise FinViaje(f"Viaje cancelado. {error}") from error
        if self.tramo.nombre == GIRO:
            if self.ruta.cerca_de_caja(robot):
                raise FinViaje("Viaje cancelado. Giro demasiado cerca del ArUco 4.")
            if _distancia(robot, self.inicio_tramo) > DERIVA_GIRO_MAXIMA_CM:
                raise FinViaje("Viaje cancelado por deriva durante el giro.")
            if self.destino == DEPOSITO:
                self.cajas_giro.append(self.ruta.obstaculos[malla.ID_CAJA])
        if self.tramo.nombre == ENTRADA:
            self.ruta.deposito.vigilar_entrada(
                punto_de(robot), self.tramo.centro, self.ruta.obstaculos[malla.ID_CAJA]
            )

    def _marcha_tramo(self):
        # Los márgenes junto a la caja están calculados para la velocidad normal.
        con_cuidado = (
            self.seguimiento.estimado
            or self.destino == DEPOSITO
            or self.tramo.nombre == SALIDA
            or self.ruta.cerca_de_caja(self.anterior, SEPARACION_RAPIDA_CM)
        )
        return min(1.0, self.marcha) if con_cuidado else self.marcha

    def _orden_entrada(self, robot):
        """Corrige sin parar sitio y rumbo: después ya no hay tramo que los afine."""
        marcha = self._marcha_tramo()
        error = _error_angular(robot, self.tramo.rumbo)
        caja = self.ruta.obstaculos[malla.ID_CAJA]
        cerca = min(self.distancia, _distancia(robot, caja)) < FIN_CORRECCION_CM
        # Junto a la caja solo caben retoques: girar más la golpearía.
        cabe = not cerca or abs(error) <= TOLERANCIA_LLEGADA_GRADOS
        giro = _giro(error, marcha) if cabe else 0.0
        return *_desplazamiento(robot, self.tramo.centro, marcha), giro

    def _en_deposito(self, robot, ahora):
        # Las ruedas pueden no dar para afinar más: así ya suele caer dentro.
        plazo = PLAZO_AFINAR_S + self._pausa_total(ahora)
        if ahora - self.progreso_desde >= plazo:
            return self.tramo.colocado(robot)
        return self.tramo.centrado(robot)

    def _radio_llegada(self, ahora):
        if self.tramo.nombre != MARCHA or self.seguimiento.estimado:
            return RADIO_LLEGADA_CM
        if ahora - self.progreso_desde >= PLAZO_AFINAR_S + self._pausa_total(ahora):
            return RADIO_LLEGADA_CM
        return self._radio_cm

    def _orden_tramo(self, robot, radio_cm=RADIO_LLEGADA_CM):
        if self.tramo.nombre == GIRO:
            error = self._error_giro()
            if abs(error) <= TOLERANCIA_GIRO_GRADOS:
                return PARADA
            return 0.0, 0.0, _giro(error, self._marcha_tramo())
        if self.tramo.nombre == ENTRADA:
            return self._orden_entrada(robot)
        rumbo = self._rumbo_tramo(robot)
        if (
            self.tramo.nombre == SALIDA
            or self.ruta.cerca_de_caja(robot, FIN_CORRECCION_CM)
            or self._a_ciegas_junto_a_la_caja(robot, self.seguimiento)
        ):
            rumbo = robot.angulo
        destino = Tramo(self.tramo.nombre, self.tramo.centro, rumbo, radio_cm=radio_cm)
        return calcular_orden(robot, destino, self._marcha_tramo())

    def _avanzar_tramo(self, robot, ahora):
        orden = self._orden_tramo(robot, self._radio_llegada(ahora))
        llegado = orden == PARADA
        if self.tramo.nombre == ENTRADA:
            llegado = self._en_deposito(robot, ahora)
        self.llegadas = self.llegadas + 1 if llegado else 0
        if self.llegadas >= LECTURAS_LLEGADA:
            if not self.tramos:
                raise Completado(
                    "Giro completado." if self.giro else "Destino alcanzado."
                )
            self._iniciar_tramo(ahora)
            return PARADA
        self._comprobar_progreso(ahora)
        if not self.seguimiento.estimado:
            self.avance_visto = self._avance()
        return orden

    def _rechazar_salto(self, tipo):
        self.llegadas = 0
        self.saltos += 1
        if self.saltos >= SALTOS_CONSECUTIVOS:
            raise FinViaje(f"Viaje cancelado por saltos de {tipo}.")
        return PARADA

    def _es_salto(self, lectura):
        robot = lectura.robot
        if _distancia(self.anterior, (robot.x, robot.y)) > SALTO_MAXIMO_CM:
            return "posición"
        if self.giro:
            incremento = _error_angular(self.anterior, robot.angulo)
            intervalo = lectura.instante - self.ultima_valida
            if not self.giro.aceptar_incremento(incremento, intervalo):
                return "rumbo"
        return None

    def _avance(self):
        return self.referencia, self.progreso_desde, self.pausa_acumulada

    def _corregir_cuenta(self, robot, ahora):
        """El salto ya está contrastado: es lo que se desviaron las ruedas."""
        contado = self._error_pendiente()
        if self.giro:
            self.giro.corregir(_error_angular(self.anterior, robot.angulo))
        self.anterior = robot
        self.distancia = self._distancia_pendiente()
        error = self._error_pendiente()
        # Se descuenta el fallo de la cuenta, no lo que haya retrocedido de verdad.
        self.mejor += max(0, error - contado)
        self.por_asentar = LECTURAS_ASENTAR
        if self.avance_visto is None:
            self.referencia = error
        else:
            # Lo avanzado según las ruedas no cuenta: puede que solo patinen.
            self.referencia, self.progreso_desde, pausa = self.avance_visto
            self.pausa_acumulada = max(self.pausa_acumulada, pausa)
        lejos = _distancia(robot, self.tramo.centro) > RADIO_LLEGADA_CM
        if lejos and self.tramo.nombre == GIRO and not (self.giro or self.recolocado):
            # Llegó sin verse: se coloca bien, una vez, antes de terminar de girar.
            self.recolocado = True
            self.tramos[:0] = [replace(self.tramo, nombre=MARCHA), self.tramo]
            self._iniciar_tramo(ahora)

    def _nueva_lectura(self, lectura, ahora):
        robot = lectura.robot
        if not malla_vista.dentro_malla(self.ruta.calculada, robot):
            raise FinViaje("Viaje cancelado. El robot salió de la malla.")
        if not math.isfinite(robot.angulo):
            raise FinViaje("Viaje cancelado por rumbo inválido.")
        if lectura.seguimiento.correcciones != self.seguimiento.correcciones:
            self._corregir_cuenta(robot, ahora)
        elif salto := self._es_salto(lectura):
            return self._rechazar_salto(salto)
        self.saltos = 0
        self.anterior = robot
        self.ultima_valida = lectura.instante
        self.seguimiento = lectura.seguimiento
        self._vigilar_tramo(robot)
        if self.giro and self.giro.origen is None:
            return PARADA
        self.distancia = self._distancia_pendiente()
        return self._avanzar_tramo(robot, ahora)

    def actualizar(self, lectura, ahora):
        if lectura is not None and lectura.calculada is not self.ruta.calculada:
            raise FinViaje("Viaje cancelado. Cambió la malla.")
        if self._lo_han_movido(lectura):
            raise FinViaje("Viaje cancelado. El robot no está donde dicen las ruedas.")
        motivo = _motivo_perdida(lectura, ahora) or self._falta_verlo(lectura)
        if ahora - self.ultima_valida >= PERDIDA_MAXIMA_S:
            raise FinViaje(
                f"Viaje cancelado. {motivo or self.perdida or PERDIDA_ROBOT}"
            )
        if ahora - self.progreso_desde >= PLAZO_PROGRESO_S + self._pausa_total(ahora):
            raise FinViaje("Viaje cancelado por falta de progreso.")
        nueva = lectura is not None and lectura.instante > self.ultima_vista
        if nueva and motivo != IMAGEN_CONGELADA:
            self.ultima_vista = lectura.instante
            motivo = self._vigilar_caja(lectura) or motivo
        if motivo:
            self._pausar(motivo, ahora)
        elif nueva:
            self.orden = self._nueva_lectura(lectura, ahora)
        return self.orden


class Espera:
    casilla = distancia = perdida = None
    seguimiento = Seguimiento()

    def __init__(self, segundos, ahora):
        self.destino = f"Esperar {segundos} s"
        self.tramo = Tramo("esperando", (0, 0), 0)
        self.fin = ahora + segundos

    def actualizar(self, _lectura, ahora):
        if ahora >= self.fin:
            raise Completado("Espera terminada.")
        return PARADA
