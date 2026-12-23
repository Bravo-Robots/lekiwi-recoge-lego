"""Desplazamiento por tramos con realimentación del trípode."""

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from statistics import fmean, median

import malla
import malla_vista
from tripode import (
    ALCANCE_OCULTACION_CM,
    DESPLAZAMIENTO_CAJA_MAXIMO_CM,
    LECTURAS_ALERTA_CAJA,
)

# --- Constantes ---

PERIODO_CONTROL_S = 0.05
EDAD_MAXIMA_S = 0.4
PERDIDA_MAXIMA_S = 1.5
SALTO_MAXIMO_CM = 15
SALTOS_CONSECUTIVOS = 3
PROGRESO_MINIMO_CM = 2
PLAZO_PROGRESO_S = 4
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
DESFASE_CAJA_GRADOS = -90
ESPERA_CM = 25
DERIVA_GIRO_MAXIMA_CM = 10
TOLERANCIA_GIRO_GRADOS = 3
TOLERANCIA_LLEGADA_GRADOS = 10
SEMIANCHO_ACCESO_CM = 8
VELOCIDAD_BASE_CM_S = 10
VELOCIDAD_LENTA_CM_S = 5
VELOCIDAD_RAPIDA_CM_S = 15
# La base sigue avanzando entre la captura y la última orden que usa esa imagen.
FIN_CORRECCION_CM = (
    SEPARACION_MINIMA_CM + VELOCIDAD_BASE_CM_S * VELOCIDAD_MAXIMA * EDAD_MAXIMA_S
)
PROGRESO_GIRO_GRADOS = 5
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
IMAGEN_CONGELADA = "Imagen del trípode congelada."


# --- Tipos ---


class ViajeRechazado(ValueError):
    pass


class _FinViaje(Exception):
    pass


class _GiroRelativo:
    def __init__(self, grados):
        if (
            type(grados) is not int
            or not GIRO_MINIMO_GRADOS <= abs(grados) <= GIRO_MAXIMO_GRADOS
        ):
            raise ViajeRechazado(
                f"El giro debe ser de {GIRO_MINIMO_GRADOS} a {GIRO_MAXIMO_GRADOS} grados enteros."
            )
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
        if len(self.rumbos) == LECTURAS_RUMBO:
            self.rumbo_filtrado = median(self.rumbos)
            if self.origen is None:
                self.origen = self.rumbo_filtrado
            self.pendiente = self.grados - (self.rumbo_filtrado - self.origen)
        return True


@dataclass(frozen=True)
class _Tramo:
    nombre: str
    centro: tuple[float, float]
    rumbo: float

    def colocado(self, robot):
        return (
            _distancia(robot, self.centro) <= RADIO_LLEGADA_CM
            and abs(_error_angular(robot, self.rumbo)) <= TOLERANCIA_LLEGADA_GRADOS
        )


# --- Internas ---


def _distancia(postura, punto):
    return math.hypot(punto[0] - postura.x, punto[1] - postura.y)


def _punto(postura):
    return postura.x, postura.y


def _error_angular(robot, rumbo):
    return math.remainder(rumbo - robot.angulo, VUELTA_GRADOS)


def _giro(error, marcha):
    maximo = GIRO_MAXIMO * marcha
    return max(-maximo, min(maximo, GANANCIA_POR_GRADO * error))


def _separacion(inicio, fin, obstaculo):
    avance_x, avance_y = fin[0] - inicio[0], fin[1] - inicio[1]
    hacia_x, hacia_y = obstaculo[0] - inicio[0], obstaculo[1] - inicio[1]
    proyeccion = avance_x * hacia_x + avance_y * hacia_y
    longitud_cuadrada = avance_x**2 + avance_y**2
    fraccion = (
        min(1.0, max(0.0, proyeccion / longitud_cuadrada)) if longitud_cuadrada else 0
    )
    distancia = math.hypot(hacia_x - fraccion * avance_x, hacia_y - fraccion * avance_y)
    return distancia, proyeccion <= 0


def _caja_dudosa(lectura):
    caja = lectura.caja
    return lectura.caja_dudosa or (
        caja is not None and not all(map(math.isfinite, (caja.x, caja.y, caja.angulo)))
    )


def _validar_salida(lectura, ahora):
    if lectura is None:
        raise ViajeRechazado("No hay malla vigente del trípode.")
    if lectura.robot is None or not 0 <= ahora - lectura.instante <= EDAD_MAXIMA_S:
        raise ViajeRechazado("No hay una postura reciente del robot.")
    if not malla_vista.dentro_malla(lectura.calculada, lectura.robot):
        raise ViajeRechazado("El robot está fuera de la malla.")
    if not math.isfinite(lectura.robot.angulo):
        raise ViajeRechazado("Rumbo del robot inválido.")
    if _caja_dudosa(lectura) and not lectura.caja_recordada:
        raise ViajeRechazado(CAJA_DUDOSA)


