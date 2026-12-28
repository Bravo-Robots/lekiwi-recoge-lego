"""Pruebas sin red ni hardware para gx10/servir_agarre.sh."""

import json
import os
import shlex
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import draccus
import pytest
from lerobot.configs import PreTrainedConfig
from lerobot.policies import PreTrainedPolicy
from lerobot.policies.pi05.configuration_pi05 import PI05Config
from lerobot.policies.vla_jepa.configuration_vla_jepa import VLAJEPAConfig
from lerobot.policies.vla_jepa.modeling_vla_jepa import VLAJEPAPolicy
from lerobot.remote_inference import ServerConfig

# --- Constantes ---
GUION = Path(__file__).resolve().parent / "servir_agarre.sh"
REPOSITORIO = GUION.parent.parent
IP_PRUEBA = "198.51.100.42"
PUERTOS_MODELO = {"pi05": 7447, "vla_jepa": 7448}
ACCIONES_PI05 = 50
ACCIONES_VLA_JEPA = 15
MEMINFO_AMPLIO = "MemTotal:       134217728 kB\nMemAvailable:   104857600 kB\n"
MEMINFO_BAJO = "MemTotal:       134217728 kB\nMemAvailable:    12582912 kB\n"
SESIONES_PRUEBA = ("servir_agarre", "servir_agarre_pi05", "servir_agarre_vla_jepa")
NOMBRES_CONTRATO = (
    "arm_shoulder_pan.pos",
    "arm_shoulder_lift.pos",
    "arm_elbow_flex.pos",
    "arm_wrist_flex.pos",
    "arm_wrist_roll.pos",
    "arm_gripper.pos",
    "x.vel",
    "y.vel",
    "theta.vel",
)
ESPERADO_CAMARAS = {
    "pi05": (
        ("observation.images.left_wrist_0_rgb", "rgb-pinza"),
        ("observation.images.base_0_rgb", "rgb-frontal"),
    ),
    "vla_jepa": (
        ("observation.images.exterior_1_left", "rgb-frontal"),
        ("observation.images.exterior_2_left", "rgb-pinza"),
    ),
}


# --- Internas ---
def _config_pi05_falsa():
    return {
        "type": "pi05",
        "n_obs_steps": 1,
        "chunk_size": ACCIONES_PI05,
        "n_action_steps": ACCIONES_PI05,
        "dtype": "bfloat16",
        "empty_cameras": 1,
        "gradient_checkpointing": True,
        "text_tokenizer_name": "/ruta/local/paligemma_tokenizer",
        "action_feature_names": list(NOMBRES_CONTRATO),
        "input_features": {
            "observation.state": {"type": "STATE", "shape": [9]},
            "observation.images.left_wrist_0_rgb": {
                "type": "VISUAL",
                "shape": [3, 224, 224],
            },
            "observation.images.base_0_rgb": {"type": "VISUAL", "shape": [3, 224, 224]},
            "observation.images.empty_camera_0": {
                "type": "VISUAL",
                "shape": [3, 224, 224],
            },
        },
        "output_features": {"action": {"type": "ACTION", "shape": [9]}},
    }


def _config_vla_jepa_falsa():
    return {
        "type": "vla_jepa",
        "n_obs_steps": 1,
        "chunk_size": ACCIONES_VLA_JEPA,
        "n_action_steps": ACCIONES_VLA_JEPA,
        "dtype": "bfloat16",
        "enable_world_model": True,
        "num_video_frames": 8,
        "resize_images_to": [288, 384],
        "use_relative_actions": False,
        "pre_snap_gripper_action": False,
        "binarize_gripper_action": False,
        "reinit_modules": [
            "model.action_model.action_encoder",
            "model.action_model.action_decoder",
            "model.action_model.state_encoder",
        ],
        "action_feature_names": list(NOMBRES_CONTRATO),
        "input_features": {
            "observation.images.exterior_1_left": {
                "type": "VISUAL",
                "shape": [3, 480, 640],
            },
            "observation.images.exterior_2_left": {
                "type": "VISUAL",
                "shape": [3, 480, 640],
            },
            "observation.state": {"type": "STATE", "shape": [9]},
        },
        "output_features": {"action": {"type": "ACTION", "shape": [9]}},
    }


def _crear_modelo_falso(raiz_home, modelo, configuracion):
    return _crear_modelo_en_paso(raiz_home, f"{modelo}:last", configuracion)


def _crear_modelo_en_paso(raiz_home, modelo_y_paso, configuracion):
    modelo, paso = modelo_y_paso.split(":", 1)
    carpeta = (
        raiz_home
        / "agarre_lego_gx10"
        / "outputs"
        / f"{modelo}_agarre"
        / "checkpoints"
        / paso
        / "pretrained_model"
    )
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "config.json").write_text(
        json.dumps(configuracion, indent=2) + "\n", encoding="utf-8"
    )
    (carpeta / "model.safetensors").write_bytes(b"pesos-falsos")
    (carpeta / "policy_preprocessor.json").write_text("{}", encoding="utf-8")
    (carpeta / "policy_postprocessor.json").write_text("{}", encoding="utf-8")
    return carpeta


