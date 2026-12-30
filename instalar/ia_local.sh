#!/usr/bin/env bash
# Una IA gratuita (Ollama) para quien no tiene ninguna: sin sudo, y encendida solo mientras LeKiwi está abierto.

# --- Constantes ---
PROGRAMA_IA="$HOME/.local/share/lekiwi/ollama"
MODELOS_IA="$HOME/.local/share/lekiwi/ollama_modelos"
MODELO_IA="qwen3.5:9b"
PUERTO_IA="${LEKIWI_PUERTO_IA:-11434}"
SESION_IA="lekiwi_ia"
URL_OLLAMA="${LEKIWI_URL_OLLAMA:-https://github.com/ollama/ollama/releases/download/v0.40.26}"
HUELLA_X86_64="af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d"
HUELLA_AARCH64="9be76f2e6c315b9d60b4a4bdcf6620e91bb742ab238f0daffb71a4c8e110aaaa"
# El paquete, el programa ya abierto y el modelo.
ESPACIO_IA_GB=12
ESPERA_IA_S=15

# --- Estado ---
IA_PROPIA=""

# --- Internas ---
# Las funciones de poner la IA usan paso, bien, fallar, preguntar y TEMPORAL, de app.sh.
con_la_app() { (cd "$DESTINO/src" && PYTHONDONTWRITEBYTECODE=1 "$ENTORNO/bin/python" -c "$@"); }

ia_responde() { timeout 2 bash -c "</dev/tcp/127.0.0.1/$PUERTO_IA" 2>/dev/null; }

hay_ia() {
  con_la_app 'import sys
from configuracion_ia import conexion_activa
sys.exit(conexion_activa() is None)'
}

# Lo ya descargado cuenta: si no, repetir tras un corte pediría otra vez todo el espacio.
comprobar_espacio_ia() {
  local libre puesto
  libre="$(df --output=avail -BG "$HOME" | tail -1 | tr -dc '0-9')"
  puesto="$({ du -scBG "$PROGRAMA_IA" "$MODELOS_IA" 2>/dev/null || true; } | tail -1 | tr -dc '0-9')"
  [ "$((libre + puesto))" -ge "$ESPACIO_IA_GB" ] ||
    fallar "Para la IA hacen falta $((ESPACIO_IA_GB - puesto)) GB libres y hay $libre."
}

descargar_ollama() {
  local paquete huella
  [ ! -x "$PROGRAMA_IA/bin/ollama" ] || return 0
  case "$(uname -m)" in
    x86_64) paquete="ollama-linux-amd64.tar.zst" huella="$HUELLA_X86_64" ;;
    aarch64) paquete="ollama-linux-arm64.tar.zst" huella="$HUELLA_AARCH64" ;;
    *) fallar "Ollama no tiene versión para este ordenador." ;;
  esac
  command -v zstd >/dev/null || fallar "Falta «zstd» en este ordenador: sudo apt install zstd"
  wget -q --show-progress "$URL_OLLAMA/$paquete" -O "$TEMPORAL/ollama.tar.zst" || fallar "No he podido descargar Ollama."
  sha256sum --status -c <<<"$huella  $TEMPORAL/ollama.tar.zst" ||
    fallar "La descarga de Ollama no es la esperada. No la instalo."
  # Un solo cambio de nombre: si se corta antes, no queda un programa a medias que parezca bueno.
  mkdir -p "$TEMPORAL/ollama" "$(dirname "$PROGRAMA_IA")" &&
    tar --zstd -xf "$TEMPORAL/ollama.tar.zst" -C "$TEMPORAL/ollama" --no-same-owner &&
    rm "$TEMPORAL/ollama.tar.zst" && rm -rf "$PROGRAMA_IA" &&
    mv -T "$TEMPORAL/ollama" "$PROGRAMA_IA" || fallar "No he podido colocar Ollama."
}

guardar_conexion_ia() {
  con_la_app 'import sys
import configuracion_ia as ia
modelo, direccion = sys.argv[1:]
datos = {"nombre": "IA de este ordenador", "tipo": "ollama", "direccion": direccion, "modelo": modelo, "activar": True}
for otra in ia._leer_estado_archivo(ia.RUTA_ARCHIVO_DEFECTO)["conexiones"]:
    if (otra["direccion"], otra["modelo"]) == (direccion, modelo):
        datos |= {"id": otra["id"], "nombre": otra["nombre"]}
ia._guardar_conexion(ia.RUTA_ARCHIVO_DEFECTO, datos)' "$MODELO_IA" "http://127.0.0.1:$PUERTO_IA/v1"
}

# --- API pública ---
# Si ya hay un Ollama en marcha en este ordenador, se usa ese.
arrancar_ia() {
  ia_responde && return 0
  [ -x "$PROGRAMA_IA/bin/ollama" ] || return 0
  IA_PROPIA=1
  tmux kill-session -t "=$SESION_IA" 2>/dev/null
  tmux new-session -d -s "$SESION_IA" env OLLAMA_HOST="127.0.0.1:$PUERTO_IA" OLLAMA_MODELS="$MODELOS_IA" \
    OLLAMA_NO_CLOUD=1 "$PROGRAMA_IA/bin/ollama" serve 9>&-
  for _ in $(seq "$ESPERA_IA_S"); do
    ia_responde && return 0
    sleep 1
  done
  echo "La IA de este ordenador no arranca. LeKiwi se abre igual, pero no entenderá todas las órdenes."
  return 1
}

parar_ia() { [ -z "$IA_PROPIA" ] || tmux kill-session -t "=$SESION_IA" 2>/dev/null || true; }

poner_ia() {
  local ollama
  comprobar_espacio_ia
  ia_responde || descargar_ollama
  # Al cerrar la ventana a media descarga se quedaría encendida para siempre: nadie sabría ya que es nuestra.
  trap 'parar_ia; exit 1' INT HUP TERM
  arrancar_ia || { parar_ia; fallar "Ollama no arranca."; }
  ollama="$PROGRAMA_IA/bin/ollama"
  [ -x "$ollama" ] || ollama="$(command -v ollama)" || fallar "Hay otro programa en el puerto de la IA ($PUERTO_IA)."
  if ! OLLAMA_HOST="127.0.0.1:$PUERTO_IA" "$ollama" pull "$MODELO_IA"; then
    parar_ia
    fallar "No se ha podido descargar el modelo de la IA. Repítelo: sigue por donde iba."
  fi
  parar_ia
  guardar_conexion_ia || fallar "La IA está descargada, pero no he podido apuntarla. Hazlo en Configuración."
  bien "IA lista"
}

ofrecer_ia() {
  local respuesta
  hay_ia && return 0
  paso "Una IA para entender las órdenes"
  echo "Sin ella, el robot no recoge piezas. Puedo poner una gratuita en este ordenador: 8,4 GB de descarga y 7 GB de la memoria de la gráfica."
  respuesta="$(preguntar "ENTER para ponerla, o N y ENTER si prefieres usar la tuya:")" || return 1
  [[ "$respuesta" =~ ^[Nn] ]] || poner_ia
}
