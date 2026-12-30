"""Instala en una casa vacía, con el robot, la gráfica y las descargas grandes simuladas."""

import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

# --- Constantes ---

CARPETA = Path(__file__).resolve().parent
MAC = "2c:cf:67:00:00:01"
CLAVE = "AAAAC3NzaC1lZDI1NTE5AAAAIbuena"
OTRO_EQUIPO = "AAAAC3NzaC1lZDI1NTE5AAAAIajena"
VERSION = "2027.1.1\n"
ORDENES = {
    "nvidia-smi": 'case "$*" in *driver_version*) echo "${CONTROLADOR:-580.65.06}";; *) echo "GPU de prueba";; esac',
    "tmux": 'echo "$*" >>"$HOME/tmux.txt"; case "$*" in has-session*) exit "${SIN_SESION:-1}";; esac',
    "gnome-terminal": "true",
    "ping": 'case "$*" in *192.0.2.8*) exit 1;; esac',
    "ssh-copy-id": "exit 1",
    "ssh": 'mkdir -p "$HOME/.ssh"; if [ -n "${OTRA_CLAVE:-}" ] && [ ! -e "$HOME/olvidada" ]; then echo "REMOTE HOST IDENTIFICATION HAS CHANGED!" >&2; exit 255; fi; echo "192.0.2.9 ssh-ed25519 $CLAVE_VISTA" >>"$HOME/.ssh/known_hosts"; case "$*" in *test*) exit "${SIN_PROGRAMA:-0}";; *by-path*) [ -n "${UNA_CAMARA:-}" ] || echo /dev/v4l/by-path/a-frontal; [ -e "$HOME/quitada" ] || echo /dev/v4l/by-path/b-muneca;; esac',
    "ssh-keygen": 'case "$*" in *-R*) [ -z "${OTRA_CLAVE:-}" ] || touch "$HOME/olvidada";; esac; exec /usr/bin/ssh-keygen "$@"',
    "ssh-keyscan": 'echo "192.0.2.9 ssh-ed25519 $CLAVE_VISTA"',
    "ip": f'case "$*" in *neigh*) printf "192.0.2.9 dev x lladdr {MAC} REACHABLE\\n192.0.2.8 dev x lladdr {MAC} STALE\\n192.0.2.7 dev x lladdr 00:11:22:33:44:55 STALE\\n";; esac',
    "wget": 'case "$*" in *lekiwi.tgz*) cp "$PAQUETES_DE_PRUEBA/lekiwi.tgz" "${@: -1}";; *voz.zip*) cp "$PAQUETES_DE_PRUEBA/voz.zip" "${@: -1}";; */VERSION*) echo "${PUBLICADA:-}";; *) exit 1;; esac',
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
        "calibracion/malla.json",
        "src/configuracion_ia.py",
    ):
        (datos / ruta).parent.mkdir(parents=True, exist_ok=True)
        (datos / ruta).write_bytes(b"{}")
    (datos / "instalar").mkdir()
    for guion in CARPETA.glob("*.sh"):
        (datos / "instalar" / guion.name).write_bytes(guion.read_bytes())
    (datos / "VERSION").write_text(VERSION)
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


INSTALAR = """
elegir_camara() { CAMARA="/dev/cámara con espacios"; }
preguntar() {
  case "$1" in
    Desenchufa*) touch "$HOME/quitada" ;;
    "Vuelve a enchufarla"*) [ -n "${NO_VUELVE:-}" ] || rm "$HOME/quitada" ;;
    *"escribe SI:") echo "$OTRA_CLAVE" ;;
    *) exit 1 ;;
  esac
}
sleep() { :; }
instalar
"""


# --- Pruebas ---