def _destino(lectura, casilla):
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


class _Deposito:
    def __init__(self, caja):
        self.centro = _punto(caja)
        self.rumbo = caja.angulo + DESFASE_CAJA_GRADOS
        angulo = math.radians(self.rumbo)
        self.coseno, self.seno = math.cos(angulo), math.sin(angulo)
        self.espera = caja.x - ESPERA_CM * self.coseno, caja.y - ESPERA_CM * self.seno

    def profundidad(self, punto, centro=None):
        x, y = centro if centro is not None else self.centro
        return (punto[0] - x) * self.coseno + (punto[1] - y) * self.seno

    def en_acceso(self, robot):
        lateral = (robot.y - self.centro[1]) * self.coseno - (
            robot.x - self.centro[0]
        ) * self.seno
        return (
            abs(lateral) <= SEMIANCHO_ACCESO_CM
            and self.profundidad(_punto(robot)) <= LIMITE_HACIA_CAJA_CM
        )

    def vigilar_entrada(self, punto, objetivo, medido):
        if self.profundidad(objetivo, medido) > LIMITE_HACIA_CAJA_CM:
            raise _FinViaje(
                "Viaje cancelado. El objetivo está demasiado cerca de la caja."
            )
        if (
            self.profundidad(punto, objetivo) > LIMITE_ENTRADA_CM
            or self.profundidad(punto, medido) > LIMITE_HACIA_CAJA_CM
        ):
            raise _FinViaje("Viaje cancelado. Se sobrepasó el depósito.")


def _abandona_zona(inicio, fin, punto):
    return math.dist(inicio, punto) < SEPARACION_MINIMA_CM <= math.dist(fin, punto)


class _Ruta:
    def __init__(self, lectura):
        self.calculada = lectura.calculada
        self.inicio = _punto(lectura.robot)
        self.rumbo = lectura.robot.angulo
        self.deposito = _Deposito(lectura.caja) if lectura.caja else None
        self.obstaculos = dict(self.calculada.centros)
        if self.deposito:
            self.obstaculos[malla.ID_CAJA] = self.deposito.centro

    def cerca_de_caja(self, robot, limite=SEPARACION_MINIMA_CM):
        caja = self.obstaculos.get(malla.ID_CAJA)
        return caja is not None and _distancia(robot, caja) < limite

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
            separacion, se_aleja = _separacion(inicio, fin, punto)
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
            codo = _Tramo(CODO, punto, self.rumbo)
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

    def _salida(self, robot):
        if (
            not self.deposito
            or _distancia(robot, self.deposito.centro) >= SEPARACION_MINIMA_CM
        ):
            return []
        if not self.deposito.en_acceso(robot):
            return []
        salida = _Tramo(SALIDA, self.deposito.espera, self.rumbo)
        self.validar_tramo(self.inicio, salida)
        return [salida]

    def _al_deposito(self, robot):
        deposito = self.deposito
        entrada = _Tramo(ENTRADA, deposito.centro, deposito.rumbo)
        if entrada.colocado(robot):
            self.validar_tramo(self.inicio, entrada)
            return [entrada]
        aproximacion = self._salida(robot) or self._hasta(
            self.inicio, _Tramo(APROXIMACION, deposito.espera, self.rumbo)
        )
        giro = _Tramo(GIRO, deposito.espera, deposito.rumbo)
        self.validar_tramo(deposito.espera, giro)
        self.validar_tramo(deposito.espera, entrada)
        return [*aproximacion, giro, entrada]

    def planificar(self, robot, destino):
        if destino == DEPOSITO:
            return self._al_deposito(robot)
        try:
            centro = malla_vista.centro_casilla(self.calculada, destino)
        except ValueError as error:
            raise ViajeRechazado(str(error)) from error
        salida = self._salida(robot)
        inicio = salida[0].centro if salida else self.inicio
        return salida + self._hasta(inicio, _Tramo(MARCHA, centro, self.rumbo))


def _motivo_perdida(lectura, ahora):
    if lectura is None:
        return PERDIDA_MALLA
    if not 0 <= ahora - lectura.instante <= EDAD_MAXIMA_S:
        return IMAGEN_CONGELADA
    if lectura.robot is None:
        return PERDIDA_ROBOT
    return None


