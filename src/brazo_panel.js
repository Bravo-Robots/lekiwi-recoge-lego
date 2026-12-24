"use strict";

// --- Constantes ---

const RUTAS_GESTO = {
  "boton-ensenar-gesto": "/api/brazo/ensenar",
  "boton-guardar-gesto": "/api/brazo/guardar",
  "boton-descartar-gesto": "/api/brazo/descartar",
};
const NODOS_GESTO = [
  "bloque-soltar", "pasos-gesto", "estado-gesto", "segundos-gesto",
  "boton-probar-gesto", ...Object.keys(RUTAS_GESTO), "mensaje-brazo", "error-viaje",
];
const ESTADOS_GESTO = {
  moviendo: "El brazo se mueve solo. Lo cortan Parar, Escape y P.",
  ensenando: "Enseñando",
  aprendido: "Gesto aprendido",
  nuevo: "",
};

// --- Internas ---

function situacionGesto(brazo) {
  if (brazo.moviendo) return "moviendo";
  if (brazo.ensenando) return "ensenando";
  return brazo.aprendido ? "aprendido" : "nuevo";
}

function escribirSiCambia(nodo, texto) {
  // Reescribir el mismo texto haría que el lector de pantalla lo repita.
  if (nodo.textContent !== texto) nodo.textContent = texto;
}

function alPulsar(accion) {
  return (evento) => {
    evento.currentTarget.blur();
    // Al cambiar los botones, el segundo clic de un doble clic caería en otro y movería el brazo.
    if (evento.detail > 1) return;
    accion();
  };
}

function pintarBotonesGesto(nodos, situacion, bloqueado) {
  const probar = nodos["boton-probar-gesto"];
  const ensenar = nodos["boton-ensenar-gesto"];
  const aprendido = situacion === "aprendido";
  probar.hidden = !aprendido;
  ensenar.hidden = !aprendido && situacion !== "nuevo";
  probar.disabled = ensenar.disabled = bloqueado;
  ensenar.textContent = aprendido ? "Volver a enseñar" : "Enseñar";
  ensenar.classList.toggle("accion-primaria", !aprendido);
  ensenar.classList.toggle("accion-pausa", aprendido);
  nodos["boton-guardar-gesto"].hidden = situacion !== "ensenando";
  nodos["boton-descartar-gesto"].hidden = situacion !== "ensenando";
}

// --- API pública ---

function montarBrazo(acciones) {
  const nodos = Object.fromEntries(NODOS_GESTO.map((id) => [id, document.getElementById(id)]));
  nodos["boton-probar-gesto"].addEventListener("click", alPulsar(acciones.probar));
  for (const [id, ruta] of Object.entries(RUTAS_GESTO)) {
    nodos[id].addEventListener("click", alPulsar(() => acciones.ordenar(ruta)));
  }
  return {
    pintar(brazo, bloqueado) {
      nodos["bloque-soltar"].hidden = !brazo;
      // Un gesto rechazado llega dos veces: como error de la orden y como mensaje del brazo.
      const repetido = brazo?.mensaje === nodos["error-viaje"].textContent;
      // En pleno viaje «pulsa P» sería falso: P lo pararía. De eso ya informa el viaje.
      const sobra = repetido || (bloqueado && !brazo?.moviendo);
      escribirSiCambia(nodos["mensaje-brazo"], sobra ? "" : brazo?.mensaje || "");
      if (!brazo) return;
      const situacion = situacionGesto(brazo);
      nodos["bloque-soltar"].classList.toggle("en-marcha", situacion === "moviendo");
      nodos["pasos-gesto"].hidden = situacion !== "nuevo";
      escribirSiCambia(nodos["estado-gesto"], ESTADOS_GESTO[situacion]);
      nodos["segundos-gesto"].hidden = situacion !== "ensenando";
      nodos["segundos-gesto"].textContent = `${Number(brazo.segundos || 0).toFixed(1).replace(".", ",")} s`;
      pintarBotonesGesto(nodos, situacion, bloqueado);
    },
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarBrazo = montarBrazo;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarBrazo };
}
