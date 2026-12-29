#!/usr/bin/env bash
set -euo pipefail

# --- Constantes ---
readonly CARPETA_TRABAJO="$HOME/agarre_lego_gx10"
readonly CARPETA_SALIDAS="$CARPETA_TRABAJO/outputs"
readonly CARPETA_ESTADO="$CARPETA_TRABAJO/estado"
readonly CARPETA_SERVIR_BASE="$CARPETA_TRABAJO/servir"
readonly PREFIJO_SESION_TMUX="servir_agarre"
readonly SESION_TMUX_HEREDADA="servir_agarre"
readonly ARCHIVO_ACTIVO_HEREDADO="$CARPETA_SERVIR_BASE/activo.env"
readonly ARCHIVO_BLOQUEO_HEREDADO="$CARPETA_SERVIR_BASE/servidor.pid"

readonly PASO_POR_DEFECTO="last"
readonly PUERTO_PI05=7447
readonly PUERTO_VLA_JEPA=7448
readonly FRECUENCIA_ACCIONES="30.0"
readonly SEMANTICA_LEKIWI="lekiwi-grados-pinza-porcentaje"
readonly TIPO_ROBOT="lekiwi_client"
readonly VERSION_LEROBOT="0.7.0"
readonly NOMBRES_ESTADO_ACCION_YAML="[arm_shoulder_pan.pos, arm_shoulder_lift.pos, arm_elbow_flex.pos, arm_wrist_flex.pos, arm_wrist_roll.pos, arm_gripper.pos, x.vel, y.vel, theta.vel]"

readonly ENTORNO_PI05_EXISTENTE="$HOME/lerobot-pi05"
readonly ENTORNO_PI05_PROPIO="$HOME/lerobot-agarre-pi05"
readonly ENTORNO_VLA_JEPA_PROPIO="$HOME/lerobot-vla_jepa"

readonly ESPERA_LISTO_SEGUNDOS=300
readonly PAUSA_SONDEO_SEGUNDOS=1
readonly LINEAS_ERROR_REGISTRO=30
readonly MARCA_SERVIDOR_LISTO="Policy server ready:"
# Consulta puramente local de la tabla de rutas; no envia paquetes a internet.
readonly SONDA_RUTA_LOCAL="1.1.1.1"
readonly MEMORIA_MINIMA_AVISO_GIB=24
readonly KIB_POR_GIB=1048576
ARCHIVO_MEMINFO="${ARCHIVO_MEMINFO:-/proc/meminfo}"

IFS= read -r -d "" CODIGO_VERSIONES <<'PYTHON' || true
import importlib.metadata as metadata
import lerobot
import torch

print(
    torch.__version__,
    torch.version.cuda,
    metadata.version("torch"),
    lerobot.__version__,
    metadata.version("lerobot"),
)
PYTHON
readonly CODIGO_VERSIONES

IFS= read -r -d "" CODIGO_RESTRICCIONES <<'PYTHON' || true
import importlib.metadata as metadata

for paquete in ("torch", "torchvision", "torchcodec", "lerobot"):
    try:
        print(f"{paquete}=={metadata.version(paquete)}")
    except metadata.PackageNotFoundError:
        pass
PYTHON
readonly CODIGO_RESTRICCIONES

IFS= read -r -d "" CODIGO_ADAPTACION <<'PYTHON' || true
import json
import sys
from pathlib import Path

# --- Constantes ---
DIMENSION_ESTADO_ACCION = 9
FORMA_IMAGEN_CHW = [3, 480, 640]
CANALES_RGB = 3
PREFIJO_CAMARA_VACIA = "observation.images.empty_camera_"
NOMBRES_ESTADO_ACCION = [
    "arm_shoulder_pan.pos",
    "arm_shoulder_lift.pos",
    "arm_elbow_flex.pos",
    "arm_wrist_flex.pos",
    "arm_wrist_roll.pos",
    "arm_gripper.pos",
    "x.vel",
    "y.vel",
    "theta.vel",
]
CONTRATO_MODELOS = {
    "pi05": {
        "camaras": [
            "observation.images.left_wrist_0_rgb",
            "observation.images.base_0_rgb",
        ],
        "acciones_por_tanda": 50,
        "permite_vacias": True,
    },
    "vla_jepa": {
        "camaras": [
            "observation.images.exterior_1_left",
            "observation.images.exterior_2_left",
        ],
        "acciones_por_tanda": 15,
        "permite_vacias": False,
    },
}


