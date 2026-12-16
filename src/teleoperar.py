import argparse
import select
import sys
import termios
import threading
import time
import tty
from dataclasses import dataclass, field

from lerobot.cameras.opencv import OpenCVCameraConfig
from lerobot.robots.lekiwi import LeKiwiClient, LeKiwiClientConfig
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig
from lerobot.utils.robot_utils import precise_sleep
from lerobot.utils.visualization_utils import init_rerun, log_rerun_data

# --- Constantes ---

FRECUENCIA_CONTROL_HZ = 30
FRECUENCIA_VISOR_HZ = 10
ANCHO_CAMARA = 640
ALTO_CAMARA = 480
FPS_CAMARA = 30
FORMATO_CAMARA = "MJPG"

RUTA_CAMARA_MUNECA = "/dev/v4l/by-path/platform-xhci-hcd.0-usb-0:1:1.0-video-index0"
RUTA_CAMARA_FRONTAL = "/dev/v4l/by-path/platform-xhci-hcd.1-usb-0:1:1.0-video-index0"

PUERTO_LEADER_DEFECTO = "/dev/ttyACM0"
ID_ROBOT_DEFECTO = "lekiwi_lego"
ID_LEADER_DEFECTO = "lekiwi_leader"


# --- Tipos ---


@dataclass
class EstadoVisor:
    observacion: dict | None = None
    accion: dict | None = None
    detener: bool = False
    bloqueo: threading.Lock = field(default_factory=threading.Lock)


# --- Internas ---


def _parsear_argumentos() -> argparse.Namespace:
    analizador = argparse.ArgumentParser(description="Teleoperacion del LeKiwi con camaras en vivo.")
    analizador.add_argument("--ip", required=True, help="IP de la Raspberry Pi del LeKiwi.")
    analizador.add_argument("--puerto-leader", default=PUERTO_LEADER_DEFECTO)
    analizador.add_argument("--robot-id", default=ID_ROBOT_DEFECTO)
    analizador.add_argument("--leader-id", default=ID_LEADER_DEFECTO)
    analizador.add_argument("--sin-visor", action="store_true", help="Desactiva Rerun.")
    return analizador.parse_args()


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


def _conectar_dispositivos(argumentos: argparse.Namespace) -> tuple[LeKiwiClient, SO101Leader]:
    camaras = _construir_camaras()
    config_cliente = LeKiwiClientConfig(
        remote_ip=argumentos.ip,
        id=argumentos.robot_id,
        cameras=camaras,
    )
    config_leader = SO101LeaderConfig(port=argumentos.puerto_leader, id=argumentos.leader_id)
    cliente = LeKiwiClient(config_cliente)
    maestro = SO101Leader(config_leader)
    cliente.connect()
    maestro.connect()
    if not cliente.is_connected or not maestro.is_connected:
        raise RuntimeError("No se pudo conectar el cliente LeKiwi o el brazo leader.")
    return cliente, maestro


def _enviar_a_rerun(observacion: dict, accion: dict | None) -> None:
    try:
        log_rerun_data(observation=observacion, action=accion)
    except Exception:
        pass


def _hilo_visor(estado: EstadoVisor) -> None:
    periodo = 1.0 / FRECUENCIA_VISOR_HZ
    while not estado.detener:
        with estado.bloqueo:
            observacion = estado.observacion
            accion = estado.accion
        if observacion is not None:
            _enviar_a_rerun(observacion, accion)
        time.sleep(periodo)


def _iniciar_visor() -> EstadoVisor:
    init_rerun(session_name="lekiwi_teleop")
    estado = EstadoVisor()
    hilo = threading.Thread(target=_hilo_visor, args=(estado,), daemon=True)
    hilo.start()
    return estado


def _leer_teclas_presionadas() -> list[str]:
    teclas: list[str] = []
    while select.select([sys.stdin], [], [], 0)[0]:
        caracter = sys.stdin.read(1)
        if caracter:
            teclas.append(caracter.lower())
    return teclas


def _ejecutar_paso(cliente: LeKiwiClient, maestro: SO101Leader, estado: EstadoVisor | None) -> None:
    observacion = cliente.get_observation()
    teclas = _leer_teclas_presionadas()
    accion_base = cliente._from_keyboard_to_base_action(teclas)
    accion_brazo = {f"arm_{clave}": valor for clave, valor in maestro.get_action().items()}
    accion = {**accion_brazo, **accion_base}
    cliente.send_action(accion)
    if estado is None:
        return
    with estado.bloqueo:
        estado.observacion = observacion
        estado.accion = accion


def _bucle_control(cliente: LeKiwiClient, maestro: SO101Leader, estado: EstadoVisor | None) -> None:
    periodo = 1.0 / FRECUENCIA_CONTROL_HZ
    descriptor = sys.stdin.fileno()
    atributos_previos = termios.tcgetattr(descriptor)
    tty.setcbreak(descriptor)
    try:
        while True:
            inicio = time.perf_counter()
            _ejecutar_paso(cliente, maestro, estado)
            precise_sleep(max(periodo - (time.perf_counter() - inicio), 0.0))
    except KeyboardInterrupt:
        print("\nTeleoperacion detenida.")
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, atributos_previos)


# --- Punto de entrada ---


def main() -> None:
    argumentos = _parsear_argumentos()
    cliente, maestro = _conectar_dispositivos(argumentos)
    estado = None if argumentos.sin_visor else _iniciar_visor()
    print("Teleoperacion activa. W/S/A/D mover, Z/X girar, R/F velocidad, Ctrl+C salir.")
    try:
        _bucle_control(cliente, maestro, estado)
    finally:
        if estado is not None:
            estado.detener = True
        cliente.disconnect()
        maestro.disconnect()


if __name__ == "__main__":
    main()
