import io
import sys
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock

import zmq
from lerobot.robots.lekiwi import LeKiwiClient, LeKiwiClientConfig

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conexion_lekiwi

# --- Constantes ---

IP_PRUEBA = "127.0.0.50"
PUERTO_ORDENES_SIN_RED = 15555
PUERTO_OBSERVACIONES_SIN_RED = 15556
LIMITE_CIERRE_SIN_RED_SEGUNDOS = 1.0


# --- Internas ---


def _crear_cliente_zmq_local(
    puerto_ordenes: int, puerto_observaciones: int
) -> LeKiwiClient:
    configuracion = LeKiwiClientConfig(
        remote_ip=IP_PRUEBA,
        port_zmq_cmd=puerto_ordenes,
        port_zmq_observations=puerto_observaciones,
        cameras={},
    )
    cliente = LeKiwiClient(configuracion)
    cliente.zmq_context = zmq.Context()
    cliente.zmq_cmd_socket = cliente.zmq_context.socket(zmq.PUSH)
    cliente.zmq_cmd_socket.connect(f"tcp://{IP_PRUEBA}:{puerto_ordenes}")
    cliente.zmq_cmd_socket.setsockopt(zmq.CONFLATE, 1)
    cliente.zmq_observation_socket = cliente.zmq_context.socket(zmq.PULL)
    cliente.zmq_observation_socket.connect(f"tcp://{IP_PRUEBA}:{puerto_observaciones}")
    cliente._is_connected = True
    return cliente


# --- Pruebas ---


class PruebasConexion(unittest.TestCase):
    def test_aviso_cierre_maestro_segun_modo(self):
        maestro = Mock(is_connected=True)
        maestro.disconnect.side_effect = OSError("leader desconectado")
        with redirect_stderr(io.StringIO()) as registro:
            conexion_lekiwi.cerrar_maestro(maestro, avisar_leader=False)
        self.assertIn("USB", registro.getvalue())
        self.assertNotIn("leader", registro.getvalue())
        with redirect_stderr(io.StringIO()) as registro:
            conexion_lekiwi.cerrar_maestro(maestro)
        self.assertIn("brazo leader", registro.getvalue())

    def test_cierre_zmq_sin_red_no_bloquea_y_limpia_sockets_parciales(self) -> None:
        cliente = _crear_cliente_zmq_local(
            PUERTO_ORDENES_SIN_RED, PUERTO_OBSERVACIONES_SIN_RED
        )
        conexion_lekiwi._configurar_sockets_cliente(cliente)
        cliente.send_action({"x.vel": 0.0, "y.vel": 0.0, "theta.vel": 0.0})
        inicio = time.monotonic()
        conexion_lekiwi.cerrar_cliente(cliente)
        duracion = time.monotonic() - inicio

        self.assertLess(duracion, LIMITE_CIERRE_SIN_RED_SEGUNDOS)
        self.assertFalse(cliente.is_connected)

        cliente_parcial = _crear_cliente_zmq_local(
            PUERTO_ORDENES_SIN_RED, PUERTO_OBSERVACIONES_SIN_RED
        )
        cliente_parcial._is_connected = False
        inicio_parcial = time.monotonic()
        conexion_lekiwi.cerrar_cliente(cliente_parcial)
        duracion_parcial = time.monotonic() - inicio_parcial

        self.assertLess(duracion_parcial, LIMITE_CIERRE_SIN_RED_SEGUNDOS)
        self.assertTrue(cliente_parcial.zmq_cmd_socket.closed)
        self.assertTrue(cliente_parcial.zmq_observation_socket.closed)


if __name__ == "__main__":
    unittest.main()
