"""Centrado fino de la base del LeKiwi sobre una pieza usando la cámara frontal."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

# --- Constantes ---

ANCHO_REFERENCIA = 640
ALTO_REFERENCIA = 480
CANALES_RGB = 3
MAXIMO_CANAL = 255

# Geometría pinhole calibrada con 19 piezas conocidas (v_bot = 342..460):
# s_u(v) = PENDIENTE_ESCALA_U * (v - HORIZONTE_V), error mediano 1,7 %.
# d(v) = CONSTANTE_PROFUNDIDAD / (v - HORIZONTE_V) + d_0, error mediano en h 4,6 %.
HORIZONTE_V = 293.5
PENDIENTE_ESCALA_U = 0.2165
CONSTANTE_PROFUNDIDAD = 2110.0
ALTURA_CAMARA_CM = 4.59
ALTURA_PIEZA_CM = 1.19
RATIO_TECHO = (ALTURA_CAMARA_CM - ALTURA_PIEZA_CM) / ALTURA_CAMARA_CM
MARGEN_HORIZONTE_PX = 15.0

OBJETIVO_U = 388.0
OBJETIVO_V = 411.0
FILA_INICIO_SUELO = 310
ALTURA_MINIMA_BASE_PX = 22.0
MARGEN_BORDE_SUPERIOR_PX = 2
FRANJA_PINZA_ARRIBA_PX = 40
FRACCION_PINZA_CONECTADA = 0.25

CENTRO_LAB = 128
VUELTA_GRADOS = 360.0
AREA_BASE_MINIMA_CM2 = 1.9
FACTOR_AREA_MINIMA = 0.35
AREA_MINIMA_PX = 40.0
AREA_MAXIMA_CM2 = 216.0
MARGEN_CROMA_MEDIANA = 4.0
MARGEN_CROMA_SUELO = 20.0

BLANCO = "blanco"
MARGEN_BLANCO_SUELO = 5
CAMBIO_MAXIMO_BLANCO = 24
DESVIACION_VERDE_MAXIMA = 25
VERDE_MINIMO_BLANCO = 70
CONTRASTE_BORDE_BLANCO = 0.15
CONTRASTE_TECHO_BLANCO = 0.07
CONTRASTE_BASE_BLANCO = 0.22
REDUCCION_SUELO = 4
VENTANA_SUELO = 45
ANCHO_MAXIMO_BLANCO_CM = 5.0
PROPORCION_MAXIMA_BLANCO = 3.5
ALTO_MAXIMO_BLANCO_CM = 2.5
AREA_MINIMA_BLANCO_CM2 = 1.5
RELLENO_MINIMO_BLANCO = 0.4
RADIO_BASE_BLANCO_CM = 0.4
FRACCION_LATERAL_DESCARTADA = 0.25

ANGULO_MAXIMO_NARANJA = 51.0
LUMINANCIA_BLANCO_FRIO = 180
CROMA_BLANCO_FRIO_CUADRADO = 900
LIMITE_B_MORADO = 18
MARGEN_ENTORNO_NARANJA_PX = 6
MARGEN_INFERIOR_NARANJA_PX = 8
FRACCION_CONTORNO_NARANJA = 0.25

PROFUNDIDAD_POR_DEFECTO_CM = 1.6
PROFUNDIDAD_MAXIMA_CM = 6.0
MARGEN_TECHO_HORIZONTE_PX = 10.0
PESO_ERROR_LARGO = 2.5
PESO_ERROR_AREA = 2.5

LARGO_PIEZA_CM = {"2x2": 1.6, "2x4": 3.2, "2x6": 4.8}
ANCHO_PIEZA_CM = LARGO_PIEZA_CM["2x2"]
PASO_PIVOTES_CM = ANCHO_PIEZA_CM / 2
FOCAL_HORIZONTAL_PX = PENDIENTE_ESCALA_U * CONSTANTE_PROFUNDIDAD
PASO_ANGULAR_GRADOS = 3
INCERTIDUMBRE_MAXIMA_GRADOS = 15
MEDIA_VUELTA = VUELTA_GRADOS / 2
CUARTO_VUELTA = MEDIA_VUELTA / 2
ANGULOS = np.arange(
    -CUARTO_VUELTA + PASO_ANGULAR_GRADOS, CUARTO_VUELTA + 1, PASO_ANGULAR_GRADOS
)
SENO = np.sin(np.radians(ANGULOS[:, None]))
COSENO = np.cos(np.radians(ANGULOS[:, None]))
AREA_PROYECTADA_CM2 = {"2x2": 2.2, "2x4": 3.8, "2x6": 4.8}

ALIAS_COLORES = {
    "verde": "verde",
    "green": "verde",
    "azul": "azul",
    "blue": "azul",
    "morado": "morado",
    "morada": "morado",
    "purple": "morado",
    "amarillo": "amarillo",
    "amarilla": "amarillo",
    "yellow": "amarillo",
    "naranja": "naranja",
    "orange": "naranja",
    "blanco": "blanco",
    "blanca": "blanco",
    "white": "blanco",
}

TOLERANCIA_CENTRADO_CM = 1.0
GANANCIA_PROPORCIONAL = 0.09
VELOCIDAD_MAXIMA = 0.4
GIRO_NULO = 0.0

NUCLEO_APERTURA = np.ones((3, 3), dtype=np.uint8)
NUCLEO_CIERRE = np.ones((5, 5), dtype=np.uint8)
NUCLEO_GRADIENTE = np.ones((7, 7), dtype=np.uint8)
NUCLEO_OTRO_COLOR = np.ones((9, 9), dtype=np.uint8)
NUCLEO_ENTORNO_BORDE = np.ones((15, 15), dtype=np.uint8)


# --- Tipos ---


@dataclass(frozen=True)
class _SectorColor:
    angulo_minimo: float
    angulo_maximo: float
    croma_minima: float
    luminancia_minima: int
    saturacion_minima: int
    cruza_cero: bool = False


@dataclass(frozen=True)
class _CanalesRoi:
    luminancia: np.ndarray
    canal_a: np.ndarray
    canal_b: np.ndarray
    saturacion: np.ndarray
    croma_cuadrado: np.ndarray


@dataclass(frozen=True)
class _Componente:
    indice: int
    caja_local: tuple[int, int, int, int]
    area: int
    centro_u: float


@dataclass(frozen=True)
class _ContextoBusqueda:
    imagen_rgb: np.ndarray
    canales: _CanalesRoi | None
    etiquetas: np.ndarray
    color: str
    tamano: str | None


@dataclass(frozen=True)
class VistaPieza:
    """Pieza localizada en coordenadas de referencia 640x480."""

    u: float
    v: float
    caja: tuple[int, int, int, int]
    area: int
    color: str


SECTORES_COLOR = {
    "naranja": _SectorColor(23.0, 54.0, 34.0, 80, 105),
    "amarillo": _SectorColor(58.0, 96.0, 28.0, 85, 95),
    "verde": _SectorColor(118.0, 185.0, 22.0, 40, 65),
    "azul": _SectorColor(215.0, 300.0, 22.0, 30, 95),
    "morado": _SectorColor(-50.0, 19.0, 22.0, 30, 65, cruza_cero=True),
}


# --- Internas ---


def _normalizar_color(color: str) -> str | None:
    if not isinstance(color, str):
        return None
    return ALIAS_COLORES.get(color.strip().lower())


def _normalizar_tamano(tamano: str | None) -> str | None:
    if not isinstance(tamano, str):
        return None
    clave = tamano.strip().lower()
    return clave if clave in LARGO_PIEZA_CM else None


def _preparar_imagen(imagen: np.ndarray) -> np.ndarray:
    if (
        not isinstance(imagen, np.ndarray)
        or imagen.ndim != CANALES_RGB
        or imagen.shape[2] != CANALES_RGB
        or imagen.dtype != np.uint8
    ):
        raise ValueError("La imagen debe ser un array numpy RGB uint8 de forma HxWx3.")
    if imagen.shape[0] == ALTO_REFERENCIA and imagen.shape[1] == ANCHO_REFERENCIA:
        return imagen
    return cv2.resize(
        imagen,
        (ANCHO_REFERENCIA, ALTO_REFERENCIA),
        interpolation=cv2.INTER_AREA,
    )


def _extraer_canales(recorte_rgb: np.ndarray) -> _CanalesRoi:
    espacio_lab = cv2.cvtColor(recorte_rgb, cv2.COLOR_RGB2LAB)
    espacio_hsv = cv2.cvtColor(recorte_rgb, cv2.COLOR_RGB2HSV)
    canal_a = espacio_lab[:, :, 1].astype(np.int16) - CENTRO_LAB
    canal_b = espacio_lab[:, :, 2].astype(np.int16) - CENTRO_LAB
    croma_cuadrado = canal_a * canal_a + canal_b * canal_b
    return _CanalesRoi(
        luminancia=espacio_lab[:, :, 0],
        canal_a=canal_a,
        canal_b=canal_b,
        saturacion=espacio_hsv[:, :, 1],
        croma_cuadrado=croma_cuadrado,
    )


def _mascara_sector(canales: _CanalesRoi, color: str) -> np.ndarray:
    sector = SECTORES_COLOR[color]
    umbral_croma_cuadrado = int(sector.croma_minima * sector.croma_minima)
    base = (
        (canales.croma_cuadrado >= umbral_croma_cuadrado)
        & (canales.luminancia >= sector.luminancia_minima)
        & (canales.saturacion >= sector.saturacion_minima)
    )
    if color == "morado":
        base &= canales.canal_b <= LIMITE_B_MORADO
    elif color == "azul":
        base &= ~(
            (canales.luminancia > LUMINANCIA_BLANCO_FRIO)
            & (canales.croma_cuadrado < CROMA_BLANCO_FRIO_CUADRADO)
        )
    mascara = np.zeros(base.shape, dtype=bool)
    if not base.any():
        return mascara
    angulos = np.degrees(np.arctan2(canales.canal_b[base], canales.canal_a[base]))
    if not sector.cruza_cero:
        angulos = np.where(angulos < 0.0, angulos + VUELTA_GRADOS, angulos)
    mascara[base] = (angulos >= sector.angulo_minimo) & (
        angulos <= sector.angulo_maximo
    )
    return mascara


def _mascara_pieza(canales: _CanalesRoi, color: str) -> np.ndarray:
    mascara = _mascara_sector(canales, color)
    if color == "amarillo":
        # Con luz cálida la madera también da amarillo, pero más apagado que la pieza.
        amarillo_suelo = max(0.0, float(np.median(canales.canal_b)))
        minimo = amarillo_suelo + MARGEN_CROMA_SUELO
        mascara &= canales.croma_cuadrado >= minimo * minimo
    return mascara


def _suelo_alrededor(canal: np.ndarray) -> np.ndarray:
    alto, ancho = canal.shape
    pequeno = cv2.resize(
        canal,
        (ancho // REDUCCION_SUELO, alto // REDUCCION_SUELO),
        interpolation=cv2.INTER_AREA,
    )
    borde = VENTANA_SUELO // 2
    ampliado = cv2.copyMakeBorder(
        pequeno, borde, borde, borde, borde, cv2.BORDER_REFLECT
    )
    mediana = cv2.medianBlur(ampliado, VENTANA_SUELO)[borde:-borde, borde:-borde]
    return cv2.resize(mediana, (ancho, alto)).astype(np.int16)


def _mascara_blanca(recorte_rgb: np.ndarray) -> np.ndarray:
    # La proporción de azul respecto al rojo cambia menos con las sombras que el brillo.
    rojo, verde, azul = cv2.split(recorte_rgb.astype(np.float32))
    proporcion = (MAXIMO_CANAL * azul / (rojo + azul + 1)).astype(np.uint8)
    diferencia = proporcion - _suelo_alrededor(proporcion)
    otro_color = (
        (np.abs(diferencia) > CAMBIO_MAXIMO_BLANCO)
        | (np.abs(verde - (rojo + azul) / 2) > DESVIACION_VERDE_MAXIMA)
        | (verde < VERDE_MINIMO_BLANCO)
    )
    blanca = diferencia >= MARGEN_BLANCO_SUELO
    blanca &= cv2.dilate(otro_color.astype(np.uint8), NUCLEO_OTRO_COLOR) == 0
    # El reflejo de la madera también pierde amarillo, pero no tiene bordes marcados.
    gradiente = cv2.morphologyEx(verde, cv2.MORPH_GRADIENT, NUCLEO_GRADIENTE)
    bordes = blanca & (gradiente >= CONTRASTE_BORDE_BLANCO * verde)
    continuos = cv2.morphologyEx(
        bordes.astype(np.uint8), cv2.MORPH_OPEN, NUCLEO_APERTURA
    )
    return blanca & (cv2.dilate(continuos, NUCLEO_ENTORNO_BORDE) > 0)


def _cuerpo_blanco(
    contexto: _ContextoBusqueda, componente: _Componente
) -> _Componente | None:
    izquierda, arriba, ancho, alto = componente.caja_local
    techo = arriba + FILA_INICIO_SUELO
    escala = PENDIENTE_ESCALA_U * (techo + alto - HORIZONTE_V)
    if componente.area < AREA_MINIMA_PX:
        return None

    # Un reflejo lateral puede quedar unido a la pieza por una franja estrecha.
    columnas = slice(izquierda, izquierda + ancho)
    etiquetas = contexto.etiquetas[arriba : arriba + alto, columnas]
    interior = etiquetas == componente.indice
    radio = round(RADIO_BASE_BLANCO_CM * escala)
    verde = contexto.imagen_rgb[techo : techo + alto + radio + 1, columnas, 1]
    pico = verde[:alto].max(axis=0, where=interior, initial=0)
    oscuro = verde[alto // 2 :].min(axis=0)
    cuerpo = interior.sum(axis=0) >= RELLENO_MINIMO_BLANCO * alto
    cuerpo &= oscuro <= (1 - CONTRASTE_BASE_BLANCO) * pico
    ocupadas = np.flatnonzero(cuerpo)
    if not ocupadas.size:
        return None
    inicio, fin = int(ocupadas[0]), int(ocupadas[-1]) + 1
    recorte = interior[:, inicio:fin]
    _, margen, ancho, alto = cv2.boundingRect(recorte.astype(np.uint8))
    caja = (izquierda + inicio, arriba + margen, ancho, alto)
    centro = izquierda + (inicio + fin - 1) / 2
    return _Componente(componente.indice, caja, int(recorte.sum()), centro)


def _base_blanca(
    imagen_rgb: np.ndarray, componente: _Componente, escala_u: float
) -> int | None:
    izquierda, arriba, ancho, alto = componente.caja_local
    techo = arriba + FILA_INICIO_SUELO
    radio = round(RADIO_BASE_BLANCO_CM * escala_u)
    if (
        arriba < radio
        or ancho > PROPORCION_MAXIMA_BLANCO * alto
        or componente.area < AREA_MINIMA_BLANCO_CM2 * escala_u**2
    ):
        return None
    # La sombra de otra pieza puede oscurecer el suelo sin un borde claro en el techo.
    margen = int(ancho * FRACCION_LATERAL_DESCARTADA)
    centro = imagen_rgb[:, izquierda + margen : izquierda + ancho - margen]
    perfil = centro[techo : techo + alto + radio + 1, :, 1].mean(axis=1)
    brillo = perfil[: alto // 2].max()
    fondo = centro[techo - radio : techo, :, 1].mean()
    base = techo + int(perfil.argmin())
    rojo, verde, azul = centro[base].astype(np.int16).T
    escala = PENDIENTE_ESCALA_U * (base - HORIZONTE_V)
    if (
        fondo > (1 - CONTRASTE_TECHO_BLANCO) * brillo
        or verde.mean() > (1 - CONTRASTE_BASE_BLANCO) * brillo
        or np.any(np.abs(verde - (rojo + azul) / 2) > DESVIACION_VERDE_MAXIMA)
        or ancho > ANCHO_MAXIMO_BLANCO_CM * escala
        or not ALTURA_PIEZA_CM <= (base - techo) / escala <= ALTO_MAXIMO_BLANCO_CM
    ):
        return None
    return base


def _limpiar_mascara(mascara: np.ndarray) -> np.ndarray:
    binaria = mascara.astype(np.uint8) * MAXIMO_CANAL
    abierta = cv2.morphologyEx(binaria, cv2.MORPH_OPEN, NUCLEO_APERTURA)
    return cv2.morphologyEx(abierta, cv2.MORPH_CLOSE, NUCLEO_CIERRE)


def _es_pinza_descendida(
    imagen_rgb: np.ndarray, caja_local: tuple[int, int, int, int]
) -> bool:
    izquierda, arriba, ancho, _ = caja_local
    if arriba > MARGEN_BORDE_SUPERIOR_PX or ancho <= 0:
        return False
    fila_superior = max(0, FILA_INICIO_SUELO - FRANJA_PINZA_ARRIBA_PX)
    franja = imagen_rgb[fila_superior:FILA_INICIO_SUELO, izquierda : izquierda + ancho]
    if franja.size == 0:
        return False
    mascara = _mascara_sector(_extraer_canales(franja), "naranja")
    return float(mascara.mean()) >= FRACCION_PINZA_CONECTADA


def _es_naranja_sobreexpuesta(canales: _CanalesRoi, componente: _Componente) -> bool:
    izquierda, arriba, ancho, alto = componente.caja_local
    alto_roi, ancho_roi = canales.luminancia.shape
    x_inicio = max(0, izquierda - MARGEN_ENTORNO_NARANJA_PX)
    y_inicio = max(0, arriba - MARGEN_ENTORNO_NARANJA_PX)
    x_fin = min(ancho_roi, izquierda + ancho + MARGEN_ENTORNO_NARANJA_PX)
    y_fin = min(alto_roi, arriba + alto + MARGEN_INFERIOR_NARANJA_PX)
    subcanales = _CanalesRoi(
        luminancia=canales.luminancia[y_inicio:y_fin, x_inicio:x_fin],
        canal_a=canales.canal_a[y_inicio:y_fin, x_inicio:x_fin],
        canal_b=canales.canal_b[y_inicio:y_fin, x_inicio:x_fin],
        saturacion=canales.saturacion[y_inicio:y_fin, x_inicio:x_fin],
        croma_cuadrado=canales.croma_cuadrado[y_inicio:y_fin, x_inicio:x_fin],
    )
    pixeles_naranja = int(_mascara_sector(subcanales, "naranja").sum())
    return pixeles_naranja > FRACCION_CONTORNO_NARANJA * componente.area


def _es_naranja_valido(
    contexto: _ContextoBusqueda, componente: _Componente, mascara_pixel: np.ndarray
) -> bool:
    assert contexto.canales is not None
    angulos = np.degrees(
        np.arctan2(
            contexto.canales.canal_b[mascara_pixel],
            contexto.canales.canal_a[mascara_pixel],
        )
    )
    angulos_positivos = np.where(angulos < 0.0, angulos + VUELTA_GRADOS, angulos)
    if float(np.median(angulos_positivos)) > ANGULO_MAXIMO_NARANJA:
        return False
    return not _es_pinza_descendida(contexto.imagen_rgb, componente.caja_local)


def _validar_nucleo(contexto: _ContextoBusqueda, componente: _Componente) -> bool:
    assert contexto.canales is not None
    sector = SECTORES_COLOR[contexto.color]
    mascara_pixel = contexto.etiquetas == componente.indice
    croma_minima_nucleo = sector.croma_minima + MARGEN_CROMA_MEDIANA
    croma_mediana_cuadrado = float(
        np.median(contexto.canales.croma_cuadrado[mascara_pixel])
    )
    if croma_mediana_cuadrado < croma_minima_nucleo * croma_minima_nucleo:
        return False
    if contexto.color == "naranja":
        return _es_naranja_valido(contexto, componente, mascara_pixel)
    if contexto.color == "amarillo":
        return not _es_naranja_sobreexpuesta(contexto.canales, componente)
    return True


def _estimar_dimensiones(
    caja: tuple[int, int, int, int], area: int
) -> tuple[float, float]:
    izquierda, v_superior, derecha, v_base = caja
    escala_u = PENDIENTE_ESCALA_U * (v_base - HORIZONTE_V)
    ancho_cm = (derecha - izquierda) / escala_u
    area_cm2 = area / (escala_u * escala_u)
    v_techo_delantero = HORIZONTE_V + (v_base - HORIZONTE_V) * RATIO_TECHO
    if (
        v_superior < v_techo_delantero
        and v_superior > HORIZONTE_V + MARGEN_TECHO_HORIZONTE_PX
    ):
        constante_techo = CONSTANTE_PROFUNDIDAD * RATIO_TECHO
        profundidad_cm = constante_techo * (
            1.0 / (v_superior - HORIZONTE_V) - 1.0 / (v_techo_delantero - HORIZONTE_V)
        )
    else:
        profundidad_cm = PROFUNDIDAD_POR_DEFECTO_CM
    largo_cm = max(ancho_cm, min(profundidad_cm, PROFUNDIDAD_MAXIMA_CM))
    return largo_cm, area_cm2


def _coste_candidata(vista: VistaPieza, tamano: str | None) -> float:
    avance_cm, lateral_cm = desvio(vista)
    distancia_cm = math.hypot(avance_cm, lateral_cm)
    if tamano is None:
        return distancia_cm
    largo_cm, area_cm2 = _estimar_dimensiones(vista.caja, vista.area)
    error_largo = abs(largo_cm - LARGO_PIEZA_CM[tamano])
    error_area = abs(area_cm2 - AREA_PROYECTADA_CM2[tamano])
    return distancia_cm + PESO_ERROR_LARGO * error_largo + PESO_ERROR_AREA * error_area


def _base_validada(contexto: _ContextoBusqueda, componente: _Componente) -> int | None:
    _, arriba, _, alto = componente.caja_local
    v_base = arriba + alto + FILA_INICIO_SUELO
    if v_base <= HORIZONTE_V + ALTURA_MINIMA_BASE_PX:
        return None
    escala_u = PENDIENTE_ESCALA_U * (v_base - HORIZONTE_V)
    area_minima = max(
        AREA_MINIMA_PX,
        FACTOR_AREA_MINIMA * AREA_BASE_MINIMA_CM2 * escala_u * escala_u,
    )
    if (
        componente.area < area_minima
        or componente.area > AREA_MAXIMA_CM2 * escala_u * escala_u
    ):
        return None
    if contexto.color == BLANCO:
        return _base_blanca(contexto.imagen_rgb, componente, escala_u)
    return v_base if _validar_nucleo(contexto, componente) else None


def _evaluar_componente(
    contexto: _ContextoBusqueda, componente: _Componente
) -> tuple[float, VistaPieza] | None:
    if contexto.color == BLANCO:
        componente = _cuerpo_blanco(contexto, componente)
        if componente is None:
            return None
    v_base = _base_validada(contexto, componente)
    if v_base is None:
        return None
    izquierda, arriba, ancho, _ = componente.caja_local
    v_superior = arriba + FILA_INICIO_SUELO
    caja = (izquierda, v_superior, izquierda + ancho, v_base)
    vista = VistaPieza(
        u=componente.centro_u,
        v=float(v_base),
        caja=caja,
        area=componente.area,
        color=contexto.color,
    )
    return _coste_candidata(vista, contexto.tamano), vista


def _mejor_candidata(
    contexto: _ContextoBusqueda,
    estadisticas: np.ndarray,
    centroides: np.ndarray,
) -> tuple[VistaPieza, np.ndarray] | None:
    mejor_vista: VistaPieza | None = None
    mejor_indice = 0
    mejor_coste = math.inf
    for indice in range(1, len(estadisticas)):
        izquierda, arriba, ancho, alto, area = (
            int(valor) for valor in estadisticas[indice]
        )
        componente = _Componente(
            indice=indice,
            caja_local=(izquierda, arriba, ancho, alto),
            area=area,
            centro_u=float(centroides[indice][0]),
        )
        resultado = _evaluar_componente(contexto, componente)
        if resultado is not None and resultado[0] < mejor_coste:
            mejor_coste, mejor_vista = resultado
            mejor_indice = indice
    if mejor_vista is None:
        return None
    izquierda, arriba, derecha, base = mejor_vista.caja
    filas = slice(arriba - FILA_INICIO_SUELO, base - FILA_INICIO_SUELO)
    return mejor_vista, contexto.etiquetas[filas, izquierda:derecha] == mejor_indice


def _localizar(
    imagen: np.ndarray, color: str, tamano: str | None
) -> tuple[VistaPieza, np.ndarray] | None:
    color_canonico = _normalizar_color(color)
    if color_canonico is None:
        return None
    imagen_rgb = _preparar_imagen(imagen)
    recorte_rgb = imagen_rgb[FILA_INICIO_SUELO:]
    if color_canonico == BLANCO:
        canales = None
        mascara = _mascara_blanca(recorte_rgb)
    else:
        canales = _extraer_canales(recorte_rgb)
        mascara = _mascara_pieza(canales, color_canonico)
    mascara = _limpiar_mascara(mascara)
    _, etiquetas, estadisticas, centroides = cv2.connectedComponentsWithStats(mascara)
    contexto = _ContextoBusqueda(
        imagen_rgb=imagen_rgb,
        canales=canales,
        etiquetas=etiquetas,
        color=color_canonico,
        tamano=_normalizar_tamano(tamano),
    )
    return _mejor_candidata(contexto, estadisticas, centroides)


def _entrada_eje(
    centro: np.ndarray, direccion: np.ndarray, longitud: float
) -> np.ndarray:
    # Un rayo paralelo al par de caras no limita la entrada en el rectángulo.
    cara = centro - np.sign(direccion) * longitud / 2
    return np.divide(
        cara, direccion, out=np.zeros_like(direccion), where=direccion != 0
    )


def _perfil_base(mascara: np.ndarray, base: int) -> np.ndarray:
    # Con los pivotes hacia abajo, el borde salta entre el cuerpo y el suelo.
    escala = PENDIENTE_ESCALA_U * (base - HORIZONTE_V)
    radio = round(PASO_PIVOTES_CM * escala / 2)
    nucleo = np.ones((2 * radio + 1, 1), dtype=np.uint8)
    filas = base - mascara[::-1].argmax(axis=0).astype(np.float64)
    # El margen evita que el cierre aplane los extremos de una pieza de punta.
    perfil = cv2.morphologyEx(np.pad(filas, radio), cv2.MORPH_CLOSE, nucleo)
    return perfil[radio : radio + filas.size, 0]


def _error_perfil(diferencia: np.ndarray) -> np.ndarray:
    residuos = diferencia - np.median(diferencia, axis=1, keepdims=True)
    residuos = np.clip(residuos, -ANCHO_PIEZA_CM, ANCHO_PIEZA_CM)
    # Dos encajes de ancho similar pueden tener pendientes opuestas.
    mitad = (diferencia.shape[1] + 1) // 2
    izquierda = residuos[:, :mitad].mean(axis=1)
    derecha = residuos[:, -mitad:].mean(axis=1)
    return abs(residuos).mean(axis=1) + abs(izquierda - derecha) / 2


def _errores_encaje(borde: np.ndarray, centro_u: float, largo: float) -> np.ndarray:
    # Una fila por ángulo. Se proyectan las cuatro esquinas sobre el eje horizontal.
    profundidad = borde.min() + (largo * COSENO + ANCHO_PIEZA_CM * abs(SENO)) / 2
    lateral = (OBJETIVO_U - centro_u) * profundidad / FOCAL_HORIZONTAL_PX
    longitudinal = np.array([-1, -1, 1, 1]) * largo / 2
    transversal = np.array([-1, 1, 1, -1]) * ANCHO_PIEZA_CM / 2
    esquinas = (lateral + longitudinal * SENO + transversal * COSENO) / (
        profundidad + longitudinal * COSENO - transversal * SENO
    )
    amplitud = np.ptp(esquinas, axis=1, keepdims=True)
    columnas = (np.arange(borde.size) + 0.5) / borde.size
    rayos = esquinas.max(axis=1, keepdims=True) - amplitud * columnas
    frente = _entrada_eje(
        lateral * SENO + profundidad * COSENO, rayos * SENO + COSENO, largo
    )
    lado = _entrada_eje(
        lateral * COSENO - profundidad * SENO, rayos * COSENO - SENO, ANCHO_PIEZA_CM
    )
    # El rayo entra cuando ha cruzado ambas caras. La mediana absorbe el desfase de la base.
    diferencia = borde - np.maximum(frente, lado)
    error_ancho = abs(amplitud - borde.size / FOCAL_HORIZONTAL_PX) * profundidad
    return _error_perfil(diferencia) + error_ancho[:, 0] / 2


def _angulo_fiable(errores: np.ndarray, margen_cm: float) -> float | None:
    mejor = errores.argmin()
    if errores[mejor] > ANCHO_PIEZA_CM / 2:
        return None
    # Los dos extremos son intercambiables. Un costado puede cruzar el corte de ±90°.
    cercanos = ANGULOS[errores <= errores[mejor] + margen_cm]
    diferencias = (
        cercanos - ANGULOS[mejor] + CUARTO_VUELTA
    ) % MEDIA_VUELTA - CUARTO_VUELTA
    if np.ptp(diferencias) > 2 * INCERTIDUMBRE_MAXIMA_GRADOS:
        return None
    centro = ANGULOS[mejor] + (diferencias.min() + diferencias.max()) / 2
    return float(CUARTO_VUELTA - (CUARTO_VUELTA - centro) % MEDIA_VUELTA)


# --- API pública ---


def buscar(
    imagen: np.ndarray,
    color: str,
    tamano: str | None = None,
) -> VistaPieza | None:
    """Devuelve la pieza más cercana al objetivo del color pedido, o None si hay duda."""
    resultado = _localizar(imagen, color, tamano)
    return resultado[0] if resultado is not None else None


def orientacion(imagen: np.ndarray, color: str, tamano: str) -> float | None:
    """Ángulo en (-90, 90] desde la punta, positivo si el extremo lejano queda a la izquierda."""
    medida = _normalizar_tamano(tamano)
    if medida is None or medida == "2x2":
        return None
    resultado = _localizar(imagen, color, medida)
    if resultado is None:
        return None
    vista, mascara = resultado
    izquierda, _, derecha, base = vista.caja
    if izquierda == 0 or derecha == ANCHO_REFERENCIA or base == ALTO_REFERENCIA:
        return None
    if not mascara.any(axis=0).all():
        return None
    filas = _perfil_base(mascara, base)
    borde = CONSTANTE_PROFUNDIDAD / (filas - HORIZONTE_V)
    centro_u = (izquierda + derecha - 1) / 2
    errores = _errores_encaje(borde, centro_u, LARGO_PIEZA_CM[medida])
    # Variación de profundidad correspondiente a un píxel en la base.
    margen_cm = borde.min() ** 2 / CONSTANTE_PROFUNDIDAD
    return _angulo_fiable(errores, margen_cm)


def desvio(vista: VistaPieza) -> tuple[float, float]:
    """Desplazamiento (avance_cm, lateral_cm) de la base; lateral positivo hacia la izquierda."""
    altura_sobre_horizonte = max(vista.v - HORIZONTE_V, MARGEN_HORIZONTE_PX)
    altura_objetivo = OBJETIVO_V - HORIZONTE_V
    avance_cm = CONSTANTE_PROFUNDIDAD * (
        1.0 / altura_sobre_horizonte - 1.0 / altura_objetivo
    )
    escala_u = PENDIENTE_ESCALA_U * altura_sobre_horizonte
    lateral_cm = -(vista.u - OBJETIVO_U) / escala_u
    return avance_cm, lateral_cm


def centrada(desvio_cm: tuple[float, float]) -> bool:
    """Comprueba si el desvío está dentro de la tolerancia de centrado."""
    avance_cm, lateral_cm = desvio_cm
    return math.hypot(avance_cm, lateral_cm) <= TOLERANCIA_CENTRADO_CM


def orden(desvio_cm: tuple[float, float]) -> tuple[float, float, float]:
    """Orden (avance, lateral, 0.0) en escala de mover_base (1.0 = 10 cm/s)."""
    avance_cm, lateral_cm = desvio_cm
    avance = GANANCIA_PROPORCIONAL * avance_cm
    lateral = GANANCIA_PROPORCIONAL * lateral_cm
    norma = math.hypot(avance, lateral)
    if norma > VELOCIDAD_MAXIMA:
        escala = VELOCIDAD_MAXIMA / norma
        avance *= escala
        lateral *= escala
    return avance, lateral, GIRO_NULO
