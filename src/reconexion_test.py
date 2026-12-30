"""Reconexión sin robot: programa del robot, ssh y app simulados."""

import fcntl
import os
import pty
import select
import signal
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

import grabacion_motor as motor
from grabacion_motor_test import DIRECCION, Host, Maestro, _esperar, _fase
from modo_admin import ModoAdmin
from reconexion import CAIDO, REGISTRO, RELANZAR, CanalHost, explicar_fallo

# --- Constantes ---

GUION = Path(__file__).with_name("arrancar_teleop.sh")
IP_GUION = "127.0.0.42"
PLAZO_CIERRE_S = 6
PLAZO_AVISO_S = 15
FIN_TECLADO = b"\x04"
REINTENTO = "volver a intentarlo"
ESPERA_SIN_REINTENTO_S = 1.5
FALLO_PINZA = "Failed to enable torque after 6 tries on 'arm_gripper' (motor ID 6): x"
FALLO_RUEDA = (
    "ConnectionError: Failed to enable torque after 1 tries on 'base_left_wheel' "
    "(motor ID 7): Operation timed out."
)
# Ejecuta de verdad la orden remota: el cerrojo, el latido y la parada son los de la Pi.
SSH_FALSO = f"""#!{sys.executable}
import os, signal, subprocess, sys
carpeta = os.environ["PRUEBA"]
if os.path.exists(carpeta + "/apagado"):
    print("ssh: connect to host: No route to host", flush=True)
    sys.exit(255)
def como_sshd():
    for aviso in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(aviso, signal.SIG_DFL)
remoto = ["bash", "-c", sys.argv[-1]]
sys.exit(subprocess.call(
    remoto, cwd=carpeta + "/pi", preexec_fn=como_sshd, start_new_session=True
))
"""
ROBOT_FALSO = f"""#!{sys.executable}
import os, socket, sys, time
carpeta = os.environ["PRUEBA"]
with open(carpeta + "/lanzados", "a") as registro:
    registro.write("x")
if os.path.exists(carpeta + "/rueda"):
    os.remove(carpeta + "/rueda")
    sys.exit("{FALLO_RUEDA}")
while os.path.exists(carpeta + "/lento"):
    time.sleep(0.05)
puerto = socket.create_server(("{IP_GUION}", 5555))
try:
    while not os.path.exists(carpeta + "/averia"):
        time.sleep(0.05)
except KeyboardInterrupt:
    sys.exit(0)
sys.exit("There is no status packet")
"""
APP_FALSA = f"""#!/bin/bash
[ "$1" = -c ] && exec {sys.executable} "$@"
while [ $# -gt 0 ]; do [ "$1" = --canal ] && echo "$2" >"$PRUEBA/canal"; shift; done
while [ ! -e "$PRUEBA/cerrar" ]; do sleep 0.05; done
"""


# --- Internas ---


@pytest.fixture
def sesion(tmp_path):
    canal = tmp_path / "canal"
    canal.mkdir()
    with ExitStack() as pila:
        host = Host()
        host.iniciar(pila)
        maestros = [host.maestro]

        def conectar(_config, _pila, calibrar=True):
            if isinstance(maestros[-1], Exception):
                raise maestros[-1]
            return maestros[-1]

        pila.enter_context(patch.object(motor, "ruta_estable", return_value="simulado"))
        pila.enter_context(patch.object(motor, "conectar_maestro", conectar))
        pila.enter_context(patch.object(motor, "cerrar_maestro"))
        pila.enter_context(patch.object(motor, "PLAZO_RELANZAR_S", 5))
        config = motor.ConfigGrabacion(DIRECCION, tmp_path / "datos", canal=canal)
        grabador = motor.MotorGrabacion(config)
        grabador.usar_leader(True)
        pila.callback(grabador.cerrar)
        grabador.iniciar()
        _esperar(lambda: grabador.fotograma("front"))
        _esperar(lambda: not grabador._impedimento_para_seguir())
        yield grabador, host, canal, maestros, pila


