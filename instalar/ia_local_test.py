"""Pruebas de la IA gratuita: un Ollama de mentira y un puerto propio, sin red ni gráfica."""

import hashlib
import json
import socket
import subprocess
import sys

import pytest

from app_test import CARPETA, INSTALAR, _bash, _ejecutable, casa  # noqa: F401

# --- Constantes ---

SIN_IA = '[[ "$*" != *"conexion_activa() is None"* ]]'
OLLAMA = 'echo "$OLLAMA_HOST $*" >>"$HOME/ollama.txt"; [ ! -e "$HOME/sin_red" ]'


# --- Internas ---


@pytest.fixture
def puerto():
    with socket.socket() as libre:
        libre.bind(("127.0.0.1", 0))
        return libre.getsockname()[1]


@pytest.fixture
def paquete(casa, tmp_path):  # noqa: F811
    """Un Ollama de mentira empaquetado como el de verdad; devuelve las órdenes que lo hacen valer."""
    _ejecutable(tmp_path / "ollama/bin/ollama", OLLAMA)
    comprimido = tmp_path / "ollama.tar.zst"
    orden = ["tar", "--zstd", "-cf", comprimido, "-C", tmp_path / "ollama", "bin"]
    subprocess.run(orden, check=True)
    huella = hashlib.sha256(comprimido.read_bytes()).hexdigest()
    return (
        f'wget() {{ cp "{comprimido}" "${{@: -1}}"; }}; HUELLA_X86_64={huella}; HUELLA_AARCH64={huella}; '
        "arrancar_ia() { IA_PROPIA=1; }; "
    )


def _poner(casa, puerto, antes):  # noqa: F811
    guion = casa / "paquete/instalar/ia_local.sh"
    orden = f'source "{guion}"; {antes} crear_temporal; poner_ia'
    destino = casa / "casa nueva/lekiwi-recoge-lego/src"
    destino.mkdir(parents=True, exist_ok=True)
    return _bash(casa, orden, LEKIWI_PUERTO_IA=str(puerto))


# --- Pruebas ---


def test_sin_terminal_para_contestar_la_instalacion_acaba_igual(casa):  # noqa: F811
    _ejecutable(casa / "casa nueva/lerobot-agarre-pi05/bin/python", SIN_IA)
    hecho = _bash(casa, INSTALAR)
    assert hecho.returncode == 0, hecho.stderr
    assert "Poner una IA gratuita" in hecho.stdout
    assert (casa / "casa nueva/lekiwi-recoge-lego/.instalado").read_text()


def test_con_una_ia_puesta_no_pregunta(casa):  # noqa: F811
    hecho = _bash(casa, INSTALAR)
    assert hecho.returncode == 0, hecho.stderr
    assert "Una IA para entender" not in hecho.stdout


def test_pone_la_ia_y_la_apaga_al_acabar(casa, puerto, paquete):  # noqa: F811
    hecho = _poner(casa, puerto, paquete)
    assert hecho.returncode == 0, hecho.stderr
    hogar = casa / "casa nueva"
    assert (hogar / "ollama.txt").read_text().split() == [
        f"127.0.0.1:{puerto}",
        "pull",
        "qwen3.5:9b",
    ]
    assert "kill-session -t =lekiwi_ia" in (hogar / "tmux.txt").read_text()
    assert not list(hogar.glob(".lekiwi-instalar.*"))


def test_una_descarga_distinta_de_la_esperada_no_se_instala(casa, puerto, paquete):  # noqa: F811
    hecho = _poner(casa, puerto, paquete + "HUELLA_X86_64=0; HUELLA_AARCH64=0;")
    assert hecho.returncode != 0 and "No la instalo" in hecho.stderr
    assert not (casa / "casa nueva/.local/share/lekiwi/ollama").exists()


def test_si_se_corta_el_modelo_se_dice_y_se_apaga(casa, puerto, paquete):  # noqa: F811
    (casa / "casa nueva/sin_red").touch()
    hecho = _poner(casa, puerto, paquete)
    assert hecho.returncode != 0 and "sigue por donde iba" in hecho.stderr
    assert "kill-session" in (casa / "casa nueva/tmux.txt").read_text()