def test_instala_en_una_casa_vacia_y_se_puede_repetir(casa):
    ajustes = casa / "casa nueva/.config/lekiwi"
    for _ in range(2):
        hecho = _bash(casa, INSTALAR)
        assert hecho.returncode == 0, hecho.stdout + hecho.stderr
    leido = _bash(
        casa,
        f'source "{ajustes}/equipo.env"; echo "$ROBOT_MAC|$ROBOT_IP|$ROBOT_CLAVE|$LEKIWI_CAMARA|$LEKIWI_CAMARA_MUNECA|$LEKIWI_CAMARA_FRONTAL"',
    )
    assert leido.stdout.strip() == (
        f"{MAC}|192.0.2.9|{CLAVE}|/dev/cámara con espacios"
        "|/dev/v4l/by-path/b-muneca|/dev/v4l/by-path/a-frontal"
    )
    assert "127.0.0.1:7447" in (ajustes / "agarre.json").read_text()
    assert (casa / "casa nueva/.local/share/applications/lekiwi.desktop").exists()


def test_repetir_no_pisa_lo_que_ha_cambiado_el_usuario(casa):
    ajustes = casa / "casa nueva/.config/lekiwi"
    ajustes.mkdir(parents=True)
    (ajustes / "soltar.json").write_text("mío")
    assert _bash(casa, INSTALAR).returncode == 0
    assert (ajustes / "soltar.json").read_text() == "mío"


def test_si_el_robot_cambia_de_clave_se_acepta_solo_con_un_si(casa):
    conocidos = casa / "casa nueva/.ssh/known_hosts"
    conocidos.parent.mkdir()
    conocidos.write_text(f"192.0.2.9 ssh-ed25519 {OTRO_EQUIPO}\n")
    assert _bash(casa, INSTALAR, OTRA_CLAVE="SI").returncode == 0
    assert OTRO_EQUIPO not in conocidos.read_text()


def test_no_toca_una_carpeta_que_no_es_suya(casa):
    ajena = casa / "casa nueva/lekiwi-recoge-lego"
    ajena.mkdir()
    (ajena / "trabajo.py").write_text("importante")
    hecho = _bash(casa, INSTALAR)
    assert hecho.returncode != 0 and "No lo toco" in hecho.stderr
    assert [ruta.name for ruta in ajena.iterdir()] == ["trabajo.py"]


def test_un_robot_sin_preparar_se_dice_y_no_deja_ajustes(casa):
    hecho = _bash(casa, INSTALAR, SIN_PROGRAMA="1")
    assert hecho.returncode != 0 and "paso 1 de la portada" in hecho.stderr
    assert not (casa / "casa nueva/.config/lekiwi/equipo.env").exists()


@pytest.mark.parametrize(
    "codigo, aviso", [("1", "paso 1 de la portada"), ("255", "cortado")]
)
def test_distingue_un_robot_vacio_de_una_conexion_cortada(casa, codigo, aviso):
    assert aviso in _bash(casa, INSTALAR, SIN_PROGRAMA=codigo).stderr


@pytest.mark.parametrize(
    "entorno, aviso",
    [
        ({"CONTROLADOR": "575.12"}, "hace falta el 580"),
        ({"UNA_CAMARA": "1"}, "y veo 1"),
        ({"NO_VUELVE": "1"}, "no ha vuelto al mismo USB"),
        ({"OTRA_CLAVE": "no"}, "No he entrado en el robot"),
    ],
)
def test_lo_que_falta_se_dice_y_no_deja_ajustes(casa, entorno, aviso):
    hecho = _bash(casa, INSTALAR, **entorno)
    assert hecho.returncode != 0 and aviso in hecho.stderr
    assert not (casa / "casa nueva/.config/lekiwi/equipo.env").exists()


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
    orden = "servir_modelo() { :; }; arrancar_agarre; parar_agarre"
    _bash(casa, orden, "abrir.sh", SIN_SESION=ya_en_marcha)
    assert (casa / "casa nueva/tmux.txt").read_text().count(
        "kill-session -t =servir_agarre_pi05"
    ) == apagados


