#!/usr/bin/env bash
# Instala la app de LeKiwi para este usuario, sin sudo. Se puede repetir: salta lo que ya está hecho.
set -euo pipefail

# --- Constantes ---
readonly PROGRAMA="${LEKIWI_PROGRAMA:-https://github.com/FateEnjoyer/lekiwi-recoge-lego/archive/refs/heads/main.tar.gz}"
readonly DESTINO="$HOME/lekiwi-recoge-lego"
readonly MARCA="$DESTINO/.instalado"
readonly ENTORNO="$HOME/lerobot-agarre-pi05"
readonly MODELO="$HOME/agarre_lego_gx10/outputs/pi05_agarre/checkpoints/last/pretrained_model"
readonly REPO_MODELO="Panchesco4/lekiwi-agarre-pi05"
readonly DETECTOR="$HOME/lekiwi-datasets/yolo_piezas/pesos/piezas.torchscript"
readonly VOZ="$HOME/.local/share/lekiwi/voz"
readonly URL_VOZ="https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
readonly CARPETA_AJUSTES="$HOME/.config/lekiwi"
readonly ICONO="$HOME/.local/share/applications/lekiwi.desktop"
readonly INDICE_PYTORCH="https://download.pytorch.org/whl/cu130"
readonly PYTORCH=("torch==2.14.1" "torchvision==0.29.1" "torchcodec==0.17.0")
readonly PAQUETES=("lerobot[pi,remote,lekiwi,dataset]==0.7.0" "vosk==0.3.45" "starlette==1.10.0"
  "uvicorn==0.56.0" "websockets==17.4" "python-multipart==0.0.34")
readonly PRUEBA_ENTORNO="import torch, transformers, sentencepiece, zenoh, msgpack, zmq, serial, vosk, starlette, uvicorn, websockets, cv2, lerobot; assert torch.cuda.is_available(), 'sin CUDA'"
# Que se pueda importar no basta: una versión nueva de la app puede pedir otra de un paquete.
readonly PRUEBA_VERSIONES="import re, sys
from importlib.metadata import version
for pedido in sys.argv[1:]:
    nombre, numero = re.split(r'(?:\[.*\])?==', pedido)
    assert version(nombre).split('+')[0] == numero, pedido"
readonly ESPACIO_MINIMO_GB=35
readonly CONTROLADOR_MINIMO=580
readonly PAQUETES_UBUNTU="tmux python3-venv zstd gnome-terminal openssh-client wget"
readonly MAC_RASPBERRY="^(2c:cf:67|d8:3a:dd|dc:a6:32|e4:5f:01|28:cd:c1|b8:27:eb|88:a2:9e)"
readonly USUARIO_ROBOT="lekiwi"
readonly PYTHON_ROBOT="miniforge3/envs/lerobot/bin/python"
readonly SSH_SIN_CONEXION=255

# --- Internas ---
paso() { printf '\n\033[1m%s\033[0m\n' "$1"; }
bien() { printf '✔ %s\n' "$1"; }
fallar() { printf '\n✘ %s\n' "$1" >&2; exit 1; }

# Con «wget | bash» la entrada estándar es este guion: las respuestas se leen del teclado.
preguntar() {
  local respuesta
  read -rp "$1 " respuesta </dev/tty || fallar "Hace falta una terminal para contestar."
  printf '%s' "$respuesta"
}

elegir() {
  local titulo="$1" numero
  shift
  [ "$#" -eq 1 ] && { printf '%s' "$1"; return; }
  printf '%s\n' "$titulo" >&2
  printf '%s\n' "$@" | cat -n >&2
  numero="$(preguntar "Número:")"
  [[ "$numero" =~ ^[1-9][0-9]*$ ]] && [ "$numero" -le "$#" ] || fallar "Ese número no está en la lista."
  printf '%s' "${!numero}"
}

comprobar_equipo() {
  paso "1/7 Este ordenador"
  local orden libre grafica controlador
  command -v nvidia-smi >/dev/null || fallar "Falta el controlador de NVIDIA. Pega esto, reinicia y repite: sudo ubuntu-drivers install"
  for orden in python3 tmux wget ssh-copy-id ssh-keyscan ping ip gnome-terminal; do
    command -v "$orden" >/dev/null || fallar "Falta «$orden». Pega esto y repite: sudo apt install $PAQUETES_UBUNTU"
  done
  python3 -c 'import sys, ensurepip; sys.exit(sys.version_info < (3, 12))' 2>/dev/null ||
    fallar "Hace falta Python 3.12 con venv: sudo apt install python3-venv"
  libre="$(df --output=avail -BG "$HOME" | tail -1 | tr -dc '0-9')"
  [ -d "$ENTORNO" ] || [ "$libre" -ge "$ESPACIO_MINIMO_GB" ] ||
    fallar "Hacen falta $ESPACIO_MINIMO_GB GB libres y hay $libre."
  grafica="$(nvidia-smi --id=0 --query-gpu=name --format=csv,noheader)" || fallar "La gráfica NVIDIA no responde."
  controlador="$(nvidia-smi --id=0 --query-gpu=driver_version --format=csv,noheader)"
  [ "${controlador%%.*}" -ge "$CONTROLADOR_MINIMO" ] ||
    fallar "El controlador de NVIDIA es el $controlador y hace falta el $CONTROLADOR_MINIMO o posterior. Pega esto, reinicia y repite: sudo ubuntu-drivers install"
  bien "$grafica, $libre GB libres"
}

