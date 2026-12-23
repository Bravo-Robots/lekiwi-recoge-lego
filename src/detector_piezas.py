"""Teselas en coordenadas de la imagen original, con extremos finales exclusivos."""

import json
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import cv2
import numpy as np

# --- Constantes ---

LADO = 320
SOLAPE = 64
PASO = LADO - SOLAPE
AMPLIACION = 2
ENTRADA = LADO * AMPLIACION
FONDO = (114,) * 3
MARGEN_INTERIOR = 2
IOU_DUPLICADO = 0.5
IOU_DISTINTO_COLOR = 0.7
CONFIANZA = 0.35
MAXIMO_CANAL = 255


# --- Tipos ---


@dataclass(frozen=True)
class Deteccion:
    etiqueta: str
    confianza: float
    caja: tuple[float, float, float, float]


# --- Internas ---


def _inicios(inicio, fin, desplazamiento):
    ultimo = max(inicio, fin - LADO)
    interiores = range(inicio + desplazamiento, ultimo, PASO)
    return sorted({inicio, *interiores, ultimo})


def _cortada(caja, tesela, limites_imagen):
    return any(
        borde != limite and abs(valor - borde) <= MARGEN_INTERIOR
        for valor, borde, limite in zip(caja, tesela, limites_imagen)
    )


def _duplicada(primera, segunda):
    mismo_color = primera.etiqueta.split()[-1] == segunda.etiqueta.split()[-1]
    umbral = IOU_DUPLICADO if mismo_color else IOU_DISTINTO_COLOR
    return iou(primera.caja, segunda.caja) >= umbral


# --- API pública ---


def teselas(zona, desplazamiento=(0, 0)):
    izquierda, arriba, derecha, abajo = zona
    columnas = _inicios(izquierda, derecha, desplazamiento[0])
    filas = _inicios(arriba, abajo, desplazamiento[1])
    for y, x in product(filas, columnas):
        yield x, y, min(x + LADO, derecha), min(y + LADO, abajo)


def ampliar(imagen, tesela):
    x, y, derecha, abajo = tesela
    parte = imagen[y:abajo, x:derecha]
    faltan_y, faltan_x = LADO - parte.shape[0], LADO - parte.shape[1]
    if faltan_x or faltan_y:
        parte = cv2.copyMakeBorder(
            parte, 0, faltan_y, 0, faltan_x, cv2.BORDER_CONSTANT, value=FONDO
        )
    return cv2.resize(parte, (ENTRADA, ENTRADA))


def interseccion(primera, segunda):
    return (
        max(primera[0], segunda[0]),
        max(primera[1], segunda[1]),
        min(primera[2], segunda[2]),
        min(primera[3], segunda[3]),
    )


def area(caja):
    x, y, derecha, abajo = caja
    return max(0, derecha - x) * max(0, abajo - y)


def iou(primera, segunda):
    comun = area(interseccion(primera, segunda))
    return comun / (area(primera) + area(segunda) - comun) if comun else 0.0


def caja_global(local, tesela):
    origen = tesela[:2] * 2
    completa = tuple(base + valor / AMPLIACION for base, valor in zip(origen, local))
    return interseccion(completa, tesela)


def unir(detecciones):
    elegidas = []
    for candidata in sorted(
        detecciones, key=lambda pieza: pieza.confianza, reverse=True
    ):
        if not any(_duplicada(candidata, otra) for otra in elegidas):
            elegidas.append(candidata)
    return elegidas


class DetectorPiezas:
    def __init__(self, ruta_modelo):
        ruta = Path(ruta_modelo).resolve(strict=True)
        import torch
        import torchvision  # noqa: F401  Registra torchvision::nms para TorchScript.

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA no disponible")
        extra = {"config.txt": ""}
        self._modelo = torch.jit.load(
            str(ruta), map_location="cuda", _extra_files=extra
        )
        # Media precisión: 58 ms por imagen en vez de 94 en la RTX 4060.
        self._modelo = self._modelo.half().eval()
        self._nombres = json.loads(extra["config.txt"])["names"]

    def _inferir(self, imagen, ventanas):
        import torch

        lote = np.stack([ampliar(imagen, ventana) for ventana in ventanas])
        with torch.inference_mode():
            entrada = torch.from_numpy(lote).cuda().flip(-1).permute(0, 3, 1, 2)
            salida = self._modelo(entrada.contiguous().half() / MAXIMO_CANAL)
            if isinstance(salida, (tuple, list)):
                salida = salida[0]
            return salida.float().cpu().numpy()

    def _predicciones(self, resultado, recorte):
        tesela, limites_imagen = recorte
        for *local, confianza, clase in resultado[resultado[:, 4] > CONFIANZA].tolist():
            caja = caja_global(local, tesela)
            if area(caja) and not _cortada(caja, tesela, limites_imagen):
                yield Deteccion(self._nombres[str(int(clase))], confianza, caja)

    def detectar(self, imagen_bgr, zona) -> list[Deteccion]:
        alto, ancho = imagen_bgr.shape[:2]
        limites_imagen = (0, 0, ancho, alto)
        zona = zona or limites_imagen
        if not (0 <= zona[0] < zona[2] <= ancho and 0 <= zona[1] < zona[3] <= alto):
            raise ValueError(f"Zona inválida: {zona}")
        ventanas = list(teselas(zona))
        resultados = self._inferir(imagen_bgr, ventanas)
        return unir(
            pieza
            for resultado, ventana in zip(resultados, ventanas, strict=True)
            for pieza in self._predicciones(resultado, (ventana, limites_imagen))
        )
