"""Forma real de la hoja del ArUco del robot: aprende sus 4 alturas y calcula su postura.

python src/hoja_robot.py VIDEO
"""

import argparse
import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import malla

# --- Constantes ---

NOMBRE_ARCHIVO = "hoja_robot.json"
NOMBRE_RESPALDO = "hoja_robot.anterior.json"
RUTA_MALLA_POR_DEFECTO = (
    Path(__file__).resolve().parent.parent / "calibracion" / "malla.json"
)
RUTA_HOJA_ROBOT = RUTA_MALLA_POR_DEFECTO.with_name(NOMBRE_ARCHIVO)

CANTIDAD_ESQUINAS = 4
DIMENSION_PIXEL = 2
COMPONENTES_RESIDUO = CANTIDAD_ESQUINAS * DIMENSION_PIXEL
DIMENSION_ESTADO = 3
SEMILADO_ROBOT_CM = malla.LADO_ROBOT_CM / 2
# En el marco del robot el frente (+x) es el borde superior (esquinas 0 y 1).
ESQUINAS_LOCALES = np.array(
    [
        [SEMILADO_ROBOT_CM, SEMILADO_ROBOT_CM],
        [SEMILADO_ROBOT_CM, -SEMILADO_ROBOT_CM],
        [-SEMILADO_ROBOT_CM, -SEMILADO_ROBOT_CM],
        [-SEMILADO_ROBOT_CM, SEMILADO_ROBOT_CM],
    ],
    dtype=float,
)

ALTURA_INICIAL_CM = 9.0
ALTURA_MINIMA_CM = 0.0
ALTURA_MAXIMA_CM = 50.0
TOLERANCIA_LADO_HOJA = 0.55
LADO_PROYECTADO_MINIMO_PX = 15.0
# Por encima de 6 px el rumbo puede desviarse >10 grados o ser una lectura falsa.
ERROR_ENCAJE_MAXIMO_PX = 6.0

ITERACIONES_POSTURA = 20
VUELTAS_APRENDIZAJE = 6
PASO_DIFERENCIA_POSTURA = 1e-4
PASO_DIFERENCIA_ALTURA = 1e-3
AMORTIGUACION_INICIAL = 1e-3
FACTOR_BAJADA_AMORTIGUACION = 5.0
FACTOR_SUBIDA_AMORTIGUACION = 8.0
MEJORA_CONVERGENCIA = 1e-9
PASO_CONVERGENCIA = 1e-5
COSTE_MINIMO_ESCALA = 1e-12
REGULARIZACION_MINIMA = 1e-6
FACTOR_REGULARIZACION = 1e-5

MINIMO_LECTURAS = 6
ARCO_MINIMO_GRADOS = 60.0
ERROR_VALIDACION_MAXIMO_PX = 1.0
PASO_VALIDACION = 3
INDICE_VALIDACION = 1
VUELTA_GRADOS = 360.0
MEDIA_VUELTA_GRADOS = 180.0
MUESTRAS_VIDEO_MAXIMAS = 120
ESTADOS_MALLA_VALIDOS = ("vigente", "recolocada")
CLAVE_ALTURAS = "alturas"


# --- Tipos ---


class HojaNoAprendible(Exception):
    pass


@dataclass(frozen=True)
class FormaHoja:
    """Alturas en cm de las 4 esquinas del ArUco 10 en el orden del detector."""

    alturas: tuple[float, float, float, float]

    @property
    def altura_media(self) -> float:
        return float(sum(self.alturas) / CANTIDAD_ESQUINAS)


@dataclass(frozen=True)
class EncajeHoja:
    postura: malla.Postura
    error_pixeles: float


@dataclass(frozen=True)
class ResultadoAprendizaje:
    forma: FormaHoja
    error_validacion: float
    lecturas: int
    arco_grados: float


# --- Internas ---