@pytest.mark.parametrize(
    "escrito, existe, servidos",
    [
        (None, False, ["last"]),
        ("7", True, ["7", "last"]),
        ("7", False, ["last"]),
        ("../7", True, ["last"]),
        ("002000", True, ["last"]),
    ],
)
def test_si_el_modelo_del_usuario_no_arranca_se_abre_con_el_nuestro(
    casa, escrito, existe, servidos
):
    hogar = casa / "casa nueva"
    ajuste = hogar / ".config/lekiwi/modelo_agarre"
    ajuste.parent.mkdir(parents=True)
    if escrito:
        ajuste.write_text(escrito)
    if existe:
        copias = hogar / "agarre_lego_gx10/outputs/pi05_agarre/checkpoints"
        (copias / "7").mkdir()
        (copias / "002000").mkdir()
        (copias / "7/modelo_lekiwi.txt").touch()
    probar = 'servir_modelo() { echo "$1" >>"$HOME/servidos"; [ "$1" = last ]; }'
    hecho = _bash(casa, f"{probar}; arrancar_agarre", "abrir.sh")
    assert hecho.returncode == 0
    assert (hogar / "servidos").read_text().split() == servidos


def test_si_no_arranca_ninguno_se_conserva_el_modelo_elegido(casa):
    hogar = casa / "casa nueva"
    ajuste = hogar / ".config/lekiwi/modelo_agarre"
    ajuste.parent.mkdir(parents=True)
    ajuste.write_text("7")
    copia = hogar / "agarre_lego_gx10/outputs/pi05_agarre/checkpoints/7"
    copia.mkdir()
    (copia / "modelo_lekiwi.txt").touch()
    hecho = _bash(casa, "servir_modelo() { return 1; }; arrancar_agarre", "abrir.sh")
    assert hecho.returncode != 0 and ajuste.read_text() == "7"


def test_una_sesion_vieja_con_otro_modelo_no_impide_abrir(casa):
    probar = (
        'servir_modelo() { [ -e "$HOME/tmux.txt" ] && '
        'grep -q kill-session "$HOME/tmux.txt"; }'
    )
    hecho = _bash(casa, f"{probar}; arrancar_agarre", "abrir.sh", SIN_SESION="0")
    assert hecho.returncode == 0, hecho.stdout


def test_si_el_agarre_viejo_no_se_cierra_no_carga_otro_encima(casa):
    hogar = casa / "casa nueva"
    copia = hogar / "agarre_lego_gx10/outputs/pi05_agarre/checkpoints/7"
    copia.mkdir()
    (copia / "modelo_lekiwi.txt").touch()
    ajuste = hogar / ".config/lekiwi/modelo_agarre"
    ajuste.parent.mkdir(parents=True)
    ajuste.write_text("7")
    _ejecutable(casa / "bin/pgrep", "exit 0")
    probar = (
        'ESPERA_CIERRE_S=1; servir_modelo() { echo "$1" >>"$HOME/servidos"; false; }'
    )
    hecho = _bash(casa, f"{probar}; arrancar_agarre", "abrir.sh", SIN_SESION="0")
    assert hecho.returncode == 1 and "reinicia el ordenador" in hecho.stdout
    assert (hogar / "servidos").read_text().split() == ["7"]
    assert ajuste.read_text() == "7"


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


@pytest.fixture
def ya_instalado(casa):
    assert _bash(casa, INSTALAR).returncode == 0
    programa = casa / "casa nueva/lekiwi-recoge-lego"
    (programa / "datos/soltar.json").write_text("de antes")
    (programa / "calibracion").mkdir()
    (programa / "calibracion/malla.json").write_text("suya")
    (programa / "mis notas.txt").write_text("suyas")
    (programa / ".instalado").write_text("1")
    return programa


def _contenido(carpeta):
    return {
        ruta.relative_to(carpeta): ruta.read_bytes()
        for ruta in carpeta.rglob("*")
        if ruta.is_file()
    }


