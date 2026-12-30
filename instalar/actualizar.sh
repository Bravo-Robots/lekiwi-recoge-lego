#!/usr/bin/env bash
# Si en GitHub hay una versión más nueva, pregunta y la instala. Sale con 0 solo si ha cambiado el programa.

# --- Constantes ---
VERSION_PUBLICADA="${LEKIWI_VERSION_PUBLICADA:-https://raw.githubusercontent.com/FateEnjoyer/lekiwi-recoge-lego/main/VERSION}"
PROGRAMA="${LEKIWI_PROGRAMA:-https://github.com/FateEnjoyer/lekiwi-recoge-lego/archive/refs/heads/main.tar.gz}"
MARCA="${LEKIWI_MARCA:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.instalado}"
ESPERA_AVISO_S=5
ESPERA_PROGRAMA_S=30

# --- Internas ---
es_mas_nueva() { [ "$1" != "$2" ] && [ "$(printf '%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]; }

# GitHub sirve el número y el paquete por separado: durante unos minutos pueden no coincidir.
preparar() {
  mkdir "$TEMPORAL/programa" &&
    wget -q --timeout="$ESPERA_PROGRAMA_S" --tries=2 "$PROGRAMA" -O "$TEMPORAL/lekiwi.tgz" &&
    tar -xzf "$TEMPORAL/lekiwi.tgz" -C "$TEMPORAL/programa" --no-same-owner --strip-components=1 &&
    [ "$(cat "$TEMPORAL/programa/VERSION")" = "$1" ]
}

# --- API pública ---
actualizar_si_hay() {
  local nueva respuesta
  [ -e "$MARCA" ] || return 1
  nueva="$(wget -qO- --timeout="$ESPERA_AVISO_S" --tries=1 "$VERSION_PUBLICADA")" || return 1
  [[ "$nueva" =~ ^[0-9]+(\.[0-9]+)*$ ]] && es_mas_nueva "$nueva" "$(<"$MARCA")" || return 1
  echo "Hay una versión nueva de LeKiwi ($nueva)."
  read -rp "ENTER para actualizar, o N y ENTER para seguir con la tuya: " respuesta || return 1
  [[ ! "$respuesta" =~ ^[Nn] ]] || return 1
  # El instalador que trae el paquete y no el de aquí: es el que sabe qué necesita la versión nueva.
  preparar "$nueva" && bash "$TEMPORAL/programa/instalar/app.sh" actualizar "$TEMPORAL/programa" && return 0
  echo "No se ha podido actualizar. Se abre la que tenías y la próxima vez te lo vuelve a preguntar."
  return 1
}

# --- Entrada ---
TEMPORAL="$(mktemp -d)" || exit 1
trap 'rm -rf "$TEMPORAL"' EXIT
actualizar_si_hay
