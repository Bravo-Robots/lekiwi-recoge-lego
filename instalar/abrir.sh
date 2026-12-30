#!/usr/bin/env bash
# Abre LeKiwi: arranca pi0.5 si hace falta, busca el robot y lanza la app.

# --- Constantes ---
AJUSTES="${LEKIWI_AJUSTES:-$HOME/.config/lekiwi/equipo.env}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLAVES_CONOCIDAS="$HOME/.ssh/known_hosts"
TIPO_CLAVE="ssh-ed25519"
PING_UNO=(-c1 -W1)
ULTIMO_HOST=254
PUERTO_AGARRE=7447
SESION_AGARRE="servir_agarre_pi05"
MODELOS="$HOME/agarre_lego_gx10/outputs/pi05_agarre/checkpoints"
MODELO_FABRICA="last"
MARCA_MODELO="modelo_lekiwi.txt"
PROCESO_AGARRE="lerobot-policy-server.*servidor_pi05"
ESPERA_CIERRE_S=30

# --- Estado ---
AGARRE_PROPIO=""
# shellcheck source=/dev/null
source "$REPO/instalar/ia_local.sh"

# --- Internas ---
direccion_por_mac() {
  local candidata
  for candidata in $(ip -4 neigh show | awk -v mac="$1" 'tolower($5) == mac { print $1 }'); do
    ping "${PING_UNO[@]}" "$candidata" >/dev/null 2>&1 && { echo "$candidata"; return 0; }
  done
  return 1
}

# shortcut: solo redes domésticas de 254 equipos; en una más grande, escribir la dirección a mano.
barrer_red() {
  local propia host
  propia="$(ip -4 route show default | awk '{ for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit } }')"
  [ -n "$propia" ] || propia="$(hostname -I | awk '{ print $1 }')"
  [ -n "$propia" ] || return 1
  for host in $(seq 1 "$ULTIMO_HOST"); do
    ping "${PING_UNO[@]}" "${propia%.*}.$host" >/dev/null 2>&1 &
  done
  wait
}

buscar_robot() {
  ping "${PING_UNO[@]}" "$ROBOT_IP" >/dev/null 2>&1
  direccion_por_mac "$ROBOT_MAC" && return 0
  echo "Buscando el robot en la red..." >&2
  barrer_red
  direccion_por_mac "$ROBOT_MAC"
}

clave_guardada() {
  ssh-keygen -F "$1" -f "$CLAVES_CONOCIDAS" 2>/dev/null |
    awk -v tipo="$TIPO_CLAVE" '$2 == tipo { print $3; exit }'
}

