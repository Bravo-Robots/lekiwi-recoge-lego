from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

# --- Constantes ---

RUTA_ARCHIVO_ADMIN = Path.home() / ".config" / "lekiwi" / "admin.json"
VERSION_ESQUEMA = 1

PERMISOS_CARPETA = 0o700
PERMISOS_ARCHIVO = 0o600
BYTES_SAL = 16
BYTES_SUFIJO_TEMPORAL = 8

PIN_MINIMO = 4
PIN_MAXIMO = 8

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_LONGITUD = 32

MAX_FALLOS_SEGUIDOS = 5
ESPERA_BLOQUEO_SEGUNDOS = 30.0

HTTP_PETICION_INVALIDA = 400
HTTP_PROHIBIDO = 403
HTTP_CONFLICTO = 409
HTTP_DEMASIADAS_PETICIONES = 429

MENSAJE_PIN_INVALIDO = f"El PIN debe tener entre {PIN_MINIMO} y {PIN_MAXIMO} cifras."
MENSAJE_PIN_INCORRECTO = "PIN incorrecto."
MENSAJE_ERROR_GUARDADO = (
    "No se pudo guardar la configuración del modo admin. Revisa permisos y espacio."
)
AVISO_SALIR_SIN_GUARDAR = (
    "Has salido del modo admin, pero no se pudo guardar el cambio: "
    "en el próximo arranque puede volver a entrar solo."
)


# --- Tipos ---


class ErrorModoAdmin(Exception):
    def __init__(self, mensaje: str, codigo_http: int = HTTP_PETICION_INVALIDA) -> None:
        super().__init__(mensaje)
        self.codigo_http = codigo_http


# --- Internas ---


def _validar_pin(pin: Any) -> str:
    if not isinstance(pin, str):
        raise ErrorModoAdmin(MENSAJE_PIN_INVALIDO, HTTP_PETICION_INVALIDA)
    limpio = pin.strip()
    longitud_valida = PIN_MINIMO <= len(limpio) <= PIN_MAXIMO
    solo_cifras = limpio.isascii() and limpio.isdigit()
    if not (longitud_valida and solo_cifras):
        raise ErrorModoAdmin(MENSAJE_PIN_INVALIDO, HTTP_PETICION_INVALIDA)
    return limpio


def _derivar_hash(pin: str, sal: bytes) -> bytes:
    return hashlib.scrypt(
        pin.encode("ascii"),
        salt=sal,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_LONGITUD,
    )


def _decodificar_hex(valor: Any, longitud_bytes: int) -> bytes | None:
    if not isinstance(valor, str):
        return None
    try:
        decodificado = bytes.fromhex(valor)
    except ValueError:
        return None
    return decodificado if len(decodificado) == longitud_bytes else None


