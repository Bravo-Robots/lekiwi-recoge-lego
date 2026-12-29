from __future__ import annotations

import argparse
import io
import math
import sys
import threading
import time
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

import malla
import malla_vista
from grabacion_servidor import (
    COLORES,
    PUERTO_DEFECTO,
    TAMANOS,
    ConfiguracionServidor,
    FichaEpisodioLocal,
    arrancar_servidor,
)
from tripode import Tripode

# --- Constantes ---

LADO_REFERENCIA = 48
RADIO_PIEZA = 32
RECORRIDO_PIEZA = 240
COLOR_PIEZA = (220, 100, 25)
FONDO_SUELO = 225
ANCHO_IMAGEN = 640
ALTO_IMAGEN = 480
CALIDAD_JPEG = 75
INTERVALO_HILO_SEGUNDOS = 0.05
CADUCIDAD_BASE_SEGUNDOS = 0.2
DURACION_MINIMA_SEGUNDOS = 1.0
DURACION_GUARDADO_SEGUNDOS = 0.35
DURACION_GESTO_SEGUNDOS = 15.0
SIN_GESTO = "Todavía no sé soltar la pieza. Enséñame el gesto con el leader."

FASES_INICIALES = ("pausado", "listo", "grabando", "revision", "error")
CONTEO_DEMO_INICIAL = {
    "2x2": {
        "azul": 4,
        "amarillo": 3,
        "naranja": 2,
        "verde": 1,
        "morado": 0,
        "blanco": 2,
    },
    "2x4": {
        "azul": 2,
        "amarillo": 2,
        "naranja": 1,
        "verde": 0,
        "morado": 1,
        "blanco": 0,
    },
    "2x6": {
        "azul": 1,
        "amarillo": 0,
        "naranja": 1,
        "verde": 2,
        "morado": 0,
        "blanco": 1,
    },
}


# --- Tipos ---


class OrdenNoPermitida(Exception):
    pass


# --- Internas ---


class _CamaraSimulada:
    def __init__(self):
        self._suelo = np.full(
            (malla.ALTO_IMAGEN, malla.ANCHO_IMAGEN, 3), FONDO_SUELO, np.uint8
        )
        calculada = malla.cargar(malla_vista.RUTA_MALLA)
        diccionario = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        for identificador, centro in calculada.centros.items():
            pixel = calculada.a_pixel([*centro, 0])[0]
            x, y = np.round(pixel).astype(int) - LADO_REFERENCIA // 2
            cuadro = self._suelo[y : y + LADO_REFERENCIA, x : x + LADO_REFERENCIA]
            if cuadro.shape[:2] == (LADO_REFERENCIA, LADO_REFERENCIA):
                marcador = cv2.aruco.generateImageMarker(
                    diccionario, identificador, LADO_REFERENCIA
                )
                cuadro[:] = marcador[:, :, None]

    def read(self):
        imagen = self._suelo.copy()
        x = malla.ANCHO_IMAGEN // 2 + int(math.sin(time.monotonic()) * RECORRIDO_PIEZA)
        y = malla.ALTO_IMAGEN // 2
        imagen[y - RADIO_PIEZA : y + RADIO_PIEZA, x - RADIO_PIEZA : x + RADIO_PIEZA] = (
            COLOR_PIEZA
        )
        return True, imagen


@contextmanager
def _camara_simulada():
    yield _CamaraSimulada()


