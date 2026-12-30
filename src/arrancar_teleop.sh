#!/usr/bin/env bash
# Uso: bash src/arrancar_teleop.sh IP_DE_LA_PI [grabar]

# --- Constantes ---
IP="${1:?Falta la IP de la Pi}"
MODO="${2:-grabar}"
case "$MODO" in
  grabar)
    PROGRAMA="src/grabacion_servidor.py"
    AYUDA="Se abre el panel en el navegador. El brazo no te sigue hasta que lo actives allí. Ctrl+C aquí para terminar."
    CONFIRMACION="abrir la app" ;;
  *) echo "Modo desconocido: $MODO (solo grabar)"; exit 1 ;;
esac
DESTINO="lekiwi@$IP"
ENTORNO_PC="${LEKIWI_ENTORNO:-$HOME/miniforge3/envs/lerobot/bin}"
PYTHON_PC="$ENTORNO_PC/python"
export PATH="$ENTORNO_PC:$PATH"
PUERTO_ORDENES=5555
ESPERA_MAXIMA_S=90
ESPERA_ANTERIOR_S=30
VACIAR_TECLADO_S=0.05
SALTO_MAXIMO_GRADOS=10
SIN_LATIDO_MAXIMO_S=20
SSH_CORTADO=255
DURACION_MAXIMA_S=7200
REGISTRO_PI=".lekiwi_host.log"
CERROJO_PI=".lekiwi_host.cerrojo"
PARADA_CONFIRMADA="PARADA_CONFIRMADA"
CAMARA_COMUN="type: opencv, width: 640, height: 480, fps: 30, fourcc: MJPG"
RUTA_USB="/dev/v4l/by-path/platform-xhci-hcd"
CAMARA_MUNECA="${LEKIWI_CAMARA_MUNECA:-$RUTA_USB.0-usb-0:1:1.0-video-index0}"
CAMARA_FRONTAL="${LEKIWI_CAMARA_FRONTAL:-$RUTA_USB.1-usb-0:1:1.0-video-index0}"
CAMARAS="{wrist: {$CAMARA_COMUN, index_or_path: '$CAMARA_MUNECA'}, front: {$CAMARA_COMUN, index_or_path: '$CAMARA_FRONTAL'}}"
ORDEN_HOST="miniforge3/envs/lerobot/bin/python -u -m lerobot.robots.lekiwi.lekiwi_host --robot.id=lekiwi_lego --robot.max_relative_target=$SALTO_MAXIMO_GRADOS --robot.cameras=\"$CAMARAS\" --host.connection_time_s=$DURACION_MAXIMA_S"
# Tras un corte de wifi el programa anterior sigue vivo un rato, y dos a la vez moverian los mismos motores.
# El programa hereda el descriptor 9: el cerrojo sigue cogido mientras viva.
# Un intento por latido: si el guion termina, la espera acaba en el acto.
ORDEN_ESPERAR="exec 9>$CERROJO_PI; intentos=0; until flock -n 9; do [ \$((intentos += 1)) -le $ESPERA_ANTERIOR_S ] && read -r -t $SIN_LATIDO_MAXIMO_S _ || { echo 'El programa anterior sigue en marcha.'; exit 1; }; done"
# La Pi suelta los motores por si misma si deja de recibir el latido del PC.
# set -m: sin el, bash lanza el proceso de fondo ignorando SIGINT y no habria parada limpia.
# La salida va a un fichero de la Pi: con el canal roto, un print del host fallaria antes de soltar los motores.
# El cerrojo se suelta antes del cat, que con el canal roto puede quedarse bloqueado.
ORDEN_REMOTA="$ORDEN_ESPERAR; set -m; $ORDEN_HOST </dev/null >$REGISTRO_PI 2>&1 & host=\$!; while kill -0 \$host 2>/dev/null && read -r -t $SIN_LATIDO_MAXIMO_S _; do :; done; kill -INT \$host 2>/dev/null; wait \$host; codigo=\$?; exec 9>&-; cat $REGISTRO_PI; [ \$codigo -eq 0 ] && echo $PARADA_CONFIRMADA"

# --- Estado ---
# La app lee aqui si el programa del robot ha caido y pide relanzarlo (src/reconexion.py).
CANAL="$(mktemp -d --suffix=_lekiwi)" || exit 1
REGISTRO="$CANAL/registro.log"
HISTORIAL="$CANAL/historial.log"
TESTIGO="$CANAL/latido"
CAIDO="$CANAL/caido"
RELANZAR="$CANAL/relanzar"
# LISTO: el ultimo arranque llego a verse en marcha. SUELTO: ningun programa nuestro tiene cogidos los motores.
LISTO="$CANAL/listo"
SUELTO="$CANAL/suelto"
CODIGO_SSH="$CANAL/codigo_ssh"
PID_HOST=""
touch "$TESTIGO" "$SUELTO" || exit 1

# --- Internas ---
puerto_abierto() { timeout 1 bash -c "</dev/tcp/$IP/$PUERTO_ORDENES" 2>/dev/null; }

confirmar() { read -rp "   ENTER: $1 " || exit 1; }

app_viva() { [ -e "$TESTIGO" ] && kill -0 $$ 2>/dev/null; }

latir() {
  trap '' INT HUP
  while app_viva; do echo || return; sleep 1; done
}

en_la_pi() {
  ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
    "$DESTINO" "$1" >"$REGISTRO" 2>&1
}

pedido() { [ -e "$RELANZAR" ] && app_viva; }