def _validar_alturas(alturas) -> tuple[float, float, float, float]:
    if not isinstance(alturas, (list, tuple, np.ndarray)):
        raise TypeError("Las alturas deben ser una secuencia de cuatro números.")
    if len(alturas) != CANTIDAD_ESQUINAS:
        raise ValueError("La forma necesita exactamente cuatro alturas.")
    valores = []
    for valor in alturas:
        if isinstance(valor, bool):
            raise TypeError("Las alturas no admiten valores booleanos.")
        numero = float(valor)
        if not math.isfinite(numero) or not (
            ALTURA_MINIMA_CM <= numero <= ALTURA_MAXIMA_CM
        ):
            raise ValueError("Las alturas de la hoja están fuera de rango.")
        valores.append(numero)
    return tuple(valores)


def _normalizar_esquinas(esquinas) -> np.ndarray | None:
    try:
        matriz = np.asarray(esquinas, dtype=float)
    except (TypeError, ValueError):
        return None
    if matriz.shape != (CANTIDAD_ESQUINAS, DIMENSION_PIXEL):
        return None
    return matriz if np.isfinite(matriz).all() else None


def _normalizar_angulo(grados: float) -> float:
    return float((grados + MEDIA_VUELTA_GRADOS) % VUELTA_GRADOS - MEDIA_VUELTA_GRADOS)


def _puntos_mundo(estado: np.ndarray, alturas: np.ndarray) -> np.ndarray:
    x, y, angulo = estado
    coseno, seno = math.cos(angulo), math.sin(angulo)
    rotacion = np.array([[coseno, seno], [-seno, coseno]])
    return np.c_[ESQUINAS_LOCALES @ rotacion + (x, y), alturas]


def _proyeccion_valida(calculada: malla.Malla, puntos: np.ndarray, proyectadas) -> bool:
    if not (np.isfinite(puntos).all() and np.isfinite(proyectadas).all()):
        return False
    rotacion = cv2.Rodrigues(np.array(calculada.giro))[0]
    profundidades = puntos @ rotacion[2] + calculada.traslacion[2]
    if not np.all(profundidades > 0):
        return False
    lados = np.linalg.norm(proyectadas - np.roll(proyectadas, 1, axis=0), axis=1)
    return float(lados.mean()) >= LADO_PROYECTADO_MINIMO_PX


def _evaluar_postura(calculada: malla.Malla, estado_y_alturas, esquinas):
    estado, alturas = estado_y_alturas
    paso = PASO_DIFERENCIA_POSTURA
    estados = (
        estado,
        estado + (paso, 0.0, 0.0),
        estado + (0.0, paso, 0.0),
        estado + (0.0, 0.0, paso),
    )
    lote = np.vstack([_puntos_mundo(elemento, alturas) for elemento in estados])
    proyectadas = calculada.a_pixel(lote).reshape(
        DIMENSION_ESTADO + 1, CANTIDAD_ESQUINAS, DIMENSION_PIXEL
    )
    residuo = (proyectadas[0] - esquinas).ravel()
    jacobiano = (
        (proyectadas[1:] - proyectadas[0]).reshape(
            DIMENSION_ESTADO, COMPONENTES_RESIDUO
        )
        / paso
    ).T
    return residuo, jacobiano


def _semilla_postura(
    calculada: malla.Malla, esquinas: np.ndarray, altura_media: float
) -> np.ndarray | None:
    try:
        inicial = malla.postura(calculada, esquinas, altura_media)
    except (cv2.error, ValueError, FloatingPointError):
        return None
    estado = np.array([inicial.x, inicial.y, math.radians(inicial.angulo)], dtype=float)
    return estado if np.isfinite(estado).all() else None


def _resolver_paso(jacobiano: np.ndarray, residuo: np.ndarray, amortiguacion: float):
    normal = jacobiano.T @ jacobiano
    diagonal = amortiguacion * np.eye(DIMENSION_ESTADO)
    return np.linalg.solve(normal + diagonal, jacobiano.T @ residuo)


def _probar_candidato(calculada: malla.Malla, candidato, alturas_y_esquinas):
    alturas, esquinas = alturas_y_esquinas
    nuevo_residuo = (
        calculada.a_pixel(_puntos_mundo(candidato, alturas)) - esquinas
    ).ravel()
    nuevo_coste = float(nuevo_residuo @ nuevo_residuo)
    return nuevo_coste if math.isfinite(nuevo_coste) else float("inf")


