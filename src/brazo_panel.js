"use strict";

// --- Constantes ---

const RUTAS_GESTO = {
  "boton-ensenar-gesto": "/api/brazo/ensenar",
  "boton-guardar-gesto": "/api/brazo/guardar",
  "boton-descartar-gesto": "/api/brazo/descartar",
};
const MODELOS_AGARRE = ["pi05", "vla_jepa"];
const NODOS_GESTO = [
  "bloque-agarre", "titulo-agarre", "estado-agarre", ...MODELOS_AGARRE.map((nombre) => "modelo-" + nombre),
  "bloque-soltar", "pasos-gesto", "estado-gesto", "segundos-gesto",
  "boton-probar-gesto", ...Object.keys(RUTAS_GESTO), "mensaje-brazo", "error-viaje",
];
const MILISEGUNDOS_POR_SEGUNDO = 1000;
// Lo que puede tardar el segundo clic de un doble clic.
const ESPERA_BOTONES_NUEVOS_MS = 500;
const ESTADOS_GESTO = {
  moviendo: "El brazo se mueve solo. Parar lo lleva a reposo; Escape lo deja donde esté.",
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

function textoSegundos(situacion, segundos, transcurridos) {
  if (situacion === "ensenando") return `${segundos.toFixed(1).replace(".", ",")} s`;
  // Soltar tarda de 15 a 25 s: sin ver correr el tiempo parecería colgado.
  return `${Math.floor(transcurridos)} s de unos ${Math.ceil(segundos)} s`;
}

function pintarAgarre(nodos, agarre, bloqueado) {
  nodos["bloque-agarre"].hidden = !agarre;
  if (!agarre) return;
  const sinJepa = agarre.vla_jepa === false;
  nodos["modelo-vla_jepa"].hidden = sinJepa;
  for (const nombre of MODELOS_AGARRE) {
    const boton = nodos["modelo-" + nombre];
    const activo = nombre === agarre.modelo;
    boton.setAttribute("aria-pressed", activo);
    boton.classList.toggle("accion-primaria", activo);
    boton.classList.toggle("accion-pausa", !activo);
    boton.disabled = bloqueado || activo || (nombre === "vla_jepa" && sinJepa);
    if (activo) escribirSiCambia(nodos["titulo-agarre"], "Agarre: " + boton.textContent);
  }
  escribirSiCambia(nodos["estado-agarre"], agarre.motivo || "Lista");
}

function pintarBotonesGesto(nodos, situacion, bloqueado) {
  const probar = nodos["boton-probar-gesto"];
  const ensenar = nodos["boton-ensenar-gesto"];
  const aprendido = situacion === "aprendido";
  probar.hidden = !aprendido;
  ensenar.hidden = !aprendido && situacion !== "nuevo";
  probar.disabled = ensenar.disabled = bloqueado;
  nodos["boton-guardar-gesto"].disabled = nodos["boton-descartar-gesto"].disabled = bloqueado;
  ensenar.textContent = aprendido ? "Volver a enseñar" : "Enseñar";
  ensenar.classList.toggle("accion-primaria", !aprendido);
  ensenar.classList.toggle("accion-pausa", aprendido);
  nodos["boton-guardar-gesto"].hidden = situacion !== "ensenando";
  nodos["boton-descartar-gesto"].hidden = situacion !== "ensenando";
}

// --- API pública ---

function montarBrazo(acciones) {
  const nodos = Object.fromEntries(NODOS_GESTO.map((id) => [id, document.getElementById(id)]));
  let situacionPintada = null;
  let momentoCambio = 0;
  const vincular = (id, accion) => nodos[id].addEventListener("click", (evento) => {
    evento.currentTarget.blur();
    momentoCambio = performance.now();
    accion();
  });
  for (const nombre of MODELOS_AGARRE) {
    vincular("modelo-" + nombre, () => acciones.ordenar("/api/brazo/modelo/" + nombre));
  }
  vincular("boton-probar-gesto", acciones.probar);
  for (const [id, ruta] of Object.entries(RUTAS_GESTO)) {
    vincular(id, () => acciones.ordenar(ruta));
  }
  return {
    pintar(brazo, bloqueado, viajando) {
      const adminActivo = typeof acciones.esAdmin === "function" ? Boolean(acciones.esAdmin()) : true;
      pintarAgarre(nodos, adminActivo ? brazo?.agarre : null, bloqueado);
      nodos["bloque-soltar"].hidden = !adminActivo || !brazo;
      if (!adminActivo) {
        nodos["bloque-agarre"].open = false;
        nodos["bloque-soltar"].open = false;
      }
      // Un gesto rechazado llega dos veces: como error de la orden y como mensaje del brazo.
      const soloAdmin = acciones.mensajeSoloAdmin?.(brazo?.mensaje);
      const mensaje = !soloAdmin ? brazo?.mensaje
        : acciones.necesitaReposo?.() ? "El brazo está desplegado. Pulsa «Llevar a reposo»." : "";
      const repetido = mensaje === nodos["error-viaje"].textContent;
      const sobra = repetido || (viajando && !brazo?.moviendo);
      escribirSiCambia(nodos["mensaje-brazo"], sobra ? "" : mensaje || "");
      if (!brazo) return;
      const situacion = situacionGesto(brazo);
      if (situacion !== situacionPintada) momentoCambio = performance.now();
      situacionPintada = situacion;
      const transcurridos = performance.now() - momentoCambio;
      nodos["bloque-soltar"].classList.toggle("en-marcha", situacion === "moviendo");
      nodos["pasos-gesto"].hidden = situacion !== "nuevo";
      escribirSiCambia(nodos["estado-gesto"], ESTADOS_GESTO[situacion]);
      nodos["segundos-gesto"].hidden = !brazo.ensenando && !brazo.moviendo;
      nodos["segundos-gesto"].textContent = textoSegundos(
        situacion, Number(brazo.segundos || 0), transcurridos / MILISEGUNDOS_POR_SEGUNDO,
      );
      // El segundo clic de un doble clic caería en un botón recién aparecido y movería el brazo.
      pintarBotonesGesto(nodos, situacion, bloqueado || transcurridos < ESPERA_BOTONES_NUEVOS_MS);
    },
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarBrazo = montarBrazo;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarBrazo };
}