# --- Internas ---
def _validar_estado_y_accion(configuracion):
    entradas = configuracion.get("input_features")
    salidas = configuracion.get("output_features")
    assert isinstance(entradas, dict) and entradas, "Falta input_features en config.json"
    assert isinstance(salidas, dict) and "action" in salidas, "Falta output_features.action en config.json"

    assert "observation.state" in entradas, "Falta observation.state en input_features"
    estado = entradas["observation.state"]
    assert estado.get("type") == "STATE", f"observation.state tiene tipo inesperado: {estado.get('type')}"
    assert list(estado.get("shape", [])) == [DIMENSION_ESTADO_ACCION], (
        f"observation.state debe tener forma [{DIMENSION_ESTADO_ACCION}], recibido {estado.get('shape')}"
    )

    accion = salidas["action"]
    assert accion.get("type") == "ACTION", f"action tiene tipo inesperado: {accion.get('type')}"
    assert list(accion.get("shape", [])) == [DIMENSION_ESTADO_ACCION], (
        f"action debe tener forma [{DIMENSION_ESTADO_ACCION}], recibido {accion.get('shape')}"
    )

    nombres_accion = configuracion.get("action_feature_names")
    if nombres_accion:
        assert list(nombres_accion) == NOMBRES_ESTADO_ACCION, (
            f"action_feature_names no coincide con el contrato: {nombres_accion}"
        )


def _validar_horizonte(configuracion, especificacion):
    assert configuracion.get("n_obs_steps", 1) == 1, "El servidor remoto exige n_obs_steps=1"
    esperadas = especificacion["acciones_por_tanda"]
    assert configuracion.get("n_action_steps") == esperadas, (
        f"n_action_steps debe ser {esperadas}, recibido {configuracion.get('n_action_steps')}"
    )
    assert configuracion.get("chunk_size", 0) >= esperadas, (
        f"chunk_size ({configuracion.get('chunk_size')}) menor que n_action_steps ({esperadas})"
    )


def _clave_entrada_permitida(clave, especificacion):
    if clave == "observation.state" or clave in especificacion["camaras"]:
        return True
    return especificacion["permite_vacias"] and clave.startswith(PREFIJO_CAMARA_VACIA)


def _validar_camaras(configuracion, especificacion):
    entradas = configuracion["input_features"]
    claves_extra = [clave for clave in entradas if not _clave_entrada_permitida(clave, especificacion)]
    assert not claves_extra, f"Entradas inesperadas en input_features: {claves_extra}"

    camaras_reales = [
        clave
        for clave, valor in entradas.items()
        if valor.get("type") == "VISUAL" and not clave.startswith(PREFIJO_CAMARA_VACIA)
    ]
    assert camaras_reales == especificacion["camaras"], (
        f"Camaras u orden distintos al contrato: {camaras_reales} != {especificacion['camaras']}"
    )

    for camara in camaras_reales:
        forma = list(entradas[camara].get("shape", []))
        assert len(forma) == 3 and forma[0] == CANALES_RGB, f"Forma visual invalida en {camara}: {forma}"
        if not especificacion["permite_vacias"] and not configuracion.get("resize_images_to"):
            assert forma == FORMA_IMAGEN_CHW, f"Forma de {camara} distinta al contrato: {forma}"


def _adaptar_pi05(configuracion, camaras):
    entradas_originales = configuracion["input_features"]
    permitidas = set(camaras) | {"observation.state"}
    # PreTrainedPolicy.validate_chunk_input_features exige forma exacta [3, 480, 640]; pi05 reescala luego.
    configuracion["input_features"] = {
        clave: {"type": "VISUAL", "shape": list(FORMA_IMAGEN_CHW)} if clave in camaras else valor
        for clave, valor in entradas_originales.items()
        if clave in permitidas
    }
    configuracion["empty_cameras"] = 0
    configuracion["gradient_checkpointing"] = False

    camaras_finales = [
        clave for clave, valor in configuracion["input_features"].items() if valor.get("type") == "VISUAL"
    ]
    assert camaras_finales == camaras, "Se altero el orden de camaras de pi05 al adaptar"
    assert configuracion["empty_cameras"] == 0
    assert configuracion["gradient_checkpointing"] is False


def _adaptar_vla_jepa(configuracion, camaras):
    # enable_world_model debe conservarse como se entreno: load_deployment carga con strict=True.
    configuracion["reinit_modules"] = None
    camaras_finales = [
        clave for clave, valor in configuracion["input_features"].items() if valor.get("type") == "VISUAL"
    ]
    assert camaras_finales == camaras, "Se altero el orden de camaras de vla_jepa al adaptar"
    assert configuracion["reinit_modules"] is None


