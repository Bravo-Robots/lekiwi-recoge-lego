"""Instala en una casa vacía, con el robot, la gráfica y las descargas grandes simuladas."""

import os
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

# --- Constantes ---

CARPETA = Path(__file__).resolve().parent
MAC = "2c:cf:67:00:00:01"
CLAVE = "AAAAC3NzaC1lZDI1NTE5AAAAIbuena"
OTRO_EQUIPO = "AAAAC3NzaC1lZDI1NTE5AAAAIajena"
ORDENES = {
    "nvidia-smi": 'echo "GPU de prueba"',
    "tmux": 'echo "$*" >>"$HOME/tmux.txt"; case "$*" in has-session*) exit "${SIN_SESION:-1}";; esac',
    "gnome-terminal": "true",
    "ping": 'case "$*" in *192.0.2.8*) exit 1;; esac',
    "ssh-copy-id": "exit 1",
    "ssh": 'mkdir -p "$HOME/.ssh"; echo "192.0.2.9 ssh-ed25519 $CLAVE_VISTA" >>"$HOME/.ssh/known_hosts"; case "$*" in *test*) exit "${SIN_PROGRAMA:-0}";; esac',
    "ssh-keyscan": 'echo "192.0.2.9 ssh-ed25519 $CLAVE_VISTA"',
    "ip": f'case "$*" in *neigh*) printf "192.0.2.9 dev x lladdr {MAC} REACHABLE\\n192.0.2.8 dev x lladdr {MAC} STALE\\n192.0.2.7 dev x lladdr 00:11:22:33:44:55 STALE\\n";; esac',
    "wget": 'case "$*" in *lekiwi.tgz*) cp "$PAQUETES_DE_PRUEBA/lekiwi.tgz" "${@: -1}";; *voz.zip*) cp "$PAQUETES_DE_PRUEBA/voz.zip" "${@: -1}";; *) exit 1;; esac',
}


# --- Internas ---


def _ejecutable(ruta, cuerpo):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(f"#!/usr/bin/env bash\n{cuerpo}\n")
    ruta.chmod(0o755)


@pytest.fixture
def casa(tmp_path):
    for nombre, cuerpo in ORDENES.items():
        _ejecutable(tmp_path / "bin" / nombre, cuerpo)
    hogar = tmp_path / "casa nueva"
    _ejecutable(hogar / "lerobot-agarre-pi05/bin/python", "true")
    (hogar / ".local/share/lekiwi/voz/am").mkdir(parents=True)
    (
        hogar / "agarre_lego_gx10/outputs/pi05_agarre/checkpoints/last/pretrained_model"
    ).mkdir(parents=True)
    datos = tmp_path / "paquete"
    for ruta in (
        "datos/soltar.json",
        "datos/piezas.torchscript",
        "instalar/abrir.sh",
        "calibracion/malla.json",
    ):
        (datos / ruta).parent.mkdir(parents=True, exist_ok=True)
        (datos / ruta).write_bytes(
            (CARPETA / "abrir.sh").read_bytes() if "abrir" in ruta else b"{}"
        )
    with tarfile.open(tmp_path / "lekiwi.tgz", "w:gz") as paquete:
        paquete.add(datos, arcname="lekiwi-recoge-lego-main")
    return tmp_path


def _bash(casa, orden, guion="app.sh", **entorno):
    return subprocess.run(  # noqa: PLW1510
        ["bash", "-c", f'source "{CARPETA / guion}"; {orden}'],
        env={
            "PATH": f"{casa / 'bin'}:{os.environ['PATH']}",
            "HOME": str(casa / "casa nueva"),
            "USER": "prueba",
            "PAQUETES_DE_PRUEBA": str(casa),
            "CLAVE_VISTA": CLAVE,
            **entorno,
        },
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )


INSTALAR = 'elegir_camara() { CAMARA="/dev/cámara con espacios"; }; instalar'


# --- Pruebas ---


def test_instala_en_una_casa_vacia_y_se_puede_repetir(casa):
    ajustes = casa / "casa nueva/.config/lekiwi"
    for _ in range(2):
        hecho = _bash(casa, INSTALAR)
        assert hecho.returncode == 0, hecho.stdout + hecho.stderr
    leido = _bash(
        casa,
        f'source "{ajustes}/equipo.env"; echo "$ROBOT_MAC|$ROBOT_IP|$ROBOT_CLAVE|$LEKIWI_CAMARA"',
    )
    assert leido.stdout.strip() == f"{MAC}|192.0.2.9|{CLAVE}|/dev/cámara con espacios"
    assert "127.0.0.1:7447" in (ajustes / "agarre.json").read_text()
    assert (casa / "casa nueva/.local/share/applications/lekiwi.desktop").exists()


def test_repetir_no_pisa_lo_que_ha_cambiado_el_usuario(casa):
    ajustes = casa / "casa nueva/.config/lekiwi"
    ajustes.mkdir(parents=True)
    (ajustes / "soltar.json").write_text("mío")
    assert _bash(casa, INSTALAR).returncode == 0
    assert (ajustes / "soltar.json").read_text() == "mío"