def _leer_archivo_admin(ruta_archivo: Path) -> tuple[bytes, bytes, bool] | None:
    if not ruta_archivo.exists():
        return None
    try:
        datos = json.loads(ruta_archivo.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(datos, dict) or datos.get("version") != VERSION_ESQUEMA:
        return None
    sal = _decodificar_hex(datos.get("sal"), BYTES_SAL)
    resumen = _decodificar_hex(datos.get("hash"), SCRYPT_LONGITUD)
    recordar = datos.get("recordar", False)
    if sal is None or resumen is None or not isinstance(recordar, bool):
        return None
    return sal, resumen, recordar


def _escribir_archivo_atomico(ruta_archivo: Path, datos: dict[str, Any]) -> None:
    carpeta = ruta_archivo.parent
    carpeta.mkdir(parents=True, exist_ok=True, mode=PERMISOS_CARPETA)
    os.chmod(carpeta, PERMISOS_CARPETA)
    sufijo = secrets.token_hex(BYTES_SUFIJO_TEMPORAL)
    ruta_temporal = carpeta / f".{ruta_archivo.name}.{sufijo}.temporal"
    contenido = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    descriptor = os.open(
        ruta_temporal,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        PERMISOS_ARCHIVO,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            archivo.write(contenido)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.chmod(ruta_temporal, PERMISOS_ARCHIVO)
        os.replace(ruta_temporal, ruta_archivo)
    except Exception:
        if ruta_temporal.exists():
            ruta_temporal.unlink(missing_ok=True)
        raise


def _construir_datos_archivo(
    sal: bytes, resumen: bytes, recordar: bool
) -> dict[str, Any]:
    return {
        "version": VERSION_ESQUEMA,
        "sal": sal.hex(),
        "hash": resumen.hex(),
        "recordar": recordar,
    }


def _guardar_datos_admin(ruta_archivo: Path, datos: dict[str, Any]) -> None:
    try:
        _escribir_archivo_atomico(ruta_archivo, datos)
    except OSError as error:
        raise ErrorModoAdmin(MENSAJE_ERROR_GUARDADO, HTTP_CONFLICTO) from error


# --- API pública ---


class ModoAdmin:
    def __init__(
        self,
        ruta_archivo: Path = RUTA_ARCHIVO_ADMIN,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ruta_archivo = Path(ruta_archivo)
        self._reloj = reloj
        self._cerrojo = threading.Lock()
        self._sal: bytes | None = None
        self._hash: bytes | None = None
        self._recordar = False
        self._activo = False
        self._fallos = 0
        self._bloqueo_hasta = 0.0
        guardado = _leer_archivo_admin(self._ruta_archivo)
        if guardado is not None:
            self._sal, self._hash, self._recordar = guardado
            self._activo = self._recordar

    @property
    def activo(self) -> bool:
        with self._cerrojo:
            return self._activo

    @property
    def pin_creado(self) -> bool:
        with self._cerrojo:
            return self._hash is not None

    def estado(self) -> dict[str, bool]:
        with self._cerrojo:
            return {
                "activo": self._activo,
                "pin_creado": self._hash is not None,
            }

    def entrar(self, pin: str, recordar: bool = False) -> None:
        if not isinstance(recordar, bool):
            raise ErrorModoAdmin(
                "El campo recordar debe ser booleano.", HTTP_PETICION_INVALIDA
            )
        with self._cerrojo:
            ahora = self._reloj()
            self._exigir_sin_bloqueo(ahora)
            pin_limpio = _validar_pin(pin)
            if self._hash is None:
                self._crear_pin(pin_limpio, recordar)
                return
            self._comprobar_pin(pin_limpio, recordar)

    def salir(self) -> str | None:
        with self._cerrojo:
            aviso = self._desactivar_recordar()
            self._activo = False
            return aviso

    def _desactivar_recordar(self) -> str | None:
        if not self._recordar or self._hash is None:
            return None
        assert self._sal is not None
        datos = _construir_datos_archivo(self._sal, self._hash, False)
        try:
            _guardar_datos_admin(self._ruta_archivo, datos)
        except ErrorModoAdmin:
            return AVISO_SALIR_SIN_GUARDAR
        self._recordar = False
        return None

    def _exigir_sin_bloqueo(self, ahora: float) -> None:
        if ahora >= self._bloqueo_hasta:
            return
        restante = max(1, math.ceil(self._bloqueo_hasta - ahora))
        raise ErrorModoAdmin(
            f"Demasiados intentos fallidos. Espera {restante} s.",
            HTTP_DEMASIADAS_PETICIONES,
        )

    def _registrar_fallo(self, ahora: float) -> None:
        self._fallos += 1
        if self._fallos >= MAX_FALLOS_SEGUIDOS:
            self._fallos = 0
            self._bloqueo_hasta = ahora + ESPERA_BLOQUEO_SEGUNDOS
            espera = int(ESPERA_BLOQUEO_SEGUNDOS)
            raise ErrorModoAdmin(
                f"{MENSAJE_PIN_INCORRECTO} Espera {espera} s antes de volver a intentarlo.",
                HTTP_PROHIBIDO,
            )
        raise ErrorModoAdmin(MENSAJE_PIN_INCORRECTO, HTTP_PROHIBIDO)

    def _crear_pin(self, pin_limpio: str, recordar: bool) -> None:
        sal = secrets.token_bytes(BYTES_SAL)
        resumen = _derivar_hash(pin_limpio, sal)
        datos = _construir_datos_archivo(sal, resumen, recordar)
        _guardar_datos_admin(self._ruta_archivo, datos)
        self._sal = sal
        self._hash = resumen
        self._recordar = recordar
        self._activo = True
        self._fallos = 0
        self._bloqueo_hasta = 0.0

    def _comprobar_pin(self, pin_limpio: str, recordar: bool) -> None:
        assert self._sal is not None and self._hash is not None
        resumen = _derivar_hash(pin_limpio, self._sal)
        if not secrets.compare_digest(resumen, self._hash):
            self._registrar_fallo(self._reloj())
        if recordar != self._recordar:
            datos = _construir_datos_archivo(self._sal, self._hash, recordar)
            _guardar_datos_admin(self._ruta_archivo, datos)
            self._recordar = recordar
        self._fallos = 0
        self._bloqueo_hasta = 0.0
        self._activo = True