def _escribir_ejecutable(ruta, contenido):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido, encoding="utf-8")
    ruta.chmod(ruta.stat().st_mode | stat.S_IXUSR)


def _crear_entorno_simulado(raiz_entorno, servidor_script=""):
    carpeta_bin = raiz_entorno / "bin"
    carpeta_bin.mkdir(parents=True, exist_ok=True)
    # Responde a sondas de imports sin depender de paquetes del portatil; delega el resto al Python real.
    _escribir_ejecutable(
        carpeta_bin / "python",
        f"""#!/usr/bin/env bash
codigo="${{2:-}}"
case "$codigo" in
  *"import torch, transformers,"*|*"import zenoh, msgpack"*) exit 0 ;;
esac
exec {shlex.quote(sys.executable)} "$@"
""",
    )
    cuerpo_servidor = servidor_script or "#!/usr/bin/env bash\nexit 0\n"
    _escribir_ejecutable(carpeta_bin / "lerobot-policy-server", cuerpo_servidor)
    return raiz_entorno


def _crear_entorno_sonda(raiz_entorno, patron_permitido):
    carpeta_bin = raiz_entorno / "bin"
    carpeta_bin.mkdir(parents=True, exist_ok=True)
    _escribir_ejecutable(
        carpeta_bin / "python",
        f"""#!/usr/bin/env bash
codigo="${{2:-}}"
case "$codigo" in
  *{patron_permitido}*) exit 0 ;;
  *) exit 1 ;;
esac
""",
    )
    _escribir_ejecutable(
        carpeta_bin / "lerobot-policy-server", "#!/usr/bin/env bash\nexit 0\n"
    )
    return raiz_entorno


def _ejecutar_funcion(raiz_home, orden, entorno_extra=None):
    entorno = os.environ.copy()
    entorno["HOME"] = str(raiz_home)
    entorno["CUDA_VISIBLE_DEVICES"] = ""
    if entorno_extra:
        entorno.update(entorno_extra)
    guion_citado = shlex.quote(str(GUION))
    return subprocess.run(
        ["bash", "-c", f"source {guion_citado}\n{orden}"],
        env=entorno,
        capture_output=True,
        text=True,
        check=False,
    )


def _ejecutar_guion(raiz_home, argumentos, entorno_extra):
    entorno = os.environ.copy()
    entorno.update(
        {"HOME": str(raiz_home), "CUDA_VISIBLE_DEVICES": "", **entorno_extra}
    )
    return subprocess.run(
        [str(GUION), *argumentos],
        env=entorno,
        capture_output=True,
        text=True,
        check=False,
    )


def _cargar_server_config(ruta_yaml, ruta_modelo, puerto):
    return draccus.parse(
        ServerConfig,
        config_path=str(ruta_yaml),
        args=[
            f"--zenoh.listen_endpoints=[tcp/127.0.0.1:{puerto}]",
            f"--model.repo_or_path={ruta_modelo}",
        ],
    )


def _crear_herramientas_simuladas(carpeta_bin, puertos_ocupados=()):
    carpeta_sesiones = carpeta_bin / "sesiones_tmux"
    carpeta_sesiones.mkdir(parents=True, exist_ok=True)
    ocupados = " ".join(str(puerto) for puerto in puertos_ocupados)
    _escribir_ejecutable(
        carpeta_bin / "ss",
        f"""#!/usr/bin/env bash
consulta="$*"
for puerto in {ocupados}; do
  case "$consulta" in
    *":$puerto"*) printf 'LISTEN 0 128 0.0.0.0:%s 0.0.0.0:*\\n' "$puerto" ;;
  esac
done
""",
    )
    _escribir_ejecutable(
        carpeta_bin / "ip",
        f"#!/usr/bin/env bash\nprintf '1.1.1.1 via 198.51.100.1 dev eth0 src {IP_PRUEBA} uid 1000\\n'\n",
    )
    _escribir_ejecutable(
        carpeta_bin / "tmux",
        f"""#!/usr/bin/env bash
carpeta={shlex.quote(str(carpeta_sesiones))}
resolver_sesion() {{
  local objetivo="$1" nombre archivo
  if [[ "$objetivo" == =* ]]; then
    nombre="${{objetivo#=}}"
    archivo="$carpeta/$nombre.pid"
    [ -f "$archivo" ] && kill -0 "$(cat "$archivo")" 2>/dev/null && printf '%s\\n' "$archivo"
    return 0
  fi
  archivo="$carpeta/$objetivo.pid"
  if [ -f "$archivo" ] && kill -0 "$(cat "$archivo")" 2>/dev/null; then
    printf '%s\\n' "$archivo"
    return 0
  fi
  for archivo in "$carpeta/$objetivo"*.pid; do
    [ -f "$archivo" ] && kill -0 "$(cat "$archivo")" 2>/dev/null && {{ printf '%s\\n' "$archivo"; return 0; }}
  done
  return 1
}}
case "$1" in
  has-session)
    [ -n "$(resolver_sesion "$3" || true)" ]
    ;;
  new-session)
    archivo="$carpeta/$4.pid"
    nohup bash -c "$5" </dev/null >/dev/null 2>&1 &
    printf '%s\\n' "$!" > "$archivo"
    ;;
  kill-session)
    archivo="$(resolver_sesion "$3" || true)"
    if [ -n "$archivo" ] && [ -f "$archivo" ]; then
      kill "$(cat "$archivo")" 2>/dev/null || true
      rm -f "$archivo"
    fi
    ;;
  *) exit 1 ;;
esac
""",
    )