@pytest.mark.parametrize("aviso", ["INT", "HUP", "TERM"])
def test_cerrar_a_media_descarga_no_la_deja_encendida(casa, puerto, paquete, aviso):  # noqa: F811
    cortar = f'PROGRAMA_IA="$HOME/cortada"; descargar_ollama() {{ :; }}; export QUIEN=$$; {paquete}'
    _ejecutable(casa / "casa nueva/cortada/bin/ollama", f'kill -{aviso} "$QUIEN"')
    assert _poner(casa, puerto, cortar).returncode != 0
    assert "kill-session" in (casa / "casa nueva/tmux.txt").read_text()
    assert not list((casa / "casa nueva").glob(".lekiwi-instalar.*"))


@pytest.mark.parametrize("puesto, cabe", [(0, False), (9, True)])
def test_lo_ya_descargado_cuenta_como_espacio(casa, puesto, cabe):  # noqa: F811
    medidas = f"df() {{ echo 5G; }}; du() {{ echo '{puesto}G total'; }};"
    orden = f"{medidas} comprobar_espacio_ia; echo cabe"
    hecho = _bash(casa, f'source "{CARPETA}/ia_local.sh"; {orden}')
    assert ("cabe" in hecho.stdout) is cabe, hecho.stderr


def test_apunta_la_ia_una_sola_vez_y_respeta_la_que_habia(casa):  # noqa: F811
    hogar = casa / "casa nueva"
    python = hogar / "lerobot-agarre-pi05/bin/python"
    _ejecutable(python, f'exec "{sys.executable}" "$@"')
    (hogar / "lekiwi-recoge-lego").mkdir()
    (hogar / "lekiwi-recoge-lego/src").symlink_to(CARPETA.parent / "src")
    ajustes = hogar / ".config/lekiwi/ia.json"
    ajustes.parent.mkdir(parents=True)
    suya = {
        "id": "a1",
        "nombre": "La mía",
        "tipo": "otra",
        "direccion": "https://ia.example/v1",
        "clave": "inventada",
        "modelo": "uno",
    }
    ajustes.write_text(json.dumps({"version": 1, "activa": None, "conexiones": [suya]}))
    orden = f'source "{CARPETA}/ia_local.sh"; hay_ia && exit 9; guardar_conexion_ia && guardar_conexion_ia && hay_ia'
    hecho = _bash(casa, orden)
    assert hecho.returncode == 0, hecho.stderr
    conexiones = json.loads(ajustes.read_text())["conexiones"]
    assert conexiones[0] == suya
    assert [una["modelo"] for una in conexiones] == ["uno", "qwen3.5:9b"]


def test_al_abrir_no_enciende_otra_si_ya_hay_una(casa):  # noqa: F811
    _ejecutable(casa / "casa nueva/.local/share/lekiwi/ollama/bin/ollama", OLLAMA)
    with socket.create_server(("127.0.0.1", 0)) as otra:
        puerto = str(otra.getsockname()[1])
        orden = "arrancar_ia && parar_ia"
        hecho = _bash(casa, orden, "abrir.sh", LEKIWI_PUERTO_IA=puerto)
    assert hecho.returncode == 0
    assert not (casa / "casa nueva/tmux.txt").exists()


def test_si_la_ia_no_arranca_lo_dice_y_no_se_queda_encendida(casa, puerto):  # noqa: F811
    _ejecutable(casa / "casa nueva/.local/share/lekiwi/ollama/bin/ollama", OLLAMA)
    orden = "ESPERA_IA_S=1; arrancar_ia; parar_ia"
    hecho = _bash(casa, orden, "abrir.sh", LEKIWI_PUERTO_IA=str(puerto))
    assert "no arranca" in hecho.stdout
    ordenes = (casa / "casa nueva/tmux.txt").read_text()
    assert "new-session" in ordenes and ordenes.strip().endswith("=lekiwi_ia")
