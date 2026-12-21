from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# --- Constantes ---

DPI_IMPRESION = 300
MM_POR_PULGADA = 25.4
ANCHO_A4_MM = 210
ALTO_A4_MM = 297

DICCIONARIO_ARUCO = cv2.aruco.DICT_4X4_50
BORDE_BLANCO_MM = 15
TAMANO_ROBOT_MM = 110
TAMANO_SUELO_MM = 90
MARCA_CORTE_MM = 6

COLOR_BLANCO = (255, 255, 255)
COLOR_NEGRO = (0, 0, 0)
COLOR_GUIA = (160, 160, 160)

RUTA_SALIDA_PDF = (
    Path(__file__).resolve().parent.parent / "arucos" / "arucos_lekiwi_A4.pdf"
)
RUTA_FUENTE_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


# --- Tipos ---


@dataclass(frozen=True)
class EspecificacionMarcador:
    identificador: int
    titulo: str
    tamano_mm: int
    centro_x_mm: float
    centro_y_mm: float


# --- Internas ---


def _mm_a_pixeles(milimetros: float) -> int:
    return round(milimetros * DPI_IMPRESION / MM_POR_PULGADA)


def _cargar_fuente(tamano_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(RUTA_FUENTE_MONO, tamano_px)
    except OSError:
        return ImageFont.load_default()


def _crear_lienzo_a4() -> Image.Image:
    ancho_px = _mm_a_pixeles(ANCHO_A4_MM)
    alto_px = _mm_a_pixeles(ALTO_A4_MM)
    return Image.new("RGB", (ancho_px, alto_px), COLOR_BLANCO)


def _dibujar_marcas_corte(
    dibujo: ImageDraw.ImageDraw, caja_total: tuple[int, int, int, int]
) -> None:
    x0, y0, x1, y1 = caja_total
    largo = _mm_a_pixeles(MARCA_CORTE_MM)
    dibujo.rectangle([x0, y0, x1, y1], outline=COLOR_GUIA, width=2)
    for x, dx in ((x0, -largo), (x1, largo)):
        dibujo.line([(x, y0), (x + dx, y0)], fill=COLOR_NEGRO, width=2)
        dibujo.line([(x, y1), (x + dx, y1)], fill=COLOR_NEGRO, width=2)
    for y, dy in ((y0, -largo), (y1, largo)):
        dibujo.line([(x0, y), (x0, y + dy)], fill=COLOR_NEGRO, width=2)
        dibujo.line([(x1, y), (x1, y + dy)], fill=COLOR_NEGRO, width=2)


def _pegar_marcador(lienzo: Image.Image, marcador: EspecificacionMarcador) -> None:
    diccionario = cv2.aruco.getPredefinedDictionary(DICCIONARIO_ARUCO)
    lado_px = _mm_a_pixeles(marcador.tamano_mm)
    matriz = cv2.aruco.generateImageMarker(diccionario, marcador.identificador, lado_px)
    imagen_aruco = Image.fromarray(np.stack([matriz] * 3, axis=-1))

    centro_x = _mm_a_pixeles(marcador.centro_x_mm)
    centro_y = _mm_a_pixeles(marcador.centro_y_mm)
    borde_px = _mm_a_pixeles(BORDE_BLANCO_MM)

    x0 = centro_x - lado_px // 2
    y0 = centro_y - lado_px // 2
    lienzo.paste(imagen_aruco, (x0, y0))

    dibujo = ImageDraw.Draw(lienzo)
    caja_total = (
        x0 - borde_px,
        y0 - borde_px,
        x0 + lado_px + borde_px,
        y0 + lado_px + borde_px,
    )
    _dibujar_marcas_corte(dibujo, caja_total)

    fuente = _cargar_fuente(_mm_a_pixeles(4.5))
    etiqueta = f"ID {marcador.identificador} - {marcador.titulo} ({marcador.tamano_mm // 10}x{marcador.tamano_mm // 10} cm)"
    dibujo.text(
        (caja_total[0], caja_total[3] + _mm_a_pixeles(3)),
        etiqueta,
        fill=COLOR_NEGRO,
        font=fuente,
    )


def _dibujar_regla_escala(
    lienzo: Image.Image, centro_x_mm: float, posicion_y_mm: float
) -> None:
    dibujo = ImageDraw.Draw(lienzo)
    fuente = _cargar_fuente(_mm_a_pixeles(3.5))
    largo_px = _mm_a_pixeles(100)
    centro_px = _mm_a_pixeles(centro_x_mm)
    x0 = centro_px - largo_px // 2
    y0 = _mm_a_pixeles(posicion_y_mm)
    dibujo.line([(x0, y0), (x0 + largo_px, y0)], fill=COLOR_NEGRO, width=4)
    dibujo.line([(x0, y0 - 15), (x0, y0 + 15)], fill=COLOR_NEGRO, width=4)
    dibujo.line(
        [(x0 + largo_px, y0 - 15), (x0 + largo_px, y0 + 15)], fill=COLOR_NEGRO, width=4
    )
    texto = "Escala 10,0 cm (imprimir al 100%)"
    dibujo.text((centro_px, y0 + 26), texto, fill=COLOR_NEGRO, font=fuente, anchor="ma")


def _generar_paginas() -> list[Image.Image]:
    pagina_robot = _crear_lienzo_a4()
    _pegar_marcador(
        pagina_robot,
        EspecificacionMarcador(10, "Encima LeKiwi", TAMANO_ROBOT_MM, 105, 130),
    )
    _dibujar_regla_escala(pagina_robot, 105, 250)

    pagina_fondo = _crear_lienzo_a4()
    _pegar_marcador(
        pagina_fondo,
        EspecificacionMarcador(0, "Suelo Fondo Izq", TAMANO_SUELO_MM, 105, 75),
    )
    _pegar_marcador(
        pagina_fondo,
        EspecificacionMarcador(1, "Suelo Fondo Der", TAMANO_SUELO_MM, 105, 215),
    )

    pagina_frente = _crear_lienzo_a4()
    _pegar_marcador(
        pagina_frente,
        EspecificacionMarcador(2, "Suelo Del. Der", TAMANO_SUELO_MM, 105, 75),
    )
    _pegar_marcador(
        pagina_frente,
        EspecificacionMarcador(3, "Suelo Del. Izq", TAMANO_SUELO_MM, 105, 215),
    )

    pagina_caja = _crear_lienzo_a4()
    _pegar_marcador(
        pagina_caja, EspecificacionMarcador(4, "Caja Fija", TAMANO_SUELO_MM, 105, 130)
    )
    _dibujar_regla_escala(pagina_caja, 105, 250)

    return [pagina_robot, pagina_fondo, pagina_frente, pagina_caja]


# --- API pública ---


def generar_pdf_arucos(ruta_salida: Path) -> Path:
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)
    paginas = _generar_paginas()
    paginas[0].save(
        ruta_salida,
        "PDF",
        resolution=DPI_IMPRESION,
        save_all=True,
        append_images=paginas[1:],
    )
    return ruta_salida


# --- Punto de entrada ---


def main() -> None:
    ruta = generar_pdf_arucos(RUTA_SALIDA_PDF)
    print(f"PDF generado en: {ruta}")


if __name__ == "__main__":
    main()