class _Viaje:
    def __init__(self, lectura, objetivo, ahora):
        _validar_salida(lectura, ahora)
        self.ruta = _Ruta(lectura)
        self.giro = objetivo if isinstance(objetivo, _GiroRelativo) else None
        self._planificar(lectura, objetivo)
        self.cajas_giro = deque(maxlen=LECTURAS_LLEGADA)
        self.anterior = lectura.robot
        self.ultima_valida = lectura.instante
        self.ultima_vista = lectura.instante
        self.saltos = 0
        self.alertas_caja = 0
        self.orden = PARADA
        self.marcha = 1.0
        self._iniciar_tramo(ahora)

    def _planificar(self, lectura, objetivo):
        if self.giro:
            if self.ruta.cerca_de_caja(lectura.robot):
                raise ViajeRechazado(
                    "Demasiado cerca del ArUco 4. Al girar podría golpear la caja."
                )
            self.destino = nombre_giro(self.giro.grados)
            self.casilla = None
            rumbo = self.ruta.rumbo + self.giro.grados
            self.tramos = [_Tramo(GIRO, self.ruta.inicio, rumbo)]
            return
        self.destino = _destino(lectura, objetivo)
        self.casilla = (
            malla_vista.casilla_de_postura(lectura.calculada, lectura.caja)
            if self.destino == DEPOSITO
            else self.destino
        )
        self.tramos = self.ruta.planificar(lectura.robot, self.destino)

    def _iniciar_tramo(self, ahora):
        self.tramo = self.tramos.pop(0)
        if self.tramo.nombre == ENTRADA and self.cajas_giro:
            # El desplazamiento de la caja sigue referido a la medida al salir.
            centro = tuple(fmean(eje) for eje in zip(*self.cajas_giro, strict=True))
            self.tramo = _Tramo(ENTRADA, centro, self.tramo.rumbo)
        self.inicio_tramo = _punto(self.anterior)
        self.progreso_desde = ahora
        self.pausa_desde = None
        self.pausa_acumulada = 0.0
        self.perdida = None
        self.distancia = self._distancia_pendiente()
        self.referencia = self.mejor = self._error_pendiente()
        self.llegadas = 0

    def _distancia_pendiente(self):
        return None if self.giro else _distancia(self.anterior, self.tramo.centro)

    def _error_giro(self):
        if self.giro:
            return self.giro.pendiente
        return _error_angular(self.anterior, self.tramo.rumbo)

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
        self.mejor = min(self.mejor, error)
        minimo = PROGRESO_MINIMO_CM
        if self.tramo.nombre == GIRO:
            minimo = PROGRESO_GIRO_GRADOS
            if self.giro and error > self.mejor + RETROCESO_GIRO_MAXIMO_GRADOS:
                raise _FinViaje("Giro cancelado. La base gira en sentido contrario.")
        elif error > self.mejor + RETROCESO_MAXIMO_CM:
            raise _FinViaje("Viaje cancelado. El robot se aleja del destino.")
        if error <= self.referencia - minimo:
            self.progreso_desde = ahora
            self.pausa_acumulada = 0.0
            self.referencia = error

    def _incorporar_caja(self, lectura):
        deposito = _Deposito(lectura.caja)
        inicio = _punto(lectura.robot or self.anterior)
        for tramo in (self.tramo, *self.tramos):
            separacion, _ = _separacion(inicio, tramo.centro, deposito.centro)
            if separacion < SEPARACION_MINIMA_CM:
                raise _FinViaje("Viaje cancelado. Apareció el ArUco 4 en el recorrido.")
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
                self.ruta.obstaculos[malla.ID_CAJA] = _punto(lectura.caja)
        elif self.destino == DEPOSITO and lectura.robot is not None:
            centro = self.ruta.obstaculos[malla.ID_CAJA]
            if _distancia(lectura.robot, centro) > ALCANCE_OCULTACION_CM:
                self.alertas_caja = 0
                return PERDIDA_CAJA
        self.alertas_caja = self.alertas_caja + 1 if alerta else 0
        if self.alertas_caja >= LECTURAS_ALERTA_CAJA:
            raise _FinViaje(f"Viaje cancelado. {alerta}")
        return alerta

    def _pausar(self, motivo, ahora):
        if self.pausa_desde is None:
            self.pausa_desde = ahora
        self.perdida = motivo
        self.llegadas = 0
        self.orden = PARADA

    def _vigilar_tramo(self, robot):
        if not self.giro:
            try:
                self.ruta.validar_tramo(_punto(robot), self.tramo, self.inicio_tramo)
            except ViajeRechazado as error:
                raise _FinViaje(f"Viaje cancelado. {error}") from error
        if self.tramo.nombre == GIRO:
            if self.ruta.cerca_de_caja(robot):
                raise _FinViaje("Viaje cancelado. Giro demasiado cerca del ArUco 4.")
            if _distancia(robot, self.inicio_tramo) > DERIVA_GIRO_MAXIMA_CM:
                raise _FinViaje("Viaje cancelado por deriva durante el giro.")
            if self.destino == DEPOSITO:
                self.cajas_giro.append(self.ruta.obstaculos[malla.ID_CAJA])
        if self.tramo.nombre == ENTRADA:
            self.ruta.deposito.vigilar_entrada(
                _punto(robot), self.tramo.centro, self.ruta.obstaculos[malla.ID_CAJA]
            )

    def _marcha_tramo(self):
        # Los márgenes junto a la caja están calculados para la velocidad normal.
        junto_a_caja = (
            self.destino == DEPOSITO
            or self.tramo.nombre == SALIDA
            or self.ruta.cerca_de_caja(self.anterior, SEPARACION_RAPIDA_CM)
        )
        return min(1.0, self.marcha) if junto_a_caja else self.marcha

    def _orden_tramo(self, robot):
        if self.tramo.nombre == GIRO:
            error = self._error_giro()
            if abs(error) <= TOLERANCIA_GIRO_GRADOS:
                return PARADA
            return 0.0, 0.0, _giro(error, self._marcha_tramo())
        rumbo = self.tramo.rumbo
        if self.tramo.nombre == ENTRADA:
            caja = self.ruta.obstaculos[malla.ID_CAJA]
            if min(self.distancia, _distancia(robot, caja)) < FIN_CORRECCION_CM:
                rumbo = robot.angulo
        elif self.tramo.nombre == SALIDA or self.ruta.cerca_de_caja(robot):
            rumbo = robot.angulo
        destino = _Tramo(self.tramo.nombre, self.tramo.centro, rumbo)
        return calcular_orden(robot, destino, self._marcha_tramo())

    def _avanzar_tramo(self, robot, ahora):
        orden = self._orden_tramo(robot)
        llegado = orden == PARADA
        if self.tramo.nombre == ENTRADA:
            llegado = self.tramo.colocado(robot)
        self.llegadas = self.llegadas + 1 if llegado else 0
        if self.llegadas >= LECTURAS_LLEGADA:
            if not self.tramos:
                raise _FinViaje(
                    "Giro completado." if self.giro else "Destino alcanzado."
                )
            self._iniciar_tramo(ahora)
            return PARADA
        self._comprobar_progreso(ahora)
        return orden

    def _rechazar_salto(self, tipo):
        self.llegadas = 0
        self.saltos += 1
        if self.saltos >= SALTOS_CONSECUTIVOS:
            raise _FinViaje(f"Viaje cancelado por saltos de {tipo}.")
        return PARADA

    def _nueva_lectura(self, lectura, ahora):
        robot = lectura.robot
        if not malla_vista.dentro_malla(self.ruta.calculada, robot):
            raise _FinViaje("Viaje cancelado. El robot salió de la malla.")
        if not math.isfinite(robot.angulo):
            raise _FinViaje("Viaje cancelado por rumbo inválido.")
        if _distancia(self.anterior, (robot.x, robot.y)) > SALTO_MAXIMO_CM:
            return self._rechazar_salto("posición")
        if self.giro:
            incremento = _error_angular(self.anterior, robot.angulo)
            intervalo = lectura.instante - self.ultima_valida
            if not self.giro.aceptar_incremento(incremento, intervalo):
                return self._rechazar_salto("rumbo")
        self.saltos = 0
        self.anterior = robot
        self.ultima_valida = lectura.instante
        self._vigilar_tramo(robot)
        if self.giro and self.giro.origen is None:
            return PARADA
        self.distancia = self._distancia_pendiente()
        return self._avanzar_tramo(robot, ahora)

    def actualizar(self, lectura, ahora):
        if lectura is not None and lectura.calculada is not self.ruta.calculada:
            raise _FinViaje("Viaje cancelado. Cambió la malla.")
        motivo = _motivo_perdida(lectura, ahora)
        if ahora - self.ultima_valida >= PERDIDA_MAXIMA_S:
            raise _FinViaje(
                f"Viaje cancelado. {motivo or self.perdida or PERDIDA_ROBOT}"
            )
        if ahora - self.progreso_desde >= PLAZO_PROGRESO_S + self._pausa_total(ahora):
            raise _FinViaje("Viaje cancelado por falta de progreso.")
        nueva = lectura is not None and lectura.instante > self.ultima_vista
        if nueva and motivo != IMAGEN_CONGELADA:
            self.ultima_vista = lectura.instante
            motivo = self._vigilar_caja(lectura) or motivo
        if motivo:
            self._pausar(motivo, ahora)
        elif nueva:
            self.orden = self._nueva_lectura(lectura, ahora)
        return self.orden