@pytest.mark.parametrize(
    "fallo",
    [
        "crear_entorno() { fallar x; }",
        "descargar_modelo() { fallar x; }",
        "tar() { command tar --version; return 130; }",
        'cp() { command cp "$@"; kill -KILL $$; }',
        "intercambiar() { return 1; }",
    ],
)
def test_si_falla_la_actualizacion_queda_la_app_de_antes(casa, ya_instalado, fallo):
    detector = casa / "casa nueva/lekiwi-datasets/yolo_piezas/pesos/piezas.torchscript"
    detector.write_text("de antes")
    antes = _contenido(ya_instalado)
    hecho = _bash(casa, f'{fallo}; actualizar "{casa / "paquete"}"')
    assert hecho.returncode != 0
    assert _contenido(ya_instalado) == antes
    assert detector.read_text() == "de antes"


def test_actualiza_sin_buscar_el_robot_y_conserva_lo_del_usuario(casa, ya_instalado):
    ya_instalado.chmod(0o700)
    hecho = _bash(casa, f'actualizar "{casa / "paquete"}"')
    assert hecho.returncode == 0, hecho.stdout + hecho.stderr
    assert ya_instalado.stat().st_mode & 0o777 == 0o700
    assert "Robot" not in hecho.stdout
    assert (ya_instalado / "datos/soltar.json").read_text() == "{}"
    assert (ya_instalado / ".instalado").read_text() == VERSION
    assert (ya_instalado / "calibracion/malla.json").read_text() == "suya"
    assert (ya_instalado / "mis notas.txt").read_text() == "suyas"
    assert not list((casa / "casa nueva").glob(".lekiwi-instalar*"))
    assert (casa / "paquete/calibracion/malla.json").exists()


def _abrir(casa, ya_instalado, antes=":"):
    orden = f'{antes}; printf "\\n" | bash "{ya_instalado}/instalar/abrir.sh"'
    return _bash(casa, orden, PUBLICADA=VERSION.strip(), LEKIWI_AJUSTES="")


def test_al_abrir_se_actualiza_una_vez_y_sigue_con_la_nueva(casa, ya_instalado):
    (casa / "casa nueva/.config/lekiwi/equipo.env").unlink()
    hecho = _abrir(casa, ya_instalado)
    assert hecho.stdout.count("Hay una versión nueva") == 1, hecho.stdout + hecho.stderr
    assert (ya_instalado / ".instalado").read_text() == VERSION
    assert hecho.stdout.rstrip().endswith("Falta la instalación en este usuario.")


def test_una_segunda_ventana_ni_abre_ni_actualiza(casa, ya_instalado):
    cerrojo = casa / "casa nueva/.config/lekiwi/abierto.lock"
    hecho = _abrir(casa, ya_instalado, f'exec 8>"{cerrojo}"; flock 8')
    assert "ya está abierto" in hecho.stdout
    assert (ya_instalado / ".instalado").read_text() == "1"


def test_una_instalacion_a_medias_no_se_apunta_como_nueva(casa, ya_instalado):
    assert _bash(casa, f"crear_entorno() {{ fallar x; }}; {INSTALAR}").returncode != 0
    assert (ya_instalado / ".instalado").read_text() == "1"


def test_un_paquete_sin_version_no_se_coloca(casa, ya_instalado):
    antes = _contenido(ya_instalado)
    sin_version = 'tar() { command tar "$@" && rm -f "$HOME"/.lekiwi-instalar.*/programa/VERSION; }'
    hecho = _bash(casa, f"{sin_version}; {INSTALAR}")
    assert hecho.returncode != 0 and "no está completa" in hecho.stderr
    assert _contenido(ya_instalado) == antes


def test_con_lekiwi_abierto_no_se_instala_encima(casa, ya_instalado):
    antes = _contenido(ya_instalado)
    cerrojo = casa / "casa nueva/.config/lekiwi/abierto.lock"
    hecho = _bash(casa, f'exec 8>"{cerrojo}"; flock 8; {INSTALAR}')
    assert hecho.returncode != 0 and "está abierto" in hecho.stderr
    assert _contenido(ya_instalado) == antes