def _adaptar_configuracion(modelo, ruta_origen, ruta_destino):
    assert modelo in CONTRATO_MODELOS, f"Modelo no soportado: {modelo}"
    especificacion = CONTRATO_MODELOS[modelo]
    configuracion = json.loads(ruta_origen.read_text(encoding="utf-8"))
    assert configuracion.get("type") == modelo, (
        f"El config.json es de '{configuracion.get('type')}', no de '{modelo}'"
    )
    _validar_estado_y_accion(configuracion)
    _validar_horizonte(configuracion, especificacion)
    _validar_camaras(configuracion, especificacion)
    if modelo == "pi05":
        _adaptar_pi05(configuracion, especificacion["camaras"])
    else:
        _adaptar_vla_jepa(configuracion, especificacion["camaras"])
    temporal = ruta_destino.with_suffix(".json.nuevo")
    temporal.write_text(json.dumps(configuracion, indent=2) + "\n", encoding="utf-8")
    temporal.replace(ruta_destino)


# --- Entrada ---
_adaptar_configuracion(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
PYTHON
readonly CODIGO_ADAPTACION

# --- Estado ---
ENTORNO_ACTIVO=""
DIRECCION_ACTIVA=""

# --- Internas ---
puerto_de_modelo() {
    if [ "$1" = "pi05" ]; then
        printf '%s\n' "$PUERTO_PI05"
    else
        printf '%s\n' "$PUERTO_VLA_JEPA"
    fi
}

sesion_tmux_de() {
    printf '%s_%s\n' "$PREFIJO_SESION_TMUX" "$1"
}

archivo_activo_de() {
    printf '%s/activo_%s.env\n' "$CARPETA_SERVIR_BASE" "$1"
}

archivo_bloqueo_de() {
    printf '%s/servidor_%s.pid\n' "$CARPETA_SERVIR_BASE" "$1"
}

archivo_registro_de() {
    printf '%s/servidor_%s.log\n' "$CARPETA_SERVIR_BASE" "$1"
}

archivo_lanzador_de() {
    printf '%s/lanzar_servidor_%s.sh\n' "$CARPETA_SERVIR_BASE" "$1"
}

validar_paso() {
    local paso="$1"
    if [[ "$paso" != "last" && ! "$paso" =~ ^[0-9]+$ ]]; then
        printf 'Valor de PASO invalido: %s (usa "last" o un numero como 002000).\n' "$paso" >&2
        return 1
    fi
}

validar_modelo_y_paso() {
    local modelo="$1" paso="$2"
    case "$modelo" in
        pi05|vla_jepa) ;;
        *)
            printf 'Modelo desconocido: %s. Usa: %s [pi05|vla_jepa]\n' "$modelo" "$0" >&2
            return 1
            ;;
    esac
    validar_paso "$paso"
}