def _iterar_postura(calculada: malla.Malla, esquinas: np.ndarray, semilla_y_alturas):
    estado, alturas = semilla_y_alturas
    amortiguacion = AMORTIGUACION_INICIAL
    residuo, jacobiano = _evaluar_postura(calculada, (estado, alturas), esquinas)
    coste = float(residuo @ residuo)
    for _ in range(ITERACIONES_POSTURA):
        paso = _resolver_paso(jacobiano, residuo, amortiguacion)
        if not np.isfinite(paso).all():
            return None
        if float(np.max(np.abs(paso))) < PASO_CONVERGENCIA:
            return estado, coste
        candidato = estado - paso
        nuevo_coste = _probar_candidato(calculada, candidato, (alturas, esquinas))
        if nuevo_coste >= coste:
            amortiguacion *= FACTOR_SUBIDA_AMORTIGUACION
            continue
        mejora = (coste - nuevo_coste) / max(coste, COSTE_MINIMO_ESCALA)
        estado, coste = candidato, nuevo_coste
        amortiguacion /= FACTOR_BAJADA_AMORTIGUACION
        if mejora < MEJORA_CONVERGENCIA:
            return estado, coste
        residuo, jacobiano = _evaluar_postura(calculada, (estado, alturas), esquinas)
    return None


def _ajustar_postura(calculada: malla.Malla, esquinas: np.ndarray, alturas: np.ndarray):
    altura_media = float(np.mean(alturas))
    semilla = _semilla_postura(calculada, esquinas, altura_media)
    if semilla is None:
        return None
    try:
        resultado = _iterar_postura(calculada, esquinas, (semilla, alturas))
    except (np.linalg.LinAlgError, cv2.error, ValueError, FloatingPointError):
        return None
    if resultado is None:
        return None
    estado, coste = resultado
    puntos = _puntos_mundo(estado, alturas)
    proyectadas = calculada.a_pixel(puntos)
    if not _proyeccion_valida(calculada, puntos, proyectadas):
        return None
    return estado, math.sqrt(coste / COMPONENTES_RESIDUO)


def _jacobianos_lectura(
    calculada: malla.Malla, estado: np.ndarray, alturas: np.ndarray
):
    lote = [_puntos_mundo(estado, alturas)]
    for delta in np.eye(DIMENSION_ESTADO) * PASO_DIFERENCIA_POSTURA:
        lote.append(_puntos_mundo(estado + delta, alturas))
    for delta in np.eye(CANTIDAD_ESQUINAS) * PASO_DIFERENCIA_ALTURA:
        lote.append(_puntos_mundo(estado, alturas + delta))
    total = 1 + DIMENSION_ESTADO + CANTIDAD_ESQUINAS
    proyectadas = calculada.a_pixel(np.vstack(lote)).reshape(
        total, CANTIDAD_ESQUINAS, DIMENSION_PIXEL
    )
    jacobiano_postura = (
        (proyectadas[1 : 1 + DIMENSION_ESTADO] - proyectadas[0]).reshape(
            DIMENSION_ESTADO, COMPONENTES_RESIDUO
        )
        / PASO_DIFERENCIA_POSTURA
    ).T
    jacobiano_alturas = (
        (proyectadas[1 + DIMENSION_ESTADO :] - proyectadas[0]).reshape(
            CANTIDAD_ESQUINAS, COMPONENTES_RESIDUO
        )
        / PASO_DIFERENCIA_ALTURA
    ).T
    return proyectadas[0], jacobiano_postura, jacobiano_alturas


def _ecuaciones_lectura(lectura, alturas: np.ndarray):
    calculada, esquinas = lectura
    ajuste = _ajustar_postura(calculada, esquinas, alturas)
    if ajuste is None:
        return None
    estado, _ = ajuste
    proyectadas, jacobiano_postura, jacobiano_alturas = _jacobianos_lectura(
        calculada, estado, alturas
    )
    residuo = (proyectadas - esquinas).ravel()
    base, _ = np.linalg.qr(jacobiano_postura)
    proyectado_alturas = jacobiano_alturas - base @ (base.T @ jacobiano_alturas)
    proyectado_residuo = residuo - base @ (base.T @ residuo)
    return (
        proyectado_alturas.T @ proyectado_alturas,
        proyectado_alturas.T @ proyectado_residuo,
    )