@pytest.mark.parametrize(
    "pedido, vale",
    [
        (f"pytest=={pytest.__version__}", True),
        (f"pytest[dev]=={pytest.__version__}", True),
        ("pytest==0.0.1", False),
        ("paquete-que-no-existe==1.0", False),
    ],
)
def test_un_paquete_de_otra_version_no_cuenta_como_listo(casa, pedido, vale):
    orden = f'"{sys.executable}" -c "$PRUEBA_VERSIONES" "{pedido}"'
    assert (_bash(casa, orden).returncode == 0) is vale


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


def _instalado(casa):
    hogar = casa / "casa nueva"
    assert _bash(casa, INSTALAR).returncode == 0
    copias = hogar / "agarre_lego_gx10/outputs/pi05_agarre/checkpoints"
    (copias / "7").mkdir()
    (copias / "7/modelo_lekiwi.txt").touch()
    (copias / "002000").mkdir()
    (hogar / "lekiwi-datasets/agarre_lego").mkdir()
    return hogar, copias


@pytest.mark.parametrize("respuesta, borrado", [("BORRAR", True), ("s", False)])
def test_desinstalar_deja_las_demos_y_los_entrenamientos(casa, respuesta, borrado):
    hogar, copias = _instalado(casa)
    orden = f"preguntar() {{ echo {respuesta}; }}; desinstalar"
    hecho = _bash(casa, orden, "mantener.sh")
    assert (hecho.returncode == 0) is borrado, hecho.stdout + hecho.stderr
    for ruta in (
        hogar / "lekiwi-recoge-lego",
        hogar / "lerobot-agarre-pi05",
        hogar / ".config/lekiwi",
        hogar / ".local/share/applications/lekiwi.desktop",
        copias / "last",
        copias / "7",
    ):
        assert ruta.exists() is not borrado, ruta
    assert (copias / "002000").exists()
    assert (hogar / "lekiwi-datasets/agarre_lego").exists()


def test_no_desinstala_sobre_un_modelo_entrenado_aqui(casa):
    hogar, copias = _instalado(casa)
    (copias / "last/pretrained_model/.completo").unlink()
    orden = "preguntar() { echo BORRAR; }; desinstalar"
    assert _bash(casa, orden, "mantener.sh").returncode != 0
    assert (copias / "last").exists() and (hogar / "lekiwi-recoge-lego").exists()


def test_no_desinstala_lo_que_no_puso_el_instalador(casa):
    hogar, copias = _instalado(casa)
    (hogar / "lekiwi-recoge-lego/.instalado").unlink()
    orden = "preguntar() { echo BORRAR; }; desinstalar"
    assert _bash(casa, orden, "mantener.sh").returncode != 0
    assert (copias / "7").exists() and (hogar / "lekiwi-recoge-lego").exists()


def test_olvidar_el_pin_conserva_los_demas_ajustes(casa):
    ajustes = _instalado(casa)[0] / ".config/lekiwi"
    (ajustes / "admin.json").write_text("{}")
    assert _bash(casa, "olvidar_pin", "mantener.sh").returncode == 0
    assert not (ajustes / "admin.json").exists() and (ajustes / "equipo.env").exists()


def test_calibra_el_leader_con_el_nombre_que_usa_la_app(casa):
    hogar, _ = _instalado(casa)
    calibrar = hogar / "lerobot-agarre-pi05/bin/lerobot-calibrate"
    _ejecutable(calibrar, 'echo "$*" >"$HOME/calibrado"')
    puerto = casa / "leader"
    hecho = _bash(casa, "calibrar", "mantener.sh", PUERTO_LEADER=str(puerto))
    assert hecho.returncode != 0 and "Conéctalo" in hecho.stderr
    puerto.touch()
    hecho = _bash(casa, "calibrar", "mantener.sh", PUERTO_LEADER=str(puerto))
    assert hecho.returncode == 0, hecho.stderr
    assert "--teleop.id=lekiwi_leader" in (hogar / "calibrado").read_text()