listar_copias_disponibles() {
    local carpeta_copias="$1" disponibles=() carpeta nombre
    [ -d "$carpeta_copias" ] || return 0
    for carpeta in "$carpeta_copias"/*; do
        [ -f "$carpeta/pretrained_model/config.json" ] || continue
        nombre="$(basename "$carpeta")"
        disponibles+=("$nombre")
    done
    if [ "${#disponibles[@]}" -gt 0 ]; then
        printf 'Copias disponibles en %s: %s\n' "$carpeta_copias" "${disponibles[*]}" >&2
    fi
}

buscar_ruta_modelo() {
    local modelo="$1" paso="$2"
    local carpeta_copias="$CARPETA_SALIDAS/${modelo}_agarre/checkpoints"
    local ruta_modelo="$carpeta_copias/${paso}/pretrained_model"
    if [ ! -d "$ruta_modelo" ]; then
        printf 'No encuentro el modelo %s (copia "%s") en %s.\n' "$modelo" "$paso" "$ruta_modelo" >&2
        listar_copias_disponibles "$carpeta_copias"
        printf 'Comprueba que el entrenamiento haya terminado o indica otra copia con PASO=002000.\n' >&2
        return 1
    fi
    if [ ! -f "$ruta_modelo/config.json" ] || [ ! -f "$ruta_modelo/model.safetensors" ]; then
        printf 'La copia de %s en %s esta incompleta (falta config.json o model.safetensors).\n' \
            "$modelo" "$ruta_modelo" >&2
        return 1
    fi
    printf '%s\n' "$ruta_modelo"
}

comprobar_entorno_modelo() {
    local modelo="$1" ruta_entorno="$2" prueba
    [ -n "$ruta_entorno" ] || return 1
    [ -x "$ruta_entorno/bin/python" ] && [ -x "$ruta_entorno/bin/lerobot-policy-server" ] || return 1
    if [ "$modelo" = "pi05" ]; then
        prueba="import torch, transformers, sentencepiece, lerobot; assert lerobot.__version__ == '$VERSION_LEROBOT'"
    else
        prueba="import torch, transformers, diffusers, qwen_vl_utils, lerobot; from lerobot.policies.vla_jepa.modeling_vla_jepa import VLAJEPAPolicy; assert lerobot.__version__ == '$VERSION_LEROBOT'"
    fi
    "$ruta_entorno/bin/python" -c "$prueba" >/dev/null 2>&1
}

buscar_entorno_python() {
    local modelo="$1" archivo_guardado="$CARPETA_ESTADO/entorno_${1}.ruta" guardada=""
    local candidatas=() ruta
    if [ -f "$archivo_guardado" ]; then
        IFS= read -r guardada < "$archivo_guardado" || guardada=""
    fi
    if [ "$modelo" = "pi05" ]; then
        candidatas=("$guardada" "$ENTORNO_PI05_EXISTENTE" "$ENTORNO_PI05_PROPIO")
    else
        candidatas=("$guardada" "$ENTORNO_VLA_JEPA_PROPIO")
    fi
    for ruta in "${candidatas[@]}"; do
        if comprobar_entorno_modelo "$modelo" "$ruta"; then
            printf '%s\n' "$ruta"
            return 0
        fi
    done
    printf 'No encuentro un entorno Python valido de LeRobot %s para %s.\n' "$VERSION_LEROBOT" "$modelo" >&2
    return 1
}

instalar_extra_remoto() {
    local ruta_entorno="$1" archivo_restricciones="$2"
    printf 'Instalando lerobot[remote]==%s en %s sin cambiar torch ni lerobot...\n' \
        "$VERSION_LEROBOT" "$ruta_entorno"
    if ! "$ruta_entorno/bin/pip" install -q --upgrade-strategy only-if-needed \
        -c "$archivo_restricciones" "lerobot[remote]==$VERSION_LEROBOT"; then
        rm -f "$archivo_restricciones"
        printf 'No se pudo instalar lerobot[remote]==%s en %s.\n' "$VERSION_LEROBOT" "$ruta_entorno" >&2
        return 1
    fi
    rm -f "$archivo_restricciones"
}

asegurar_dependencias_remotas() {
    local ruta_entorno="$1" python_entorno="$1/bin/python"
    if "$python_entorno" -c "import zenoh, msgpack" >/dev/null 2>&1; then
        return 0
    fi
    if [ ! -x "$ruta_entorno/bin/pip" ]; then
        printf 'Falta zenoh o msgpack y no existe pip en %s.\n' "$ruta_entorno" >&2
        return 1
    fi
    local versiones_antes versiones_despues archivo_restricciones
    versiones_antes="$("$python_entorno" -c "$CODIGO_VERSIONES")" || return 1
    mkdir -p "$CARPETA_SERVIR_BASE"
    archivo_restricciones="$CARPETA_SERVIR_BASE/restricciones_pip_$$.txt"
    "$python_entorno" -c "$CODIGO_RESTRICCIONES" > "$archivo_restricciones" || return 1
    instalar_extra_remoto "$ruta_entorno" "$archivo_restricciones" || return 1
    "$python_entorno" -c "import zenoh, msgpack" >/dev/null 2>&1 || {
        printf 'Tras instalar lerobot[remote]==%s sigue faltando zenoh o msgpack.\n' "$VERSION_LEROBOT" >&2
        return 1
    }
    versiones_despues="$("$python_entorno" -c "$CODIGO_VERSIONES")" || return 1
    if [ "$versiones_antes" != "$versiones_despues" ]; then
        printf 'ERROR: cambio la version de torch o lerobot (%s -> %s).\n' \
            "$versiones_antes" "$versiones_despues" >&2
        return 1
    fi
}

preparar_enlaces_modelo() {
    local ruta_origen="$1" ruta_destino="$2" entrada nombre
    mkdir -p "$CARPETA_SERVIR_BASE"
    case "$ruta_destino" in
        "$CARPETA_SERVIR_BASE"/?*) ;;
        *)
            printf 'Ruta de servido fuera de %s: %s\n' "$CARPETA_SERVIR_BASE" "$ruta_destino" >&2
            return 1
            ;;
    esac
    rm -rf "$ruta_destino"
    mkdir -p "$ruta_destino"
    for entrada in "$ruta_origen"/*; do
        [ -e "$entrada" ] || continue
        nombre="$(basename "$entrada")"
        [ "$nombre" = "config.json" ] && continue
        ln -s "$entrada" "$ruta_destino/$nombre"
    done
}

adaptar_config_modelo() {
    local modelo="$1" ruta_origen="$2" ruta_destino="$3"
    "$ENTORNO_ACTIVO/bin/python" -c "$CODIGO_ADAPTACION" \
        "$modelo" "$ruta_origen/config.json" "$ruta_destino/config.json"
}

escribir_camaras_yaml() {
    local modelo="$1"
    if [ "$modelo" = "pi05" ]; then
        cat <<'YAML'
  - name: observation.images.left_wrist_0_rgb
    shape: [480, 640, 3]
    dtype: uint8
    kind: rgb
    semantics: rgb-pinza
  - name: observation.images.base_0_rgb
    shape: [480, 640, 3]
    dtype: uint8
    kind: rgb
    semantics: rgb-frontal
YAML
    else
        cat <<'YAML'
  - name: observation.images.exterior_1_left
    shape: [480, 640, 3]
    dtype: uint8
    kind: rgb
    semantics: rgb-frontal
  - name: observation.images.exterior_2_left
    shape: [480, 640, 3]
    dtype: uint8
    kind: rgb
    semantics: rgb-pinza
YAML
    fi
}

generar_yaml_servidor() {
    local modelo="$1" ruta_modelo="$2" ruta_yaml="$3"
    local ruta_escapada="${ruta_modelo//\'/\'\'}"
    mkdir -p "$(dirname "$ruta_yaml")"
    {
        cat <<YAML
deployment: lekiwi_${modelo}
model:
  repo_or_path: '${ruta_escapada}'
  device: cuda
execution:
  supported_modes: [chunk]
  action_fps: ${FRECUENCIA_ACCIONES}
semantics: ${SEMANTICA_LEKIWI}
robot_type: ${TIPO_ROBOT}
features:
  - name: observation.state
    shape: [9]
    dtype: float32
    names: ${NOMBRES_ESTADO_ACCION_YAML}
    semantics: ${SEMANTICA_LEKIWI}
YAML
        escribir_camaras_yaml "$modelo"
        cat <<YAML
action_feature:
  name: action
  shape: [9]
  dtype: float32
  names: ${NOMBRES_ESTADO_ACCION_YAML}
  semantics: ${SEMANTICA_LEKIWI}
YAML
    } > "$ruta_yaml"
}

puerto_ocupado() {
    local puerto="$1"
    if command -v ss >/dev/null 2>&1; then
        ss -H -ltn "sport = :$puerto" 2>/dev/null | grep -q .
        return $?
    fi
    local puerto_hex
    puerto_hex="$(printf '%04X' "$puerto")"
    awk -v objetivo=":$puerto_hex" \
        '$4 == "0A" && substr($2, length($2) - 4) == objetivo { encontrado = 1 } END { exit !encontrado }' \
        /proc/net/tcp /proc/net/tcp6 2>/dev/null
}

detectar_direccion_local() {
    local direccion=""
    if command -v ip >/dev/null 2>&1; then
        direccion="$(ip -4 route get "$SONDA_RUTA_LOCAL" 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i == "src") {print $(i + 1); exit}}')"
        if [ -z "$direccion" ]; then
            direccion="$(ip -4 -o addr show scope global up 2>/dev/null | awk '$2 !~ /^(lo|docker|br-|veth)/ {split($4, partes, "/"); print partes[1]; exit}')"
        fi
    fi
    if [ -z "$direccion" ] && command -v hostname >/dev/null 2>&1; then
        direccion="$(hostname -I 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/ && $i !~ /^127\./) {print $i; exit}}')"
    fi
    if [[ "$direccion" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] && [[ "$direccion" != 127.* ]]; then
        printf '%s\n' "$direccion"
        return 0
    fi
    printf 'No se pudo averiguar la direccion IPv4 local del equipo.\n' >&2
    return 1
}

leer_memoria_disponible_gib() {
    local archivo="${1:-$ARCHIVO_MEMINFO}" kib
    [ -r "$archivo" ] || return 1
    kib="$(awk '/^MemAvailable:/ { print $2; exit }' "$archivo")"
    [[ "$kib" =~ ^[0-9]+$ ]] || return 1
    printf '%s\n' $((kib / KIB_POR_GIB))
}

avisar_si_poca_memoria() {
    local modelo="$1" disponible_gib
    disponible_gib="$(leer_memoria_disponible_gib)" || return 0
    if [ "$disponible_gib" -lt "$MEMORIA_MINIMA_AVISO_GIB" ]; then
        printf 'AVISO: queda poca memoria unificada disponible (%s GiB; umbral %s GiB) antes de cargar %s. Se continua igualmente.\n' \
            "$disponible_gib" "$MEMORIA_MINIMA_AVISO_GIB" "$modelo" >&2
    fi
}

pid_vivo_en() {
    local archivo_pid="$1" pid_activo
    [ -f "$archivo_pid" ] || return 1
    IFS= read -r pid_activo < "$archivo_pid" || pid_activo=""
    [[ "$pid_activo" =~ ^[0-9]+$ ]] && kill -0 "$pid_activo" 2>/dev/null
}

leer_campo_archivo() {
    local archivo="$1" clave="$2"
    [ -f "$archivo" ] || return 0
    awk -F= -v buscada="$clave" '$1 == buscada { print substr($0, length(buscada) + 2); exit }' "$archivo"
}

sesion_tmux_existe() {
    # El prefijo "=" fuerza coincidencia exacta en tmux (sin el, "servir_agarre" casa con "servir_agarre_vla_jepa").
    command -v tmux >/dev/null 2>&1 && tmux has-session -t "=$1" 2>/dev/null
}

sesion_heredada_activa() {
    if sesion_tmux_existe "$SESION_TMUX_HEREDADA"; then
        return 0
    fi
    pid_vivo_en "$ARCHIVO_BLOQUEO_HEREDADO"
}

modelo_de_sesion_heredada() {
    local modelo_guardado
    modelo_guardado="$(leer_campo_archivo "$ARCHIVO_ACTIVO_HEREDADO" MODELO_ACTIVO)"
    printf '%s\n' "${modelo_guardado:-pi05}"
}

sesion_heredada_es_de() {
    sesion_heredada_activa && [ "$(modelo_de_sesion_heredada)" = "$1" ]
}

sesion_propia_activa() {
    local modelo="$1" sesion
    sesion="$(sesion_tmux_de "$modelo")"
    if sesion_tmux_existe "$sesion"; then
        return 0
    fi
    pid_vivo_en "$(archivo_bloqueo_de "$modelo")"
}

sesion_activa_de() {
    sesion_propia_activa "$1" || sesion_heredada_es_de "$1"
}

paso_activo_de() {
    local modelo="$1"
    if sesion_propia_activa "$modelo"; then
        leer_campo_archivo "$(archivo_activo_de "$modelo")" PASO_ACTIVO
        return 0
    fi
    if sesion_heredada_es_de "$modelo"; then
        leer_campo_archivo "$ARCHIVO_ACTIVO_HEREDADO" PASO_ACTIVO
    fi
}

puerto_activo_de() {
    local modelo="$1" puerto_guardado
    if sesion_propia_activa "$modelo"; then
        puerto_guardado="$(leer_campo_archivo "$(archivo_activo_de "$modelo")" PUERTO_ACTIVO)"
        printf '%s\n' "${puerto_guardado:-$(puerto_de_modelo "$modelo")}"
        return 0
    fi
    if sesion_heredada_es_de "$modelo"; then
        # La version anterior servia cualquier modelo en el puerto 7447.
        printf '%s\n' "$PUERTO_PI05"
        return 0
    fi
    puerto_de_modelo "$modelo"
}

orden_parada_de() {
    local modelo="$1" sesion archivo_pid pid_activo
    sesion="$(sesion_tmux_de "$modelo")"
    archivo_pid="$(archivo_bloqueo_de "$modelo")"
    if sesion_tmux_existe "$sesion"; then
        printf "tmux kill-session -t '=%s'\n" "$sesion"
        return 0
    fi
    if pid_vivo_en "$archivo_pid"; then
        IFS= read -r pid_activo < "$archivo_pid"
        printf 'kill %s\n' "$pid_activo"
        return 0
    fi
    if sesion_heredada_es_de "$modelo"; then
        orden_parada_heredada
        return 0
    fi
    printf "tmux kill-session -t '=%s'\n" "$sesion"
}

orden_parada_heredada() {
    local pid_activo
    if sesion_tmux_existe "$SESION_TMUX_HEREDADA"; then
        printf "tmux kill-session -t '=%s'\n" "$SESION_TMUX_HEREDADA"
        return 0
    fi
    if pid_vivo_en "$ARCHIVO_BLOQUEO_HEREDADO"; then
        IFS= read -r pid_activo < "$ARCHIVO_BLOQUEO_HEREDADO"
        printf 'kill %s\n' "$pid_activo"
        return 0
    fi
    printf "tmux kill-session -t '=%s'\n" "$SESION_TMUX_HEREDADA"
}

mostrar_resumen_modelo() {
    local modelo="$1" paso="$2" direccion="$3"
    local puerto parada
    puerto="$(puerto_activo_de "$modelo")"
    parada="$(orden_parada_de "$modelo")"
    printf 'Servidor listo (%s, copia %s, despliegue lekiwi_%s).\n' "$modelo" "$paso" "$modelo"
    printf 'Copiar en el portatil: tcp/%s:%s  |  modelo: %s\n' "$direccion" "$puerto" "$modelo"
    printf 'agarre.json: {"direccion": "tcp/%s:%s", "modelo": "%s"}\n' "$direccion" "$puerto" "$modelo"
    printf 'Parar %s: %s\n' "$modelo" "$parada"
}

mostrar_linea_resumen() {
    local modelo="$1" direccion="$2" paso_activo puerto parada
    if sesion_activa_de "$modelo"; then
        paso_activo="$(paso_activo_de "$modelo")"
        puerto="$(puerto_activo_de "$modelo")"
        parada="$(orden_parada_de "$modelo")"
        printf -- '- %-8s EN MARCHA (copia %s) | tcp/%s:%s | despliegue: lekiwi_%s | parar: %s\n' \
            "${modelo}:" "${paso_activo:-desconocida}" "$direccion" "$puerto" "$modelo" "$parada"
    else
        puerto="$(puerto_de_modelo "$modelo")"
        printf -- '- %-8s DETENIDO (puerto %s; revisa los avisos anteriores)\n' "${modelo}:" "$puerto"
    fi
}

mostrar_resumen_ambos() {
    local direccion
    direccion="${DIRECCION_ACTIVA:-$(detectar_direccion_local 2>/dev/null || printf '<direccion>')}"
    printf '\n=== Resumen de servidores de agarre ===\n'
    mostrar_linea_resumen pi05 "$direccion"
    mostrar_linea_resumen vla_jepa "$direccion"
}

gestionar_sesion_existente() {
    local modelo="$1" paso="$2" paso_activo parada
    paso_activo="$(paso_activo_de "$modelo")"
    parada="$(orden_parada_de "$modelo")"
    if [ -z "$paso_activo" ] || [ "$paso_activo" = "$paso" ]; then
        printf 'Ya esta en marcha %s (copia %s); se mantiene sin duplicar.\n' \
            "$modelo" "${paso_activo:-$paso}"
        return 0
    fi
    printf 'Ya esta en marcha %s con copia %s (se pidio %s). No se detiene ni se duplica.\n' \
        "$modelo" "$paso_activo" "$paso" >&2
    printf 'Para cambiar %s a la copia %s, paralo antes con: %s\n' "$modelo" "$paso" "$parada" >&2
    return 1
}

escribir_lanzador_interno() {
    local modelo="$1" ruta_yaml="$2" ruta_modelo="$3"
    local ruta_lanzador ruta_bloqueo ruta_activo ruta_registro puerto binario_servidor escucha
    ruta_lanzador="$(archivo_lanzador_de "$modelo")"
    ruta_bloqueo="$(archivo_bloqueo_de "$modelo")"
    ruta_activo="$(archivo_activo_de "$modelo")"
    ruta_registro="$(archivo_registro_de "$modelo")"
    puerto="$(puerto_de_modelo "$modelo")"
    binario_servidor="$ENTORNO_ACTIVO/bin/lerobot-policy-server"
    escucha="[tcp/${DIRECCION_ACTIVA}:${puerto}]"
    {
        printf '#!/usr/bin/env bash\nset -euo pipefail\n'
        # Fuerza lectura de Qwen3-VL, V-JEPA2 y tokenizers locales desde cache sin red.
        printf 'export HF_HUB_OFFLINE=1\nexport TRANSFORMERS_OFFLINE=1\n'
        printf 'trap '\''rm -f %q %q'\'' EXIT\n' "$ruta_bloqueo" "$ruta_activo"
        printf 'printf '\''%%s\\n'\'' "$$" > %q\n' "$ruta_bloqueo"
        printf '%q --config_path=%q --zenoh.listen_endpoints=%q --model.repo_or_path=%q 2>&1 | tee %q\n' \
            "$binario_servidor" "$ruta_yaml" "$escucha" "$ruta_modelo" "$ruta_registro"
    } > "$ruta_lanzador"
    chmod 700 "$ruta_lanzador"
    printf '%s\n' "$ruta_lanzador"
}

lanzar_sesion_servidor() {
    local modelo="$1" ruta_lanzador="$2" ruta_registro="$3"
    local sesion orden_tmux
    sesion="$(sesion_tmux_de "$modelo")"
    : > "$ruta_registro"
    if command -v tmux >/dev/null 2>&1; then
        orden_tmux="$(printf 'bash %q' "$ruta_lanzador")"
        tmux new-session -d -s "$sesion" "$orden_tmux"
    else
        nohup bash "$ruta_lanzador" </dev/null >/dev/null 2>&1 &
        printf '%s\n' "$!" > "$(archivo_bloqueo_de "$modelo")"
    fi
}

esperar_servidor_listo() {
    local modelo="$1" ruta_registro="$2" segundos=0 interrumpido=0
    trap 'interrumpido=1' INT TERM
    while [ "$segundos" -lt "$ESPERA_LISTO_SEGUNDOS" ] && [ "$interrumpido" -eq 0 ]; do
        if grep -Fq "$MARCA_SERVIDOR_LISTO" "$ruta_registro" 2>/dev/null && sesion_activa_de "$modelo"; then
            trap - INT TERM
            return 0
        fi
        if ! sesion_activa_de "$modelo"; then
            trap - INT TERM
            printf 'El servidor de %s se detuvo antes de quedar listo. Ultimas lineas de %s:\n' \
                "$modelo" "$ruta_registro" >&2
            tail -n "$LINEAS_ERROR_REGISTRO" "$ruta_registro" >&2 || true
            return 1
        fi
        sleep "$PAUSA_SONDEO_SEGUNDOS"
        segundos=$((segundos + PAUSA_SONDEO_SEGUNDOS))
    done
    trap - INT TERM
    if [ "$interrumpido" -eq 1 ]; then
        printf '\nEspera cancelada. %s sigue arrancando en segundo plano (%s).\n' \
            "$modelo" "$(orden_parada_de "$modelo")" >&2
        return 130
    fi
    printf '%s sigue cargando tras %s s. Revisa %s o paralo con: %s\n' \
        "$modelo" "$ESPERA_LISTO_SEGUNDOS" "$ruta_registro" "$(orden_parada_de "$modelo")" >&2
    return 1
}

arrancar_modelo() {
    local modelo="$1" paso="$2" puerto ruta_modelo ruta_servir ruta_yaml ruta_registro ruta_lanzador
    puerto="$(puerto_de_modelo "$modelo")"
    if puerto_ocupado "$puerto"; then
        printf 'AVISO: el puerto %s (de %s) ya esta ocupado. No se ha matado nada ni se arranca otro servidor.\n' \
            "$puerto" "$modelo" >&2
        printf 'Revisa que proceso lo usa con: ss -ltnp '\''sport = :%s'\''\n' "$puerto" >&2
        return 1
    fi
    ruta_modelo="$(buscar_ruta_modelo "$modelo" "$paso")" || return 1
    ENTORNO_ACTIVO="$(buscar_entorno_python "$modelo")" || return 1
    asegurar_dependencias_remotas "$ENTORNO_ACTIVO" || return 1
    ruta_servir="$CARPETA_SERVIR_BASE/${modelo}_${paso}"
    preparar_enlaces_modelo "$ruta_modelo" "$ruta_servir" || return 1
    adaptar_config_modelo "$modelo" "$ruta_modelo" "$ruta_servir" || return 1
    DIRECCION_ACTIVA="${DIRECCION_SERVIR:-$(detectar_direccion_local)}" || return 1
    avisar_si_poca_memoria "$modelo"
    ruta_yaml="$CARPETA_SERVIR_BASE/servidor_${modelo}.yaml"
    ruta_registro="$(archivo_registro_de "$modelo")"
    generar_yaml_servidor "$modelo" "$ruta_servir" "$ruta_yaml" || return 1
    printf 'MODELO_ACTIVO=%s\nPASO_ACTIVO=%s\nPUERTO_ACTIVO=%s\n' "$modelo" "$paso" "$puerto" \
        > "$(archivo_activo_de "$modelo")"
    ruta_lanzador="$(escribir_lanzador_interno "$modelo" "$ruta_yaml" "$ruta_servir")" || return 1
    printf 'Arrancando servidor de %s (copia %s, puerto %s) en segundo plano...\n' "$modelo" "$paso" "$puerto"
    lanzar_sesion_servidor "$modelo" "$ruta_lanzador" "$ruta_registro" || return 1
    esperar_servidor_listo "$modelo" "$ruta_registro"
}

# --- API publica ---
ejecutar_servidor() {
    local modelo="$1" paso="$2"
    validar_modelo_y_paso "$modelo" "$paso" || return 1
    if sesion_activa_de "$modelo"; then
        gestionar_sesion_existente "$modelo" "$paso" || return $?
        local direccion paso_mostrado
        direccion="${DIRECCION_ACTIVA:-$(detectar_direccion_local 2>/dev/null || printf '<direccion>')}"
        paso_mostrado="$(paso_activo_de "$modelo")"
        mostrar_resumen_modelo "$modelo" "${paso_mostrado:-$paso}" "$direccion"
        return 0
    fi
    arrancar_modelo "$modelo" "$paso" || return $?
    mostrar_resumen_modelo "$modelo" "$paso" "$DIRECCION_ACTIVA"
}

ejecutar_todos() {
    local paso="$1" codigo_final=0 modelo
    validar_paso "$paso" || return 1
    for modelo in pi05 vla_jepa; do
        if sesion_activa_de "$modelo"; then
            gestionar_sesion_existente "$modelo" "$paso" || codigo_final=1
        elif ! arrancar_modelo "$modelo" "$paso"; then
            printf 'AVISO: %s no pudo arrancar; se continua con el resto.\n' "$modelo" >&2
            codigo_final=1
        fi
    done
    mostrar_resumen_ambos
    return "$codigo_final"
}

# --- Entrada ---
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    if [ "$#" -eq 0 ]; then
        ejecutar_todos "${PASO:-$PASO_POR_DEFECTO}"
    elif [ "$#" -eq 1 ]; then
        ejecutar_servidor "$1" "${PASO:-$PASO_POR_DEFECTO}"
    else
        printf 'Demasiados argumentos. Usa: %s [pi05|vla_jepa]\n' "$0" >&2
        exit 1
    fi
fi