# El router puede darle otra dirección: solo se acepta si tiene la misma clave que el día de la instalación.
reconocer_robot() {
  local ip="$1" linea
  [ -n "${ROBOT_CLAVE:-}" ] || { echo "No tengo la clave del robot. Repite la instalación."; return 1; }
  [ "$(clave_guardada "$ip")" = "$ROBOT_CLAVE" ] && return 0
  linea="$(ssh-keyscan -H -t "${TIPO_CLAVE#ssh-}" "$ip" 2>/dev/null | awk -v tipo="$TIPO_CLAVE" '$2 == tipo { print; exit }')"
  [ "$(awk '{ print $3 }' <<<"$linea")" = "$ROBOT_CLAVE" ] || { echo "En $ip responde otro equipo, no tu robot. Si le has cambiado la microSD o la Raspberry, repite la línea de instalar."; return 1; }
  # Esa dirección era antes de otro equipo; ssh-keygen deja copia en known_hosts.old.
  ssh-keygen -R "$ip" -f "$CLAVES_CONOCIDAS" >/dev/null 2>&1
  printf '\n%s\n' "$linea" >>"$CLAVES_CONOCIDAS"
}

modelo_elegido() {
  local elegido
  elegido="$(cat "$(dirname "$AJUSTES")/modelo_agarre" 2>/dev/null)"
  [[ "$elegido" =~ ^[0-9]+$ ]] && [ -f "$MODELOS/$elegido/$MARCA_MODELO" ] || elegido="$MODELO_FABRICA"
  echo "$elegido"
}

# Solo escucha en este ordenador: nadie más de la red puede usarlo.
servir_modelo() {
  PASO="$1" DIRECCION_SERVIR=127.0.0.1 bash "$REPO/gx10/servir_agarre.sh" pi05 >/dev/null 9>&- &&
    timeout 2 bash -c "</dev/tcp/127.0.0.1/$PUERTO_AGARRE" 2>/dev/null
}

arrancar_agarre() {
  local elegido
  elegido="$(modelo_elegido)"
  echo "Cargando el agarre (puede tardar unos minutos)..."
  tmux has-session -t "=$SESION_AGARRE" 2>/dev/null || AGARRE_PROPIO=1
  servir_modelo "$elegido" && return 0
  # Con el cerrojo puesto nadie la usa: es una sesión que quedó de antes, con otro modelo.
  if [ -z "$AGARRE_PROPIO" ]; then
    AGARRE_PROPIO=1
    parar_agarre || return 1
    servir_modelo "$elegido" && return 0
  fi
  # Sin esto, un modelo que no carga dejaría la app sin abrir y sin poder elegir otro.
  if [ "$elegido" != "$MODELO_FABRICA" ]; then
    echo "Tu modelo no ha arrancado. Pruebo con el nuestro..."
    parar_agarre || return 1
    if servir_modelo "$MODELO_FABRICA"; then
      echo "$MODELO_FABRICA" >"$(dirname "$AJUSTES")/modelo_agarre"
      return 0
    fi
  fi
  echo "El agarre no ha arrancado. Si otra persona tiene LeKiwi abierto en este ordenador, que lo cierre."
  return 1
}

# Encendido ocuparía la gráfica y no dejaría abrirlo a otro usuario. Si ya estaba en marcha, no es nuestro.
parar_agarre() {
  [ -n "$AGARRE_PROPIO" ] || return 0
  tmux kill-session -t "=$SESION_AGARRE" 2>/dev/null
  # Hasta que el proceso no termina, no suelta la memoria de la gráfica.
  for _ in $(seq "$ESPERA_CIERRE_S"); do
    pgrep -u "$UID" -f "$PROCESO_AGARRE" >/dev/null || return 0
    sleep 1
  done
  echo "El agarre anterior no se cierra. Si LeKiwi no abre, reinicia el ordenador."
  return 1
}

abrir() {
  local ip
  # shellcheck disable=SC1090
  source "$AJUSTES" 2>/dev/null || { echo "Falta la instalación en este usuario."; return 1; }
  [ -e "$LEKIWI_CAMARA" ] || { echo "No veo la cámara del trípode. Conéctala por USB y vuelve a abrir LeKiwi."; return 1; }
  export LEKIWI_CAMARA LEKIWI_ENTORNO LEKIWI_CAMARA_MUNECA LEKIWI_CAMARA_FRONTAL
  ip="$(buscar_robot)" || { echo "No encuentro el robot. ¿Está encendido y en esta misma wifi?"; return 1; }
  reconocer_robot "$ip" || return 1
  arrancar_ia || true
  arrancar_agarre || return 1
  # Un manejador propio (no ignorar): el hijo recibe Ctrl+C y esta terminal sigue abierta después.
  trap ':' INT
  cd "$REPO" && bash src/arrancar_teleop.sh "$ip" grabar 9>&-
}

# --- Entrada ---
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  # Una ventana a la vez, y sin cambiar de versión con otra en marcha. El 9 no se hereda:
  # el navegador o tmux lo dejarían cerrado para siempre.
  if [ -z "${LEKIWI_ACTUALIZADO:-}" ]; then
    mkdir -p -m 700 "$(dirname "$AJUSTES")"
    exec 9>"$(dirname "$AJUSTES")/abierto.lock"
  fi
  flock -n 9 || { echo "LeKiwi ya está abierto en otra ventana."; exec bash 9>&-; }
  if [ -z "${LEKIWI_ACTUALIZADO:-}" ] && bash "$REPO/instalar/actualizar.sh"; then
    LEKIWI_ACTUALIZADO=1 exec bash "$REPO/instalar/abrir.sh"
  fi
  unset LEKIWI_ACTUALIZADO
  trap 'parar_ia; parar_agarre; exit 1' INT HUP TERM
  abrir
  parar_ia
  parar_agarre
  exec bash 9>&-
fi