def _dibujar_fotograma(camara: str, contador: int, fase: str) -> bytes:
    fondo = (18, 32, 48) if camara == "front" else (28, 24, 46)
    imagen = Image.new("RGB", (ANCHO_IMAGEN, ALTO_IMAGEN), fondo)
    dibujo = ImageDraw.Draw(imagen)
    centro_x = ANCHO_IMAGEN // 2
    centro_y = ALTO_IMAGEN // 2
    desplazamiento = int(math.sin(contador * 0.12) * 110)
    color_pieza = (56, 189, 248) if camara == "front" else (250, 204, 21)
    dibujo.rectangle(
        (20, 20, ANCHO_IMAGEN - 20, ALTO_IMAGEN - 20), outline=(71, 85, 105), width=2
    )
    dibujo.line(
        (centro_x - 30, centro_y, centro_x + 30, centro_y),
        fill=(148, 163, 184),
        width=2,
    )
    dibujo.line(
        (centro_x, centro_y - 30, centro_x, centro_y + 30),
        fill=(148, 163, 184),
        width=2,
    )
    dibujo.rounded_rectangle(
        (
            centro_x + desplazamiento - 45,
            centro_y - 32,
            centro_x + desplazamiento + 45,
            centro_y + 32,
        ),
        radius=8,
        fill=color_pieza,
        outline=(248, 250, 252),
        width=3,
    )
    etiqueta = f"SIMULACION {camara.upper()} | fase: {fase} | fotograma #{contador}"
    dibujo.text((34, ALTO_IMAGEN - 44), etiqueta, fill=(226, 232, 240))
    salida = io.BytesIO()
    imagen.save(salida, format="JPEG", quality=CALIDAD_JPEG)
    return salida.getvalue()


def _conteo_inicial() -> dict[str, dict[str, int]]:
    conteo = deepcopy(CONTEO_DEMO_INICIAL)
    for tamano in TAMANOS:
        conteo.setdefault(tamano, {})
        for color in COLORES:
            conteo[tamano].setdefault(color, 0)
    return conteo


def _total_conteo(conteo: dict[str, dict[str, int]]) -> int:
    return sum(sum(colores.values()) for colores in conteo.values())


# --- API pública ---