# --- API pública ---


def nombre_giro(grados: int) -> str:
    sentido = "izquierda" if grados > 0 else "derecha"
    return f"Girar {abs(grados)}° a la {sentido}"


def calcular_orden(robot, tramo, marcha=1.0):
    centro = tramo.centro
    distancia = _distancia(robot, centro)
    if distancia <= RADIO_LLEGADA_CM:
        return PARADA
    factor = min(GANANCIA_POR_CM, VELOCIDAD_MAXIMA * marcha / distancia)
    error_x, error_y = centro[0] - robot.x, centro[1] - robot.y
    angulo = math.radians(robot.angulo)
    avance = error_x * math.cos(angulo) + error_y * math.sin(angulo)
    lateral = -error_x * math.sin(angulo) + error_y * math.cos(angulo)
    return (
        avance * factor,
        lateral * factor,
        _giro(_error_angular(robot, tramo.rumbo), marcha),
    )


class Navegacion:
    def __init__(self, motor, tripode, reloj=time.monotonic):
        self._motor = motor
        self._tripode = tripode
        self._reloj = reloj
        self._cerrojo = threading.Lock()
        self._viaje = None
        self._destino = None
        self._distancia = None
        self._mensaje = ""
        self._velocidad = VELOCIDAD_BASE_CM_S

    def _finalizar(self, mensaje):
        self._viaje = None
        self._mensaje = mensaje
        try:
            self._motor.mover_base(*PARADA)
        except Exception as error:  # noqa: BLE001
            self._mensaje += f" No se pudo enviar la parada: {error}"

    def _paso(self, viaje):
        try:
            lectura = self._tripode.lectura_navegacion()
            with self._cerrojo:
                if self._viaje is not viaje:
                    return False
                viaje.marcha = self._velocidad / VELOCIDAD_BASE_CM_S
                orden = viaje.actualizar(lectura, self._reloj())
                self._motor.mover_base(*orden)
                self._distancia = viaje.distancia
                self._mensaje = (
                    f"{viaje.perdida} En espera."
                    if viaje.perdida
                    else viaje.tramo.nombre
                )
                return True
        except _FinViaje as fin:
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

    def _iniciar(self, objetivo, version_malla=None):
        with self._cerrojo:
            if self._viaje is not None:
                raise ViajeRechazado(
                    "Hay un viaje en curso. Pulsa Parar antes de iniciar otro."
                )
            if self._tripode is None:
                raise ViajeRechazado("Trípode no disponible.")
            if self._motor.estado()["fase"] != "listo":
                raise ViajeRechazado("La base solo se mueve en fase listo.")
            lectura = self._tripode.lectura_navegacion()
            if version_malla is not None and (
                lectura is None or lectura.version_malla != version_malla
            ):
                raise ViajeRechazado("Cambió la malla. Vuelve a elegir la casilla.")
            viaje = _Viaje(lectura, objetivo, self._reloj())
            self._motor.mover_base(*PARADA)
            self._viaje = viaje
            self._destino = viaje.destino
            self._mensaje = viaje.tramo.nombre
            self._distancia = viaje.distancia
            try:
                self._lanzar(viaje)
            except Exception as error:
                self._finalizar(f"No se pudo iniciar el viaje: {error}")
                raise ViajeRechazado(self._mensaje) from error

    def ir(self, casilla, version_malla=None):
        self._iniciar(casilla, version_malla)

    def girar(self, grados: int) -> None:
        self._iniciar(_GiroRelativo(grados))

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

    def fijar_velocidad(self, centimetros_s: int) -> None:
        if not VELOCIDAD_LENTA_CM_S <= centimetros_s <= VELOCIDAD_RAPIDA_CM_S:
            raise ViajeRechazado(
                f"La velocidad debe ser de {VELOCIDAD_LENTA_CM_S} a "
                f"{VELOCIDAD_RAPIDA_CM_S} cm/s."
            )
        with self._cerrojo:
            self._velocidad = centimetros_s

    def estado(self):
        with self._cerrojo:
            return {
                "activo": self._viaje is not None,
                "destino": self._destino,
                "casilla": self._viaje.casilla if self._viaje else None,
                "distancia_cm": self._distancia,
                "mensaje": self._mensaje,
                "velocidad_maxima_cm_s": self._velocidad,
            }