def _altura_semilla(lecturas) -> np.ndarray:
    estimaciones = []
    for calculada, esquinas in lecturas:
        altura = malla.altura_marcador(calculada, esquinas, malla.LADO_ROBOT_CM)
        if math.isfinite(altura) and ALTURA_MINIMA_CM <= altura <= ALTURA_MAXIMA_CM:
            estimaciones.append(altura)
    inicial = float(np.median(estimaciones)) if estimaciones else ALTURA_INICIAL_CM
    return np.full(CANTIDAD_ESQUINAS, inicial, dtype=float)


def _vuelta_alturas(lecturas, alturas: np.ndarray) -> np.ndarray:
    normal = np.zeros((CANTIDAD_ESQUINAS, CANTIDAD_ESQUINAS), dtype=float)
    gradiente = np.zeros(CANTIDAD_ESQUINAS, dtype=float)
    validas = 0
    for lectura in lecturas:
        ecuacion = _ecuaciones_lectura(lectura, alturas)
        if ecuacion is None:
            continue
        normal += ecuacion[0]
        gradiente += ecuacion[1]
        validas += 1
    if validas == 0:
        raise HojaNoAprendible("No se pudo ajustar ninguna lectura del robot.")
    regularizacion = max(
        REGULARIZACION_MINIMA,
        float(np.trace(normal)) * FACTOR_REGULARIZACION / CANTIDAD_ESQUINAS,
    )
    try:
        paso = np.linalg.solve(
            normal + regularizacion * np.eye(CANTIDAD_ESQUINAS), gradiente
        )
    except np.linalg.LinAlgError as error:
        raise HojaNoAprendible("El ajuste de las alturas no converge.") from error
    return alturas - paso


def _ajustar_alturas(lecturas) -> FormaHoja:
    alturas = _altura_semilla(lecturas)
    for _ in range(VUELTAS_APRENDIZAJE):
        alturas = _vuelta_alturas(lecturas, alturas)
    try:
        return FormaHoja(_validar_alturas(alturas))
    except ValueError as error:
        raise HojaNoAprendible(
            "El ajuste dio alturas imposibles para la hoja."
        ) from error


def _arco_angulos(angulos) -> float:
    if len(angulos) < 2:
        return 0.0
    ordenados = np.sort(np.mod(angulos, VUELTA_GRADOS))
    huecos = np.diff(ordenados)
    hueco_cierre = VUELTA_GRADOS - (ordenados[-1] - ordenados[0])
    hueco_maximo = max(float(huecos.max()), float(hueco_cierre))
    return float(VUELTA_GRADOS - hueco_maximo)


def _ordenar_lecturas(lecturas) -> list:
    preparadas = []
    for calculada, esquinas in lecturas:
        matriz = _normalizar_esquinas(esquinas)
        if matriz is None or not es_creible_hoja(calculada, matriz):
            continue
        postura = malla.postura(calculada, matriz, ALTURA_INICIAL_CM)
        preparadas.append((postura.angulo, calculada, matriz))
    preparadas.sort(key=lambda entrada: entrada[0])
    return [(calculada, matriz) for _, calculada, matriz in preparadas]


def _dividir_lecturas(lecturas: list) -> tuple[list, list]:
    entrenamiento = []
    validacion = []
    for indice, lectura in enumerate(lecturas):
        if indice % PASO_VALIDACION == INDICE_VALIDACION:
            validacion.append(lectura)
        else:
            entrenamiento.append(lectura)
    return entrenamiento, validacion


def _evaluar_lecturas(lecturas: list, forma: FormaHoja) -> tuple[list, list]:
    rumbos = []
    errores = []
    for calculada, esquinas in lecturas:
        encaje = situar(calculada, esquinas, forma)
        if encaje is None:
            raise HojaNoAprendible("No se pudo encajar una lectura de validación.")
        rumbos.append(encaje.postura.angulo)
        errores.append(encaje.error_pixeles)
    return rumbos, errores


