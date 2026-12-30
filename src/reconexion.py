"""Habla con arrancar_teleop.sh para volver a lanzar el programa del robot."""

import re
import socket
from os import SEEK_END
from pathlib import Path

# --- Constantes ---

PUERTO_ORDENES = 5555
ESPERA_PUERTO_S = 0.3
CAIDO = "caido"
RELANZAR = "relanzar"
LISTO = "listo"
REGISTRO = "registro.log"
BYTES_FINALES = 8192
MOTORES = {
    1: "giro del hombro",
    2: "hombro",
    3: "codo",
    4: "muñeca",
    5: "giro de la muñeca",
    6: "pinza",
    7: "rueda izquierda",
    8: "rueda trasera",
    9: "rueda derecha",
}
MOTOR_CITADO = re.compile(r"motor ID (\d+)")
MOTORES_AUSENTES = re.compile(r"Missing motor IDs:((?:\s*- \d+[^\n]*)+)")
CAUSAS = (
    (
        re.compile(r"anterior sigue en marcha"),
        (
            "El programa anterior del robot sigue en marcha. Espera unos segundos y "
            "repite; si sigue igual, apaga y enciende el robot."
        ),
    ),
    (
        re.compile(
            r"timed out|No route to host|Connection refused|not responding|"
            r"unreachable|Connection reset|Broken pipe"
        ),
        "El robot no responde por la red. Comprueba que está encendido y espera a que arranque.",
    ),
    (
        re.compile(r"motor IDs|sync read|There is no status packet"),
        "Los motores del robot no responden. Revisa su alimentación y el cable.",
    ),
    (
        re.compile(r"[Cc]amera"),
        "Una cámara del robot no responde. Revisa su USB; si la has cambiado de sitio, repite la línea de instalar.",
    ),
    (
        re.compile(r"PARADA_CONFIRMADA"),
        "El programa del robot terminó y soltó los motores.",
    ),
)
CAUSA_DESCONOCIDA = "El programa del robot se ha parado."


# --- Internas ---


def _motores_citados(texto):
    ausentes = MOTORES_AUSENTES.search(texto)
    if ausentes:
        return re.findall(r"- (\d+)", ausentes[1])
    return MOTOR_CITADO.findall(texto)


# --- API pública ---


def explicar_fallo(texto: str) -> str:
    """Traduce el error de LeRobot o de ssh a lo que hay que revisar."""
    numeros = sorted({int(numero) for numero in _motores_citados(texto)} & set(MOTORES))
    if numeros:
        nombres = ", ".join(f"{numero} ({MOTORES[numero]})" for numero in numeros)
        return f"No responde el motor {nombres}. Revisa su cable."
    for expresion, causa in CAUSAS:
        if expresion.search(texto):
            return causa
    return CAUSA_DESCONOCIDA


class CanalHost:
    """Carpeta compartida con el script, el único que lanza y para el programa del robot."""

    def __init__(self, carpeta: Path, ip: str) -> None:
        self._carpeta = carpeta
        self._ip = ip

    def caido(self) -> bool:
        return (self._carpeta / CAIDO).exists()

    def causa(self) -> str:
        try:
            with (self._carpeta / REGISTRO).open("rb") as registro:
                tamano = registro.seek(0, SEEK_END)
                registro.seek(max(0, tamano - BYTES_FINALES))
                final = registro.read()
        except OSError:
            return CAUSA_DESCONOCIDA
        return explicar_fallo(final.decode(errors="replace"))

    def relanzar(self) -> None:
        (self._carpeta / RELANZAR).touch()

    def relanzando(self) -> bool:
        return (self._carpeta / RELANZAR).exists()

    def escucha(self) -> bool:
        try:
            with socket.create_connection((self._ip, PUERTO_ORDENES), ESPERA_PUERTO_S):
                pass
        except OSError:
            return False
        # Sin esta marca, el script cancela el arranque si la app se cierra.
        (self._carpeta / LISTO).touch()
        return True
