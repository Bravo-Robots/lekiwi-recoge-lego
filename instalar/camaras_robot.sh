#!/usr/bin/env bash
# Averigua en qué USB de la Raspberry está cada cámara del robot: en cada LeKiwi puede ser uno distinto.

# --- Constantes ---
CAMARAS_ROBOT="/dev/v4l/by-path/*-usb-0:*-video-index0"
ESPERA_CAMARAS_S=10

# --- Estado ---
VISTAS=()

# --- Internas ---
# Usa preguntar, bien, fallar y en_el_robot, de app.sh. Al enchufarla, la cámara tarda un momento en salir.
esperar_camaras() {
  local cuantas="$1"
  for _ in $(seq "$ESPERA_CAMARAS_S"); do
    mapfile -t VISTAS < <(en_el_robot "ls -1 $CAMARAS_ROBOT 2>/dev/null")
    [ "${#VISTAS[@]}" -ne "$cuantas" ] || return 0
    sleep 1
  done
  return 1
}

# --- API pública ---
# Cambiadas, las dos se abren igual y el robot falla al coger sin decir por qué: hay que preguntarlo.
distinguir_camaras() {
  local todas=()
  esperar_camaras 2 || fallar "El robot tiene que tener dos cámaras, la de la muñeca y la frontal, y veo ${#VISTAS[@]}. Revisa sus USB y que siga en la wifi, y repite la misma línea."
  todas=("${VISTAS[@]}")
  preguntar "Desenchufa de la Raspberry la cámara de la MUÑECA y pulsa ENTER." >/dev/null
  esperar_camaras 1 || fallar "No he notado que falte una cámara, o se ha cortado la conexión con el robot. Repite la misma línea."
  LEKIWI_CAMARA_FRONTAL="${VISTAS[0]}"
  LEKIWI_CAMARA_MUNECA="${todas[0]}"
  [ "$LEKIWI_CAMARA_MUNECA" != "$LEKIWI_CAMARA_FRONTAL" ] || LEKIWI_CAMARA_MUNECA="${todas[1]}"
  preguntar "Vuelve a enchufarla en el MISMO sitio y pulsa ENTER." >/dev/null
  esperar_camaras 2 && [ "${VISTAS[*]}" = "${todas[*]}" ] ||
    fallar "La cámara no ha vuelto al mismo USB, o se ha cortado la conexión con el robot. Repite la misma línea."
  bien "Cámaras del robot reconocidas. Si quitaste la que no era, repite la misma línea al terminar."
}