def _validar_arco(rumbos: list) -> float:
    arco = _arco_angulos(rumbos)
    if arco < ARCO_MINIMO_GRADOS:
        raise HojaNoAprendible(
            f"Las lecturas solo cubren {arco:.1f} grados; hacen falta al menos {ARCO_MINIMO_GRADOS:.0f}."
        )
    return arco


def _leer_lectura_video(video, calculada: malla.Malla):
    correcto, imagen = video.retrieve()
    if not correcto:
        return None
    vistos = malla.detectar(imagen)
    if malla.ID_ROBOT not in vistos:
        return None
    situacion = malla.situar(calculada, vistos)
    if situacion.estado not in ESTADOS_MALLA_VALIDOS:
        return None
    return situacion.malla, np.asarray(vistos[malla.ID_ROBOT], dtype=float)


def _muestrear_video(video, calculada: malla.Malla, paso: int) -> list:
    lecturas = []
    indice = 0
    while video.grab():
        tomar = indice % paso == 0
        indice += 1
        if not tomar:
            continue
        lectura = _leer_lectura_video(video, calculada)
        if lectura is not None:
            lecturas.append(lectura)
    return lecturas


def _extraer_lecturas_video(ruta_video: Path, calculada: malla.Malla) -> list:
    video = cv2.VideoCapture(str(ruta_video))
    if not video.isOpened():
        raise HojaNoAprendible(f"No se pudo abrir el vídeo {ruta_video}.")
    try:
        total = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
        paso = max(1, total // MUESTRAS_VIDEO_MAXIMAS) if total > 0 else 1
        return _muestrear_video(video, calculada, paso)
    finally:
        video.release()


def _escribir_bytes_atomico(ruta: Path, contenido: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, nombre_temporal = tempfile.mkstemp(
        prefix=f".{ruta.name}.", suffix=".tmp", dir=ruta.parent
    )
    ruta_temporal = Path(nombre_temporal)
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(contenido)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(ruta_temporal, ruta)
    except BaseException:
        ruta_temporal.unlink(missing_ok=True)
        raise


def _escribir_atomico(ruta: Path, contenido: str) -> None:
    _escribir_bytes_atomico(ruta, contenido.encode("utf-8"))


def _respaldar_anterior(ruta: Path) -> None:
    if not ruta.exists():
        return
    _escribir_bytes_atomico(ruta.with_name(NOMBRE_RESPALDO), ruta.read_bytes())


def _argumentos():
    analizador = argparse.ArgumentParser(
        description="Aprende la forma real de la hoja del ArUco 10 desde un vídeo del trípode"
    )
    analizador.add_argument("video", type=Path, help="vídeo grabado con el trípode")
    analizador.add_argument(
        "--malla",
        type=Path,
        default=RUTA_MALLA_POR_DEFECTO,
        help="ruta al archivo malla.json",
    )
    analizador.add_argument(
        "--salida",
        type=Path,
        default=RUTA_HOJA_ROBOT,
        help="ruta donde guardar hoja_robot.json",
    )
    return analizador.parse_args()


# --- API pública ---


def es_creible_hoja(
    calculada: malla.Malla, esquinas, altura: float = ALTURA_INICIAL_CM
) -> bool:
    """Comprueba que las 4 esquinas correspondan a un cuadro de tamaño compatible con el ArUco 10."""
    matriz = _normalizar_esquinas(esquinas)
    if matriz is None:
        return False
    try:
        suelo = calculada.a_suelo(matriz, altura)
    except (cv2.error, ValueError, FloatingPointError):
        return False
    if not np.isfinite(suelo).all():
        return False
    lados = np.linalg.norm(suelo - np.roll(suelo, 1, axis=0), axis=1)
    return bool(
        np.all(np.abs(lados / malla.LADO_ROBOT_CM - 1.0) < TOLERANCIA_LADO_HOJA)
    )


def situar(calculada: malla.Malla, esquinas, forma: FormaHoja) -> EncajeHoja | None:
    """Postura (x, y, rumbo) y error de encaje en px minimizando la reproyección de las 4 esquinas."""
    matriz = _normalizar_esquinas(esquinas)
    if matriz is None:
        return None
    alturas = np.asarray(forma.alturas, dtype=float)
    ajuste = _ajustar_postura(calculada, matriz, alturas)
    if ajuste is None:
        return None
    estado, error = ajuste
    postura = malla.Postura(
        float(estado[0]), float(estado[1]), _normalizar_angulo(math.degrees(estado[2]))
    )
    return EncajeHoja(postura, float(error))


def aprender(lecturas) -> ResultadoAprendizaje:
    """Aprende las 4 alturas de la hoja y valida el encaje en lecturas no usadas."""
    ordenadas = _ordenar_lecturas(lecturas)
    if len(ordenadas) < MINIMO_LECTURAS:
        raise HojaNoAprendible(
            f"Hacen falta al menos {MINIMO_LECTURAS} lecturas del robot (solo hay {len(ordenadas)})."
        )
    entrenamiento, validacion = _dividir_lecturas(ordenadas)
    forma_entrenamiento = _ajustar_alturas(entrenamiento)
    rumbos_previos, _ = _evaluar_lecturas(ordenadas, forma_entrenamiento)
    _validar_arco(rumbos_previos)
    _, errores_validacion = _evaluar_lecturas(validacion, forma_entrenamiento)
    error_validacion = float(np.mean(errores_validacion))
    if error_validacion > ERROR_VALIDACION_MAXIMO_PX:
        raise HojaNoAprendible(
            f"El encaje medio en lecturas no usadas es {error_validacion:.2f} px (máximo {ERROR_VALIDACION_MAXIMO_PX:.1f} px)."
        )
    forma_final = _ajustar_alturas(ordenadas)
    rumbos_finales, _ = _evaluar_lecturas(ordenadas, forma_final)
    arco_grados = _validar_arco(rumbos_finales)
    return ResultadoAprendizaje(
        forma_final, error_validacion, len(ordenadas), arco_grados
    )


def evaluar_validacion(lecturas, forma: FormaHoja) -> float | None:
    """Error medio en px de `forma` sobre el mismo subconjunto de validación que `aprender`."""
    ordenadas = _ordenar_lecturas(lecturas)
    if len(ordenadas) < MINIMO_LECTURAS:
        return None
    _, validacion = _dividir_lecturas(ordenadas)
    errores = []
    for calculada, esquinas in validacion:
        encaje = situar(calculada, esquinas, forma)
        if encaje is None:
            return None
        errores.append(encaje.error_pixeles)
    return float(np.mean(errores))


def aprender_de_video(
    ruta_video: Path, ruta_malla: Path = RUTA_MALLA_POR_DEFECTO
) -> ResultadoAprendizaje:
    calculada = malla.cargar(ruta_malla)
    lecturas = _extraer_lecturas_video(ruta_video, calculada)
    return aprender(lecturas)


def guardar(forma: FormaHoja, ruta: Path = RUTA_HOJA_ROBOT) -> None:
    alturas = list(_validar_alturas(forma.alturas))
    contenido = json.dumps({CLAVE_ALTURAS: alturas}, indent=2) + "\n"
    _respaldar_anterior(ruta)
    _escribir_atomico(ruta, contenido)


def cargar(ruta: Path = RUTA_HOJA_ROBOT) -> FormaHoja:
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, dict) or CLAVE_ALTURAS not in datos:
        raise ValueError("El archivo de la hoja del robot no tiene el campo alturas.")
    return FormaHoja(_validar_alturas(datos[CLAVE_ALTURAS]))


def cargar_si_existe(ruta: Path = RUTA_HOJA_ROBOT) -> FormaHoja | None:
    try:
        return cargar(ruta)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"Aviso: no se pudo cargar {ruta}: {error}", file=sys.stderr)
        return None


# --- Entrada ---


def main() -> int:
    opciones = _argumentos()
    try:
        resultado = aprender_de_video(opciones.video, opciones.malla)
        guardar(resultado.forma, opciones.salida)
    except (HojaNoAprendible, OSError, RuntimeError, TypeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    alturas = ", ".join(f"{altura:.2f}" for altura in resultado.forma.alturas)
    print(
        f"Guardada en {opciones.salida}. Alturas: [{alturas}] cm | "
        f"encaje no usadas: {resultado.error_validacion:.2f} px | "
        f"{resultado.lecturas} lecturas en {resultado.arco_grados:.0f} grados."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