def _entorno_con_herramientas(carpeta_bin, contenido_meminfo=MEMINFO_AMPLIO):
    archivo_meminfo = carpeta_bin / "meminfo_simulado"
    archivo_meminfo.write_text(contenido_meminfo, encoding="utf-8")
    return {
        "PATH": f"{carpeta_bin}:{os.environ.get('PATH', '')}",
        "ARCHIVO_MEMINFO": str(archivo_meminfo),
    }


def _servidor_falso(modelo, archivo_contador):
    return (
        f"#!/usr/bin/env bash\n"
        f"printf '%s %s\\n' {shlex.quote(modelo)} \"$*\" >> {shlex.quote(str(archivo_contador))}\n"
        f"printf 'Policy server ready: deployment=lekiwi_{modelo} instance=prueba; awaiting one client\\n'\n"
        f"sleep 30\n"
    )


def _preparar_entorno_pip_falso(raiz_entorno, estado_archivo, registro_pip):
    _escribir_ejecutable(
        raiz_entorno / "bin" / "python",
        f"""#!/usr/bin/env bash
codigo="${{2:-}}"
read -r estado version_torch version_lerobot < {shlex.quote(str(estado_archivo))}
case "$codigo" in
  *"import zenoh, msgpack"*) [ "$estado" = "con_remoto" ] ;;
  *"metadata.version(\\"torch\\")"*)
    printf '%s 13.0 %s %s %s\\n' "$version_torch" "$version_torch" "$version_lerobot" "$version_lerobot" ;;
  *"for paquete in"*) printf 'torch==%s\\nlerobot==%s\\n' "$version_torch" "$version_lerobot" ;;
  *) exit 1 ;;
esac
""",
    )
    _escribir_ejecutable(
        raiz_entorno / "bin" / "pip",
        f"""#!/usr/bin/env bash
printf '%s\\n' "$*" > {shlex.quote(str(registro_pip))}
printf 'con_remoto 2.9.0+cu130 0.7.0\\n' > {shlex.quote(str(estado_archivo))}
""",
    )


def _detener_sesiones_prueba(carpeta_bin, raiz_home):
    for sesion in SESIONES_PRUEBA:
        subprocess.run(
            [str(carpeta_bin / "tmux"), "kill-session", "-t", f"={sesion}"], check=False
        )
    carpeta_servir = raiz_home / "agarre_lego_gx10" / "servir"
    for nombre in ("servidor.pid", "servidor_pi05.pid", "servidor_vla_jepa.pid"):
        archivo_pid = carpeta_servir / nombre
        if not archivo_pid.exists():
            continue
        try:
            os.kill(int(archivo_pid.read_text(encoding="utf-8").strip()), 15)
        except (ProcessLookupError, ValueError):
            pass


# --- API publica ---
def test_adaptacion_pi05_conserva_original_y_cumple_contrato(tmp_path):
    origen = _crear_modelo_falso(tmp_path, "pi05", _config_pi05_falsa())
    original_antes = (origen / "config.json").read_text(encoding="utf-8")
    entorno = _crear_entorno_simulado(tmp_path / "lerobot-pi05")
    destino = tmp_path / "agarre_lego_gx10" / "servir" / "pi05_last"
    orden = (
        f"ENTORNO_ACTIVO={shlex.quote(str(entorno))}\n"
        f"preparar_enlaces_modelo {shlex.quote(str(origen))} {shlex.quote(str(destino))}\n"
        f"adaptar_config_modelo pi05 {shlex.quote(str(origen))} {shlex.quote(str(destino))}\n"
    )
    resultado = _ejecutar_funcion(tmp_path, orden)

    assert resultado.returncode == 0, resultado.stderr
    assert (origen / "config.json").read_text(encoding="utf-8") == original_antes
    assert (destino / "model.safetensors").is_symlink()
    assert not (destino / "config.json").is_symlink()

    adaptada = json.loads((destino / "config.json").read_text(encoding="utf-8"))
    assert adaptada["empty_cameras"] == 0
    assert adaptada["gradient_checkpointing"] is False
    assert "observation.images.empty_camera_0" not in adaptada["input_features"]
    camaras = [
        k for k, v in adaptada["input_features"].items() if v["type"] == "VISUAL"
    ]
    assert camaras == [
        "observation.images.left_wrist_0_rgb",
        "observation.images.base_0_rgb",
    ]
    assert adaptada["input_features"]["observation.images.left_wrist_0_rgb"][
        "shape"
    ] == [3, 480, 640]
    assert adaptada["input_features"]["observation.images.base_0_rgb"]["shape"] == [
        3,
        480,
        640,
    ]

    config_lerobot = PreTrainedConfig.from_pretrained(destino)
    assert isinstance(config_lerobot, PI05Config)
    assert config_lerobot.empty_cameras == 0
    assert config_lerobot.gradient_checkpointing is False