class _Guion:
    def __init__(self, carpeta, proceso, teclado):
        self.carpeta = carpeta
        self._proceso = proceso
        self._teclado = teclado
        os.write(teclado, b"\n\n")
        aviso = carpeta / "canal"
        _esperar(lambda: aviso.exists() and aviso.read_text().strip())
        self.host = CanalHost(Path(aviso.read_text().strip()), IP_GUION)

    def lanzados(self):
        return len((self.carpeta / "lanzados").read_text())

    def averiar(self):
        (self.carpeta / "averia").touch()
        _esperar(self.host.caido)
        (self.carpeta / "averia").unlink()

    @contextmanager
    def cerrojo(self):
        """Como si el programa anterior siguiera vivo en la Pi."""
        with (self.carpeta / "pi/.lekiwi_host.cerrojo").open() as archivo:
            fcntl.flock(archivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def terminar(self):
        (self.carpeta / "cerrar").touch()
        os.write(self._teclado, b"\n")
        return self.esperar_fin()

    def cortar(self, aviso):
        os.killpg(self._proceso.pid, aviso)
        return self.esperar_fin()

    def esperar_fin(self):
        salida, _ = self._proceso.communicate(timeout=PLAZO_CIERRE_S)
        return self._proceso.returncode, salida


@contextmanager
def _lanzar_guion(carpeta):
    casa, python = carpeta / "casa", "miniforge3/envs/lerobot/bin/python"
    _ejecutable(carpeta / "bin/ssh", SSH_FALSO)
    _ejecutable(carpeta / "pi" / python, ROBOT_FALSO)
    _ejecutable(casa / python, APP_FALSA)
    entorno = os.environ | {
        "HOME": str(casa),
        "PRUEBA": str(carpeta),
        "PATH": f"{carpeta}/bin:{os.environ['PATH']}",
        "TMPDIR": str(carpeta),
    }
    teclado, terminal = pty.openpty()
    # Con nohup se hereda SIGHUP ignorada y bash no puede recuperarla.
    sin_heredar = ["env", "--default-signal=HUP"]
    proceso = subprocess.Popen(
        [*sin_heredar, "bash", str(GUION), IP_GUION, "grabar"],
        stdin=terminal,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=entorno,
        text=True,
        start_new_session=True,
    )
    try:
        yield proceso, teclado
    finally:
        if proceso.poll() is None:
            os.killpg(proceso.pid, signal.SIGKILL)
        # El robot simulado tarda un momento en notar que falta el latido.
        _esperar(lambda: not CanalHost(carpeta, IP_GUION).escucha())
        os.close(teclado)
        os.close(terminal)


@pytest.fixture
def guion(tmp_path):
    with _lanzar_guion(tmp_path) as (proceso, teclado):
        yield _Guion(tmp_path, proceso, teclado)


def _leer_hasta(proceso, texto):
    leido, limite = "", time.monotonic() + PLAZO_AVISO_S
    while texto not in leido:
        listos, _, _ = select.select(
            [proceso.stdout], [], [], limite - time.monotonic()
        )
        assert listos, leido
        trozo = os.read(proceso.stdout.fileno(), 4096)
        assert trozo, leido
        leido += trozo.decode(errors="replace")
    return leido


def _estado(grabador):
    return grabador.estado()["reconexion"]


def _apagar(host):
    host.parar.set()
    host.hilo.join()


def _ejecutable(ruta, contenido):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido)
    ruta.chmod(0o755)


# --- Entrada ---


