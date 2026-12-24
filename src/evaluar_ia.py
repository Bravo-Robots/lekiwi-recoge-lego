"""Evalúa un modelo de IA contra el corpus de frases de órdenes y mide aciertos y tiempos."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from configuracion_ia import RUTA_ARCHIVO_DEFECTO, conexion_activa
from interprete_ia import ErrorInterprete, interpretar_con_ia

# --- Constantes ---

RUTA_CORPUS_DEFECTO = (
    Path(__file__).resolve().parent / "datos_prueba" / "frases_ordenes.json"
)
MS_POR_SEGUNDO = 1000.0


# --- Tipos ---


@dataclass(frozen=True)
class ResultadoCaso:
    categoria: str
    frase: str
    acierto: bool
    tiempo_ms: float
    esperado: dict[str, Any]
    obtenido: dict[str, Any]
    motivo_fallo: str = ""


# --- Internas ---


def _parsear_argumentos(argumentos: list[str] | None = None) -> argparse.Namespace:
    analizador = argparse.ArgumentParser(
        description="Evalúa la IA activa contra el corpus de frases de órdenes."
    )
    analizador.add_argument(
        "--corpus",
        type=Path,
        default=RUTA_CORPUS_DEFECTO,
        help="Ruta al archivo JSON del corpus.",
    )
    analizador.add_argument(
        "--config",
        type=Path,
        default=RUTA_ARCHIVO_DEFECTO,
        help="Ruta al archivo de configuración de IA.",
    )
    analizador.add_argument(
        "--modelo",
        type=str,
        default="",
        help="Sustituye el nombre del modelo de la conexión activa para comparar.",
    )
    return analizador.parse_args(argumentos)


def _motivo_contiene(respuesta: dict[str, Any], caso: dict[str, Any]) -> bool:
    motivo = str(respuesta.get("motivo", "")).lower()
    return all(dato.lower() in motivo for dato in caso.get("motivo_contiene", []))


def _resumen_categorias(resultados: list[ResultadoCaso]) -> list[str]:
    por_categoria: dict[str, list[bool]] = {}
    for caso in resultados:
        por_categoria.setdefault(caso.categoria, []).append(caso.acierto)
    lineas = ["Por categoría:"]
    for categoria, marcas in sorted(por_categoria.items()):
        ok = sum(marcas)
        total = len(marcas)
        lineas.append(f"  - {categoria}: {ok}/{total}")
    return lineas


# --- API pública ---


def cargar_corpus(ruta: Path = RUTA_CORPUS_DEFECTO) -> list[dict[str, Any]]:
    """Carga el corpus JSON de frases y planes esperados."""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, list) or not datos:
        raise ValueError("El corpus debe ser una lista no vacía.")
    return datos


def evaluar_frase(conexion: dict[str, Any], caso: dict[str, Any]) -> ResultadoCaso:
    """Evalúa una sola frase directamente contra el modelo, sin reglas de lenguaje."""
    frase = caso["frase"]
    esperado = {"accion": caso["accion"], "pasos": caso["pasos"]}
    contexto = caso.get("contexto")
    inicio = time.perf_counter()
    try:
        respuesta = interpretar_con_ia(conexion, frase, contexto)
    except ErrorInterprete as error:
        tiempo_ms = (time.perf_counter() - inicio) * MS_POR_SEGUNDO
        return ResultadoCaso(
            categoria=caso.get("categoria", "general"),
            frase=frase,
            acierto=False,
            tiempo_ms=tiempo_ms,
            esperado=esperado,
            obtenido={"accion": "error", "pasos": []},
            motivo_fallo=str(error),
        )
    tiempo_ms = (time.perf_counter() - inicio) * MS_POR_SEGUNDO
    obtenido = {
        "accion": respuesta.get("accion", "ninguna"),
        "pasos": respuesta.get("pasos", []),
    }
    acierto = obtenido == esperado and _motivo_contiene(respuesta, caso)
    motivo_fallo = (
        "" if acierto else str(respuesta.get("motivo") or "Plan distinto al esperado.")
    )
    return ResultadoCaso(
        categoria=caso.get("categoria", "general"),
        frase=frase,
        acierto=acierto,
        tiempo_ms=tiempo_ms,
        esperado=esperado,
        obtenido=obtenido,
        motivo_fallo=motivo_fallo,
    )


def evaluar_corpus(
    conexion: dict[str, Any],
    corpus: list[dict[str, Any]],
    al_terminar: Callable[[int, ResultadoCaso], None] | None = None,
) -> list[ResultadoCaso]:
    """Ejecuta todas las frases del corpus sobre la conexión dada."""
    resultados: list[ResultadoCaso] = []
    for indice, caso in enumerate(corpus, start=1):
        resultado = evaluar_frase(conexion, caso)
        resultados.append(resultado)
        if al_terminar is not None:
            al_terminar(indice, resultado)
    return resultados


def formatear_linea_caso(indice: int, item: ResultadoCaso) -> str:
    """Formatea el resultado de una frase para imprimirlo al terminar."""
    marca = "OK  " if item.acierto else "FAIL"
    lineas = [f"[{indice:02d}] {marca} ({item.tiempo_ms:6.1f} ms) {item.frase}"]
    if not item.acierto:
        lineas.append(f"     esperado: {item.esperado}")
        lineas.append(f"     obtenido: {item.obtenido} ({item.motivo_fallo})")
    return "\n".join(lineas)


def formatear_resumen(resultados: list[ResultadoCaso]) -> str:
    """Formatea el resumen global y por categoría sin clave ni dirección."""
    total = len(resultados)
    aciertos = sum(1 for item in resultados if item.acierto)
    fallos = total - aciertos
    tiempos = [item.tiempo_ms for item in resultados]
    total_ms = sum(tiempos)
    media_ms = statistics.mean(tiempos) if tiempos else 0.0
    mediana_ms = statistics.median(tiempos) if tiempos else 0.0
    porcentaje = (aciertos / total * 100.0) if total else 0.0
    lineas = [
        "",
        f"Resultado: {aciertos}/{total} aciertos ({porcentaje:.1f} %), {fallos} fallos.",
        (
            f"Tiempos: total {total_ms / MS_POR_SEGUNDO:.2f} s | "
            f"media {media_ms:.1f} ms | mediana {mediana_ms:.1f} ms"
        ),
        "",
        *_resumen_categorias(resultados),
    ]
    return "\n".join(lineas)


def formatear_informe(modelo: str, resultados: list[ResultadoCaso]) -> str:
    """Genera un informe completo con aciertos, fallos y tiempos sin clave ni dirección."""
    lineas = [f"Evaluación IA — modelo: {modelo}", ""]
    for indice, item in enumerate(resultados, start=1):
        lineas.append(formatear_linea_caso(indice, item))
    lineas.append(formatear_resumen(resultados))
    return "\n".join(lineas)


def main(argumentos: list[str] | None = None) -> int:
    """Punto de entrada CLI: imprime cada frase al terminarla y el resumen al final."""
    opciones = _parsear_argumentos(argumentos)
    conexion = conexion_activa(opciones.config)
    if conexion is None:
        print(
            "No hay ninguna IA activa en Configuración. Activa una primero.",
            file=sys.stderr,
        )
        return 1
    if opciones.modelo.strip():
        conexion = {**conexion, "modelo": opciones.modelo.strip()}
    corpus = cargar_corpus(opciones.corpus)
    print(
        f"Evaluación IA — modelo: {conexion.get('modelo', 'desconocido')}\n", flush=True
    )
    resultados = evaluar_corpus(
        conexion,
        corpus,
        al_terminar=lambda indice, item: print(
            formatear_linea_caso(indice, item), flush=True
        ),
    )
    print(formatear_resumen(resultados), flush=True)
    return 0


# --- Entrada ---

if __name__ == "__main__":
    raise SystemExit(main())