def test_adaptacion_vla_jepa_conserva_world_model_y_limpia_reinit(tmp_path):
    origen = _crear_modelo_falso(tmp_path, "vla_jepa", _config_vla_jepa_falsa())
    original_antes = (origen / "config.json").read_text(encoding="utf-8")
    entorno = _crear_entorno_simulado(tmp_path / "lerobot-vla_jepa")
    destino = tmp_path / "agarre_lego_gx10" / "servir" / "vla_jepa_last"
    orden = (
        f"ENTORNO_ACTIVO={shlex.quote(str(entorno))}\n"
        f"preparar_enlaces_modelo {shlex.quote(str(origen))} {shlex.quote(str(destino))}\n"
        f"adaptar_config_modelo vla_jepa {shlex.quote(str(origen))} {shlex.quote(str(destino))}\n"
    )
    resultado = _ejecutar_funcion(tmp_path, orden)

    assert resultado.returncode == 0, resultado.stderr
    assert (origen / "config.json").read_text(encoding="utf-8") == original_antes
    assert (destino / "model.safetensors").is_symlink()
    assert not (destino / "config.json").is_symlink()

    adaptada = json.loads((destino / "config.json").read_text(encoding="utf-8"))
    assert adaptada["enable_world_model"] is True
    assert adaptada["reinit_modules"] is None
    camaras = [
        k for k, v in adaptada["input_features"].items() if v["type"] == "VISUAL"
    ]
    assert camaras == [
        "observation.images.exterior_1_left",
        "observation.images.exterior_2_left",
    ]

    config_lerobot = PreTrainedConfig.from_pretrained(destino)
    assert isinstance(config_lerobot, VLAJEPAConfig)
    assert config_lerobot.enable_world_model is True
    assert config_lerobot.reinit_modules is None


@pytest.mark.parametrize("modelo", ["pi05", "vla_jepa"])
def test_yaml_valido_con_server_config_y_contrato_politica(tmp_path, modelo):
    configuracion = (
        _config_pi05_falsa() if modelo == "pi05" else _config_vla_jepa_falsa()
    )
    origen = _crear_modelo_falso(tmp_path, modelo, configuracion)
    entorno = _crear_entorno_simulado(tmp_path / f"entorno_{modelo}")
    destino = tmp_path / "agarre_lego_gx10" / "servir" / f"{modelo}_last"
    ruta_yaml = tmp_path / "agarre_lego_gx10" / "servir" / f"servidor_{modelo}.yaml"
    orden = (
        f"ENTORNO_ACTIVO={shlex.quote(str(entorno))}\n"
        f"preparar_enlaces_modelo {shlex.quote(str(origen))} {shlex.quote(str(destino))}\n"
        f"adaptar_config_modelo {modelo} {shlex.quote(str(origen))} {shlex.quote(str(destino))}\n"
        f"generar_yaml_servidor {modelo} {shlex.quote(str(destino))} {shlex.quote(str(ruta_yaml))}\n"
    )
    resultado = _ejecutar_funcion(tmp_path, orden)
    assert resultado.returncode == 0, resultado.stderr
    assert IP_PRUEBA not in ruta_yaml.read_text(encoding="utf-8")

    servidor = _cargar_server_config(ruta_yaml, destino, PUERTOS_MODELO[modelo])
    assert servidor.deployment == f"lekiwi_{modelo}"
    assert servidor.execution.supported_modes == ["chunk"]
    assert servidor.execution.action_fps == 30.0
    assert servidor.semantics == "lekiwi-grados-pinza-porcentaje"
    assert servidor.robot_type == "lekiwi_client"
    assert servidor.action_feature is not None
    assert (
        servidor.action_feature.shape == (9,)
        and servidor.action_feature.names == NOMBRES_CONTRATO
    )

    estado, primera_camara, segunda_camara = servidor.features
    assert (estado.name, estado.shape, estado.dtype, estado.names) == (
        "observation.state",
        (9,),
        "float32",
        NOMBRES_CONTRATO,
    )
    esperadas = ESPERADO_CAMARAS[modelo]
    assert (primera_camara.name, primera_camara.semantics, primera_camara.shape) == (
        *esperadas[0],
        (480, 640, 3),
    )
    assert (segunda_camara.name, segunda_camara.semantics, segunda_camara.shape) == (
        *esperadas[1],
        (480, 640, 3),
    )

    politica_falsa = SimpleNamespace(config=PreTrainedConfig.from_pretrained(destino))
    validador = (
        PreTrainedPolicy.validate_chunk_input_features
        if modelo == "pi05"
        else VLAJEPAPolicy.validate_chunk_input_features
    )
    validador(politica_falsa, tuple(servidor.features))