@pytest.mark.parametrize(
    "texto, causa",
    [
        (FALLO_PINZA, "motor 6 (pinza)"),
        (FALLO_RUEDA, "motor 7 (rueda izquierda)"),
        ("\nMissing motor IDs:\n  - 1 (expected model: 777)\n  - 8 (x)\n", "1 (giro"),
        ("Failed to sync read 'x' from motor IDs [1, 2] after 1 tries", "Los motores"),
        ("ssh: connect to host x: No route to host", "encendido"),
        ("Timeout, server x not responding.", "encendido"),
        ("OpenCVCamera(0) read failed", "cámara"),
        ("algo raro", "se ha parado"),
    ],
)
def test_explica_que_hay_que_revisar(texto, causa):
    assert causa in explicar_fallo(texto)


def test_registro_enorme_lee_el_final_y_sin_registro_no_falla(tmp_path):
    canal = CanalHost(tmp_path, IP_GUION)
    assert "se ha parado" in canal.causa()
    (tmp_path / REGISTRO).write_text("camera ok\n" * 10_000 + FALLO_PINZA)
    assert "pinza" in canal.causa()


def test_robot_apagado_se_reconecta_solo_al_pedirlo(sesion):
    grabador, host, canal, _, pila = sesion
    with pytest.raises(motor.OrdenNoPermitida):
        grabador.reconectar()
    grabador.activar_seguimiento()
    _fase(grabador, "listo")
    _apagar(host)
    _fase(grabador, "pausado")
    assert not _estado(grabador)["disponible"]
    (canal / REGISTRO).write_text(FALLO_PINZA)
    (canal / CAIDO).touch()
    assert _estado(grabador)["disponible"]
    assert "pinza" in _estado(grabador)["mensaje"]
    assert "Sujeta el brazo" in _estado(grabador)["mensaje"]
    assert not (canal / RELANZAR).exists()
    anterior = grabador._cliente
    grabador.reconectar()
    assert _estado(grabador)["en_curso"]
    _esperar((canal / RELANZAR).exists)
    assert not anterior.is_connected
    with pytest.raises(motor.OrdenNoPermitida):
        grabador.reconectar()
    nuevo = Host()
    nuevo.iniciar(pila)
    (canal / CAIDO).unlink()
    (canal / RELANZAR).unlink()
    _esperar(lambda: "Reconectado" in grabador.estado()["mensaje"])
    assert grabador._cliente is not anterior
    assert _estado(grabador) == {"disponible": False, "en_curso": False, "mensaje": ""}
    assert not nuevo.ordenes and grabador.estado()["fase"] == "pausado"
    _esperar(lambda: not grabador._impedimento_para_seguir())
    grabador.activar_seguimiento()
    _esperar(lambda: nuevo.ordenes)


def test_si_el_robot_vuelve_a_fallar_lo_dice_y_se_puede_repetir(sesion):
    grabador, host, canal, _, _ = sesion
    _apagar(host)
    (canal / CAIDO).touch()
    _esperar(lambda: _estado(grabador)["disponible"])
    for _ in range(2):
        grabador.reconectar()
        _esperar((canal / RELANZAR).exists)
        (canal / REGISTRO).write_text("ssh: connect to host x: No route to host")
        (canal / RELANZAR).unlink()
        _esperar(lambda: _estado(grabador)["disponible"])
        assert "encendido" in _estado(grabador)["mensaje"]
    assert grabador.estado()["fase"] == "pausado"


def test_leader_desenchufado(sesion):
    grabador, host, _, maestros, _ = sesion
    host.maestro.falla = True
    _esperar(lambda: _estado(grabador)["disponible"])
    assert "leader" in _estado(grabador)["mensaje"]
    assert "Sujeta" not in _estado(grabador)["mensaje"]
    maestros.append(OSError("no such port"))
    grabador.reconectar()
    _esperar(lambda: _estado(grabador)["disponible"])
    assert grabador.estado()["fase"] == "pausado"
    maestros.append(Maestro())
    grabador.reconectar()
    _esperar(lambda: "Reconectado" in grabador.estado()["mensaje"])
    grabador.activar_seguimiento()