class MotorGrabacionFalso:
    def __init__(self, fase_inicial: str = "pausado") -> None:
        self._bloqueo = threading.Lock()
        self._evento_parada = threading.Event()
        self._hilo: threading.Thread | None = None
        self._fase = fase_inicial
        self._mensaje = self._mensaje_por_fase(fase_inicial)
        self._conteo = _conteo_inicial()
        self._ficha_actual = FichaEpisodioLocal(
            tamano="2x4", color="verde", lugar="malla"
        )
        self._inicio_episodio = time.monotonic() - (
            6.4 if fase_inicial == "grabando" else 0.0
        )
        self._segundos_episodio = 8.7 if fase_inicial == "revision" else 0.0
        self._fotogramas_episodio = 261 if fase_inicial == "revision" else 0
        self._ultimo_episodio = self._ultimo_episodio_inicial(fase_inicial)
        self._velocidad_base = (0.0, 0.0, 0.0)
        self._marca_base = 0.0
        self._brazo = "leader"
        self._contador_fotogramas = 0
        self._fotogramas: dict[str, bytes | None] = {"front": None, "wrist": None}
        self._iniciado = False
        self._cerrado = False

    def _mensaje_por_fase(self, fase: str) -> str:
        if fase == "error":
            return "Sin respuesta de la cámara frontal durante más de 2 segundos."
        if fase == "pausado":
            return "Modo demo sin robot físico."
        return ""

    def _ultimo_episodio_inicial(self, fase: str) -> dict[str, Any]:
        fps_demo = 26.4 if fase == "revision" else 29.8
        repetidos_demo = 6.2 if fase == "revision" else 1.4
        return {
            "indice": _total_conteo(self._conteo) - 1,
            "tamano": "2x2",
            "color": "azul",
            "lugar": "malla",
            "segundos": 9.4,
            "fps_real": fps_demo,
            "fotogramas_repetidos_pct": repetidos_demo,
        }

    def iniciar(self) -> None:
        with self._bloqueo:
            if self._iniciado:
                return
            self._iniciado = True
            self._evento_parada.clear()
            self._fotogramas["front"] = _dibujar_fotograma("front", 1, self._fase)
            self._fotogramas["wrist"] = _dibujar_fotograma("wrist", 1, self._fase)
        self._hilo = threading.Thread(target=self._bucle_simulacion, daemon=True)
        self._hilo.start()

    def cerrar(self) -> None:
        self._evento_parada.set()
        if self._hilo is not None and self._hilo.is_alive():
            self._hilo.join(timeout=1.0)
        with self._bloqueo:
            self._cerrado = True
            self._velocidad_base = (0.0, 0.0, 0.0)

    def _bucle_simulacion(self) -> None:
        while not self._evento_parada.is_set():
            self._actualizar_paso()
            self._evento_parada.wait(INTERVALO_HILO_SEGUNDOS)

    def _actualizar_paso(self) -> None:
        with self._bloqueo:
            self._contador_fotogramas += 1
            ahora = time.monotonic()
            if self._fase == "grabando":
                self._segundos_episodio = ahora - self._inicio_episodio
                self._fotogramas_episodio = int(self._segundos_episodio * 30)
            if ahora - self._marca_base > CADUCIDAD_BASE_SEGUNDOS:
                self._velocidad_base = (0.0, 0.0, 0.0)
            contador = self._contador_fotogramas
            fase = self._fase
        frontal = _dibujar_fotograma("front", contador, fase)
        muneca = _dibujar_fotograma("wrist", contador, fase)
        with self._bloqueo:
            self._fotogramas["front"] = frontal
            self._fotogramas["wrist"] = muneca

    def estado(self) -> dict[str, Any]:
        with self._bloqueo:
            return {
                "fase": self._fase,
                "brazo": self._brazo,
                "ficha_activa": asdict(self._ficha_actual)
                if self._fase in ("grabando", "revision", "guardando")
                else None,
                "mensaje": self._mensaje,
                "segundos_episodio": round(self._segundos_episodio, 2),
                "fotogramas_episodio": self._fotogramas_episodio,
                "fps_real": 29.8,
                "fotogramas_repetidos_pct": 1.1,
                "antiguedad_imagen_ms": 18,
                "diferencia_maxima_grados": 7.4 if self._fase == "pausado" else 1.2,
                "articulacion_mas_lejana": "shoulder_lift",
                "episodios_guardados": _total_conteo(self._conteo),
                "conteo": deepcopy(self._conteo),
                "ultimo_episodio": deepcopy(self._ultimo_episodio),
                "carpeta_dataset": str(
                    Path.home() / "lekiwi-datasets" / "demo_simulada"
                ),
                "reconexion": {
                    "disponible": False,
                    "en_curso": False,
                    "mensaje": "",
                },
            }

    def fotograma(self, camara: str) -> bytes | None:
        with self._bloqueo:
            return self._fotogramas.get(camara)

    def iniciar_viaje(self) -> None:
        with self._bloqueo:
            if self._fase == "pausado":
                self._fase = "listo"
                self._brazo = "sostenido"
                self._mensaje = ""

    def terminar_viaje(self) -> None:
        with self._bloqueo:
            self._velocidad_base = (0.0, 0.0, 0.0)

    def activar_seguimiento(self) -> None:
        with self._bloqueo:
            if self._fase != "pausado" and self._brazo != "sostenido":
                raise OrdenNoPermitida("Solo se puede activar seguimiento desde pausa.")
            self._brazo = "leader"
            self._fase = "listo"
            self._mensaje = ""

    def reconectar(self) -> None:
        raise OrdenNoPermitida("Ahora no hay nada que reconectar.")

    def pausar_seguimiento(self) -> None:
        with self._bloqueo:
            if self._fase != "listo":
                raise OrdenNoPermitida("Solo se puede pausar seguimiento desde listo.")
            self._fase = "pausado"
            self._velocidad_base = (0.0, 0.0, 0.0)
            self._mensaje = "Seguimiento en pausa."

    def empezar_gesto(self) -> None:
        with self._bloqueo:
            if self._fase != "listo":
                raise OrdenNoPermitida("El brazo solo se mueve en estado listo.")
            self._brazo = "autonomo"
            self._velocidad_base = (0.0, 0.0, 0.0)

    def acabar_gesto(self, completo: bool) -> None:
        with self._bloqueo:
            self._brazo = "sostenido" if completo else "leader"
            self._fase = "listo" if completo else "pausado"

    def empezar_episodio(self, ficha: Any) -> None:
        with self._bloqueo:
            if self._brazo != "leader":
                raise OrdenNoPermitida("Pulsa P para recuperar el leader y grabar.")
            if self._fase != "listo":
                raise OrdenNoPermitida(
                    "Solo se puede empezar una demo en estado listo."
                )
            self._ficha_actual = ficha
            self._fase = "grabando"
            self._mensaje = (
                f"Grabando {ficha.tamano} {ficha.color} ({ficha.lugar or 'sin lugar'})"
            )
            self._inicio_episodio = time.monotonic()
            self._segundos_episodio = 0.0
            self._fotogramas_episodio = 0
            self._velocidad_base = (0.0, 0.0, 0.0)

    def terminar_episodio(self) -> None:
        with self._bloqueo:
            if self._fase != "grabando":
                raise OrdenNoPermitida("No hay ninguna grabación activa para terminar.")
            duracion = time.monotonic() - self._inicio_episodio
            if duracion < DURACION_MINIMA_SEGUNDOS:
                raise OrdenNoPermitida("La demo debe durar al menos 1 segundo.")
            self._segundos_episodio = duracion
            self._fase = "revision"
            self._mensaje = "Revisa la demo y elige guardar o descartar."

    def guardar_episodio(self) -> None:
        with self._bloqueo:
            if self._fase != "revision":
                raise OrdenNoPermitida("Solo se puede guardar una demo en revisión.")
            self._fase = "guardando"
            self._mensaje = "Guardando episodio simulado..."
        threading.Thread(target=self._completar_guardado, daemon=True).start()

    def _completar_guardado(self) -> None:
        time.sleep(DURACION_GUARDADO_SEGUNDOS)
        with self._bloqueo:
            if self._fase != "guardando":
                return
            tamano = self._ficha_actual.tamano
            color = self._ficha_actual.color
            self._conteo[tamano][color] += 1
            self._ultimo_episodio = {
                "indice": _total_conteo(self._conteo) - 1,
                "tamano": tamano,
                "color": color,
                "lugar": self._ficha_actual.lugar,
                "segundos": round(self._segundos_episodio, 2),
                "fps_real": 29.7,
                "fotogramas_repetidos_pct": 1.3,
            }
            self._fase = "listo"
            self._mensaje = "Demo guardada."

    def descartar_episodio(self) -> None:
        with self._bloqueo:
            if self._fase not in ("grabando", "revision"):
                raise OrdenNoPermitida(
                    "Solo se puede descartar durante grabación o revisión."
                )
            self._fase = "listo"
            self._segundos_episodio = 0.0
            self._fotogramas_episodio = 0
            self._mensaje = "Demo descartada."

    def mover_base(
        self, avance: float, lateral: float, giro: float, *, instante=None
    ) -> None:
        with self._bloqueo:
            if self._fase != "listo":
                raise OrdenNoPermitida("La base solo se puede mover en estado listo.")
            if self._brazo == "autonomo" and any((avance, lateral, giro)):
                raise OrdenNoPermitida("La base espera a que acabe el brazo.")
            self._velocidad_base = (avance, lateral, giro)
            self._marca_base = time.monotonic()


