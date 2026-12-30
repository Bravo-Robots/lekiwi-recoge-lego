#!/usr/bin/env bash
# Lo que se hace de vez en cuando: sale con el botón derecho en el icono de LeKiwi.

# --- Constantes ---
# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/app.sh"
readonly PUERTO_LEADER="${PUERTO_LEADER:-/dev/ttyACM0}"
readonly COPIAS="$HOME/agarre_lego_gx10/outputs/pi05_agarre/checkpoints"

# --- Internas ---
calibrar() {
  paso "Calibrar el brazo leader (el que mueves tú para grabar)"
  [ -e "$PUERTO_LEADER" ] || fallar "No veo el brazo leader. Conéctalo por USB, dale corriente y repítelo."
  [ -w "$PUERTO_LEADER" ] || fallar "Este usuario no puede usarlo: sudo usermod -aG dialout $USER, y reinicia el ordenador."
  cat <<'FIN'
Hará tres cosas, y lo dice en inglés:
  1. Si ya había una calibración, pregunta: escribe c y pulsa ENTER para hacer otra.
  2. «Move the joints to the middle»: pon cada articulación a la mitad de su recorrido y pulsa ENTER.
  3. «Move … through their entire ranges»: mueve una a una, de tope a tope, todas menos el giro de la muñeca. Al acabar, ENTER.
FIN
  "$ENTORNO/bin/lerobot-calibrate" --teleop.type=so101_leader --teleop.port="$PUERTO_LEADER" --teleop.id=lekiwi_leader ||
    fallar "No se ha podido calibrar. Revisa el cable y la corriente del brazo leader y repítelo."
  bien "Brazo leader calibrado"
}

olvidar_pin() {
  paso "Olvidar el PIN de administrador"
  rm -f "$CARPETA_AJUSTES/admin.json"
  bien "Hecho. Al entrar otra vez en modo administrador eliges uno nuevo."
}

# En un subproceso: la carpeta temporal se borra al acabar sin quitar el aviso de cerrar la ventana.
poner_ia_gratuita() (
  # shellcheck source=/dev/null
  source "$(dirname "${BASH_SOURCE[0]}")/ia_local.sh"
  paso "Poner una IA gratuita en este ordenador (8,4 GB)"
  crear_temporal
  poner_ia
)

# Solo lo que puso el instalador: en esas carpetas puede haber entrenamientos del usuario.
cosas_instaladas() {
  local ruta
  for ruta in "$DESTINO" "$ENTORNO" "$COPIAS/last" "$COPIAS"/*/modelo_lekiwi.txt \
    "$HOME/agarre_lego_gx10/servir" "$DETECTOR" "$(dirname "$VOZ")" "$CARPETA_AJUSTES" "$ICONO"; do
    [ ! -e "$ruta" ] || printf '%s\n' "${ruta%/modelo_lekiwi.txt}"
  done
}

desinstalar() {
  local cosas=()
  paso "Desinstalar LeKiwi"
  [ -e "$MARCA" ] || fallar "Este LeKiwi no lo puso el instalador. No borro nada."
  # Un modelo entrenado aquí no lleva la marca de la descarga: no se puede volver a bajar.
  [ ! -e "$COPIAS/last" ] || [ -e "$MODELO/.completo" ] ||
    fallar "El modelo de agarre de este ordenador no lo puso el instalador. No borro nada."
  mapfile -t cosas < <(cosas_instaladas)
  [ "${#cosas[@]}" -gt 0 ] || fallar "No hay nada que desinstalar."
  du -shc "${cosas[@]}" 2>/dev/null || true
  echo "Se borra todo eso, con tu IA, tu calibración y los modelos que añadiste a la lista. No se puede deshacer."
  echo "Se quedan tus demostraciones y vídeos, en $HOME/lekiwi-datasets."
  [ "$(preguntar "Escribe BORRAR para seguir:")" = "BORRAR" ] || fallar "No se ha borrado nada."
  rm -rf -- "${cosas[@]}"
  bien "LeKiwi ya no está en este ordenador. El robot no se ha tocado."
}

# --- Entrada ---
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  trap 'read -rp "ENTER para cerrar. " </dev/tty || true' EXIT
  exigir_app_cerrada
  case "${1:-}" in
    ia) poner_ia_gratuita ;;
    calibrar) calibrar ;;
    pin) olvidar_pin ;;
    desinstalar) desinstalar ;;
    *) fallar "No conozco la opción «${1:-}»." ;;
  esac
fi
