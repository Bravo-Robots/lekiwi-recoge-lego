"""Foto y datos de cada intento de coger, para ver después por qué falló."""

import json
import threading
from contextlib import suppress
from datetime import datetime
from pathlib import Path

import cv2

# --- Constantes ---

CARPETA = Path.home() / ".local" / "state" / "lekiwi" / "intentos"
MAXIMO_FOTOS = 300


# --- Internas ---


def _guardar(vista, datos):
    ahora = datetime.now().astimezone()
    foto = f"{ahora:%Y%m%d-%H%M%S-%f}.jpg" if vista else None
    linea = {"hora": ahora.isoformat(timespec="seconds"), "foto": foto, **datos}
    CARPETA.mkdir(parents=True, exist_ok=True)
    with (CARPETA / "intentos.jsonl").open("a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(linea, ensure_ascii=False) + "\n")
    if vista:
        cv2.imwrite(str(CARPETA / foto), cv2.cvtColor(vista[1], cv2.COLOR_RGB2BGR))
    for sobrante in sorted(CARPETA.glob("*.jpg"))[:-MAXIMO_FOTOS]:
        sobrante.unlink()


def _guardar_si_puede(vista, datos):
    with suppress(Exception):
        _guardar(vista, datos)


# --- API pública ---


def anotar(vista, datos):
    """`vista` es (instante, imagen RGB) o None. No hace esperar al control del robot."""
    hilo = threading.Thread(target=_guardar_si_puede, args=(vista, datos), daemon=True)
    hilo.start()
    return hilo