class BrazoFalso:
    """La interfaz de `Brazo` sin robot: el gesto solo existe en memoria."""

    def __init__(self, motor: MotorGrabacionFalso) -> None:
        self._motor = motor
        self._aprendido = False
        self._ensenando = False
        self._fase = "quieto"
        self._inicio = 0.0
        self._mensaje = SIN_GESTO

    def _segundos(self) -> float:
        en_curso = self._ensenando or self._fase == "moviendo"
        return time.monotonic() - self._inicio if en_curso else 0.0

    def _acabar_a_tiempo(self) -> None:
        if self._fase == "moviendo" and self._segundos() >= DURACION_GESTO_SEGUNDOS:
            self._fase = "hecho"
            self._mensaje = "El brazo mantiene la postura. Puedes dar otra orden."
            self._motor.acabar_gesto(completo=True)

    def _exigir_ensenanza(self) -> None:
        if not self._ensenando:
            raise OrdenNoPermitida("Ahora no se está enseñando ningún gesto.")

    def disponible(self) -> str:
        return "En la demo no hay agarre."

    def cambiar_modelo(self, nombre: str) -> None:
        raise OrdenNoPermitida(self.disponible())

    def coger(self, etiqueta: str) -> None:
        raise OrdenNoPermitida(self.disponible())

    def soltar(self, *, probar=False) -> None:
        if self._ensenando:
            raise OrdenNoPermitida("Guarda o descarta antes el gesto que enseñas.")
        if not self._aprendido:
            raise OrdenNoPermitida(SIN_GESTO)
        if probar:
            self._motor.iniciar_viaje()
        self._motor.empezar_gesto()
        self._fase = "moviendo"
        self._inicio = time.monotonic()
        self._mensaje = "Soltando la pieza."

    def cancelar(self) -> None:
        if self._fase == "moviendo":
            self._fase = "quieto"
            self._mensaje = "Movimiento parado."
            self._motor.acabar_gesto(completo=False)

    parar = cancelar

    def volviendo(self) -> bool:
        return False

    def plegar(self) -> bool:
        return False

    def estado(self) -> SimpleNamespace:
        self._acabar_a_tiempo()
        return SimpleNamespace(fase=self._fase, motivo=self._mensaje, lleva_pieza=False)

    def ensenar(self) -> None:
        estado = self._motor.estado()
        if estado["fase"] != "listo" or estado["brazo"] != "leader":
            raise OrdenNoPermitida("Para enseñar, pulsa P y mueve el leader.")
        self._ensenando = True
        self._inicio = time.monotonic()
        self._mensaje = "Haz el gesto con el leader y pulsa Guardar."

    def guardar(self) -> None:
        self._exigir_ensenanza()
        segundos = self._segundos()
        self._ensenando = False
        if segundos < DURACION_MINIMA_SEGUNDOS:
            self._mensaje = "El gesto es demasiado corto. Enséñamelo otra vez entero."
            raise ValueError(self._mensaje)
        self._aprendido = True
        self._mensaje = "Gesto guardado."

    def descartar(self) -> None:
        self._exigir_ensenanza()
        self._ensenando = False
        self._mensaje = "" if self._aprendido else SIN_GESTO

    def panel(self) -> dict[str, Any]:
        self._acabar_a_tiempo()
        return {
            "agarre": None,
            "aprendido": self._aprendido,
            "ensenando": self._ensenando,
            "moviendo": self._fase == "moviendo",
            "segundos": self._segundos()
            if self._ensenando
            else DURACION_GESTO_SEGUNDOS * self._aprendido,
            "mensaje": self._mensaje,
        }