def test_no_toca_una_carpeta_que_no_es_suya(casa):
    ajena = casa / "casa nueva/lekiwi-recoge-lego"
    ajena.mkdir()
    (ajena / "trabajo.py").write_text("importante")
    hecho = _bash(casa, INSTALAR)
    assert hecho.returncode != 0 and "No lo toco" in hecho.stderr
    assert [ruta.name for ruta in ajena.iterdir()] == ["trabajo.py"]


def test_un_robot_sin_preparar_se_dice_y_no_deja_ajustes(casa):
    hecho = _bash(casa, INSTALAR, SIN_PROGRAMA="1")
    assert hecho.returncode != 0 and "microSD" in hecho.stderr
    assert not (casa / "casa nueva/.config/lekiwi/equipo.env").exists()


@pytest.mark.parametrize("codigo, aviso", [("1", "microSD"), ("255", "cortado")])
def test_distingue_un_robot_vacio_de_una_conexion_cortada(casa, codigo, aviso):
    assert aviso in _bash(casa, INSTALAR, SIN_PROGRAMA=codigo).stderr


@pytest.mark.parametrize(
    "vista, admitido", [(CLAVE, True), ("AAAAotra", False), ("", False)]
)
def test_con_otra_direccion_solo_vale_el_mismo_robot(casa, vista, admitido):
    conocidos = casa / "casa nueva/.ssh/known_hosts"
    conocidos.parent.mkdir()
    conocidos.write_text(
        f"192.0.2.5 ssh-ed25519 {OTRO_EQUIPO}\n192.0.2.9 ssh-ed25519 {OTRO_EQUIPO}"
    )
    hecho = _bash(
        casa,
        f"ROBOT_CLAVE={CLAVE}; reconocer_robot 192.0.2.9",
        "abrir.sh",
        CLAVE_VISTA=vista,
    )
    assert (hecho.returncode == 0) is admitido, hecho.stdout + hecho.stderr
    assert (f"192.0.2.9 ssh-ed25519 {CLAVE}" in conocidos.read_text()) is admitido
    assert (
        f"192.0.2.9 ssh-ed25519 {OTRO_EQUIPO}" in conocidos.read_text()
    ) is not admitido


def test_la_voz_llega_entera_y_no_deja_restos(casa):
    voz = casa / "casa nueva/.local/share/lekiwi/voz"
    (voz / "am").rmdir()
    voz.rmdir()
    with zipfile.ZipFile(casa / "voz.zip", "w") as paquete:
        paquete.writestr("vosk-model-small-es-0.42/am/final.mdl", "x")
        paquete.writestr("vosk-model-small-es-0.42/conf/model.conf", "x")
    hecho = _bash(casa, INSTALAR)
    assert hecho.returncode == 0, hecho.stdout + hecho.stderr
    assert sorted(ruta.name for ruta in voz.iterdir()) == ["am", "conf"]
    assert not list((casa / "casa nueva").glob(".lekiwi-instalar.*"))


@pytest.mark.parametrize("ya_en_marcha, apagados", [("1", 1), ("0", 0)])
def test_al_terminar_apaga_solo_el_agarre_que_encendio(casa, ya_en_marcha, apagados):
    _bash(casa, "arrancar_agarre; parar_agarre", "abrir.sh", SIN_SESION=ya_en_marcha)
    assert (casa / "casa nueva/tmux.txt").read_text().count(
        "kill-session -t =servir_agarre_pi05"
    ) == apagados


def test_sin_la_clave_guardada_no_acepta_ningun_robot(casa):
    hecho = _bash(
        casa, "ROBOT_CLAVE=; reconocer_robot 192.0.2.9", "abrir.sh", CLAVE_VISTA=""
    )
    assert hecho.returncode != 0 and "Repite la instalación" in hecho.stdout


def test_ni_hereda_nuestra_calibracion_ni_pisa_la_suya(casa):
    malla = casa / "casa nueva/lekiwi-recoge-lego/calibracion/malla.json"
    assert _bash(casa, INSTALAR).returncode == 0
    assert not malla.exists()
    malla.parent.mkdir()
    malla.write_text("suya")
    assert _bash(casa, INSTALAR).returncode == 0
    assert malla.read_text() == "suya"


def test_una_descarga_cortada_no_hace_nada(casa):
    guion = (CARPETA / "app.sh").read_text()
    cortado = guion[: guion.index("# --- Entrada ---")]
    hecho = subprocess.run(  # noqa: PLW1510
        ["bash"],
        input=cortado,
        env={"PATH": os.environ["PATH"], "HOME": str(casa / "casa nueva")},
        capture_output=True,
        text=True,
    )
    assert hecho.returncode == 0 and not hecho.stdout
    assert not (casa / "casa nueva/lekiwi-recoge-lego").exists()