def test_cerrar_durante_la_reconexion_no_se_cuelga(sesion):
    grabador, host, canal, _, _ = sesion
    _apagar(host)
    (canal / CAIDO).touch()
    _esperar(lambda: _estado(grabador)["disponible"])
    grabador.reconectar()
    cierre = threading.Thread(target=grabador.cerrar)
    cierre.start()
    cierre.join(8)
    assert not cierre.is_alive()


def test_si_tarda_avisa_de_que_puede_coger_fuerza(sesion, monkeypatch):
    grabador, host, canal, _, _ = sesion
    monkeypatch.setattr(motor, "PLAZO_RELANZAR_S", 0.3)
    _apagar(host)
    (canal / CAIDO).touch()
    _esperar(lambda: _estado(grabador)["disponible"])
    grabador.reconectar()
    _esperar(lambda: _estado(grabador)["disponible"])
    assert "puede coger fuerza" in _estado(grabador)["mensaje"]
    host.maestro.falla = True
    _esperar(lambda: motor.LEADER in grabador._cortes)
    assert "puede coger fuerza" in _estado(grabador)["mensaje"]


def test_un_error_durante_la_reconexion_no_la_deja_a_medias(sesion):
    grabador, host, canal, _, _ = sesion
    _apagar(host)
    (canal / CAIDO).touch()
    _esperar(lambda: _estado(grabador)["disponible"])
    grabador.reconectar()
    grabador._error("lectura imposible")
    assert not _estado(grabador)["en_curso"]


def test_sin_el_guion_tambien_dice_que_falla_el_robot(sesion):
    grabador, host, _, _, _ = sesion
    grabador._canal = None
    _apagar(host)
    _esperar(lambda: _estado(grabador)["disponible"])
    assert "encendido" in _estado(grabador)["mensaje"]


def test_primer_arranque_sin_red_dice_el_motivo_y_no_habla_de_motores(tmp_path):
    (tmp_path / "apagado").touch()
    with _lanzar_guion(tmp_path) as (proceso, teclado):
        os.write(teclado, b"\n")
        salida = _leer_hasta(proceso, REINTENTO)
        os.write(teclado, FIN_TECLADO)
        salida += proceso.communicate(timeout=PLAZO_CIERRE_S)[0]
    assert proceso.returncode == 1 and salida.count("No route to host") == 1
    assert "Comprueba que está encendido" in salida
    assert "CON FUERZA" not in salida


def test_si_un_motor_falla_al_arrancar_lo_dice_y_se_reintenta_sin_salir(tmp_path):
    (tmp_path / "rueda").touch()
    with _lanzar_guion(tmp_path) as (proceso, teclado):
        os.write(teclado, b"\n")
        salida = _leer_hasta(proceso, REINTENTO)
        guion = _Guion(tmp_path, proceso, teclado)
        assert guion.lanzados() == 2 and guion.host.escucha()
        codigo, resto = guion.terminar()
    salida += resto
    assert codigo == 0, salida
    assert "No responde el motor 7 (rueda izquierda). Revisa su cable." in salida
    assert "SUJETA EL BRAZO: puede seguir con fuerza" in salida
    assert "Traceback" not in salida and "AVISO" not in salida


def test_un_enter_de_mas_no_reintenta_y_al_salir_avisa_de_la_fuerza(tmp_path):
    (tmp_path / "rueda").touch()
    with _lanzar_guion(tmp_path) as (proceso, teclado):
        os.write(teclado, b"\n\n\n")
        _leer_hasta(proceso, REINTENTO)
        time.sleep(ESPERA_SIN_REINTENTO_S)
        assert (tmp_path / "lanzados").read_text() == "x"
        os.write(teclado, FIN_TECLADO)
        salida, _ = proceso.communicate(timeout=PLAZO_CIERRE_S)
    assert proceso.returncode == 1 and (tmp_path / "lanzados").read_text() == "x"
    assert "CON FUERZA" in salida