def _parsear_argumentos(argumentos: list[str] | None) -> argparse.Namespace:
    analizador = argparse.ArgumentParser(
        description="Demo sin robot del panel de grabación LeKiwi"
    )
    analizador.add_argument(
        "--puerto", type=int, default=PUERTO_DEFECTO, help="Puerto local"
    )
    analizador.add_argument(
        "--fase-inicial",
        choices=FASES_INICIALES,
        default="pausado",
        help="Fase inicial del motor simulado",
    )
    analizador.add_argument(
        "--sin-navegador",
        action="store_true",
        help="No abrir el navegador automáticamente",
    )
    return analizador.parse_args(argumentos)


def main(argumentos: list[str] | None = None) -> int:
    opciones = _parsear_argumentos(argumentos)
    motor = MotorGrabacionFalso(fase_inicial=opciones.fase_inicial)
    configuracion = ConfiguracionServidor(
        puerto=opciones.puerto,
        abrir_navegador=not opciones.sin_navegador,
        gestionar_motor=True,
        crear_brazo=BrazoFalso,
    )
    try:
        with TemporaryDirectory(prefix="yolo-demo-") as carpeta:
            return arrancar_servidor(
                motor, configuracion, Tripode(carpeta, _camara_simulada)
            )
    except KeyboardInterrupt:
        return 0
    except Exception as error:  # noqa: BLE001
        print(f"Error al iniciar la demo de grabación: {error}", file=sys.stderr)
        return 1


# --- Entrada ---

if __name__ == "__main__":
    raise SystemExit(main())
