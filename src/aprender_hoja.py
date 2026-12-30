"""Aprende la forma real de la hoja del ArUco 10 girando despacio desde la app."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

import hoja_robot
import malla
from navegacion import VELOCIDAD_LENTA_CM_S, VELOCIDAD_RAPIDA_CM_S
from viaje import EDAD_MAXIMA_S, ViajeRechazado

# --- Constantes ---

VELOCIDAD_APRENDIZAJE_CM_S = VELOCIDAD_LENTA_CM_S
GRADOS_PASO_GIRO = 120
PASOS_GIRO_VUELTA = 3
TOTAL_PASOS_GIRO = PASOS_GIRO_VUELTA * 2
INDICE_PRIMER_GIRO = 2

EDAD_IMAGEN_MAXIMA_S = EDAD_MAXIMA_S
PERIODO_MUESTREO_S = 0.05
ESPERA_CIERRE_HILO_S = 2.0
LIMITE_LECTURAS_MEMORIA = 2000

MEJORA_MINIMA_PX = 0.25
FACTOR_MEJORA_MAXIMO = 0.8
FORMA_PLANA = hoja_robot.FormaHoja(
    (hoja_robot.ALTURA_INICIAL_CM,) * hoja_robot.CANTIDAD_ESQUINAS
)

FASES_MOTOR_PERMITIDAS = ("pausado", "listo")
BRAZO_MOVIENDO = "autonomo"
MENSAJES_GIRO_COMPLETADO = ("Hecho.", "Giro completado.")
PALABRAS_PARADA = ("detenido", "pausa", "operador", "cancelado por control manual")

PROGRESO_INICIO = 0
PROGRESO_FIN_GIRO = 90
PROGRESO_CALCULANDO = 95
PROGRESO_COMPLETADO = 100

AVISO_PARADO = (
    "Aprendizaje detenido. No se ha guardado ningún cambio. "
    "Pulsa el botón cuando quieras volver a intentarlo."
)
AVISO_GIRANDO = "Girando despacio para ver el ArUco 10 desde todos los lados…"
AVISO_DESHACIENDO = "Deshaciendo la vuelta para desenroscar los cables…"
AVISO_CALCULANDO = "Calculando la forma de la hoja del robot…"
AVISO_COMPLETADO = (
    "Hoja del robot aprendida y guardada. Ya se está usando sin reiniciar la app."
)


# --- Tipos ---


class AprendizajeRechazado(ViajeRechazado):
    """El entorno no cumple las condiciones de seguridad para empezar."""


@dataclass(frozen=True)
class VistaRobot:
    """Lectura reciente del ArUco 10 en la cámara del trípode."""

    instante: float
    calculada: malla.Malla
    esquinas: Any
    postura: malla.Postura | None = None


@dataclass(frozen=True)
class EntornoHoja:
    """Puertas mínimas de la app para girar con seguridad y leer el trípode."""

    estado_motor: Callable[[], dict[str, Any]]
    estado_navegacion: Callable[[], dict[str, Any]]
    ejecutar_pasos: Callable[[list[dict[str, Any]]], None]
    parar_giro: Callable[[str], None]
    leer_vista: Callable[[], VistaRobot | None]
    velocidad_actual: Callable[[], dict[str, float] | None] | None = None
    restaurar_velocidad: Callable[[int], None] | None = None


@dataclass(frozen=True)
class _EstadoInterno:
    activo: bool = False
    fase: str = "inactivo"
    progreso: int = PROGRESO_INICIO
    vistas: int = 0
    aviso: str = ""
    guardada: bool = False


# --- Internas ---


def _es_velocidad_valida(velocidad: Any) -> bool:
    return (
        type(velocidad) is int
        and VELOCIDAD_LENTA_CM_S <= velocidad <= VELOCIDAD_RAPIDA_CM_S
    )


def _robot_en_movimiento(velocidad: dict[str, float] | None) -> bool:
    if not isinstance(velocidad, dict):
        return False
    lineal = float(velocidad.get("cm_s") or 0.0)
    angular = float(velocidad.get("grados_s") or 0.0)
    return (
        not math.isfinite(lineal)
        or not math.isfinite(angular)
        or lineal > 0.0
        or angular > 0.0
    )


def _exigir_motor_listo(estado_motor: dict[str, Any]) -> None:
    fase = estado_motor.get("fase")
    if fase not in FASES_MOTOR_PERMITIDAS:
        raise AprendizajeRechazado(
            f"No se puede aprender la hoja en fase {fase}. "
            "Deja el robot quieto y vuelve a intentarlo."
        )
    if (estado_motor.get("reconexion") or {}).get("en_curso"):
        raise AprendizajeRechazado(
            "Hay una reconexión en curso. Espera a que termine y vuelve a intentarlo."
        )
    if estado_motor.get("espera_wifi") is not None:
        raise AprendizajeRechazado(
            "La conexión con el robot es inestable. Espera a que se recupere y vuelve a intentarlo."
        )


def _exigir_brazo_plegado(estado_motor: dict[str, Any]) -> None:
    if estado_motor.get("brazo") == BRAZO_MOVIENDO:
        raise AprendizajeRechazado(
            "El brazo se está moviendo. Espera a que termine o pulsa Parar y vuelve a intentarlo."
        )
    if estado_motor.get("necesita_reposo"):
        raise AprendizajeRechazado(
            "El brazo no está plegado. Pulsa «Llevar a reposo» y vuelve a intentarlo."
        )


def _exigir_robot_quieto(
    estado_motor: dict[str, Any],
    estado_navegacion: dict[str, Any],
    velocidad: dict[str, float] | None,
) -> None:
    if estado_navegacion.get("activo"):
        raise AprendizajeRechazado(
            "El robot ya está en marcha. Espera a que termine o pulsa Parar antes de empezar."
        )
    _exigir_motor_listo(estado_motor)
    _exigir_brazo_plegado(estado_motor)
    if _robot_en_movimiento(velocidad):
        raise AprendizajeRechazado(
            "El robot se está moviendo. Espera a que se quede quieto y vuelve a intentarlo."
        )


def _vista_reciente_creible(vista: VistaRobot | None, ahora: float) -> bool:
    if vista is None or vista.calculada is None or vista.esquinas is None:
        return False
    if not 0.0 <= ahora - vista.instante <= EDAD_IMAGEN_MAXIMA_S:
        return False
    return hoja_robot.es_creible_hoja(vista.calculada, vista.esquinas)


def _exigir_vista_reciente(vista: VistaRobot | None, ahora: float) -> VistaRobot:
    if vista is None or vista.calculada is None:
        raise AprendizajeRechazado(
            "No hay imagen del trípode con la malla visible. "
            "Comprueba la cámara del trípode y vuelve a intentarlo."
        )
    if not 0.0 <= ahora - vista.instante <= EDAD_IMAGEN_MAXIMA_S:
        raise AprendizajeRechazado(
            "No hay una imagen reciente del trípode. "
            "Comprueba que la cámara siga activa y vuelve a intentarlo."
        )
    if vista.esquinas is None or not hoja_robot.es_creible_hoja(
        vista.calculada, vista.esquinas
    ):
        raise AprendizajeRechazado(
            "No se ve bien el ArUco 10 del robot. "
            "Gíralo un poco hasta que se vea entero y vuelve a intentarlo."
        )
    return vista


def _seleccionar_lecturas(lecturas: list) -> list:
    total = len(lecturas)
    if total <= hoja_robot.MUESTRAS_VIDEO_MAXIMAS:
        return list(lecturas)
    indices = np.linspace(0, total - 1, hoja_robot.MUESTRAS_VIDEO_MAXIMAS, dtype=int)
    return [lecturas[int(indice)] for indice in indices]


def _mejora_clara(error_actual: float, error_nuevo: float) -> bool:
    reduccion = error_actual - error_nuevo
    return (
        reduccion >= MEJORA_MINIMA_PX
        and error_nuevo <= error_actual * FACTOR_MEJORA_MAXIMO
    )


def _mensaje_sin_mejora(error_actual: float, error_nuevo: float) -> str:
    return (
        "No se guarda la hoja nueva: la hoja guardada ya encaja de forma parecida "
        f"({error_actual:.2f} px frente a {error_nuevo:.2f} px). "
        "Se mantiene la anterior; si el ArUco se dobló, revisa que se vea bien y repite la vuelta."
    )


def _mensaje_no_aprendible(error: Exception) -> str:
    return (
        f"No se ha guardado la hoja: {error} "
        "Comprueba que el trípode vea bien el ArUco 10 durante toda la vuelta y vuelve a intentarlo."
    )


def _mensaje_interrupcion(mensaje_navegacion: str) -> tuple[str, str]:
    minusculas = mensaje_navegacion.lower()
    es_parada = any(palabra in minusculas for palabra in PALABRAS_PARADA)
    fase = "detenido" if es_parada else "error"
    detalle = mensaje_navegacion.strip() or "El giro se ha interrumpido."
    aviso = (
        f"No se ha guardado ningún cambio: {detalle} "
        "Deja el robot quieto y pulsa el botón cuando quieras repetirlo."
    )
    return fase, aviso


def _fase_y_progreso_giro(paso_actual: int) -> tuple[str, int, str]:
    indice = max(0, min(TOTAL_PASOS_GIRO - 1, paso_actual - INDICE_PRIMER_GIRO))
    progreso = round((indice / TOTAL_PASOS_GIRO) * PROGRESO_FIN_GIRO)
    if indice < PASOS_GIRO_VUELTA:
        return "girando", progreso, AVISO_GIRANDO
    return "deshaciendo", progreso, AVISO_DESHACIENDO


def _estado_final(fase: str, aviso: str, vistas: int) -> _EstadoInterno:
    progreso = (
        PROGRESO_COMPLETADO
        if fase in ("completado", "sin_cambios")
        else PROGRESO_INICIO
    )
    return _EstadoInterno(
        activo=False,
        fase=fase,
        progreso=progreso,
        vistas=vistas,
        aviso=aviso,
        guardada=fase == "completado",
    )


def _diccionario_estado(estado: _EstadoInterno) -> dict[str, Any]:
    return {
        "activo": estado.activo,
        "fase": estado.fase,
        "progreso": estado.progreso,
        "vistas": estado.vistas,
        "aviso": estado.aviso,
        "guardada": estado.guardada,
    }


# --- API pública ---


def construir_plan_vuelta(velocidad_final: int | None = None) -> list[dict[str, Any]]:
    """Plan de una sola vuelta despacio y su deshecho usando las órdenes estándar de giro."""
    ida = [{"accion": "girar", "grados": GRADOS_PASO_GIRO}] * PASOS_GIRO_VUELTA
    vuelta = [{"accion": "girar", "grados": -GRADOS_PASO_GIRO}] * PASOS_GIRO_VUELTA
    pasos: list[dict[str, Any]] = [
        {"accion": "velocidad", "cm_s": VELOCIDAD_APRENDIZAJE_CM_S},
        *ida,
        *vuelta,
    ]
    if _es_velocidad_valida(velocidad_final):
        pasos.append({"accion": "velocidad", "cm_s": velocidad_final})
    return pasos


def evaluar_aprendizaje(
    lecturas: list,
    forma_actual: hoja_robot.FormaHoja | None = None,
) -> tuple[hoja_robot.ResultadoAprendizaje | None, str]:
    """Acepta la hoja nueva si mejora con claridad; la primera vez, si no, la plana."""
    seleccionadas = _seleccionar_lecturas(lecturas)
    resultado = hoja_robot.aprender(seleccionadas)
    referencia = forma_actual if forma_actual is not None else FORMA_PLANA
    error_actual = hoja_robot.evaluar_validacion(seleccionadas, referencia)
    if error_actual is not None and not _mejora_clara(
        error_actual, resultado.error_validacion
    ):
        if forma_actual is None:
            plana = replace(resultado, forma=FORMA_PLANA, error_validacion=error_actual)
            return plana, AVISO_COMPLETADO
        aviso = _mensaje_sin_mejora(error_actual, resultado.error_validacion)
        return None, aviso
    return resultado, AVISO_COMPLETADO


class AprendizajeHoja:
    """Coordina la vuelta despacio, recoge vistas del trípode y guarda la hoja si mejora."""

    def __init__(
        self,
        entorno: EntornoHoja,
        ruta: Path = hoja_robot.RUTA_HOJA_ROBOT,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        self._entorno = entorno
        self._ruta = Path(ruta)
        self._reloj = reloj
        self._cerrojo = threading.Lock()
        self._evento_parar = threading.Event()
        self._cancelado = False
        self._velocidad_previa: int | None = None
        self._hilo: threading.Thread | None = None
        self._estado = _EstadoInterno()

    def estado(self) -> dict[str, Any]:
        with self._cerrojo:
            return _diccionario_estado(self._estado)

    def empezar(self) -> None:
        """Arranca solo por pulsación tras comprobar seguridad, brazo plegado e imagen reciente."""
        with self._cerrojo:
            if self._estado.activo:
                raise AprendizajeRechazado(
                    "Ya se está aprendiendo la hoja del robot. Espera a que acabe o pulsa Parar."
                )
            vista_inicial, velocidad_previa = self._validar_inicio()
            plan = construir_plan_vuelta(velocidad_previa)
            self._lanzar_giro(plan)
            self._activar_sesion(vista_inicial, velocidad_previa)

    def parar(self, motivo: str = AVISO_PARADO) -> None:
        """Detiene el giro de inmediato y descarta cualquier guardado en curso."""
        with self._cerrojo:
            hilo = self._hilo
            estaba_activo = self._estado.activo
            self._cancelado = True
            self._evento_parar.set()
            if estaba_activo:
                self._estado = _EstadoInterno(
                    activo=False,
                    fase="detenido",
                    progreso=PROGRESO_INICIO,
                    vistas=self._estado.vistas,
                    aviso=motivo,
                    guardada=False,
                )
        if estaba_activo:
            self._detener_giro_seguro(motivo)
        if hilo is not None and hilo is not threading.current_thread():
            hilo.join(timeout=ESPERA_CIERRE_HILO_S)
        if estaba_activo:
            self._restaurar_velocidad_segura()

    def _validar_inicio(self) -> tuple[VistaRobot, int | None]:
        estado_motor = self._entorno.estado_motor()
        estado_navegacion = self._entorno.estado_navegacion()
        velocidad = (
            self._entorno.velocidad_actual() if self._entorno.velocidad_actual else None
        )
        _exigir_robot_quieto(estado_motor, estado_navegacion, velocidad)
        vista = _exigir_vista_reciente(self._entorno.leer_vista(), self._reloj())
        velocidad_previa = estado_navegacion.get("velocidad_maxima_cm_s")
        return vista, velocidad_previa if _es_velocidad_valida(
            velocidad_previa
        ) else None

    def _lanzar_giro(self, plan: list[dict[str, Any]]) -> None:
        try:
            self._entorno.ejecutar_pasos(plan)
        except AprendizajeRechazado:
            raise
        except Exception as error:
            raise AprendizajeRechazado(str(error)) from error

    def _activar_sesion(
        self, vista_inicial: VistaRobot, velocidad_previa: int | None
    ) -> None:
        self._cancelado = False
        self._evento_parar.clear()
        self._velocidad_previa = velocidad_previa
        self._estado = _EstadoInterno(
            activo=True,
            fase="girando",
            progreso=PROGRESO_INICIO,
            vistas=1,
            aviso=AVISO_GIRANDO,
            guardada=False,
        )
        lecturas = [(vista_inicial.calculada, vista_inicial.esquinas)]
        hilo = threading.Thread(
            target=self._vigilar,
            args=(lecturas, vista_inicial.instante),
            name="aprender-hoja",
            daemon=True,
        )
        self._hilo = hilo
        hilo.start()

    def _detener_giro_seguro(self, motivo: str) -> None:
        with suppress(Exception):
            self._entorno.parar_giro(motivo)

    def _restaurar_velocidad_segura(self) -> None:
        velocidad = self._velocidad_previa
        self._velocidad_previa = None
        if velocidad is None or self._entorno.restaurar_velocidad is None:
            return
        with suppress(Exception):
            self._entorno.restaurar_velocidad(velocidad)

    def _leer_vista_segura(self) -> VistaRobot | None:
        with suppress(Exception):
            return self._entorno.leer_vista()
        return None

    def _recoger_vista(self, lecturas: list, ultimo_instante: float) -> float:
        vista = self._leer_vista_segura()
        if vista is None or vista.instante <= ultimo_instante:
            return ultimo_instante
        if not _vista_reciente_creible(vista, self._reloj()):
            return ultimo_instante
        if len(lecturas) < LIMITE_LECTURAS_MEMORIA:
            lecturas.append((vista.calculada, vista.esquinas))
        return vista.instante

    def _actualizar_progreso(
        self, estado_navegacion: dict[str, Any], total_vistas: int
    ) -> None:
        paso = int(estado_navegacion.get("paso") or 0)
        fase, progreso, aviso = _fase_y_progreso_giro(paso)
        with self._cerrojo:
            if self._cancelado or not self._estado.activo:
                return
            self._estado = _EstadoInterno(
                activo=True,
                fase=fase,
                progreso=progreso,
                vistas=total_vistas,
                aviso=aviso,
                guardada=False,
            )

    def _esperar_fin_giro(self, lecturas: list, ultimo_instante: float) -> str | None:
        while not self._evento_parar.is_set():
            ultimo_instante = self._recoger_vista(lecturas, ultimo_instante)
            estado_navegacion = self._entorno.estado_navegacion()
            if not estado_navegacion.get("activo"):
                self._recoger_vista(lecturas, ultimo_instante)
                return str(estado_navegacion.get("mensaje") or "")
            self._actualizar_progreso(estado_navegacion, len(lecturas))
            self._evento_parar.wait(PERIODO_MUESTREO_S)
        return None

    def _guardar_si_sigue_activo(
        self, forma: hoja_robot.FormaHoja, total_vistas: int
    ) -> None:
        with self._cerrojo:
            if self._cancelado:
                return
            hoja_robot.guardar(forma, self._ruta)
            self._estado = _EstadoInterno(
                activo=False,
                fase="completado",
                progreso=PROGRESO_COMPLETADO,
                vistas=total_vistas,
                aviso=AVISO_COMPLETADO,
                guardada=True,
            )

    def _fijar_estado_si_activo(self, nuevo_estado: _EstadoInterno) -> None:
        with self._cerrojo:
            if self._cancelado:
                return
            self._estado = nuevo_estado

    def _procesar_lecturas(self, lecturas: list) -> None:
        total_vistas = len(lecturas)
        self._fijar_estado_si_activo(
            _EstadoInterno(
                True, "calculando", PROGRESO_CALCULANDO, total_vistas, AVISO_CALCULANDO
            )
        )
        forma_actual = hoja_robot.cargar_si_existe(self._ruta)
        try:
            resultado, aviso = evaluar_aprendizaje(lecturas, forma_actual)
        except hoja_robot.HojaNoAprendible as error:
            self._fijar_estado_si_activo(
                _estado_final("error", _mensaje_no_aprendible(error), total_vistas)
            )
            return
        if resultado is None:
            self._fijar_estado_si_activo(
                _estado_final("sin_cambios", aviso, total_vistas)
            )
            return
        self._intentar_guardar(resultado.forma, total_vistas)

    def _intentar_guardar(self, forma: hoja_robot.FormaHoja, total_vistas: int) -> None:
        try:
            self._guardar_si_sigue_activo(forma, total_vistas)
        except OSError as error:
            aviso = (
                f"No se pudo guardar la hoja del robot ({error}). "
                "Revisa permisos y espacio y vuelve a intentarlo."
            )
            self._fijar_estado_si_activo(_estado_final("error", aviso, total_vistas))

    def _vigilar(self, lecturas: list, ultimo_instante: float) -> None:
        try:
            mensaje = self._esperar_fin_giro(lecturas, ultimo_instante)
            if mensaje is None or self._cancelado:
                return
            if mensaje not in MENSAJES_GIRO_COMPLETADO:
                self._restaurar_velocidad_segura()
                fase, aviso = _mensaje_interrupcion(mensaje)
                self._fijar_estado_si_activo(_estado_final(fase, aviso, len(lecturas)))
                return
            self._velocidad_previa = None
            self._procesar_lecturas(lecturas)
        except Exception as error:  # noqa: BLE001
            self._restaurar_velocidad_segura()
            aviso = (
                f"Se interrumpió el aprendizaje de la hoja ({error}). "
                "No se ha guardado nada; revisa el robot y vuelve a intentarlo."
            )
            self._fijar_estado_si_activo(_estado_final("error", aviso, len(lecturas)))