# RELANZAR sigue ahi hasta que el programa anterior termina: mientras exista, la app no mira el puerto.
ejecutar_host() {
  rm -f "$LISTO"
  cat "$REGISTRO" >>"$HISTORIAL" 2>/dev/null
  if en_la_pi "$ORDEN_ESPERAR" < <(latir) && pedido; then
    rm -f "$SUELTO" "$CAIDO" "$RELANZAR"
    en_la_pi "$ORDEN_REMOTA" < <(latir)
    echo $? >"$CODIGO_SSH"
    grep -qx "$PARADA_CONFIRMADA" "$REGISTRO" && touch "$SUELTO"
  fi
  rm -f "$RELANZAR"
  touch "$CAIDO"
}

mantener_host() {
  trap '' INT TERM HUP
  while app_viva; do
    pedido && ejecutar_host
    sleep 0.2
  done
}

esperar_host() {
  for _ in $(seq "$ESPERA_MAXIMA_S"); do
    if [ ! -e "$RELANZAR" ]; then
      [ -e "$CAIDO" ] && return 1
      puerto_abierto && touch "$LISTO" && return 0
    fi
    sleep 1
  done
  return 1
}

causa_del_fallo() {
  [ -e "$CAIDO" ] || { echo "Tarda más de lo normal."; return; }
  "$PYTHON_PC" -c 'import sys; from pathlib import Path; from src.reconexion import CanalHost; print(CanalHost(Path(sys.argv[1]), "").causa())' "$CANAL"
}

# Con el programa aun en marcha solo se espera mas: un segundo no podria coger los motores.
ofrecer_reintento() {
  echo "El robot no ha arrancado. $(causa_del_fallo)"
  echo "Registro: $REGISTRO"
  if [ -e "$SUELTO" ]; then
    tail -25 "$REGISTRO"
  elif [ -e "$CAIDO" ]; then
    echo "SUJETA EL BRAZO: puede seguir con fuerza, y al reintentar se suelta un momento."
  else
    echo "SUJETA EL BRAZO: puede coger fuerza en cualquier momento."
  fi
  # Un ENTER pulsado durante la espera no vale como respuesta: el brazo podria caer.
  while read -rs -t "$VACIAR_TECLADO_S" _; do :; done
  confirmar "volver a intentarlo: los motores cogen fuerza (Ctrl+C para salir)"
  if rm "$CAIDO" 2>/dev/null; then touch "$RELANZAR"; fi
}

parar_host() {
  local codigo=$?
  trap '' INT TERM HUP
  rm -f "$TESTIGO"
  [ -n "$PID_HOST" ] || exit "$codigo"
  wait "$PID_HOST"
  local codigo_ssh
  codigo_ssh="$(cat "$CODIGO_SSH" 2>/dev/null || echo 1)"
  if [ ! -e "$SUELTO" ]; then
    cat "$HISTORIAL" "$REGISTRO" | tail -25
    if [ "$codigo_ssh" -eq "$SSH_CORTADO" ]; then
      echo "AVISO: conexión perdida con el robot. En $SIN_LATIDO_MAXIMO_S s debería soltarse solo; si no, corta la corriente."
    else
      echo "AVISO: el programa del robot ha fallado y los motores pueden seguir CON FUERZA; no se sueltan solos."
      echo "Sujeta el brazo y vuelve a lanzar esto (los suelta un momento al arrancar) o corta la corriente."
    fi
    [ "$codigo" -ne 0 ] || codigo=1
  fi
  exit "$codigo"
}

# --- Punto de entrada ---
[ -t 0 ] || { echo "Hay que lanzarlo desde una terminal."; exit 1; }
cd "$(dirname "$0")/.." || exit 1
trap parar_host EXIT
trap 'exit 130' INT TERM HUP
if puerto_abierto; then echo "El programa del robot ya está en marcha. Cierra el otro LeKiwi, o apaga y enciende el robot."; exit 1; fi

echo "1) Robot con espacio libre y sin cables que le estorben. Brazo del robot apoyado."
confirmar "los motores del robot cogen fuerza (Ctrl+C para salir)"
# El primer arranque es una peticion mas.
touch "$RELANZAR"
mantener_host &
PID_HOST=$!
until esperar_host; do ofrecer_reintento; done

if [ -f "$HOME/.config/lekiwi/admin.json" ] && "$PYTHON_PC" -c 'from src.modo_admin import ModoAdmin; raise SystemExit(not ModoAdmin().activo)'; then
  echo "2) Pon el leader en la MISMA postura que el brazo del robot."
  echo "   $AYUDA"
else
  echo "2) Se abre el panel en el navegador. Ctrl+C aquí para terminar."
fi
confirmar "$CONFIRMACION"
trap : INT
"$PYTHON_PC" "$PROGRAMA" --ip "$IP" --canal "$CANAL"
codigo_teleop=$?
# Sin la app, el robot no debe coger fuerza por una reconexion que quedo a medias.
rm -f "$RELANZAR"
trap 'exit 130' INT
[ "$codigo_teleop" -eq 0 ] || echo "ERROR: el programa ha fallado (código $codigo_teleop). El mensaje está arriba."
[ -e "$LISTO" ] || { echo "Reconexión cancelada: el robot no llegó a arrancar. SUJETA EL BRAZO."; exit 1; }

echo "3) La base se para sola. SUJETA EL BRAZO: al seguir (o con Ctrl+C) se queda sin fuerza."
confirmar "soltar motores"
echo "Registros del robot: $CANAL"
exit "$codigo_teleop"
