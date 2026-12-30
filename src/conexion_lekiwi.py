"""Conecta el cliente del LeKiwi (Pi por wifi) y el brazo leader (USB del PC)."""

import contextlib
import sys
from pathlib import Path

import zmq
from lerobot.cameras.opencv import OpenCVCameraConfig
from lerobot.robots.lekiwi import LeKiwiClient, LeKiwiClientConfig
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig

# --- Constantes ---

ANCHO_CAMARA = 640
ALTO_CAMARA = 480
FPS_CAMARA = 30
FORMATO_CAMARA = "MJPG"

RUTA_CAMARA_MUNECA = "/dev/v4l/by-path/platform-xhci-hcd.0-usb-0:1:1.0-video-index0"
RUTA_CAMARA_FRONTAL = "/dev/v4l/by-path/platform-xhci-hcd.1-usb-0:1:1.0-video-index0"

LINGER_ORDENES_ZMQ_MILISEGUNDOS = 200
LINGER_OBSERVACIONES_ZMQ_MILISEGUNDOS = 0
TIEMPO_ENVIO_ZMQ_MILISEGUNDOS = 100
PUERTOS_POR_ID = Path("/dev/serial/by-id")


# --- Internas ---


def _construir_camaras() -> dict[str, OpenCVCameraConfig]:
    return {
        "wrist": OpenCVCameraConfig(
            index_or_path=RUTA_CAMARA_MUNECA,
            width=ANCHO_CAMARA,
            height=ALTO_CAMARA,
            fps=FPS_CAMARA,
            fourcc=FORMATO_CAMARA,
        ),
        "front": OpenCVCameraConfig(
            index_or_path=RUTA_CAMARA_FRONTAL,
            width=ANCHO_CAMARA,
            height=ALTO_CAMARA,
            fps=FPS_CAMARA,
            fourcc=FORMATO_CAMARA,
        ),
    }


def _configurar_socket_zmq(
    socket_zmq: object | None,
    linger_milisegundos: int,
    tiempo_envio_milisegundos: int | None = None,
) -> None:
    if socket_zmq is None or socket_zmq.closed:
        return
    socket_zmq.setsockopt(zmq.LINGER, linger_milisegundos)
    if tiempo_envio_milisegundos is not None:
        socket_zmq.setsockopt(zmq.SNDTIMEO, tiempo_envio_milisegundos)


def _configurar_sockets_cliente(cliente: LeKiwiClient) -> None:
    _configurar_socket_zmq(
        getattr(cliente, "zmq_cmd_socket", None),
        LINGER_ORDENES_ZMQ_MILISEGUNDOS,
        TIEMPO_ENVIO_ZMQ_MILISEGUNDOS,
    )
    _configurar_socket_zmq(
        getattr(cliente, "zmq_observation_socket", None),
        LINGER_OBSERVACIONES_ZMQ_MILISEGUNDOS,
    )


def _cerrar_sockets_parciales(cliente: LeKiwiClient) -> None:
    socket_observaciones = getattr(cliente, "zmq_observation_socket", None)
    socket_ordenes = getattr(cliente, "zmq_cmd_socket", None)
    contexto = getattr(cliente, "zmq_context", None)
    if socket_observaciones is not None:
        socket_observaciones.close(linger=LINGER_OBSERVACIONES_ZMQ_MILISEGUNDOS)
    if socket_ordenes is not None:
        socket_ordenes.close(linger=LINGER_OBSERVACIONES_ZMQ_MILISEGUNDOS)
    if contexto is not None:
        contexto.term()


# --- API pública ---


def cerrar_cliente(cliente: LeKiwiClient) -> None:
    try:
        _configurar_sockets_cliente(cliente)
        if cliente.is_connected:
            cliente.disconnect()
        else:
            _cerrar_sockets_parciales(cliente)
    except Exception as error:  # noqa: BLE001
        print(f"Aviso: error al cerrar el cliente LeKiwi ({error}).", file=sys.stderr)


def cerrar_maestro(maestro: SO101Leader, *, avisar_leader=True) -> None:
    try:
        if maestro.is_connected:
            maestro.disconnect()
    except Exception as error:  # noqa: BLE001
        aviso = (
            f"Aviso: error al cerrar el brazo leader ({error})."
            if avisar_leader
            else "Aviso: no se pudo cerrar el puerto USB."
        )
        print(aviso, file=sys.stderr)


def ruta_estable(puerto: str) -> str:
    """Al reenchufar, ttyACM0 puede volver como ttyACM1; la ruta por número de serie no cambia."""
    real = Path(puerto).resolve()
    enlaces = PUERTOS_POR_ID.glob("*") if PUERTOS_POR_ID.is_dir() else ()
    return next((str(enlace) for enlace in enlaces if enlace.resolve() == real), puerto)


def conectar_cliente(configuracion, pila: contextlib.ExitStack) -> LeKiwiClient:
    """`configuracion` necesita `ip` y `robot_id`; el cierre queda registrado en `pila`."""
    configuracion_cliente = LeKiwiClientConfig(
        remote_ip=configuracion.ip,
        id=configuracion.robot_id,
        cameras=_construir_camaras(),
    )
    cliente = LeKiwiClient(configuracion_cliente)
    pila.callback(cerrar_cliente, cliente)
    cliente.connect()
    _configurar_sockets_cliente(cliente)
    if not cliente.is_connected:
        raise RuntimeError("No se pudo conectar el cliente LeKiwi.")
    return cliente


def conectar_maestro(
    configuracion, pila: contextlib.ExitStack, calibrar: bool = True
) -> SO101Leader:
    """`configuracion` necesita `puerto_leader` y `leader_id`; el cierre queda registrado en `pila`."""
    configuracion_leader = SO101LeaderConfig(
        port=configuracion.puerto_leader,
        id=configuracion.leader_id,
    )
    maestro = SO101Leader(configuracion_leader)
    pila.callback(cerrar_maestro, maestro)
    maestro.connect(calibrate=calibrar)
    if not calibrar and not maestro.is_calibrated:
        raise RuntimeError("El leader ha perdido la calibración: reinicia la app.")
    if not maestro.is_connected:
        raise RuntimeError("No se pudo conectar el brazo leader.")
    return maestro