def test_asserts_rechazan_orden_camaras_invertido_y_dimensiones_erroneas(tmp_path):
    entorno = _crear_entorno_simulado(tmp_path / "lerobot-pi05")
    destino = tmp_path / "agarre_lego_gx10" / "servir" / "pi05_error"

    invertida = _config_pi05_falsa()
    invertida["input_features"] = {
        "observation.images.base_0_rgb": {"type": "VISUAL", "shape": [3, 224, 224]},
        "observation.images.left_wrist_0_rgb": {
            "type": "VISUAL",
            "shape": [3, 224, 224],
        },
        "observation.state": {"type": "STATE", "shape": [9]},
    }
    origen_invertido = _crear_modelo_en_paso(tmp_path, "pi05:001000", invertida)
    orden = (
        f"ENTORNO_ACTIVO={shlex.quote(str(entorno))}\n"
        f"preparar_enlaces_modelo {shlex.quote(str(origen_invertido))} {shlex.quote(str(destino))}\n"
        f"adaptar_config_modelo pi05 {shlex.quote(str(origen_invertido))} {shlex.quote(str(destino))}\n"
    )
    resultado_orden = _ejecutar_funcion(tmp_path, orden)
    assert resultado_orden.returncode != 0
    assert "Camaras u orden distintos al contrato" in resultado_orden.stderr

    mal_estado = _config_vla_jepa_falsa()
    mal_estado["input_features"]["observation.state"] = {"type": "STATE", "shape": [6]}
    origen_estado = _crear_modelo_en_paso(tmp_path, "vla_jepa:001000", mal_estado)
    orden_estado = (
        f"ENTORNO_ACTIVO={shlex.quote(str(entorno))}\n"
        f"preparar_enlaces_modelo {shlex.quote(str(origen_estado))} {shlex.quote(str(destino))}\n"
        f"adaptar_config_modelo vla_jepa {shlex.quote(str(origen_estado))} {shlex.quote(str(destino))}\n"
    )
    resultado_estado = _ejecutar_funcion(tmp_path, orden_estado)
    assert resultado_estado.returncode != 0
    assert "observation.state debe tener forma [9]" in resultado_estado.stderr


def test_busqueda_modelo_paso_y_error_si_falta(tmp_path):
    copia_2000 = _crear_modelo_en_paso(tmp_path, "pi05:002000", _config_pi05_falsa())

    ok = _ejecutar_funcion(tmp_path, "buscar_ruta_modelo pi05 002000")
    assert ok.returncode == 0
    assert ok.stdout.strip() == str(copia_2000)

    falta = _ejecutar_funcion(tmp_path, "buscar_ruta_modelo pi05 last")
    assert falta.returncode != 0
    assert "No encuentro el modelo pi05" in falta.stderr
    assert "002000" in falta.stderr


def test_asegurar_dependencias_remotas_comprueba_versiones_antes_y_despues(tmp_path):
    entorno = tmp_path / "entorno_falso"
    estado_archivo = tmp_path / "estado_paquetes.txt"
    registro_pip = tmp_path / "pip.log"
    estado_archivo.write_text("sin_remoto 2.9.0+cu130 0.7.0\n", encoding="utf-8")
    _preparar_entorno_pip_falso(entorno, estado_archivo, registro_pip)

    resultado_ok = _ejecutar_funcion(
        tmp_path, f"asegurar_dependencias_remotas {shlex.quote(str(entorno))}"
    )
    assert resultado_ok.returncode == 0, resultado_ok.stderr
    argumentos_pip = registro_pip.read_text(encoding="utf-8")
    assert "lerobot[remote]==0.7.0" in argumentos_pip
    assert "-c " in argumentos_pip

    estado_archivo.write_text("sin_remoto 2.9.0+cu130 0.7.0\n", encoding="utf-8")
    _escribir_ejecutable(
        entorno / "bin" / "pip",
        f"#!/usr/bin/env bash\nprintf 'con_remoto 2.10.0+cpu 0.7.0\\n' > {shlex.quote(str(estado_archivo))}\n",
    )
    resultado_cambio = _ejecutar_funcion(
        tmp_path, f"asegurar_dependencias_remotas {shlex.quote(str(entorno))}"
    )
    assert resultado_cambio.returncode != 0
    assert "cambio la version de torch o lerobot" in resultado_cambio.stderr