descargar_programa() {
  paso "2/7 Programa"
  [ ! -e "$DESTINO" ] || [ -e "$MARCA" ] || fallar "Ya existe $DESTINO y no lo puse yo. No lo toco."
  [ ! -e "$DETECTOR" ] || [ -e "$MARCA" ] || fallar "Ya existe $DETECTOR y no lo puse yo. No lo toco."
  mkdir "$TEMPORAL/programa"
  wget -q "$PROGRAMA" -O "$TEMPORAL/lekiwi.tgz" || fallar "No he podido descargar el programa."
  tar -xzf "$TEMPORAL/lekiwi.tgz" -C "$TEMPORAL/programa" --no-same-owner --strip-components=1
  [ -s "$TEMPORAL/programa/VERSION" ] || fallar "La descarga no está completa. Repite la misma línea."
}

# El núcleo cambia una carpeta por la otra en un solo paso: ni un corte de luz deja la app a medias.
intercambiar() {
  python3 -c 'import ctypes, os, sys
AQUI, INTERCAMBIAR = -100, 2
uno, otro = map(os.fsencode, sys.argv[1:])
sys.exit(ctypes.CDLL(None).renameat2(AQUI, uno, AQUI, otro, INTERCAMBIAR) != 0)' "$1" "$2"
}

# La calibración es de cada sitio: ni se hereda la nuestra ni se pisa la suya.
colocar_programa() {
  local nuevo="$1" copia="$TEMPORAL/copia"
  mkdir -p "$copia" "$(dirname "$DETECTOR")"
  [ ! -e "$DESTINO" ] || cp -a "$DESTINO/." "$copia"
  tar -C "$nuevo" --exclude=./calibracion -cf - . | tar -xf - -C "$copia" --no-overwrite-dir
  touch "$copia/$(basename "$MARCA")"
  cp "$copia/datos/piezas.torchscript" "$DETECTOR.nuevo"
  if [ -e "$DESTINO" ]; then
    intercambiar "$copia" "$DESTINO" || fallar "No he podido colocar el programa. Sigue el que tenías."
  else
    mv -T "$copia" "$DESTINO"
  fi
  mv "$DETECTOR.nuevo" "$DETECTOR"
  bien "Copiado en $DESTINO"
}