def test_el_guion_relanza_solo_a_peticion_y_confirma_la_parada(guion):
    assert guion.host.escucha() and not guion.host.caido()
    guion.averiar()
    assert "Los motores del robot no responden" in guion.host.causa()
    time.sleep(1)
    assert guion.lanzados() == 1
    (guion.carpeta / "apagado").touch()
    guion.host.relanzar()
    _esperar(lambda: not guion.host.relanzando())
    assert guion.host.caido() and "encendido" in guion.host.causa()
    (guion.carpeta / "apagado").unlink()
    guion.host.relanzar()
    _esperar(lambda: not guion.host.relanzando() and guion.host.escucha())
    assert not guion.host.caido() and guion.lanzados() == 2
    codigo, salida = guion.terminar()
    assert codigo == 0 and "AVISO" not in salida, salida


def test_no_lanza_otro_mientras_el_anterior_siga_en_los_motores(guion):
    guion.averiar()
    with guion.cerrojo():
        guion.host.relanzar()
        time.sleep(1)
        assert guion.host.relanzando() and guion.lanzados() == 1
    _esperar(lambda: guion.lanzados() == 2)


def test_al_cerrar_la_app_el_robot_no_arranca_por_una_peticion_pendiente(guion):
    guion.averiar()
    with guion.cerrojo():
        guion.host.relanzar()
        time.sleep(0.5)
        (guion.carpeta / "cerrar").touch()
        _esperar(lambda: not guion.host.relanzando())
    time.sleep(1)
    assert guion.lanzados() == 1
    codigo, salida = guion.terminar()
    assert codigo == 1 and "CON FUERZA" in salida
    assert guion.lanzados() == 1


def test_cerrar_la_app_a_medio_arranque_lo_cancela(guion):
    guion.averiar()
    (guion.carpeta / "lento").touch()
    guion.host.relanzar()
    _esperar(lambda: guion.lanzados() == 2)
    codigo, salida = guion.terminar()
    assert codigo == 1 and "cancelada" in salida
    (guion.carpeta / "lento").unlink()
    time.sleep(0.5)
    assert not guion.host.escucha()


@pytest.mark.parametrize("aviso", [signal.SIGINT, signal.SIGHUP])
def test_cortar_durante_la_espera_termina_enseguida(guion, aviso):
    guion.averiar()
    with guion.cerrojo():
        guion.host.relanzar()
        time.sleep(0.5)
        codigo, _ = guion.cortar(aviso)
    assert codigo in (1, 130) and guion.lanzados() == 1


@pytest.mark.parametrize("recordar", [False, True])
def test_paso_dos_solo_pide_postura_si_recuerda_admin(tmp_path, recordar):
    ModoAdmin(tmp_path / ".config/lekiwi/admin.json").entrar("1234", recordar)
    guion = GUION.read_text()
    entorno = guion[guion.index("ENTORNO_PC=") : guion.index("export PATH=")]
    ayuda = next(
        linea.strip()
        for linea in guion.splitlines()
        if linea.strip().startswith("AYUDA=")
    )
    inicio = guion.index('if [ -f "$HOME/.config/lekiwi/admin.json"')
    aviso = guion[inicio : guion.index("fi\n", inicio) + len("fi")]
    variables = {
        "HOME": str(tmp_path),
        "LEKIWI_ENTORNO": str(Path(sys.executable).parent),
    }
    resultado = subprocess.run(
        ["bash", "-c", ayuda + "\n" + entorno + aviso],
        env=os.environ | variables,
        cwd=GUION.parent.parent,
        text=True,
        capture_output=True,
        check=True,
    )
    assert not resultado.stderr
    assert ("leader" in resultado.stdout) is recordar
    assert ("El brazo no te sigue" in resultado.stdout) is recordar
    assert "Se abre el panel" in resultado.stdout