def test_puerto_ocupado_detecta_escucha_y_avisa_sin_matar(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as escucha:
        escucha.bind(("127.0.0.1", 0))
        escucha.listen(1)
        puerto = escucha.getsockname()[1]
        assert _ejecutar_funcion(tmp_path, f"puerto_ocupado {puerto}").returncode == 0
    assert _ejecutar_funcion(tmp_path, f"puerto_ocupado {puerto}").returncode != 0

    carpeta_bin = tmp_path / "herramientas"
    _crear_herramientas_simuladas(carpeta_bin, puertos_ocupados=(7447, 7448))
    entorno_extra = _entorno_con_herramientas(carpeta_bin)

    fallo_pi05 = _ejecutar_guion(tmp_path, ["pi05"], entorno_extra)
    assert fallo_pi05.returncode != 0
    assert "puerto 7447 (de pi05) ya esta ocupado" in fallo_pi05.stderr
    assert "No se ha matado nada" in fallo_pi05.stderr

    fallo_vla = _ejecutar_guion(tmp_path, ["vla_jepa"], entorno_extra)
    assert fallo_vla.returncode != 0
    assert "puerto 7448 (de vla_jepa) ya esta ocupado" in fallo_vla.stderr


def test_buscar_entorno_python_no_depende_del_entorno_real(tmp_path):
    # Ningun stub invoca el Python real del portatil (ni sentencepiece ni diffusers).
    entorno_roto = _crear_entorno_sonda(tmp_path / "lerobot-pi05", "nunca_coincide")
    entorno_propio = _crear_entorno_sonda(
        tmp_path / "lerobot-agarre-pi05", "sentencepiece"
    )
    entorno_guardado = _crear_entorno_sonda(
        tmp_path / "lerobot-agarre-pi05_nuevo_1", "sentencepiece"
    )
    carpeta_estado = tmp_path / "agarre_lego_gx10" / "estado"
    carpeta_estado.mkdir(parents=True, exist_ok=True)
    (carpeta_estado / "entorno_pi05.ruta").write_text(
        f"{entorno_guardado}\n", encoding="utf-8"
    )

    elegido = _ejecutar_funcion(tmp_path, "buscar_entorno_python pi05")
    assert elegido.returncode == 0, elegido.stderr
    assert elegido.stdout.strip() == str(entorno_guardado)

    (carpeta_estado / "entorno_pi05.ruta").unlink()
    reutilizado = _ejecutar_funcion(tmp_path, "buscar_entorno_python pi05")
    assert reutilizado.returncode == 0, reutilizado.stderr
    assert reutilizado.stdout.strip() == str(entorno_propio)
    assert reutilizado.stdout.strip() != str(entorno_roto)

    entorno_vla = _crear_entorno_sonda(tmp_path / "lerobot-vla_jepa", "VLAJEPAPolicy")
    vla = _ejecutar_funcion(tmp_path, "buscar_entorno_python vla_jepa")
    assert vla.returncode == 0, vla.stderr
    assert vla.stdout.strip() == str(entorno_vla)


def test_sin_argumentos_arranca_ambos_en_puertos_propios_y_no_duplica(tmp_path):
    _crear_modelo_falso(tmp_path, "pi05", _config_pi05_falsa())
    _crear_modelo_falso(tmp_path, "vla_jepa", _config_vla_jepa_falsa())
    contador = tmp_path / "arranques.log"
    _crear_entorno_simulado(
        tmp_path / "lerobot-pi05", _servidor_falso("pi05", contador)
    )
    _crear_entorno_simulado(
        tmp_path / "lerobot-vla_jepa", _servidor_falso("vla_jepa", contador)
    )
    carpeta_bin = tmp_path / "herramientas"
    _crear_herramientas_simuladas(carpeta_bin)
    entorno_extra = _entorno_con_herramientas(carpeta_bin)

    try:
        primero = _ejecutar_guion(tmp_path, [], entorno_extra)
        assert primero.returncode == 0, primero.stderr
        assert f"tcp/{IP_PRUEBA}:7447" in primero.stdout
        assert f"tcp/{IP_PRUEBA}:7448" in primero.stdout
        assert "tmux kill-session -t '=servir_agarre_pi05'" in primero.stdout
        assert "tmux kill-session -t '=servir_agarre_vla_jepa'" in primero.stdout

        lineas = contador.read_text(encoding="utf-8").splitlines()
        assert len(lineas) == 2
        assert lineas[0].startswith("pi05 ") and f"[tcp/{IP_PRUEBA}:7447]" in lineas[0]
        assert (
            lineas[1].startswith("vla_jepa ") and f"[tcp/{IP_PRUEBA}:7448]" in lineas[1]
        )

        for modelo in ("pi05", "vla_jepa"):
            lanzador = (
                tmp_path
                / "agarre_lego_gx10"
                / "servir"
                / f"lanzar_servidor_{modelo}.sh"
            ).read_text(encoding="utf-8")
            assert "export HF_HUB_OFFLINE=1" in lanzador
            assert "export TRANSFORMERS_OFFLINE=1" in lanzador

        repetido = _ejecutar_guion(tmp_path, [], entorno_extra)
        assert repetido.returncode == 0, repetido.stderr
        assert len(contador.read_text(encoding="utf-8").splitlines()) == 2

        for archivo in REPOSITORIO.glob("gx10/*"):
            if archivo.is_file() and archivo.name != Path(__file__).name:
                assert IP_PRUEBA not in archivo.read_text(encoding="utf-8")
    finally:
        _detener_sesiones_prueba(carpeta_bin, tmp_path)


def test_reconoce_pi05_heredado_sin_duplicar_y_arranca_vla_jepa(tmp_path):
    _crear_modelo_falso(tmp_path, "pi05", _config_pi05_falsa())
    _crear_modelo_falso(tmp_path, "vla_jepa", _config_vla_jepa_falsa())
    contador = tmp_path / "arranques.log"
    _crear_entorno_simulado(
        tmp_path / "lerobot-pi05", _servidor_falso("pi05", contador)
    )
    _crear_entorno_simulado(
        tmp_path / "lerobot-vla_jepa", _servidor_falso("vla_jepa", contador)
    )
    carpeta_bin = tmp_path / "herramientas"
    _crear_herramientas_simuladas(carpeta_bin)
    entorno_extra = _entorno_con_herramientas(carpeta_bin)

    carpeta_servir = tmp_path / "agarre_lego_gx10" / "servir"
    carpeta_servir.mkdir(parents=True, exist_ok=True)
    (carpeta_servir / "activo.env").write_text(
        "MODELO_ACTIVO=pi05\nPASO_ACTIVO=last\n", encoding="utf-8"
    )

    try:
        subprocess.run(
            [
                str(carpeta_bin / "tmux"),
                "new-session",
                "-d",
                "-s",
                "servir_agarre",
                "sleep 30",
            ],
            check=True,
        )
        pid_heredado = int(
            (carpeta_bin / "sesiones_tmux" / "servir_agarre.pid")
            .read_text(encoding="utf-8")
            .strip()
        )
        (carpeta_servir / "servidor.pid").write_text(
            f"{pid_heredado}\n", encoding="utf-8"
        )

        resultado = _ejecutar_guion(tmp_path, [], entorno_extra)
        assert resultado.returncode == 0, resultado.stderr
        assert (
            "Ya esta en marcha pi05 (copia last); se mantiene sin duplicar."
            in resultado.stdout
        )
        assert "tmux kill-session -t '=servir_agarre'\n" in resultado.stdout
        assert "tmux kill-session -t '=servir_agarre_vla_jepa'" in resultado.stdout
        os.kill(pid_heredado, 0)

        lineas = contador.read_text(encoding="utf-8").splitlines()
        assert len(lineas) == 1
        assert (
            lineas[0].startswith("vla_jepa ") and f"[tcp/{IP_PRUEBA}:7448]" in lineas[0]
        )
    finally:
        _detener_sesiones_prueba(carpeta_bin, tmp_path)


def test_si_uno_falla_el_otro_sigue_y_avisa_si_poca_memoria(tmp_path):
    _crear_modelo_falso(tmp_path, "pi05", _config_pi05_falsa())
    contador = tmp_path / "arranques.log"
    _crear_entorno_simulado(
        tmp_path / "lerobot-pi05", _servidor_falso("pi05", contador)
    )
    carpeta_bin = tmp_path / "herramientas"
    _crear_herramientas_simuladas(carpeta_bin)
    entorno_bajo = _entorno_con_herramientas(
        carpeta_bin, contenido_meminfo=MEMINFO_BAJO
    )

    try:
        parcial = _ejecutar_guion(tmp_path, [], entorno_bajo)
        assert parcial.returncode != 0
        assert (
            "AVISO: queda poca memoria unificada disponible (12 GiB" in parcial.stderr
        )
        assert "pi05:" in parcial.stdout and "EN MARCHA" in parcial.stdout
        assert "vla_jepa:" in parcial.stdout and "DETENIDO" in parcial.stdout

        _crear_modelo_falso(tmp_path, "vla_jepa", _config_vla_jepa_falsa())
        _crear_entorno_simulado(
            tmp_path / "lerobot-vla_jepa", _servidor_falso("vla_jepa", contador)
        )
        segundo = _ejecutar_guion(tmp_path, [], entorno_bajo)
        assert segundo.returncode == 0, segundo.stderr
        assert (
            "AVISO: queda poca memoria unificada disponible (12 GiB" in segundo.stderr
        )
        assert f"tcp/{IP_PRUEBA}:7447" in segundo.stdout
        assert f"tcp/{IP_PRUEBA}:7448" in segundo.stdout
    finally:
        _detener_sesiones_prueba(carpeta_bin, tmp_path)


def test_con_argumento_solo_arranca_el_modelo_pedido(tmp_path):
    _crear_modelo_falso(tmp_path, "pi05", _config_pi05_falsa())
    _crear_modelo_falso(tmp_path, "vla_jepa", _config_vla_jepa_falsa())
    contador = tmp_path / "arranques.log"
    _crear_entorno_simulado(
        tmp_path / "lerobot-pi05", _servidor_falso("pi05", contador)
    )
    _crear_entorno_simulado(
        tmp_path / "lerobot-vla_jepa", _servidor_falso("vla_jepa", contador)
    )
    carpeta_bin = tmp_path / "herramientas"
    _crear_herramientas_simuladas(carpeta_bin)
    entorno_extra = _entorno_con_herramientas(carpeta_bin)

    try:
        solo_vla = _ejecutar_guion(tmp_path, ["vla_jepa"], entorno_extra)
        assert solo_vla.returncode == 0, solo_vla.stderr
        assert f"tcp/{IP_PRUEBA}:7448" in solo_vla.stdout
        assert (
            "Parar vla_jepa: tmux kill-session -t '=servir_agarre_vla_jepa'"
            in solo_vla.stdout
        )
        lineas = contador.read_text(encoding="utf-8").splitlines()
        assert len(lineas) == 1 and lineas[0].startswith("vla_jepa ")
    finally:
        _detener_sesiones_prueba(carpeta_bin, tmp_path)


def test_vla_jepa_vivo_y_pi05_caido_arranca_pi05_sin_tocar_vla_jepa(tmp_path):
    _crear_modelo_falso(tmp_path, "pi05", _config_pi05_falsa())
    _crear_modelo_falso(tmp_path, "vla_jepa", _config_vla_jepa_falsa())
    contador = tmp_path / "arranques.log"
    _crear_entorno_simulado(
        tmp_path / "lerobot-pi05", _servidor_falso("pi05", contador)
    )
    _crear_entorno_simulado(
        tmp_path / "lerobot-vla_jepa", _servidor_falso("vla_jepa", contador)
    )
    carpeta_bin = tmp_path / "herramientas"
    _crear_herramientas_simuladas(carpeta_bin)
    entorno_extra = _entorno_con_herramientas(carpeta_bin)

    try:
        solo_vla = _ejecutar_guion(tmp_path, ["vla_jepa"], entorno_extra)
        assert solo_vla.returncode == 0, solo_vla.stderr
        pid_vla = int(
            (carpeta_bin / "sesiones_tmux" / "servir_agarre_vla_jepa.pid")
            .read_text(encoding="utf-8")
            .strip()
        )
        # Comprueba que el tmux falso reproduce la coincidencia por prefijo sin "=".
        prefijo = subprocess.run(
            [str(carpeta_bin / "tmux"), "has-session", "-t", "servir_agarre"],
            check=False,
        )
        assert prefijo.returncode == 0

        recuperacion = _ejecutar_guion(tmp_path, [], entorno_extra)
        assert recuperacion.returncode == 0, recuperacion.stderr
        assert "tmux kill-session -t '=servir_agarre_pi05'" in recuperacion.stdout
        assert "tmux kill-session -t '=servir_agarre_vla_jepa'" in recuperacion.stdout
        os.kill(pid_vla, 0)

        lineas = contador.read_text(encoding="utf-8").splitlines()
        assert len(lineas) == 2
        assert lineas[0].startswith("vla_jepa ")
        assert lineas[1].startswith("pi05 ") and f"[tcp/{IP_PRUEBA}:7447]" in lineas[1]
    finally:
        _detener_sesiones_prueba(carpeta_bin, tmp_path)


def test_sesion_heredada_con_tmux_real_en_socket_aislado(tmp_path):
    tmux_real = shutil.which("tmux")
    if not tmux_real:
        pytest.skip("tmux no instalado en este equipo")
    socket_prueba = f"prueba_servir_agarre_{os.getpid()}"
    carpeta_bin = tmp_path / "tmux_aislado"
    _escribir_ejecutable(
        carpeta_bin / "tmux",
        f'#!/usr/bin/env bash\nexec {shlex.quote(tmux_real)} -L {shlex.quote(socket_prueba)} -f /dev/null "$@"\n',
    )
    entorno_extra = {"PATH": f"{carpeta_bin}:{os.environ.get('PATH', '')}"}

    try:
        subprocess.run(
            [
                str(carpeta_bin / "tmux"),
                "new-session",
                "-d",
                "-s",
                "servir_agarre_vla_jepa",
                "sleep 30",
            ],
            check=True,
        )
        # Sin "=", tmux real casa por prefijo; nuestras funciones deben exigir coincidencia exacta.
        prefijo = subprocess.run(
            [str(carpeta_bin / "tmux"), "has-session", "-t", "servir_agarre"],
            check=False,
        )
        assert prefijo.returncode == 0

        assert (
            _ejecutar_funcion(
                tmp_path, "sesion_heredada_activa", entorno_extra
            ).returncode
            != 0
        )
        assert (
            _ejecutar_funcion(
                tmp_path, "sesion_activa_de pi05", entorno_extra
            ).returncode
            != 0
        )
        assert (
            _ejecutar_funcion(
                tmp_path, "sesion_activa_de vla_jepa", entorno_extra
            ).returncode
            == 0
        )
        parada = _ejecutar_funcion(tmp_path, "orden_parada_de vla_jepa", entorno_extra)
        assert parada.returncode == 0
        assert parada.stdout.strip() == "tmux kill-session -t '=servir_agarre_vla_jepa'"
    finally:
        subprocess.run([tmux_real, "-L", socket_prueba, "kill-server"], check=False)