elegir_camara() {
  paso "3/7 Cámara del trípode"
  local camaras=(/dev/v4l/by-id/*-video-index0)
  [ -e "${camaras[0]}" ] || fallar "No veo ninguna cámara. Conéctala por USB y repite la misma línea."
  CAMARA="$(elegir "¿Cuál es la del trípode?" "${camaras[@]}")"
  [ -r "$CAMARA" ] || fallar "Este usuario no puede usar la cámara: sudo usermod -aG video $USER, y vuelve a entrar."
  bien "$(basename "$CAMARA")"
}

robots_en_red() {
  local ip mac
  ip -4 neigh show | awk -v marca="$MAC_RASPBERRY" 'tolower($5) ~ marca { print $1, tolower($5) }' | sort -u |
    while read -r ip mac; do
      if ping "${PING_UNO[@]}" "$ip" </dev/null >/dev/null 2>&1; then echo "$ip $mac"; fi
    done
}

en_el_robot() {
  ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new -o HostKeyAlgorithms="$TIPO_CLAVE" "$USUARIO_ROBOT@$ROBOT_IP" "$1" </dev/null
}

# Puede ser una microSD nueva o alguien que se hace pasar por el robot: solo lo sabe quien lo tiene delante.
aceptar_clave_nueva() {
  echo "En esa dirección había antes otro equipo, o el robot tiene microSD o Raspberry nuevas."
  [ "$(preguntar "Si es eso, escribe SI:")" = "SI" ] || fallar "No he entrado en el robot."
  ssh-keygen -R "$ROBOT_IP" -f "$CLAVES_CONOCIDAS" >/dev/null 2>&1 ||
    fallar "No he podido cambiar la clave del robot en $CLAVES_CONOCIDAS."
}

dar_acceso() {
  mkdir -p -m 700 "$HOME/.ssh"
  [ -f "$HOME/.ssh/id_ed25519" ] || ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519"
  en_el_robot true 2>"$TEMPORAL/ssh.txt" && return
  if grep -q "IDENTIFICATION HAS CHANGED" "$TEMPORAL/ssh.txt"; then
    aceptar_clave_nueva
    en_el_robot true 2>/dev/null && return
  fi
  echo "Escribe la contraseña del robot. Solo se pide hoy."
  ssh-copy-id -i "$HOME/.ssh/id_ed25519.pub" -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new \
    -o HostKeyAlgorithms="$TIPO_CLAVE" "$USUARIO_ROBOT@$ROBOT_IP" </dev/tty >/dev/null 2>"$TEMPORAL/ssh.txt" && return
  tail -3 "$TEMPORAL/ssh.txt" >&2 || true
  fallar "No he podido entrar en el robot. Revisa la contraseña y repite la misma línea."
}

conectar_robot() {
  paso "4/7 Robot"
  local robots=() elegido codigo=0
  # shellcheck source=/dev/null
  source "$DESTINO/instalar/abrir.sh"
  echo "Buscándolo en la red..."
  barrer_red || true
  mapfile -t robots < <(robots_en_red)
  [ "${#robots[@]}" -gt 0 ] || fallar "No encuentro el robot. Enciéndelo en esta misma wifi y repite la misma línea."
  elegido="$(elegir "¿Cuál es tu robot?" "${robots[@]}")"
  ROBOT_IP="${elegido% *}" ROBOT_MAC="${elegido#* }"
  dar_acceso
  en_el_robot "test -x $PYTHON_ROBOT" || codigo=$?
  [ "$codigo" -ne "$SSH_SIN_CONEXION" ] || fallar "Se ha cortado la conexión con el robot. Repite la misma línea."
  [ "$codigo" -eq 0 ] || fallar "A ese robot le falta su programa. Mira el paso 1 de la portada: https://github.com/FateEnjoyer/lekiwi-recoge-lego"
  ROBOT_CLAVE="$(clave_guardada "$ROBOT_IP")"
  [ -n "$ROBOT_CLAVE" ] || fallar "No he podido guardar la clave del robot."
  bien "Robot conectado"
  # shellcheck source=/dev/null
  source "$DESTINO/instalar/camaras_robot.sh"
  distinguir_camaras
}

entorno_listo() {
  "$ENTORNO/bin/python" -c "$PRUEBA_VERSIONES" "${PYTORCH[@]}" "${PAQUETES[@]}" >/dev/null 2>&1 &&
    "$ENTORNO/bin/python" -c "$PRUEBA_ENTORNO" "$@"
}

# shortcut: los paquetes se cambian en el entorno en uso; prepararlo aparte (varios GB) si una versión los cambia a menudo.
crear_entorno() {
  local detector="$1"
  paso "5/7 Programas de IA (varios GB, tarda). Puedes dejarlo trabajando y volver al final."
  if ! entorno_listo >/dev/null 2>&1; then
    "$ENTORNO/bin/python" -m pip --version >/dev/null 2>&1 || python3 -m venv "$ENTORNO"
    "$ENTORNO/bin/python" -m pip install "${PYTORCH[@]}" --index-url "$INDICE_PYTORCH"
    "$ENTORNO/bin/python" -m pip install "${PAQUETES[@]}"
    entorno_listo || fallar "Los programas no han quedado bien. Repite la misma línea."
  fi
  "$ENTORNO/bin/python" -W ignore -c "import sys, torch, torchvision; torch.jit.load(sys.argv[1], map_location='cuda')" "$detector" ||
    fallar "El detector de piezas no carga en esta gráfica."
  bien "Programas listos"
}

descargar_modelo() {
  paso "6/7 Agarre: pi0.5 (9,4 GB)"
  if [ ! -e "$MODELO/.completo" ]; then
    "$ENTORNO/bin/python" -c 'import sys
from huggingface_hub import snapshot_download
snapshot_download(sys.argv[1], local_dir=sys.argv[2], token=False)' "$REPO_MODELO" "$MODELO" </dev/null ||
      fallar "No se ha podido descargar. Repite la misma línea: sigue por donde iba."
    touch "$MODELO/.completo"
  fi
  bien "pi0.5 descargado"
}

descargar_voz() {
  paso "7/7 Voz (40 MB)"
  if [ ! -d "$VOZ/am" ]; then
    wget -q "$URL_VOZ" -O "$TEMPORAL/voz.zip" || fallar "No he podido descargar la voz."
    python3 -m zipfile -e "$TEMPORAL/voz.zip" "$TEMPORAL"
    mkdir -p "$(dirname "$VOZ")"
    # Un solo cambio de nombre: si se corta antes, no queda una voz a medias que parezca buena.
    mv -T "$TEMPORAL"/vosk-model-* "$VOZ"
  fi
  bien "Voz lista"
}

guardar_ajustes() {
  mkdir -p "$CARPETA_AJUSTES"
  chmod 700 "$CARPETA_AJUSTES"
  printf '%s=%q\n' ROBOT_IP "$ROBOT_IP" ROBOT_MAC "$ROBOT_MAC" ROBOT_CLAVE "$ROBOT_CLAVE" \
    LEKIWI_CAMARA_MUNECA "$LEKIWI_CAMARA_MUNECA" LEKIWI_CAMARA_FRONTAL "$LEKIWI_CAMARA_FRONTAL" \
    LEKIWI_CAMARA "$CAMARA" LEKIWI_ENTORNO "$ENTORNO/bin" >"$CARPETA_AJUSTES/equipo.env"
  [ -e "$CARPETA_AJUSTES/agarre.json" ] ||
    echo '{"direccion": "tcp/127.0.0.1:7447", "modelo": "pi05"}' >"$CARPETA_AJUSTES/agarre.json"
  [ -e "$CARPETA_AJUSTES/soltar.json" ] || cp "$DESTINO/datos/soltar.json" "$CARPETA_AJUSTES/soltar.json"
}

crear_icono() {
  local terminal="gnome-terminal --title LeKiwi -- bash"
  mkdir -p "$(dirname "$ICONO")"
  cat >"$ICONO" <<FIN
[Desktop Entry]
Name=LeKiwi
Comment=Recoge piezas de LEGO
Exec=$terminal "$DESTINO/instalar/abrir.sh"
Icon=applications-science
Terminal=false
Type=Application
Actions=ia;calibrar;pin;desinstalar;

[Desktop Action ia]
Name=Poner una IA gratuita
Exec=$terminal "$DESTINO/instalar/mantener.sh" ia

[Desktop Action calibrar]
Name=Calibrar el brazo leader
Exec=$terminal "$DESTINO/instalar/mantener.sh" calibrar

[Desktop Action pin]
Name=He olvidado el PIN
Exec=$terminal "$DESTINO/instalar/mantener.sh" pin

[Desktop Action desinstalar]
Name=Desinstalar
Exec=$terminal "$DESTINO/instalar/mantener.sh" desinstalar
FIN
}

crear_temporal() {
  # En la carpeta personal y no en /tmp: así la voz se coloca con un cambio de nombre.
  TEMPORAL="$(mktemp -d "$HOME/.lekiwi-instalar.XXXXXX")"
  trap 'rm -rf "$TEMPORAL"' EXIT
}

# Sin versión apuntada, al abrir se vuelve a ofrecer la actualización: por eso es lo último.
apuntar_version() { cp "$DESTINO/VERSION" "$MARCA"; }

# Lo comparte con abrir.sh: con la app abierta se cambiarían sus archivos con el robot en marcha.
exigir_app_cerrada() {
  mkdir -p -m 700 "$CARPETA_AJUSTES"
  exec 9>"$CARPETA_AJUSTES/abierto.lock"
  flock -n 9 || fallar "LeKiwi está abierto. Ciérralo y repite la misma línea."
}

# Va al final y aparte: sin IA, la app ya funciona para mover el robot.
preguntar_por_la_ia() {
  # shellcheck source=/dev/null
  source "$DESTINO/instalar/ia_local.sh"
  (ofrecer_ia) || echo "Puedes ponerla después: clic derecho en el icono de LeKiwi, «Poner una IA gratuita»."
}

# La lanza abrir.sh, que ya tiene el cerrojo. El programa va al final: si falla lo que necesita, se sigue con el de antes.
actualizar() {
  local nuevo="$1"
  comprobar_equipo
  crear_temporal
  crear_entorno "$nuevo/datos/piezas.torchscript"
  descargar_modelo
  descargar_voz
  paso "Programa"
  colocar_programa "$nuevo"
  crear_icono
  apuntar_version
  preguntar_por_la_ia
}

instalar() {
  comprobar_equipo
  exigir_app_cerrada
  crear_temporal
  descargar_programa
  colocar_programa "$TEMPORAL/programa"
  elegir_camara
  conectar_robot
  crear_entorno "$DETECTOR"
  descargar_modelo
  descargar_voz
  guardar_ajustes
  crear_icono
  apuntar_version
  preguntar_por_la_ia
  paso "Listo. Busca «LeKiwi» en tus aplicaciones."
}

# --- Entrada ---
# En la última línea: una descarga cortada no ejecuta medio guion.
if [ "${BASH_SOURCE[0]:-$0}" = "$0" ]; then
  case "${1:-instalar}" in
    instalar) instalar ;;
    actualizar) actualizar "${2:?Falta la carpeta de la versión nueva}" ;;
    *) fallar "No conozco la opción «$1»." ;;
  esac
fi
