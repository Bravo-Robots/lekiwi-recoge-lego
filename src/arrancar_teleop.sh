#!/usr/bin/env bash
# Uso: bash src/arrancar_teleop.sh IP_DE_LA_PI [grabar]

# --- Constantes ---
IP="${1:?Falta la IP de la Pi}"
MODO="${2:-grabar}"
case "$MODO" in
  grabar)
    PROGRAMA="src/grabacion_servidor.py"
    AYUDA="Se abre el panel en el navegador. El brazo no te sigue hasta que lo actives alli. Ctrl+C aqui para terminar."
    CONFIRMACION="abrir el panel de grabacion" ;;
  *) echo "Modo desconocido: $MODO (solo grabar)"; exit 1 ;;
esac
DESTINO="lekiwi@$IP"
ENTORNO_PC="$HOME/miniforge3/envs/lerobot/bin"
PYTHON_PC="$ENTORNO_PC/python"
export PATH="$ENTORNO_PC:$PATH"
PUERTO_ORDENES=5555
ESPERA_MAXIMA_S=60
SALTO_MAXIMO_GRADOS=10
SIN_LATIDO_MAXIMO_S=20
SSH_CORTADO=255
DURACION_MAXIMA_S=7200
REGISTRO_PI=".lekiwi_host.log"
PARADA_CONFIRMADA="PARADA_CONFIRMADA"
CAMARA_COMUN="type: opencv, width: 640, height: 480, fps: 30, fourcc: MJPG"
RUTA_USB="/dev/v4l/by-path/platform-xhci-hcd"
CAMARAS="{wrist: {$CAMARA_COMUN, index_or_path: '$RUTA_USB.0-usb-0:1:1.0-video-index0'}, front: {$CAMARA_COMUN, index_or_path: '$RUTA_USB.1-usb-0:1:1.0-video-index0'}}"
ORDEN_HOST="miniforge3/envs/lerobot/bin/python -u -m lerobot.robots.lekiwi.lekiwi_host --robot.id=lekiwi_lego --robot.max_relative_target=$SALTO_MAXIMO_GRADOS --robot.cameras=\"$CAMARAS\" --host.connection_time_s=$DURACION_MAXIMA_S"
# La Pi suelta los motores por si misma si deja de recibir el latido del PC.
# set -m: sin el, bash lanza el proceso de fondo ignorando SIGINT y no habria parada limpia.
# La salida va a un fichero de la Pi: con el canal roto, un print del host fallaria antes de soltar los motores.
ORDEN_REMOTA="set -m; $ORDEN_HOST </dev/null >$REGISTRO_PI 2>&1 & host=\$!; while kill -0 \$host 2>/dev/null && read -r -t $SIN_LATIDO_MAXIMO_S _; do :; done; kill -INT \$host 2>/dev/null; wait \$host; codigo=\$?; cat $REGISTRO_PI; [ \$codigo -eq 0 ] && echo $PARADA_CONFIRMADA"

# --- Estado ---
REGISTRO="$(mktemp --suffix=_lekiwi_host.log)" || exit 1
TESTIGO="$(mktemp --suffix=_lekiwi_latido)" || exit 1
PID_SSH=""

# --- Internas ---
puerto_abierto() { timeout 1 bash -c "</dev/tcp/$IP/$PUERTO_ORDENES" 2>/dev/null; }

confirmar() { read -rp "   ENTER: $1 " || exit 1; }

latir() {
  trap '' INT HUP
  while [ -e "$TESTIGO" ] && kill -0 $$ 2>/dev/null; do echo || return; sleep 1; done
}

lanzar_host() {
  ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
    "$DESTINO" "$ORDEN_REMOTA" < <(latir) >"$REGISTRO" 2>&1 &
  PID_SSH=$!
}

esperar_host() {
  for _ in $(seq "$ESPERA_MAXIMA_S"); do
    puerto_abierto && return 0
    kill -0 "$PID_SSH" 2>/dev/null || return 1
    sleep 1
  done
  return 1
}

parar_host() {
  local codigo=$?
  trap '' INT TERM HUP
  rm -f "$TESTIGO"
  [ -n "$PID_SSH" ] || exit "$codigo"
  wait "$PID_SSH"
  local codigo_ssh=$?
  if ! grep -qx "$PARADA_CONFIRMADA" "$REGISTRO"; then
    tail -25 "$REGISTRO"
    if [ "$codigo_ssh" -eq "$SSH_CORTADO" ]; then
      echo "AVISO: conexion perdida con el robot. En $SIN_LATIDO_MAXIMO_S s deberia soltarse solo; si no, corta la corriente."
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
if puerto_abierto; then echo "Ya hay un host en marcha en la Pi. Cierralo antes."; exit 1; fi

echo "1) Robot con espacio libre y cables sueltos. Brazo del robot apoyado."
confirmar "los motores del robot cogen fuerza (Ctrl+C para salir)"
lanzar_host
if ! esperar_host; then
  echo "El robot no ha arrancado. Registro: $REGISTRO"
  exit 1
fi

echo "2) Pon el leader en la MISMA postura que el brazo del robot."
echo "   $AYUDA"
confirmar "$CONFIRMACION"
trap : INT
"$PYTHON_PC" "$PROGRAMA" --ip "$IP"
codigo_teleop=$?
trap 'exit 130' INT
[ "$codigo_teleop" -eq 0 ] || echo "ERROR: el programa ha fallado (codigo $codigo_teleop). El mensaje esta arriba."

echo "3) La base se para sola. SUJETA EL BRAZO: al seguir (o con Ctrl+C) se queda sin fuerza."
confirmar "soltar motores"
echo "Registro del robot: $REGISTRO"
exit "$codigo_teleop"
