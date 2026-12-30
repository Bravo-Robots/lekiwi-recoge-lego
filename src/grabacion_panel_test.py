from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import malla_vista
from malla_test import _malla_real

# --- Constantes ---

RUTA_PANEL_HTML = Path(__file__).resolve().with_name("grabacion_panel.html")
RUTA_BRAZO_JS = RUTA_PANEL_HTML.with_name("brazo_panel.js")
TIMEOUT_NODE_SEGUNDOS = 10

PREAMBULO_DOM_JS = """
const assert = require("assert");
const listeners = {};
const elementosPorId = {};
const botonesBase = [];
const peticiones = [];
const sockets = [];
let tiempoActual = 10000;
Date.now = () => tiempoActual;

function crearListaClases() {
  const clases = new Set();
  return {
    add: (...c) => c.forEach((x) => clases.add(x)),
    remove: (...c) => c.forEach((x) => clases.delete(x)),
    toggle: (c, f) => (
      f === undefined
        ? (clases.has(c) ? clases.delete(c) : clases.add(c))
        : (f ? clases.add(c) : clases.delete(c))
    ),
    contains: (c) => clases.has(c),
  };
}

function crearElemento(id) {
  let textoInterno = "";
  const elemento = {
    id,
    get textContent() { return textoInterno; },
    set textContent(valor) {
      textoInterno = String(valor);
      this.children = [];
    },
    value: "",
    disabled: false,
    className: "",
    style: {},
    dataset: {},
    children: [],
    classList: crearListaClases(),
    listeners: {},
    appendChild(hijo) { this.children.push(hijo); return hijo; },
    addEventListener(tipo, fn) { this.listeners[tipo] = fn; },
    getAttribute(nombre) {
      if (nombre === "content") {
        return "tok-panel";
      }
      return (this._attrs && this._attrs[nombre]) || "";
    },
    setAttribute(nombre, valor) { this._attrs = { ...this._attrs, [nombre]: String(valor) }; },
    getContext() { return { drawImage() {} }; },
    blur() {},
  };
  if (id) {
    elementosPorId[id] = elemento;
  }
  return elemento;
}

for (const id of [
  "barra-fase", "fase-icono", "fase-titulo", "fase-mensaje", "cronometro", "boton-silencio",
  "lienzo-frontal", "lienzo-muneca", "aviso-retraso-frontal", "aviso-retraso-muneca",
  "aviso-postura", "postura-texto", "postura-grados", "boton-principal", "texto-boton-principal",
  "boton-guardar", "boton-descartar", "texto-boton-descartar", "boton-pausa", "texto-boton-pausa",
  "aviso-error-accion", "etiqueta-estado-base", "contenedor-tamanos", "contenedor-colores",
  "etiqueta-propuesta", "campo-lugar", "bloque-ultima-demo", "etiqueta-total-demos",
  "barra-progreso-relleno", "cabecera-tabla", "cuerpo-tabla", "capa-desconexion",
  "titulo-desconexion", "texto-desconexion", "boton-reintentar",
  "aviso-reconexion", "texto-reconexion", "boton-reconectar",
  "resaltes-tripode", "rotulo-tripode", "casilla-cursor", "casilla-destino", "nombre-casilla",
  "pestana-agarre", "pestana-yolo", "vista-agarre", "vista-yolo", "lienzo-tripode",
  "pestana-ordenes", "vista-ordenes", "vista-tripode", "ordenes-estado-base",
  "pestana-configuracion", "vista-configuracion", "contenedor-voz",
  "yolo-aviso", "yolo-contenedor-luz", "yolo-contenedor-uso",
  "yolo-boton-grabar", "yolo-cronometro", "yolo-imagenes", "yolo-error-accion",
  "yolo-recuento", "yolo-lista-videos",
  "campo-casilla", "boton-ir", "boton-deposito", "boton-mas-lento", "boton-mas-rapido", "velocidad-maxima", "velocidad-real", "boton-parar-viaje", "boton-reposo", "progreso-recogida", "estado-viaje", "error-viaje",
  "bloque-agarre", "titulo-agarre", "estado-agarre", "modelo-pi05", "modelo-vla_jepa",
  "bloque-soltar", "pasos-gesto", "estado-gesto", "segundos-gesto", "mensaje-brazo",
  "boton-probar-gesto", "boton-ensenar-gesto", "boton-guardar-gesto", "boton-descartar-gesto",
]) {
  crearElemento(id);
}
for (const tecla of ["KeyW", "KeyS", "KeyA", "KeyD", "KeyZ", "KeyX"]) {
  const boton = crearElemento("");
  boton._attrs = { "data-tecla": tecla };
  botonesBase.push(boton);
}
const tablaElemento = crearElemento("tabla");
const metaToken = crearElemento("meta");

global.localStorage = {
  _datos: {},
  getItem(clave) { return this._datos[clave] || null; },
  setItem(clave, valor) { this._datos[clave] = String(valor); },
};
global.document = {
  hidden: false,
  activeElement: null,
  getElementById: (id) => elementosPorId[id],
  querySelector: (sel) => (sel.includes("token-sesion") ? metaToken : tablaElemento),
  querySelectorAll: () => botonesBase,
  createElement: () => crearElemento(""),
  addEventListener: (tipo, fn) => { listeners["doc:" + tipo] = fn; },
};
global.window = {
  location: { host: "127.0.0.1:8790" },
  addEventListener: (tipo, fn) => { listeners["win:" + tipo] = fn; },
};
global.WebSocket = class FakeWS {
  static OPEN = 1;
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    this.enviados = [];
    sockets.push(this);
  }
  send(datos) { this.enviados.push(JSON.parse(datos)); }
  close() { this.readyState = 3; }
};
global.Blob = class {};
const resolversFetch = [];
global.fetch = (ruta, opciones) => {
  peticiones.push({ ruta, opciones });
  return new Promise((resolve, reject) => {
    resolversFetch.push({ resolve, reject });
  });
};
global.setInterval = () => 1;
global.clearInterval = () => {};
let siguienteTemporizador = 1;
const temporizadores = new Map();
global.setTimeout = (fn, ms) => {
  const id = siguienteTemporizador++;
  temporizadores.set(id, { fn, ms });
  return id;
};
global.clearTimeout = (id) => {
  temporizadores.delete(id);
};
function dispararTemporizadores() {
  const pendientes = Array.from(temporizadores.entries());
  temporizadores.clear();
  for (const [, entrada] of pendientes) {
    entrada.fn();
  }
}

__CODIGO_PANEL__

const wsControl = sockets[0];
const estadoBase = {
  fase: "listo",
  mensaje: "",
  segundos_episodio: 0,
  fotogramas_episodio: 0,
  fps_real: 30,
  fotogramas_repetidos_pct: 0,
  antiguedad_imagen_ms: 10,
  diferencia_maxima_grados: 1,
  articulacion_mas_lejana: "gripper",
  episodios_guardados: 0,
  conteo: {},
  ultimo_episodio: null,
  ficha_activa: null,
};

function enviarSesion(cambios, yolo, admin) {
  const paquete = {
    tipo: "sesion",
    cliente_id: "c1",
    version_base: 7,
    estado: { ...estadoBase, ...cambios },
  };
  if (arguments.length >= 2) {
    paquete.yolo = yolo;
  }
  if (arguments.length >= 3) {
    paquete.admin = admin;
  }
  wsControl.onmessage({ data: JSON.stringify(paquete) });
}

function activarAdmin() {
  aplicarModoAdmin({ activo: true, pin_creado: true });
}

function enviarEstado(cambios, yolo) {
  const paquete = {
    tipo: "estado",
    version_base: 7,
    estado: { ...estadoBase, ...cambios },
  };
  if (arguments.length >= 2) {
    paquete.yolo = yolo;
  }
  wsControl.onmessage({ data: JSON.stringify(paquete) });
}

function pulsarTecla(code, extras = {}) {
  const evento = {
    code,
    key: extras.key || code,
    repeat: false,
    ctrlKey: false,
    altKey: false,
    metaKey: false,
    shiftKey: false,
    ...extras,
    preventDefault() {},
  };
  listeners["win:keydown"](evento);
}

function piezaActual() {
  return [aplicacion.tamanoSeleccionado, aplicacion.colorSeleccionado];
}

function vaciarMicrotareas() {
  return new Promise((resolve) => setImmediate(resolve));
}
"""

ESCENARIO_BLOQUEO_Y_RECHAZO_JS = """
(async () => {
  activarAdmin();
  cambiarPestana("agarre");
  enviarSesion({ fase: "listo" });
  seleccionarPieza("2x2", "azul");
  pulsarTecla("Space");

  assert.strictEqual(peticiones.length, 1);
  assert.strictEqual(peticiones[0].ruta, "/api/empezar");
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);
  assert.strictEqual(elementosPorId["contenedor-tamanos"].children[0].disabled, true);
  assert.strictEqual(tablaElemento.classList.contains("bloqueada"), true);

  seleccionarPieza("2x4", "verde");
  assert.deepStrictEqual(piezaActual(), ["2x2", "azul"]);

  resolversFetch.shift().resolve({
    ok: false,
    json: async () => ({ error: "Combinación de pieza no válida" }),
  });
  await vaciarMicrotareas();

  assert.strictEqual(
    elementosPorId["aviso-error-accion"].textContent,
    "Combinación de pieza no válida"
  );
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, false);
  assert.strictEqual(elementosPorId["contenedor-tamanos"].children[0].disabled, false);
  assert.strictEqual(tablaElemento.classList.contains("bloqueada"), false);

  seleccionarPieza("2x4", "verde");
  assert.deepStrictEqual(piezaActual(), ["2x4", "verde"]);

  pulsarTecla("Space");
  assert.strictEqual(peticiones.length, 2);
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);

  resolversFetch.shift().resolve({
    ok: true,
    json: async () => ({ aceptada: true }),
  });
  await vaciarMicrotareas();
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);

  enviarEstado({
    fase: "grabando",
    ficha_activa: { tamano: "2x4", color: "verde", lugar: "malla" },
  });
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);

  enviarEstado({ fase: "listo", ficha_activa: null });
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, false);
  console.log("JS_OK");
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""

ESCENARIO_DOBLE_ESPACIO_TRAS_OK_JS = """
(async () => {
  activarAdmin();
  cambiarPestana("agarre");
  enviarSesion({ fase: "listo" });
  seleccionarPieza("2x4", "blanco");
  pulsarTecla("Space");
  assert.strictEqual(peticiones.length, 1);

  resolversFetch.shift().resolve({
    ok: true,
    json: async () => ({ aceptada: true }),
  });
  await vaciarMicrotareas();

  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);
  pulsarTecla("Space");
  assert.strictEqual(peticiones.length, 1);
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);

  seleccionarPieza("2x6", "azul");
  assert.deepStrictEqual(piezaActual(), ["2x4", "blanco"]);

  enviarEstado({
    fase: "grabando",
    ficha_activa: { tamano: "2x4", color: "blanco", lugar: "malla" },
  });
  assert.deepStrictEqual(piezaActual(), ["2x4", "blanco"]);
  assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);
  console.log("JS_OK");
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""

ESCENARIO_RECARGA_FICHA_ACTIVA_JS = """
enviarSesion({
  fase: "grabando",
  ultimo_episodio: { indice: 0, tamano: "2x2", color: "azul", segundos: 8 },
  ficha_activa: { tamano: "2x6", color: "amarillo", lugar: "mesa" },
});
assert.deepStrictEqual(piezaActual(), ["2x6", "amarillo"]);
assert.strictEqual(elementosPorId["campo-lugar"].value, "mesa");
assert.strictEqual(elementosPorId["campo-lugar"].disabled, true);

enviarEstado({
  fase: "revision",
  ultimo_episodio: { indice: 0, tamano: "2x2", color: "azul", segundos: 8 },
  ficha_activa: { tamano: "2x6", color: "amarillo", lugar: "mesa" },
});
assert.deepStrictEqual(piezaActual(), ["2x6", "amarillo"]);

enviarEstado({
  fase: "guardando",
  ultimo_episodio: { indice: 0, tamano: "2x2", color: "azul", segundos: 8 },
  ficha_activa: { tamano: "2x6", color: "amarillo", lugar: "mesa" },
});
assert.deepStrictEqual(piezaActual(), ["2x6", "amarillo"]);

enviarEstado({
  fase: "listo",
  ultimo_episodio: { indice: 0, tamano: "2x2", color: "azul", segundos: 8 },
  ficha_activa: null,
});
assert.deepStrictEqual(piezaActual(), ["2x6", "amarillo"]);
assert.strictEqual(elementosPorId["campo-lugar"].disabled, false);
console.log("JS_OK");
"""

ESCENARIO_ULTIMA_FICHA_INVALIDA_JS = """
activarAdmin();
cambiarPestana("agarre");
enviarSesion({
  fase: "listo",
  ultimo_episodio: { indice: 5, tamano: "2x4", color: "naranja", segundos: 7 },
  ficha_activa: null,
});
assert.strictEqual(
  piezaDisponible(aplicacion.tamanoSeleccionado, aplicacion.colorSeleccionado),
  false
);

pulsarTecla("Space");
assert.strictEqual(peticiones.length, 0);
assert.ok(elementosPorId["aviso-error-accion"].textContent.length > 0);

aplicacion.tamanoSeleccionado = "2x4";
aplicacion.colorSeleccionado = "naranja";
pulsarTecla("Space");
assert.strictEqual(peticiones.length, 0);

seleccionarPieza("2x4", "verde");
pulsarTecla("Space");
assert.strictEqual(peticiones.length, 1);
assert.deepStrictEqual(JSON.parse(peticiones[0].opciones.body), {
  tamano: "2x4",
  color: "verde",
  lugar: "malla",
});
console.log("JS_OK");
"""

ESCENARIO_BARRA_Y_SUBTOTAL_PROGRESO_JS = """
enviarSesion({
  fase: "listo",
  episodios_guardados: 20,
  conteo: {
    "2x2": { azul: 12 },
    "2x4": { verde: 5, naranja: 3 },
  },
  ficha_activa: null,
});
const porcentajeEsperado = (13 / 72) * 100;
assert.strictEqual(
  elementosPorId["barra-progreso-relleno"].style.width,
  `${porcentajeEsperado}%`
);
assert.ok(elementosPorId["etiqueta-total-demos"].textContent.includes("13 / 72"));
assert.ok(elementosPorId["etiqueta-total-demos"].textContent.includes("20"));

const filas = elementosPorId["cuerpo-tabla"].children;
const total2x2 = filas[0].children[filas[0].children.length - 1].textContent;
const total2x4 = filas[1].children[filas[1].children.length - 1].textContent;
assert.strictEqual(total2x2, "8/24");
assert.strictEqual(total2x4, "5/24");
console.log("JS_OK");
"""

ESCENARIO_YOLO_PESTANAS_Y_WS_TRIPODE_JS = """
function socketsTripode() {
  return sockets.filter((s) => s.url.includes("/ws/camara/tripode"));
}

const yoloDisponible = {
  disponible: true,
  error: null,
  malla_vigente: true,
  grabando: false,
  actual: null,
  videos: [],
};

assert.strictEqual(aplicacion.pestanaActiva, "ordenes");
assert.strictEqual(socketsTripode().length, 0);

activarAdmin();
cambiarPestana("agarre");
assert.strictEqual(aplicacion.pestanaActiva, "agarre");

enviarSesion({ fase: "listo" }, null);
elementosPorId["pestana-yolo"].listeners.click({ currentTarget: elementosPorId["pestana-yolo"] });
assert.strictEqual(aplicacion.pestanaActiva, "yolo");
assert.strictEqual(elementosPorId["pestana-yolo"].classList.contains("activa"), true);
assert.strictEqual(elementosPorId["pestana-agarre"].classList.contains("activa"), false);
assert.strictEqual(elementosPorId["vista-agarre"].classList.contains("oculta"), true);
assert.strictEqual(elementosPorId["vista-yolo"].classList.contains("oculta"), false);
assert.strictEqual(socketsTripode().length, 0);
assert.strictEqual(temporizadores.size, 0);

enviarEstado({ fase: "listo" }, { ...yoloDisponible, disponible: false, error: "Sin cámara" });
assert.strictEqual(socketsTripode().length, 0);
assert.strictEqual(temporizadores.size, 0);

enviarEstado({ fase: "listo" }, yoloDisponible);
assert.strictEqual(socketsTripode().length, 1);
assert.ok(socketsTripode()[0].url.includes("token=tok-panel"));

const wsTripodePrimero = socketsTripode()[0];
elementosPorId["pestana-agarre"].listeners.click({ currentTarget: elementosPorId["pestana-agarre"] });
assert.strictEqual(aplicacion.pestanaActiva, "agarre");
assert.strictEqual(wsTripodePrimero.readyState, 3);
assert.strictEqual(elementosPorId["vista-yolo"].classList.contains("oculta"), true);

wsTripodePrimero.onclose();
dispararTemporizadores();
assert.strictEqual(socketsTripode().length, 1);

cambiarPestana("yolo");
assert.strictEqual(socketsTripode().length, 2);
const wsTripodeSegundo = socketsTripode()[1];
document.hidden = true;
listeners["doc:visibilitychange"]();
assert.strictEqual(wsTripodeSegundo.readyState, 3);
document.hidden = false;
listeners["doc:visibilitychange"]();
assert.strictEqual(socketsTripode().length, 3);

const wsTripodeTercero = socketsTripode()[2];
enviarEstado({ fase: "listo" }, { ...yoloDisponible, disponible: false, error: "Desconectada" });
assert.strictEqual(wsTripodeTercero.readyState, 3);
wsTripodeTercero.onclose();
dispararTemporizadores();
assert.strictEqual(socketsTripode().length, 3);
console.log("JS_OK");
"""

ESCENARIO_YOLO_RECONEXION_MANUAL_CANCELA_TEMPORIZADOR_JS = """
function socketsTripode() {
  return sockets.filter((s) => s.url.includes("/ws/camara/tripode"));
}

activarAdmin();
cambiarPestana("agarre");
enviarSesion({ fase: "listo" }, {
  disponible: true,
  error: null,
  malla_vigente: true,
  grabando: false,
  actual: null,
  videos: [],
});
elementosPorId["pestana-yolo"].listeners.click({ currentTarget: elementosPorId["pestana-yolo"] });
assert.strictEqual(socketsTripode().length, 1);

const wsCaido = socketsTripode()[0];
wsCaido.readyState = 3;
wsCaido.onclose();
assert.strictEqual(temporizadores.size, 1);

elementosPorId["pestana-yolo"].listeners.click({ currentTarget: elementosPorId["pestana-yolo"] });
assert.strictEqual(socketsTripode().length, 2);
const wsNuevo = socketsTripode()[1];
assert.strictEqual(wsNuevo.readyState, 1);
assert.strictEqual(temporizadores.size, 0);

dispararTemporizadores();
assert.strictEqual(wsNuevo.readyState, 1);
assert.strictEqual(socketsTripode().length, 2);
console.log("JS_OK");
"""

ESCENARIO_YOLO_ESTADOS_REPETIDOS_NO_ACELERAN_REINTENTO_JS = """
function socketsTripode() {
  return sockets.filter((s) => s.url.includes("/ws/camara/tripode"));
}

const yoloDisponible = {
  disponible: true,
  error: null,
  malla_vigente: true,
  grabando: false,
  actual: null,
  videos: [],
};

activarAdmin();
cambiarPestana("agarre");
enviarSesion({ fase: "listo" }, yoloDisponible);
elementosPorId["pestana-yolo"].listeners.click({ currentTarget: elementosPorId["pestana-yolo"] });
assert.strictEqual(socketsTripode().length, 1);

const wsCaido = socketsTripode()[0];
wsCaido.readyState = 3;
wsCaido.onclose();
assert.strictEqual(temporizadores.size, 1);

for (let i = 0; i < 10; i += 1) {
  enviarEstado({ fase: "listo" }, yoloDisponible);
}
assert.strictEqual(socketsTripode().length, 1);
assert.strictEqual(temporizadores.size, 1);

dispararTemporizadores();
assert.strictEqual(socketsTripode().length, 2);
assert.strictEqual(socketsTripode()[1].readyState, 1);
assert.strictEqual(temporizadores.size, 0);
console.log("JS_OK");
"""

ESCENARIO_YOLO_GRABAR_PARAR_Y_SELECTORES_JS = """
(async () => {
  const yoloListo = {
    disponible: true,
    error: null,
    malla_vigente: true,
    grabando: false,
    actual: null,
    videos: [
      { nombre: "v1.mp4", luz: "encendida", uso: "entrenar", segundos: 65, imagenes: 120 },
    ],
  };
  activarAdmin();
  cambiarPestana("yolo");
  enviarSesion({ fase: "listo" }, yoloListo);

  assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, false);
  assert.strictEqual(elementosPorId["yolo-boton-grabar"].textContent, "Grabar");
  assert.strictEqual(elementosPorId["yolo-recuento"].textContent, "Entrenar: 1 · Validar: 0");

  seleccionarLuzYolo("mezcla");
  seleccionarUsoYolo("validar");
  elementosPorId["yolo-boton-grabar"].listeners.click({
    currentTarget: elementosPorId["yolo-boton-grabar"],
  });

  assert.strictEqual(peticiones.length, 1);
  assert.strictEqual(peticiones[0].ruta, "/api/yolo/grabar");
  assert.strictEqual(peticiones[0].opciones.headers["X-Token-Sesion"], "tok-panel");
  assert.strictEqual(peticiones[0].opciones.headers["X-Cliente-Id"], "c1");
  assert.deepStrictEqual(JSON.parse(peticiones[0].opciones.body), {
    luz: "mezcla",
    uso: "validar",
  });
  assert.strictEqual(elementosPorId["yolo-contenedor-luz"].children[0].disabled, true);
  assert.strictEqual(elementosPorId["yolo-contenedor-uso"].children[0].disabled, true);

  const yoloGrabando = {
    disponible: true,
    error: null,
    malla_vigente: true,
    grabando: true,
    actual: { nombre: "v2.mp4", luz: "mezcla", uso: "validar", segundos: 72, imagenes: 45 },
    videos: yoloListo.videos,
  };
  resolversFetch.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({ yolo: yoloGrabando }),
  });
  await vaciarMicrotareas();

  assert.strictEqual(elementosPorId["yolo-boton-grabar"].textContent, "Parar");
  assert.strictEqual(elementosPorId["yolo-cronometro"].textContent, "01:12");
  assert.strictEqual(elementosPorId["yolo-imagenes"].textContent, "45 imágenes");
  assert.strictEqual(elementosPorId["yolo-contenedor-luz"].children[0].disabled, true);
  assert.strictEqual(elementosPorId["yolo-contenedor-uso"].children[0].disabled, true);

  seleccionarLuzYolo("apagada");
  seleccionarUsoYolo("entrenar");
  assert.strictEqual(aplicacion.luzYolo, "mezcla");
  assert.strictEqual(aplicacion.usoYolo, "validar");

  elementosPorId["yolo-boton-grabar"].listeners.click({
    currentTarget: elementosPorId["yolo-boton-grabar"],
  });
  assert.strictEqual(peticiones.length, 2);
  assert.strictEqual(peticiones[1].ruta, "/api/yolo/parar");

  const yoloTrasParar = {
    disponible: true,
    error: null,
    malla_vigente: true,
    grabando: false,
    actual: null,
    videos: [
      { nombre: "v2.mp4", luz: "mezcla", uso: "validar", segundos: 72, imagenes: 45 },
      { nombre: "v1.mp4", luz: "encendida", uso: "entrenar", segundos: 65, imagenes: 120 },
    ],
  };
  resolversFetch.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({ yolo: yoloTrasParar }),
  });
  await vaciarMicrotareas();

  assert.strictEqual(elementosPorId["yolo-boton-grabar"].textContent, "Grabar");
  assert.strictEqual(elementosPorId["yolo-cronometro"].textContent, "00:00");
  assert.strictEqual(elementosPorId["yolo-imagenes"].textContent, "0 imágenes");
  assert.strictEqual(elementosPorId["yolo-contenedor-luz"].children[0].disabled, false);
  assert.strictEqual(elementosPorId["yolo-contenedor-uso"].children[0].disabled, false);
  assert.strictEqual(elementosPorId["yolo-recuento"].textContent, "Entrenar: 1 · Validar: 1");
  const filasVideos = elementosPorId["yolo-lista-videos"].children;
  assert.strictEqual(filasVideos.length, 2);
  assert.strictEqual(filasVideos[0].children[0].textContent, "v2.mp4");
  assert.strictEqual(filasVideos[0].children[3].textContent, "01:12");
  console.log("JS_OK");
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""

ESCENARIO_YOLO_ERRORES_HTTP_JS = """
(async () => {
  const yoloBase = {
    disponible: true,
    error: null,
    malla_vigente: true,
    grabando: false,
    actual: null,
    videos: [],
  };
  activarAdmin();
  cambiarPestana("yolo");
  enviarSesion({ fase: "listo" }, yoloBase);

  elementosPorId["yolo-boton-grabar"].listeners.click({
    currentTarget: elementosPorId["yolo-boton-grabar"],
  });
  resolversFetch.shift().resolve({
    ok: false,
    status: 409,
    json: async () => ({ error: "Ya hay una grabación YOLO en curso" }),
  });
  await vaciarMicrotareas();
  assert.strictEqual(
    elementosPorId["yolo-error-accion"].textContent,
    "Ya hay una grabación YOLO en curso"
  );
  assert.strictEqual(elementosPorId["yolo-contenedor-luz"].children[0].disabled, false);

  elementosPorId["yolo-boton-grabar"].listeners.click({
    currentTarget: elementosPorId["yolo-boton-grabar"],
  });
  resolversFetch.shift().resolve({
    ok: false,
    status: 503,
    json: async () => ({ error: "Trípode no disponible" }),
  });
  await vaciarMicrotareas();
  assert.strictEqual(
    elementosPorId["yolo-error-accion"].textContent,
    "Trípode no disponible"
  );
  assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, false);
  console.log("JS_OK");
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""

ESCENARIO_YOLO_AVISOS_ESTADO_JS = """
enviarSesion({ fase: "listo" }, null);
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("visible"), true);
assert.ok(elementosPorId["yolo-aviso"].textContent.toLowerCase().includes("no conectado"));
assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, true);

enviarEstado({ fase: "listo" }, {
  disponible: false,
  error: "Cámara desconectada",
  malla_vigente: true,
  malla: { estado: "vigente", referencias: 4, mensaje: null },
  grabando: false,
  actual: null,
  videos: [],
});
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("visible"), true);
assert.ok(elementosPorId["yolo-aviso"].textContent.includes("Cámara desconectada"));
assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, true);

const casosMalla = [
  [
    { estado: "vigente", referencias: 4, mensaje: null },
    true,
    "Malla OK",
  ],
  [
    { estado: "recolocada", referencias: 4, mensaje: null },
    true,
    "Malla recolocada (se movió el trípode)",
  ],
  [
    { estado: "recalibrando", referencias: 4, mensaje: null },
    false,
    "Recalibrando la malla…",
  ],
  [
    { estado: "faltan_arucos", referencias: 2, mensaje: null },
    false,
    "Faltan ArUcos del suelo (se ven 2 de 4)",
  ],
  [
    { estado: "arucos_movidos", referencias: 3, mensaje: null },
    false,
    "ArUcos movidos: recalibrando en cuanto se vean los 4",
  ],
  [
    { estado: "arucos_movidos", referencias: 4, mensaje: "Error de ajuste" },
    false,
    "No se pudo recalibrar: Error de ajuste",
  ],
  [
    { estado: "sin_malla", referencias: 1, mensaje: null },
    false,
    "Faltan ArUcos del suelo (se ven 1 de 4)",
  ],
  [
    { estado: "sin_malla", referencias: 4, mensaje: "ArUco 3 tapado" },
    false,
    "No se pudo recalibrar: ArUco 3 tapado",
  ],
];

for (const [mallaEstado, vigente, textoEsperado] of casosMalla) {
  enviarEstado({ fase: "listo" }, {
    disponible: true,
    error: null,
    malla_vigente: vigente,
    malla: mallaEstado,
    grabando: false,
    actual: null,
    videos: [],
  });
  assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("visible"), true);
  assert.strictEqual(elementosPorId["yolo-aviso"].textContent, textoEsperado);
  assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, false);
}
console.log("JS_OK");
"""

ESCENARIO_YOLO_ZOOM_JS = """
activarAdmin();
cambiarPestana("yolo");
const lienzo = elementosPorId["lienzo-tripode"];
lienzo.parentElement = {
  getBoundingClientRect: () => ({ left: 100, top: 50, width: 800, height: 450 }),
};
let frenados = 0;
const rueda = (deltaY) => lienzo.listeners.wheel({
  deltaY, clientX: 700, clientY: 140, preventDefault() { frenados += 1; },
});
const puntoBajoCursor = () => {
  const { escala, x, y } = aplicacion.zoomTripode;
  return [(0.75 - x) / escala, (0.2 - y) / escala];
};
rueda(100);
assert.strictEqual(frenados, 0);
for (let i = 0; i < 20; i += 1) {
  rueda(-100);
  const [x, y] = puntoBajoCursor();
  assert.ok(Math.abs(x - 0.75) < 1e-9 && Math.abs(y - 0.2) < 1e-9);
}
assert.strictEqual(aplicacion.zoomTripode.escala, 5);
assert.strictEqual(frenados, 20);
const antes = aplicacion.zoomTripode.x;
lienzo.listeners.pointermove({ buttons: 0, movementX: 80, movementY: 0 });
assert.strictEqual(aplicacion.zoomTripode.x, antes);
lienzo.listeners.pointermove({ buttons: 1, movementX: 80, movementY: 0 });
assert.ok(Math.abs(aplicacion.zoomTripode.x - antes - 0.1) < 1e-9);
lienzo.listeners.pointermove({ buttons: 1, movementX: 9999, movementY: -9999 });
assert.strictEqual(aplicacion.zoomTripode.x, 0);
assert.strictEqual(aplicacion.zoomTripode.y, -4);
for (let i = 0; i < 20; i += 1) {
  rueda(100);
}
assert.deepStrictEqual(Object.values(aplicacion.zoomTripode).map(Math.abs), [1, 0, 0]);
rueda(-100);
lienzo.listeners.dblclick();
assert.strictEqual(lienzo.style.transform, "translate(0%, 0%) scale(1)");
console.log("JS_OK");
"""

ESCENARIO_TRIPODE_COMPARTIDO_JS = """
function abrirPestana(nombre) {
  const boton = elementosPorId["pestana-" + nombre];
  boton.listeners.click({ currentTarget: boton });
  assert.ok(boton.classList.contains("activa"));
  for (const vista of ["agarre", "yolo", "ordenes"]) {
    assert.strictEqual(elementosPorId["vista-" + vista].classList.contains("oculta"), vista !== nombre);
  }
  assert.strictEqual(elementos.vistaTripode.classList.contains("oculta"), nombre === "agarre");
}

activarAdmin();
cambiarPestana("agarre");
enviarSesion({ fase: "listo" }, { disponible: true, malla_vigente: true, videos: [] });
abrirPestana("yolo");
const conexiones = () => sockets.filter(socket => socket.url.includes("/ws/camara/tripode"));
const tripode = conexiones()[0];
const lienzo = elementos.lienzoTripode;
aplicarZoomTripode(2, -0.5, 0);
const zoom = lienzo.style.transform;
abrirPestana("ordenes");
assert.strictEqual(conexiones().length, 1);
assert.strictEqual(tripode.readyState, WebSocket.OPEN);
assert.strictEqual(elementos.lienzoTripode, lienzo);
assert.strictEqual(lienzo.style.transform, zoom);
assert.ok(elementos.yoloAviso.textContent.includes("Malla OK"));
pulsarTecla("KeyW");
assert.strictEqual(wsControl.enviados.at(-1).avance, 1);
assert.ok(elementos.ordenesEstadoBase.textContent.includes("Suelta"));
listeners["win:keyup"]({ code: "KeyW" });
assert.strictEqual(wsControl.enviados.at(-1).avance, 0);
aplicacion.navegacion = { activo: true };
abrirPestana("ordenes");
assert.strictEqual(peticiones.length, 0);
abrirPestana("yolo");
assert.strictEqual(peticiones[0].ruta, "/api/base/parar");
assert.strictEqual(conexiones().length, 1);
assert.strictEqual(tripode.readyState, WebSocket.OPEN);
assert.strictEqual(lienzo.style.transform, zoom);
pulsarTecla("Escape");
pulsarTecla("Space");
assert.strictEqual(peticiones.length, 1);
abrirPestana("ordenes");
abrirPestana("agarre");
assert.strictEqual(peticiones[1].ruta, "/api/base/parar");
assert.strictEqual(tripode.readyState, 3);
console.log("JS_OK");
"""

ESCENARIO_NAVEGACION_JS = """
const ir = elementos.botonIr;
const parar = elementos.botonPararViaje;

function comprobarCampoCasilla() {
  const campo = elementosPorId["campo-casilla"];
  enviarSesion({ fase: "pausado" });
  cambiarPestana("ordenes");
  assert.ok(elementos.ordenesEstadoBase.textContent.includes("Puedes dar una orden"));
  enviarEstado({ fase: "listo" });
  assert.ok(ir.disabled);
  enviarEstado({ fase: "grabando" });
  campo.value = " g11 ";
  campo.listeners.input();
  assert.ok(ir.disabled);
  assert.ok(elementos.ordenesEstadoBase.textContent.includes("GRABANDO"));
  enviarEstado({ fase: "listo" });
  assert.ok(!elementos.ordenesEstadoBase.textContent.includes("Seguimiento activo"));
  activarAdmin();
  enviarEstado({ fase: "listo" });
  assert.ok(elementos.ordenesEstadoBase.textContent.includes("Seguimiento activo"));
  document.activeElement = campo;
  campo.listeners.focus();
  for (const tecla of ["KeyA", "KeyD", "KeyW", "KeyS", "KeyX", "KeyZ"]) {
    pulsarTecla(tecla);
    listeners["win:keyup"]({ code: tecla });
  }
  assert.deepStrictEqual(wsControl.enviados, []);
  assert.ok(!ir.disabled);
}

(async () => {
  comprobarCampoCasilla();
  ir.listeners.click();
  assert.ok(ir.disabled && !parar.disabled);
  assert.strictEqual(peticiones[0].ruta, "/api/base/ir");
  assert.deepStrictEqual(JSON.parse(peticiones[0].opciones.body), { casilla: "G11", version_base: 7 });
  assert.strictEqual(peticiones[0].opciones.headers["X-Cliente-Id"], "c1");
  resolversFetch.shift().resolve({ ok: true, json: async () => ({ aceptada: true }) });
  await vaciarMicrotareas();
  const navegacion = { activo: true, destino: "G11", distancia_cm: 15.3, mensaje: "En marcha." };
  const actualizar = () => wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado: estadoBase, navegacion }) });
  actualizar();
  assert.ok(elementosPorId["estado-viaje"].textContent.includes("G11 · 15.3 cm"));
  listeners["win:blur"]();
  assert.strictEqual(peticiones.length, 1);
  pulsarTecla("Escape");
  pulsarTecla("Space");
  parar.listeners.click();
  document.hidden = true;
  listeners["doc:visibilitychange"]();
  assert.deepStrictEqual(peticiones.slice(1).map(p => p.ruta), [
    "/api/base/parar", "/api/base/plegar", "/api/base/plegar", "/api/base/parar",
  ]);
  navegacion.activo = false;
  navegacion.mensaje = "Destino alcanzado.";
  actualizar();
  assert.ok(!parar.disabled && !ir.disabled);
  assert.ok(elementosPorId["estado-viaje"].textContent.includes(navegacion.mensaje));
  console.log("JS_OK");
})();
"""

ESCENARIO_VELOCIDAD_JS = """
enviarSesion({ fase: "listo" });
cambiarPestana("ordenes");
const informar = (maxima, velocidad) => wsControl.onmessage({ data: JSON.stringify({
  tipo: "estado", estado: estadoBase, navegacion: { activo: false, velocidad_maxima_cm_s: maxima, velocidad },
}) });
assert.ok(elementos.botonMasRapido.disabled);
informar(10, { cm_s: 7.8, grados_s: 3 });
assert.strictEqual(elementos.velocidadMaxima.textContent, "Normal · máx. 10 cm/s");
assert.strictEqual(elementos.velocidadReal.textContent, "Ahora: 7,8 cm/s");
elementos.botonMasRapido.listeners.click();
elementos.botonMasLento.listeners.click();
assert.deepStrictEqual(peticiones.map(p => [p.ruta, p.opciones.body]), [
  ["/api/base/velocidad", '{"cm_s":15}'], ["/api/base/velocidad", '{"cm_s":5}'],
]);
informar(15, { cm_s: 0, grados_s: 12 });
assert.ok(elementos.botonMasRapido.disabled && !elementos.botonMasLento.disabled);
assert.strictEqual(elementos.velocidadReal.textContent, "Ahora: 12 °/s");
informar(12, null);
assert.ok(elementos.velocidadMaxima.textContent.startsWith("A medida"));
assert.strictEqual(elementos.velocidadReal.textContent, "Ahora: —");
console.log("JS_OK");
"""

ESCENARIO_GIRAR_JS = """
(async () => {
  cambiarPestana("configuracion");
  enviarSesion({ fase: "listo" });
  ejecutarPlan([{ accion: "girar", grados: -90 }]);
  assert.strictEqual(peticiones.length, 0);
  cambiarPestana("ordenes");
  ejecutarPlan([{ accion: "girar", grados: -90 }]);
  ejecutarPlan([{ accion: "volver" }]);
  assert.strictEqual(peticiones.length, 1);
  assert.strictEqual(peticiones[0].ruta, "/api/base/plan");
  assert.deepStrictEqual(JSON.parse(peticiones[0].opciones.body), { pasos: [{ accion: "girar", grados: -90 }], version_base: 7 });
  pulsarTecla("Escape");
  assert.strictEqual(peticiones[1].ruta, "/api/base/parar");
  resolversFetch.shift().resolve({ ok: false, json: async () => ({ error: "Demasiado cerca de la caja." }) });
  await vaciarMicrotareas();
  assert.ok(elementos.errorViaje.textContent.includes("Demasiado cerca"));
  peticiones.length = 0;
  resolversFetch.length = 0;
  ejecutarPlan([{ accion: "volver" }]);
  pulsarTecla("Escape");
  resolversFetch.shift().resolve({ ok: true, json: async () => ({ aceptada: true }) });
  await vaciarMicrotareas();
  assert.deepStrictEqual(peticiones.map(p => p.ruta), ["/api/base/plan", "/api/base/parar", "/api/base/parar"]);
  console.log("JS_OK");
})();
"""

ESCENARIO_DEPOSITO_JS = """
const deposito = elementos.botonDeposito;
enviarSesion({ fase: "pausado" });
cambiarPestana("ordenes");
assert.strictEqual(peticiones.length, 0);
assert.ok(!deposito.disabled && elementos.botonIr.disabled);
deposito.listeners.click();
assert.ok(deposito.disabled && elementos.botonIr.disabled);
assert.strictEqual(peticiones[0].ruta, "/api/base/ir");
assert.strictEqual(JSON.parse(peticiones[0].opciones.body).casilla, "Depósito");
const navegacion = { activo: true, destino: "Depósito", distancia_cm: 2, mensaje: "girando" };
wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado: estadoBase, navegacion }) });
assert.ok(elementos.estadoViaje.textContent.includes("Depósito · girando"));
enviarEstado({ fase: "listo", espera_wifi: 0, mensaje: "Wifi floja, espero…" });
assert.strictEqual(elementos.estadoViaje.textContent, "Wifi floja, espero…");
pulsarTecla("Escape");
assert.strictEqual(peticiones[1].ruta, "/api/base/parar");
console.log("JS_OK");
"""

ESCENARIO_PARADA_MANUAL_JS = """
enviarSesion({ fase: "listo" });
cambiarPestana("ordenes");
const caso = "__CASO__";
const fase = caso === "pausa" ? "pausado" : "listo";
const estado = { ...estadoBase, fase };
const navegacion = { activo: true, destino: "G11" };
if (caso === "front" || caso === "wrist") aplicacion.camaraCongelada[caso] = true;
wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado, navegacion }) });
const modificador = { shiftKey: caso === "modificador" };
pulsarTecla("KeyW", modificador);
assert.strictEqual(peticiones.length, 1);
assert.strictEqual(peticiones[0].ruta, "/api/base/parar");
assert.ok(!botonesBase[0].disabled);
botonesBase[0].listeners.pointerdown({
  isPrimary: true, button: 0, ...modificador, preventDefault() {},
});
assert.strictEqual(peticiones.length, 2);
assert.strictEqual(peticiones[1].ruta, "/api/base/parar");
const avances = wsControl.enviados.map(mensaje => mensaje.avance);
assert.deepStrictEqual(avances, caso === "normal" ? [1, 1] : []);
console.log("JS_OK");
"""

ESCENARIO_PARADA_SIN_VIAJE_VISIBLE_JS = """
(async () => {
  enviarSesion({ fase: "pausado" });
  cambiarPestana("ordenes");
  assert.ok(!elementos.botonPararViaje.disabled);
  elementos.botonPararViaje.listeners.click();
  pulsarTecla("Escape");
  pulsarTecla("Space");
  assert.deepStrictEqual(peticiones.map(p => p.ruta), [
    "/api/base/plegar", "/api/base/parar", "/api/base/plegar",
  ]);
  for (const peticion of resolversFetch) {
    peticion.resolve({ok: true, json: async () => ({aceptada: true})});
  }
  await vaciarMicrotareas();
  assert.strictEqual(wsControl.readyState, WebSocket.OPEN);
  wsControl.onclose({ code: 1000 });
  assert.ok(elementos.botonPararViaje.disabled);
  elementos.botonPararViaje.listeners.click();
  assert.strictEqual(peticiones.length, 3);
  console.log("JS_OK");
})();
"""

ESCENARIO_PARADA_CON_TECLA_PULSADA_JS = """
activarAdmin();
for (const pestana of ["agarre", "ordenes"]) {
  enviarSesion({ fase: "listo", brazo: "sostenido" });
  cambiarPestana(pestana);
  const antes = wsControl.enviados.length;
  pulsarTecla("KeyW");
  pulsarTecla("Escape");
  const avances = wsControl.enviados.slice(antes).map(mensaje => mensaje.avance);
  assert.deepStrictEqual(avances.filter(valor => valor !== undefined), [1, 0], pestana);
  assert.strictEqual(aplicacion.temporizadorBase, null);
}
console.log("JS_OK");
"""

ESCENARIO_FALLO_PARADA_JS = """
(async () => {
  enviarSesion({ fase: "listo" });
  cambiarPestana("ordenes");
  aplicacion.navegacion = { activo: true };
  elementos.botonPararViaje.listeners.click();
  const peticion = resolversFetch.shift();
  __RESPUESTA__
  await vaciarMicrotareas();
  assert.strictEqual(wsControl.readyState, 3);
  assert.match(elementos.errorViaje.textContent, /parada/i);
  assert.match(elementos.errorViaje.textContent, /conexión/i);
  wsControl.onclose({ code: 1000 });
  assert.match(elementos.textoDesconexion.textContent, /parada/i);
  console.log("JS_OK");
})();
"""

ESCENARIO_PARADA_SIN_RESPUESTA_JS = """
let latidoVivo = true;
global.clearInterval = () => { latidoVivo = false; };
const esperar = async () => {
  const espera = Math.max(...Array.from(temporizadores.values(), ({ ms }) => ms));
  dispararTemporizadores();
  await vaciarMicrotareas();
  return espera;
};

(async () => {
  enviarSesion({ fase: "listo" });
  latidoVivo = true;
  cambiarPestana("ordenes");
  pulsarTecla("Escape");
  await esperar();
  resolversFetch.shift().resolve({ ok: true, json: async () => ({ aceptada: true }) });
  await vaciarMicrotareas();
  await esperar();
  assert.strictEqual(wsControl.readyState, WebSocket.OPEN);
  assert.ok(latidoVivo && aplicacion.conectado);

  pulsarTecla("Escape");
  const plazo = await esperar() + await esperar();
  assert.strictEqual(plazo, 1000);
  assert.strictEqual(wsControl.readyState, 3);
  assert.ok(!latidoVivo && !aplicacion.conectado);
  assert.match(elementos.errorViaje.textContent, /parada del robot/);
  wsControl.onclose({ code: 1000 });
  conectarControl();
  const nuevo = aplicacion.conexionControl;
  nuevo.onmessage({ data: JSON.stringify({ tipo: "sesion", cliente_id: "c2", estado: estadoBase }) });
  resolversFetch.shift().resolve({ ok: false, json: async () => ({}) });
  await vaciarMicrotareas();
  assert.strictEqual(nuevo.readyState, WebSocket.OPEN);
  console.log("JS_OK");
})();
"""

ESCENARIO_PARADA_TARDIA_JS = """
(async () => {
  enviarSesion({ fase: "listo" });
  cambiarPestana("ordenes");
  aplicacion.navegacion = { activo: true };
  elementos.botonPararViaje.listeners.click();
  wsControl.onclose({ code: 1000 });
  dispararTemporizadores();
  const nuevo = aplicacion.conexionControl;
  assert.notStrictEqual(nuevo, wsControl);
  nuevo.onmessage({ data: JSON.stringify({ tipo: "sesion", cliente_id: "c2", estado: estadoBase }) });
  resolversFetch.shift().reject(new Error("red"));
  await vaciarMicrotareas();
  assert.strictEqual(nuevo.readyState, WebSocket.OPEN);
  console.log("JS_OK");
})();
"""

ESCENARIO_PAGEHIDE_JS = """
enviarSesion({ fase: "listo" });
cambiarPestana("ordenes");
aplicacion.navegacion = { activo: true };
listeners["win:pagehide"]();
assert.strictEqual(peticiones.length, 1);
assert.strictEqual(peticiones[0].ruta, "/api/base/parar");
assert.strictEqual(peticiones[0].opciones.keepalive, true);
console.log("JS_OK");
"""

ESCENARIO_PANTALLA_JS = """
(async () => {
  let encendidas = 0;
  let pedidas = 0;
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { wakeLock: {
    request: async () => {
      encendidas += 1;
      pedidas += 1;
      return { released: false, async release() { this.released = true; encendidas -= 1; } };
    },
  } } });
  const avanzar = async (activo) => {
    aplicacion.navegacion = { activo };
    for (let vez = 0; vez < 3; vez += 1) actualizarViaje();
    await vaciarMicrotareas();
    actualizarViaje();
    await vaciarMicrotareas();
  };
  enviarSesion({ fase: "listo" });
  await avanzar(false);
  assert.strictEqual(pedidas, 0);
  await avanzar(true);
  assert.deepStrictEqual([encendidas, pedidas], [1, 1]);
  await avanzar(false);
  assert.strictEqual(encendidas, 0);
  await avanzar(true);
  aplicacion.pantallaEncendida.released = true;
  await avanzar(true);
  assert.strictEqual(pedidas, 3);
  await avanzar(false);
  let conceder;
  let soltadas = 0;
  navigator.wakeLock.request = () => new Promise((resolve) => { conceder = resolve; });
  aplicacion.navegacion = { activo: true };
  actualizarViaje();
  aplicacion.navegacion = null;
  conceder({ released: false, async release() { soltadas += 1; } });
  await vaciarMicrotareas();
  assert.strictEqual(soltadas, 1);
  let rechazos = 0;
  console.warn = () => {};
  navigator.wakeLock.request = async () => { rechazos += 1; throw new Error("sin permiso"); };
  await avanzar(true);
  await avanzar(true);
  assert.strictEqual(rechazos, 1);
  assert.strictEqual(aplicacion.pidiendoPantalla, false);
  console.log("JS_OK");
})();
"""

ESCENARIO_ERROR_BASE_JS = """
(async () => {
  enviarSesion({ fase: "listo" });
  cambiarPestana("ordenes");
  elementos.campoCasilla.value = "G11";
  elementos.campoCasilla.listeners.input();
  elementos.botonIr.listeners.click();
  resolversFetch.shift().resolve({ ok: false, json: async () => ({}) });
  await vaciarMicrotareas();
  assert.match(elementos.errorViaje.textContent, /base/i);
  assert.doesNotMatch(elementos.errorViaje.textContent, /YOLO/);
  assert.strictEqual(wsControl.readyState, WebSocket.OPEN);
  console.log("JS_OK");
})();
"""

ESCENARIO_PARADA_PENDIENTE_JS = """
(async () => {
  enviarSesion({ fase: "listo" });
  cambiarPestana("ordenes");
  elementos.campoCasilla.value = "a1";
  elementos.campoCasilla.listeners.input();
  elementos.botonIr.listeners.click();
  resolversFetch.shift().resolve({ ok: false, json: async () => ({ error: "ArUco 3" }) });
  await vaciarMicrotareas();
  assert.strictEqual(elementos.errorViaje.textContent, "ArUco 3");
  elementos.botonIr.listeners.click();
  pulsarTecla("Space");
  assert.strictEqual(peticiones.at(-1).ruta, "/api/base/plegar");
  resolversFetch.shift().resolve({ ok: true, json: async () => ({ aceptada: true }) });
  await vaciarMicrotareas();
  assert.deepStrictEqual(peticiones.slice(2).map(p => p.ruta), ["/api/base/plegar", "/api/base/parar"]);
  console.log("JS_OK");
})();
"""

ESCENARIO_YOLO_TECLADO_ESPACIO_Y_WASD_JS = """
activarAdmin();
cambiarPestana("yolo");
enviarSesion({ fase: "listo" }, {
  disponible: true,
  error: null,
  malla_vigente: true,
  grabando: false,
  actual: null,
  videos: [],
});

pulsarTecla("Space");
pulsarTecla("KeyP");
pulsarTecla("Enter");
pulsarTecla("Backspace");
assert.strictEqual(peticiones.length, 0);

pulsarTecla("KeyW");
assert.strictEqual(wsControl.enviados.length, 1);
assert.strictEqual(wsControl.enviados[0].tipo, "mover_base");
assert.strictEqual(wsControl.enviados[0].avance, 1);
listeners["win:keyup"]({ code: "KeyW" });
assert.strictEqual(wsControl.enviados.length, 2);
assert.strictEqual(wsControl.enviados[1].avance, 0);

enviarEstado({ fase: "pausado" });
pulsarTecla("KeyW");
assert.strictEqual(wsControl.enviados.length, 2);

enviarEstado({ fase: "listo" });
cambiarPestana("agarre");
pulsarTecla("Space");
assert.strictEqual(peticiones.length, 1);
assert.strictEqual(peticiones[0].ruta, "/api/empezar");
console.log("JS_OK");
"""


ESCENARIO_CASILLAS_JS = """
const lienzo = elementos.lienzoTripode;
const geometria = __GEOMETRIA__;
const posiciones = __POSICIONES__;
const estadoVista = { disponible: true, malla_vigente: true, videos: [] };
let marco = { left: 34, top: 48, width: 800, height: 600 };
lienzo.parentElement = { getBoundingClientRect: () => marco };
lienzo.getBoundingClientRect = () => {
  const { x, y, escala } = aplicacion.zoomTripode;
  return {
    left: marco.left + x * marco.width, top: marco.top + y * marco.height,
    width: marco.width * escala, height: marco.height * escala,
  };
};
global.createImageBitmap = async () => ({ width: 1920, height: 1080, close() {} });
enviarSesion({ fase: "listo" }, estadoVista);
cambiarPestana("ordenes");
const camara = sockets.find(s => s.url.includes("/ws/camara/tripode"));
assert.ok(camara.url.includes("casillas=1"));

async function mostrarImagen(datos) {
  camara.onmessage({ data: JSON.stringify(datos) });
  camara.onmessage({ data: new Blob() });
  await vaciarMicrotareas();
}

function puntero([x, y]) {
  const proporcion = Math.min(marco.width / 1920, marco.height / 1080);
  const u = (marco.width - 1920 * proporcion) / 2 + x * proporcion;
  const v = (marco.height - 1080 * proporcion) / 2 + y * proporcion;
  const zoom = aplicacion.zoomTripode;
  return {
    button: 0, pointerId: 7, buttons: 0,
    clientX: marco.left + zoom.x * marco.width + u * zoom.escala,
    clientY: marco.top + zoom.y * marco.height + v * zoom.escala,
  };
}

function pulsarCasilla(evento) {
  lienzo.listeners.pointerdown(evento);
  lienzo.listeners.pointerup(evento);
}

async function comprobarPunto(nombre, pixel) {
  const evento = puntero(pixel);
  lienzo.listeners.pointermove(evento);
  assert.strictEqual(elementos.nombreCasilla.textContent, nombre);
  assert.strictEqual(elementos.casillaCursor.getAttribute("points"), geometria.casillas[nombre].join(" "));
  assert.strictEqual(peticiones.length, 0);
  pulsarCasilla(evento);
  const enviada = peticiones.shift();
  assert.strictEqual(enviada.ruta, "/api/base/ir");
  assert.deepStrictEqual(JSON.parse(enviada.opciones.body), { casilla: nombre, version_malla: "inicial", version_base: 7 });
  assert.strictEqual(elementos.campoCasilla.value, nombre);
  assert.strictEqual(elementos.casillaDestino.getAttribute("points"), geometria.casillas[nombre].join(" "));
  resolversFetch.shift().resolve({ ok: true, json: async () => ({ aceptada: true }) });
  await vaciarMicrotareas();
  enviarEstado({ fase: "listo" }, estadoVista);
  assert.strictEqual(elementos.casillaDestino.getAttribute("points"), "");
}

async function probarVentana(tamano, escala) {
  marco = { ...marco, ...tamano };
  for (const [nombre, puntos] of Object.entries(posiciones)) {
    aplicarZoomTripode(1, 0, 0);
    const centro = puntero(puntos[0]);
    const x = 0.5 - escala * (centro.clientX - marco.left) / marco.width;
    const y = 0.5 - escala * (centro.clientY - marco.top) / marco.height;
    aplicarZoomTripode(escala, x, y);
    assert.strictEqual(lienzo.style.transform, elementos.resaltesTripode.style.transform);
    for (const pixel of puntos) await comprobarPunto(nombre, pixel);
  }
}

async function probarGeometria() {
  await mostrarImagen(geometria);
  for (const escala of [1, 3]) {
    await probarVentana({ width: 800, height: 600 }, escala);
    await probarVentana({ width: 1280, height: 530 }, escala);
  }
  assert.strictEqual(peticiones.length, 0);
  console.log("JS_OK");
}

async function probarBloqueos() {
  await mostrarImagen(geometria);
  const evento = puntero(posiciones.G11[0]);
  enviarEstado({ fase: "pausado" }, estadoVista);
  await comprobarPunto("G11", posiciones.G11[0]);
  const navegacion = { activo: true, destino: "Depósito", casilla: "L7" };
  wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado: estadoBase, navegacion }) });
  elementos.campoCasilla.value = "L7";
  pulsarCasilla(evento);
  assert.strictEqual(elementos.campoCasilla.value, "L7");
  assert.ok(elementos.errorViaje.textContent.includes("Viaje en curso"));
  assert.strictEqual(elementos.casillaDestino.getAttribute("points"), geometria.casillas.L7.join(" "));
  enviarEstado({ fase: "listo" }, { ...estadoVista, malla_vigente: false });
  pulsarCasilla(evento);
  assert.strictEqual(elementos.casillaDestino.getAttribute("points"), "");
  enviarEstado({ fase: "listo" }, estadoVista);
  lienzo.listeners.pointerdown(evento);
  await mostrarImagen({ version_malla: "nueva", casillas: { H8: geometria.casillas.G11 } });
  lienzo.listeners.pointerup(evento);
  lienzo.listeners.pointermove(evento);
  assert.strictEqual(elementos.nombreCasilla.textContent, "H8");
  await mostrarImagen({ version_malla: null, casillas: null });
  assert.strictEqual(elementos.nombreCasilla.textContent, "");
  pulsarCasilla(evento);
  assert.strictEqual(peticiones.length, 0);
  console.log("JS_OK");
}

async function probarInterrupciones() {
  await mostrarImagen(geometria);
  const evento = puntero(posiciones.G11[0]);
  lienzo.listeners.pointerdown(evento);
  pulsarTecla("Escape");
  lienzo.listeners.pointerup(evento);
  assert.deepStrictEqual(peticiones.map(p => p.ruta), ["/api/base/parar", "/api/pausar"]);
  lienzo.listeners.pointerdown(evento);
  listeners["win:blur"]();
  lienzo.listeners.pointerup(evento);
  tiempoActual += UMBRAL_CAMARA_CONGELADA_MS + 1;
  pulsarCasilla(evento);
  camara.onmessage({ data: JSON.stringify({ ...geometria, version_malla: "pendiente" }) });
  camara.onmessage({ data: new Blob() });
  camara.close();
  camara.onclose();
  await vaciarMicrotareas();
  assert.strictEqual(aplicacion.geometriaTripode, null);
  pulsarCasilla(evento);
  assert.strictEqual(peticiones.length, 2);
  console.log("JS_OK");
}

async function probarGestos() {
  await mostrarImagen(geometria);
  const evento = puntero(posiciones.G11[0]);
  pulsarCasilla({ ...evento, button: 2 });
  pulsarCasilla({ ...evento, clientY: marco.top + 5 });
  pulsarCasilla(puntero([1, 1]));
  lienzo.listeners.pointerdown(evento);
  lienzo.listeners.pointerup({ ...evento, clientX: evento.clientX + 6 });
  lienzo.listeners.pointerdown(evento);
  lienzo.listeners.pointermove({ ...evento, buttons: 1, clientX: evento.clientX + 8, movementX: 8, movementY: 0 });
  lienzo.listeners.pointerup(evento);
  assert.strictEqual(peticiones.length, 0);
  assert.ok(elementos.rotuloTripode.textContent.includes("Clic"));
  aplicarZoomTripode(3, -1, -1);
  lienzo.listeners.dblclick();
  assert.strictEqual(aplicacion.zoomTripode.escala, 3);
  activarAdmin();
  cambiarPestana("yolo");
  assert.ok(elementos.rotuloTripode.textContent.includes("Doble clic"));
  lienzo.listeners.dblclick();
  assert.strictEqual(aplicacion.zoomTripode.escala, 1);
  pulsarCasilla(evento);
  assert.deepStrictEqual(peticiones.map(p => p.ruta), ["/api/base/parar"]);
  cambiarPestana("ordenes");
  lienzo.listeners.pointerdown(evento);
  lienzo.listeners.pointerup({ ...evento, clientX: evento.clientX + 5 });
  assert.strictEqual(peticiones[1].ruta, "/api/base/ir");
  console.log("JS_OK");
}
"""

ESCENARIO_SEGUIR_ROBOT_JS = """
const lienzo = elementos.lienzoTripode;
Object.assign(lienzo, { width: 1920, height: 1080 });
let marco = { left: 0, top: 0, width: 960, height: 540 };
lienzo.parentElement = { getBoundingClientRect: () => marco };
enviarSesion({ fase: "listo" }, { disponible: true, malla_vigente: true, videos: [] });
cambiarPestana("ordenes");
function enviarViaje(activo, robot_pixel = null) {
  const navegacion = { activo, destino: "G11", casilla: "G11", robot_pixel };
  wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado: { ...estadoBase, fase: "listo" }, navegacion }) });
}
const zoom = () => Object.values(aplicacion.zoomTripode).map(valor => Math.round(valor * 1000) / 1000 + 0);
const rueda = (deltaY) => lienzo.listeners.wheel({ deltaY, clientX: 480, clientY: 270, preventDefault() {} });

enviarViaje(false, [960, 540]);
assert.deepStrictEqual(zoom(), [1, 0, 0]);
enviarViaje(true);
assert.deepStrictEqual(zoom(), [1, 0, 0]);
enviarViaje(true, [960, 540]);
assert.deepStrictEqual(zoom(), [2.5, -0.75, -0.75]);
assert.ok(lienzo.classList.contains("zoom-suave") && elementos.resaltesTripode.classList.contains("zoom-suave"));
enviarViaje(true, [1152, 540]);
assert.deepStrictEqual(zoom(), [2.5, -1, -0.75]);
enviarViaje(true);
assert.deepStrictEqual(zoom(), [2.5, -1, -0.75]);
enviarViaje(true, [0, 1080]);
assert.deepStrictEqual(zoom(), [2.5, 0, -1.5]);
marco = { ...marco, height: 1080 };
enviarViaje(true, [960, 1080]);
assert.deepStrictEqual(zoom(), [2.5, -0.75, -1.375]);

enviarViaje(false, [960, 1080]);
assert.deepStrictEqual(zoom(), [1, 0, 0]);
casillaEnCursor = () => "D4";
const clic = { button: 0, pointerId: 1, clientX: 5, clientY: 5 };
lienzo.listeners.pointerdown(clic);
assert.strictEqual(aplicacion.inicioClic, null);
tiempoActual += ESPERA_CLIC_TRAS_ALEJAR_MS;
lienzo.listeners.pointerdown(clic);
assert.strictEqual(aplicacion.inicioClic.casilla, "D4");
aplicacion.inicioClic = null;

enviarViaje(true, [960, 540]);
rueda(-100);
const elegido = zoom();
assert.ok(!lienzo.classList.contains("zoom-suave"));
enviarViaje(true, [100, 100]);
enviarViaje(false, [100, 100]);
assert.deepStrictEqual(zoom(), elegido);
enviarViaje(true, [960, 540]);
assert.strictEqual(zoom()[0], 2.5);
enviarViaje(false);

enviarViaje(true);
lienzo.listeners.pointermove({ buttons: 1, movementX: 0, movementY: 0, clientX: 480, clientY: 270 });
enviarViaje(true, [960, 540]);
assert.deepStrictEqual(zoom(), [1, 0, 0]);
enviarViaje(false);

aplicarZoomTripode(3, -1, -1);
enviarViaje(false, [960, 540]);
aplicacion.salidaPendiente = { cancelada: false, casilla: "L6" };
actualizarViaje();
assert.deepStrictEqual(zoom(), [3, -1, -1]);
aplicacion.salidaPendiente = null;
actualizarViaje();
assert.deepStrictEqual(zoom(), [3, -1, -1]);

aplicacion.pestanaActiva = "yolo";
enviarViaje(true, [960, 540]);
enviarViaje(false, [960, 540]);
assert.deepStrictEqual(zoom(), [3, -1, -1]);
aplicacion.pestanaActiva = "ordenes";

const padre = lienzo.parentElement;
lienzo.parentElement = null;
enviarViaje(true, [960, 540]);
assert.ok(elementos.estadoViaje.textContent.includes("G11"));
lienzo.parentElement = padre;
enviarViaje(true, [960, 540]);
assert.strictEqual(zoom()[0], 2.5);
wsControl.onclose({ code: 1006 });
assert.deepStrictEqual(zoom(), [1, 0, 0]);
assert.ok(elementos.capaDesconexion.classList.contains("visible"));
console.log("JS_OK");
"""

UTILES_BRAZO_JS = """
const gestoNuevo = { aprendido: false, ensenando: false, moviendo: false, segundos: 0, mensaje: "" };
const gestoAprendido = { ...gestoNuevo, aprendido: true };
const gestoEnMarcha = { ...gestoAprendido, moviendo: true };
const boton = (nombre) => elementosPorId["boton-" + nombre + "-gesto"];

let reloj = 0;
performance.now = () => reloj;

function informar(brazo, { modo = "leader", fase = "listo", navegacion = { activo: false } } = {}) {
  const estado = { ...estadoBase, fase, brazo: modo };
  const paquete = { tipo: "estado", estado, version_base: 8, navegacion, brazo };
  wsControl.onmessage({ data: JSON.stringify(paquete) });
}

let focosSoltados = 0;
function clic(nombre) {
  if (boton(nombre).disabled || boton(nombre).hidden) return;
  const currentTarget = { blur() { focosSoltados += 1; } };
  boton(nombre).listeners.click({ currentTarget });
}

function informarYEsperar(...estado) {
  informar(...estado);
  reloj += 500;
  informar(...estado);
}

async function responder(ok, cuerpo) {
  resolversFetch.shift().resolve({ ok, json: async () => cuerpo });
  await vaciarMicrotareas();
}

const rutas = () => peticiones.splice(0).map((peticion) => peticion.ruta);

enviarSesion({ fase: "listo" });
activarAdmin();
cambiarPestana("ordenes");
"""

ESCENARIO_MODELO_JS = """
const bloque = elementosPorId["bloque-agarre"];
const estado = elementosPorId["estado-agarre"];
const pi = elementosPorId["modelo-pi05"];
const jepa = elementosPorId["modelo-vla_jepa"];
const listo = { ...gestoNuevo, agarre: { modelo: "pi05", motivo: null } };
informar(gestoNuevo);
assert.ok(bloque.hidden);
informar(listo);
assert.ok(!bloque.hidden && !jepa.disabled);
assert.strictEqual(pi.getAttribute("aria-pressed"), "true");
assert.strictEqual(estado.textContent, "Lista");
informar(listo, { modo: "autonomo" });
assert.ok(pi.disabled && jepa.disabled);
informar(listo, { navegacion: { activo: true, destino: "G11" } });
assert.ok(pi.disabled && jepa.disabled);
informar({ ...gestoNuevo, agarre: { modelo: "vla_jepa", motivo: "No responde." } });
assert.strictEqual(jepa.getAttribute("aria-pressed"), "true");
assert.strictEqual(pi.getAttribute("aria-pressed"), "false");
assert.strictEqual(estado.textContent, "No responde.");
assert.ok(!pi.disabled);
pi.listeners.click({ currentTarget: pi });
assert.deepStrictEqual(rutas(), ["/api/brazo/modelo/pi05"]);
assert.ok(pi.disabled && jepa.disabled);
console.log("JS_OK");
"""

ESCENARIO_BRAZO_ESTADOS_JS = """
const visibles = () => [
  "pasos-gesto", "segundos-gesto", "boton-probar-gesto", "boton-ensenar-gesto",
  "boton-guardar-gesto", "boton-descartar-gesto",
].filter((id) => !elementosPorId[id].hidden).map((id) => id.replace(/^boton-|-gesto$/g, ""));
const bloque = elementosPorId["bloque-soltar"];
const estado = elementosPorId["estado-gesto"];

informar(null);
assert.strictEqual(bloque.hidden, true);
informar(gestoNuevo);
assert.strictEqual(bloque.hidden, false);
assert.deepStrictEqual(visibles(), ["pasos", "ensenar"]);
assert.ok(boton("ensenar").disabled);
assert.strictEqual(boton("ensenar").textContent, "Enseñar");
informar({ ...gestoNuevo, ensenando: true, segundos: 7.25 });
assert.deepStrictEqual(visibles(), ["segundos", "guardar", "descartar"]);
assert.strictEqual(estado.textContent, "Enseñando");
assert.strictEqual(elementosPorId["segundos-gesto"].textContent, "7,3 s");
assert.match(elementos.ordenesEstadoBase.textContent, /enseñando/);
assert.ok(elementos.botonDeposito.disabled);
informarYEsperar({ ...gestoAprendido, mensaje: "Gesto guardado." });
assert.deepStrictEqual(visibles(), ["probar", "ensenar"]);
assert.strictEqual(boton("ensenar").textContent, "Volver a enseñar");
assert.strictEqual(elementosPorId["mensaje-brazo"].textContent, "Gesto guardado.");
assert.ok(!boton("probar").disabled && !elementos.botonDeposito.disabled);
informar({ ...gestoEnMarcha, segundos: 17.6 }, { modo: "autonomo" });
reloj += 8400;
informar({ ...gestoEnMarcha, segundos: 17.6 }, { modo: "autonomo" });
assert.strictEqual(elementosPorId["segundos-gesto"].textContent, "8 s de unos 18 s");
assert.deepStrictEqual(visibles(), ["segundos"]);
assert.ok(bloque.classList.contains("en-marcha"));
assert.match(estado.textContent, /se mueve solo/);
assert.ok(!elementos.botonPararViaje.disabled && elementos.botonDeposito.disabled);
assert.match(elementos.ordenesEstadoBase.textContent, /^El brazo se está moviendo/);
informar(gestoAprendido, { navegacion: { activo: true, destino: "G11" } });
assert.ok(boton("probar").disabled && boton("ensenar").disabled);
wsControl.onclose({ code: 1006 });
assert.strictEqual(bloque.hidden, true);
console.log("JS_OK");
"""

ESCENARIO_BRAZO_ORDENES_JS = """
(async () => {
  informarYEsperar(gestoNuevo);
  clic("ensenar");
  // Con el foco puesto en el botón, Espacio lo pulsaría en vez de parar.
  assert.strictEqual(focosSoltados, 1);
  reloj += 500;
  informar(gestoNuevo);
  assert.ok(boton("ensenar").disabled);
  ordenarBrazo("/api/brazo/ensenar");
  assert.strictEqual(peticiones[0].opciones.headers["X-Cliente-Id"], "c1");
  assert.deepStrictEqual(rutas(), ["/api/brazo/ensenar"]);
  await responder(false, { error: "Pulsa P antes de enseñar." });
  assert.strictEqual(elementos.errorViaje.textContent, "Pulsa P antes de enseñar.");
  assert.strictEqual(elementos.yoloErrorAccion.textContent, "");
  informarYEsperar({ ...gestoNuevo, ensenando: true });
  clic("guardar");
  assert.ok(boton("guardar").disabled && boton("descartar").disabled);
  await responder(false, {});
  assert.match(elementos.errorViaje.textContent, /^Orden del brazo/);
  const motivo = "El gesto no abre la pinza.";
  informar({ ...gestoNuevo, ensenando: true });
  assert.ok(boton("guardar").disabled);
  reloj += 500;
  informar({ ...gestoNuevo, ensenando: true });
  clic("guardar");
  await responder(false, { error: motivo });
  informar({ ...gestoNuevo, mensaje: motivo });
  assert.strictEqual(elementos.errorViaje.textContent, motivo);
  assert.strictEqual(elementosPorId["mensaje-brazo"].textContent, "");
  informarYEsperar({ ...gestoAprendido, ensenando: true });
  clic("descartar");
  await responder(true, { aceptada: true });
  assert.strictEqual(elementos.errorViaje.textContent, "");
  informar(gestoAprendido);
  clic("probar");
  assert.ok(boton("probar").disabled && !boton("probar").hidden);
  assert.deepStrictEqual(rutas(), ["/api/brazo/guardar", "/api/brazo/guardar", "/api/brazo/descartar"]);
  informarYEsperar(gestoAprendido, { fase: "pausado" });
  clic("probar");
  assert.ok(boton("probar").disabled);
  await responder(true, { aceptada: true });
  assert.deepStrictEqual(rutas(), ["/api/brazo/soltar"]);
  assert.ok(elementosPorId["bloque-soltar"].classList.contains("en-marcha"));
  console.log("JS_OK");
})();
"""

ESCENARIO_BRAZO_PARAR_EN_VUELO_JS = """
(async () => {
  informarYEsperar(gestoAprendido);
  clic("probar");
  assert.strictEqual(JSON.parse(peticiones[0].opciones.body).version_base, 8);
  pulsarTecla("Escape");
  await responder(true, { aceptada: true });
  assert.deepStrictEqual(rutas(), ["/api/brazo/soltar", "/api/base/parar", "/api/base/parar"]);
  resolversFetch.splice(0).forEach(({ resolve }) => resolve({ ok: true, json: async () => ({ aceptada: true }) }));
  await vaciarMicrotareas();
  informarYEsperar(gestoAprendido);
  clic("probar");
  resolversFetch.shift().reject(new Error("red"));
  await vaciarMicrotareas();
  assert.match(elementos.errorViaje.textContent, /confirmar el movimiento del brazo/);
  console.log("JS_OK");
})();
"""

ESCENARIO_BRAZO_P_NO_SE_PIERDE_JS = """
(async () => {
  informar(gestoAprendido, { fase: "pausado" });
  pulsarTecla("KeyP");
  informarYEsperar(gestoAprendido);
  clic("probar");
  pulsarTecla("KeyP");
  assert.deepStrictEqual(rutas(), ["/api/activar", "/api/brazo/soltar", "/api/base/plegar"]);
  resolversFetch.shift();
  await responder(true, { aceptada: true });
  rutas();
  const campoOrden = { id: "voz-orden-escrita", tagName: "INPUT", blur() {} };
  for (const [campo, paradas] of [
    [elementos.campoCasilla, ["/api/base/plegar"]],
    [campoOrden, []],
  ]) {
    document.activeElement = campo;
    informar(gestoEnMarcha, { modo: "autonomo" });
    pulsarTecla("KeyP", { repeat: true });
    assert.deepStrictEqual(rutas(), []);
    pulsarTecla("KeyP");
    assert.deepStrictEqual(rutas(), paradas);
    informar(null, { modo: "autonomo" });
    pulsarTecla("KeyP");
    assert.deepStrictEqual(rutas(), paradas);
    informar(gestoAprendido);
    pulsarTecla("KeyP");
    assert.deepStrictEqual(rutas(), []);
  }
  console.log("JS_OK");
})();
"""

ESCENARIO_ESCAPE_PAUSA_JS = """
informar(gestoAprendido);
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/base/parar", "/api/pausar"]);
informar(gestoAprendido, { fase: "pausado" });
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
informar(gestoAprendido, { modo: "sostenido" });
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
informar(gestoAprendido);
cambiarPestana("agarre");
rutas();
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/pausar"]);
document.activeElement = elementos.campoLugar;
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/pausar"]);
document.activeElement = null;
informar(gestoAprendido, { fase: "pausado" });
pulsarTecla("KeyP");
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/activar", "/api/pausar"]);
informar(gestoAprendido);
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/pausar"]);
informar(gestoAprendido, { fase: "grabando" });
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), []);
console.log("JS_OK");
"""

ESCENARIO_BRAZO_CORTES_JS = """
informar(gestoEnMarcha, { modo: "autonomo" });
for (const [tecla, ruta] of [
  ["Escape", "/api/base/parar"],
  ["Space", "/api/base/plegar"],
  ["KeyP", "/api/base/plegar"],
  ["KeyW", "/api/base/parar"],
]) {
  pulsarTecla(tecla);
  assert.deepStrictEqual(rutas(), [ruta], tecla);
  listeners["win:keyup"]({ code: tecla });
}
elementos.botonPararViaje.listeners.click({});
assert.deepStrictEqual(rutas(), ["/api/base/plegar"]);
botonesBase[0].listeners.pointerdown({ isPrimary: true, button: 0, preventDefault() {} });
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
let sueltaElCampo = false;
document.activeElement = {
  id: "voz-orden-escrita", tagName: "INPUT", blur() { sueltaElCampo = true; },
};
pulsarTecla("Space");
pulsarTecla("KeyP");
assert.deepStrictEqual(rutas(), []);
assert.ok(!sueltaElCampo);
pulsarTecla("Escape");
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
assert.ok(sueltaElCampo);
document.activeElement = null;
document.hidden = true;
listeners["doc:visibilitychange"]();
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
document.hidden = false;
listeners["win:pagehide"]();
assert.strictEqual(peticiones[0].opciones.keepalive, true);
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
cambiarPestana("agarre");
assert.deepStrictEqual(rutas(), ["/api/base/parar"]);
console.log("JS_OK");
"""

ESCENARIO_BRAZO_SOSTENIDO_JS = """
(async () => {
  informarYEsperar(gestoAprendido, { modo: "sostenido" });
  assert.ok(elementos.botonPrincipal.disabled);
  alternarEmpezarTerminar();
  assert.deepStrictEqual(rutas(), []);
  assert.match(elementos.avisoErrorAccion.textContent, /Pulsa P para recuperar el leader/);
  assert.ok(elementos.ordenesEstadoBase.textContent.includes("El leader no manda (P lo recupera)"));
  assert.match(elementos.faseTitulo.textContent, /El leader no manda/);
  assert.strictEqual(elementos.textoBotonPausa.textContent, "Activar seguimiento");
  assert.ok(elementos.avisoPostura.classList.contains("visible"));
  assert.ok(!elementos.botonDeposito.disabled && !boton("probar").disabled);
  document.activeElement = elementos.campoCasilla;
  pulsarTecla("KeyP");
  document.activeElement = null;
  pulsarTecla("KeyP", { repeat: true });
  assert.deepStrictEqual(rutas(), []);
  pulsarTecla("KeyP");
  assert.deepStrictEqual(rutas(), ["/api/activar"]);
  await responder(false, { error: "Acerca elbow_flex." });
  assert.strictEqual(elementos.errorViaje.textContent, "Acerca elbow_flex.");
  const enEspera = { ...gestoAprendido, mensaje: "El brazo mantiene la postura. Puedes dar otra orden." };
  informar(enEspera, { modo: "sostenido" });
  assert.strictEqual(elementosPorId["mensaje-brazo"].textContent, enEspera.mensaje);
  informar(enEspera, { modo: "sostenido", navegacion: { activo: true, destino: "G11" } });
  assert.strictEqual(elementosPorId["mensaje-brazo"].textContent, "");
  assert.ok(elementos.ordenesEstadoBase.textContent.includes("El leader no manda · "));
  pulsarTecla("KeyP");
  assert.deepStrictEqual(rutas(), ["/api/base/parar", "/api/pausar"]);
  await responder(true, { aceptada: true });
  await responder(true, { aceptada: true });
  informar(gestoAprendido, { modo: "sostenido", fase: "pausado" });
  assert.match(elementos.faseTitulo.textContent, /EN PAUSA/);
  pulsarTecla("KeyP");
  assert.deepStrictEqual(rutas(), ["/api/activar"]);
  await responder(true, { aceptada: true });
  informar(gestoAprendido);
  assert.ok(!elementos.botonPrincipal.disabled);
  assert.match(elementos.ordenesEstadoBase.textContent, /Seguimiento activo/);
  pulsarTecla("KeyP");
  assert.deepStrictEqual(rutas(), ["/api/pausar"]);
  console.log("JS_OK");
})();
"""

ESCENARIO_RECOGIDA_JS = """
const linea = (recogida) => {
  informar(null, { navegacion: { activo: Boolean(recogida), destino: "G9", mensaje: "recto", recogida } });
  return elementosPorId["progreso-recogida"].textContent;
};
const paso = { hechas: 1, total: 3, pieza: "2x4 morada", casilla: "G9", fase: "llevando" };
assert.strictEqual(linea(paso), "Pieza 2 de 3 · 2x4 morada en G9 · llevándola a la caja");
assert.match(elementos.estadoViaje.textContent, /recto/);
assert.strictEqual(linea({ ...paso, total: null, fase: "yendo" }), "Pieza 2 · 2x4 morada en G9 · yendo hacia ella");
assert.strictEqual(linea({ ...paso, fase: "cogiendo" }), "Pieza 2 de 3 · 2x4 morada en G9 · delante de ella");
assert.strictEqual(linea({ ...paso, hechas: 3, fase: "soltando" }), "Pieza 3 de 3 · 2x4 morada en G9 · soltándola en la caja");
assert.strictEqual(linea({ ...paso, pieza: null, casilla: null, fase: "yendo" }), "Pieza 2 de 3 · buscándola");
assert.strictEqual(linea(null), "");
console.log("JS_OK");
"""

ESCENARIO_ORDENES_ARUCO_DEFORMADO_JS = """
const baseYolo = {
  disponible: true,
  error: null,
  malla_vigente: true,
  malla: { estado: "vigente", referencias: 4, mensaje: null },
  aruco_robot_deformado: false,
  aruco_robot_movido: false,
  grabando: false,
  actual: null,
  videos: [],
};
enviarSesion({ fase: "listo" }, baseYolo);
cambiarPestana("ordenes");
assert.strictEqual(elementosPorId["vista-tripode"].classList.contains("oculta"), false);
assert.strictEqual(elementosPorId["yolo-aviso"].textContent, "Malla OK");
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("aviso-yolo-ok"), true);

enviarEstado({ fase: "listo" }, { ...baseYolo, aruco_robot_deformado: true });
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("visible"), true);
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("aviso-yolo-alerta"), true);
assert.strictEqual(
  elementosPorId["yolo-aviso"].textContent,
  "El ArUco del robot está torcido y el rumbo puede fallar."
);
assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, false);

enviarEstado({ fase: "listo" }, { ...baseYolo, aruco_robot_deformado: false });
assert.strictEqual(elementosPorId["yolo-aviso"].textContent, "Malla OK");
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("aviso-yolo-ok"), true);
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("aviso-yolo-alerta"), false);

enviarEstado({ fase: "listo" }, { ...baseYolo, aruco_robot_movido: true });
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("visible"), true);
assert.strictEqual(elementosPorId["yolo-aviso"].classList.contains("aviso-yolo-alerta"), true);
assert.strictEqual(
  elementosPorId["yolo-aviso"].textContent,
  "El ArUco del robot se ha movido: hay que volver a medirlo."
);

enviarEstado({ fase: "listo" }, { ...baseYolo, aruco_robot_movido: false });
assert.strictEqual(elementosPorId["yolo-aviso"].textContent, "Malla OK");

enviarEstado({ fase: "listo" }, {
  ...baseYolo,
  malla_vigente: false,
  malla: { estado: "faltan_arucos", referencias: 1, mensaje: null },
  aruco_robot_deformado: true,
  aruco_robot_movido: true,
});
assert.strictEqual(
  elementosPorId["yolo-aviso"].textContent,
  "Faltan ArUcos del suelo (se ven 1 de 4)"
);
console.log("JS_OK");
"""


# --- Internas ---


def _escenario_casillas(prueba):
    calculada = _malla_real()
    geometria = {
        "version_malla": "inicial",
        "casillas": malla_vista.casillas_proyectadas(calculada),
    }
    posiciones = {}
    for nombre, limites in {
        "A1": (0, 0, 10, 10),
        "G11": (60, 100, 70, 110),
        "M7": (120, 60, 133, 70),
        "M13": (120, 120, 133, 131),
    }.items():
        izquierda, cerca, derecha, lejos = limites
        x, y = malla_vista.centro_casilla(calculada, nombre)
        margen = 0.1
        puntos = [
            (x, y, 0),
            (izquierda + margen, y, 0),
            (derecha - margen, y, 0),
            (x, cerca + margen, 0),
            (x, lejos - margen, 0),
        ]
        posiciones[nombre] = calculada.a_pixel(puntos).tolist()
    escenario = ESCENARIO_CASILLAS_JS.replace("__GEOMETRIA__", json.dumps(geometria))
    return escenario.replace("__POSICIONES__", json.dumps(posiciones)) + prueba + "();"


def _extraer_script_panel() -> str:
    html = RUTA_PANEL_HTML.read_text(encoding="utf-8")
    coincidencia = re.search(r'<script type="module">(.*)</script>', html, re.DOTALL)
    if not coincidencia:
        raise AssertionError(
            "No se encontró el bloque <script> en grabacion_panel.html"
        )
    return coincidencia.group(1)


def _ejecutar_prueba_js(caso_js: str) -> subprocess.CompletedProcess[str]:
    montaje = "\nwindow.montarBrazo = montarBrazo;\n"
    codigo_brazo = RUTA_BRAZO_JS.read_text(encoding="utf-8") + montaje
    codigo_panel = codigo_brazo + _extraer_script_panel()
    guion = PREAMBULO_DOM_JS.replace("__CODIGO_PANEL__", codigo_panel) + "\n" + caso_js
    return subprocess.run(
        ["node"],
        input=guion,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_NODE_SEGUNDOS,
        check=False,
    )


# --- Pruebas ---


class ArchivosDePantallaTest(unittest.TestCase):
    def test_cada_archivo_de_la_pantalla_tiene_sus_propios_nombres(self) -> None:
        # Sin esto comparten nombres: el último que se carga pisa a los demás.
        html = RUTA_PANEL_HTML.read_text(encoding="utf-8")
        etiquetas = re.findall(r"<script\b[^>]*>", html)
        self.assertGreater(len(etiquetas), 1)
        for etiqueta in etiquetas:
            self.assertIn('type="module"', etiqueta)


class GrabacionPanelFichasTest(unittest.TestCase):
    def _assert_js_ok(self, caso_js: str) -> None:
        if shutil.which("node") is None:
            self.skipTest("Node no está disponible en el sistema")
        resultado = _ejecutar_prueba_js(caso_js)
        self.assertEqual(
            resultado.returncode,
            0,
            msg=f"Fallo JS:\nSTDOUT:\n{resultado.stdout}\nSTDERR:\n{resultado.stderr}",
        )
        self.assertIn("JS_OK", resultado.stdout)

    def test_ficha_bloqueada_mientras_empezar_pendiente_y_desbloqueo_al_rechazar(
        self,
    ) -> None:
        self._assert_js_ok(ESCENARIO_BLOQUEO_Y_RECHAZO_JS)

    def test_doble_espacio_entre_http_200_y_grabando_no_reenvia_ni_desbloquea(
        self,
    ) -> None:
        self._assert_js_ok(ESCENARIO_DOBLE_ESPACIO_TRAS_OK_JS)

    def test_recarga_en_demo_activa_usa_ficha_activa_y_la_mantiene_tras_guardar(
        self,
    ) -> None:
        self._assert_js_ok(ESCENARIO_RECARGA_FICHA_ACTIVA_JS)

    def test_ultima_ficha_invalida_no_se_preselecciona_ni_permite_empezar(self) -> None:
        self._assert_js_ok(ESCENARIO_ULTIMA_FICHA_INVALIDA_JS)

    def test_barra_progreso_limita_ocho_por_pieza_y_solo_cuenta_nueve_reales(
        self,
    ) -> None:
        self._assert_js_ok(ESCENARIO_BARRA_Y_SUBTOTAL_PROGRESO_JS)

    def test_cambio_entre_agarre_y_yolo_con_websocket_tripode(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_PESTANAS_Y_WS_TRIPODE_JS)

    def test_yolo_reconexion_manual_cancela_temporizador_pendiente(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_RECONEXION_MANUAL_CANCELA_TEMPORIZADOR_JS)

    def test_yolo_estados_repetidos_no_aceleran_reintento_tripode(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_ESTADOS_REPETIDOS_NO_ACELERAN_REINTENTO_JS)

    def test_yolo_grabar_parar_200_bloquea_selectores_y_actualiza_lista(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_GRABAR_PARAR_Y_SELECTORES_JS)

    def test_yolo_errores_409_y_503_muestran_aviso_y_no_bloquean(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_ERRORES_HTTP_JS)

    def test_yolo_avisos_null_no_disponible_y_malla_no_vigente(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_AVISOS_ESTADO_JS)

    def test_yolo_zoom_fija_el_cursor_y_no_sale_de_la_imagen(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_ZOOM_JS)

    def test_tripode_compartido_entre_yolo_y_ordenes(self):
        html = RUTA_PANEL_HTML.read_text(encoding="utf-8")
        self.assertEqual(html.count('id="lienzo-tripode"'), 1)
        self._assert_js_ok(ESCENARIO_TRIPODE_COMPARTIDO_JS)

    def test_clic_centro_y_bordes_con_zoom_y_bandas(self):
        self._assert_js_ok(_escenario_casillas("probarGeometria"))

    def test_clic_bloqueado_y_cambio_malla(self):
        self._assert_js_ok(_escenario_casillas("probarBloqueos"))

    def test_interrumpir_clic_y_descartar_imagen_de_socket_cerrado(self):
        self._assert_js_ok(_escenario_casillas("probarInterrupciones"))

    def test_yolo_reserva_sitio_para_los_botones_de_grabar(self):
        html = RUTA_PANEL_HTML.read_text(encoding="utf-8")
        self.assertIn(".vista-tripode > * { flex: none; }", html)

    def test_zoom_sigue_al_robot_y_vuelve_al_llegar(self):
        self._assert_js_ok(ESCENARIO_SEGUIR_ROBOT_JS)

    def test_arrastre_doble_clic_y_yolo(self):
        self._assert_js_ok(_escenario_casillas("probarGestos"))

    def test_ordenes_ir_campo_y_paradas(self):
        self._assert_js_ok(ESCENARIO_NAVEGACION_JS)

    def test_ordenes_velocidad(self):
        self._assert_js_ok(ESCENARIO_VELOCIDAD_JS)

    def test_ordenes_girar(self):
        self._assert_js_ok(ESCENARIO_GIRAR_JS)

    def test_ordenes_casilla_invertida(self):
        self._assert_js_ok(ESCENARIO_NAVEGACION_JS.replace(" g11 ", " 11g "))

    def test_deposito_sin_casilla_y_estado_del_tramo(self):
        self.assertIn(
            'id="boton-deposito"', RUTA_PANEL_HTML.read_text(encoding="utf-8")
        )
        self._assert_js_ok(ESCENARIO_DEPOSITO_JS)

    def test_tecla_y_boton_paran_incluso_si_no_se_permite_mover(self):
        for caso in ("front", "wrist", "pausa", "modificador", "normal"):
            with self.subTest(caso=caso):
                self._assert_js_ok(ESCENARIO_PARADA_MANUAL_JS.replace("__CASO__", caso))

    def test_escape_frena_la_base_aunque_la_tecla_siga_pulsada(self):
        self._assert_js_ok(ESCENARIO_PARADA_CON_TECLA_PULSADA_JS)

    def test_parar_conectado_aunque_no_se_vea_un_viaje(self):
        self._assert_js_ok(ESCENARIO_PARADA_SIN_VIAJE_VISIBLE_JS)

    def test_parada_sin_confirmacion_cierra_el_control(self):
        respuestas = (
            'peticion.reject(new Error("red"));',
            "peticion.resolve({ok: false, json: async () => ({})});",
            "peticion.resolve({ok: true, json: async () => ({aceptada: false})});",
            "peticion.resolve({ok: true, json: async () => ({})});",
        )
        for respuesta in respuestas:
            with self.subTest(respuesta=respuesta):
                self._assert_js_ok(
                    ESCENARIO_FALLO_PARADA_JS.replace("__RESPUESTA__", respuesta)
                )

    def test_parada_sin_respuesta_cierra_el_control_al_vencer_el_plazo(self):
        self._assert_js_ok(ESCENARIO_PARADA_SIN_RESPUESTA_JS)

    def test_fallo_de_parada_tardio_no_cierra_la_sesion_nueva(self):
        self._assert_js_ok(ESCENARIO_PARADA_TARDIA_JS)

    def test_pagehide_envia_parada_persistente(self):
        self._assert_js_ok(ESCENARIO_PAGEHIDE_JS)

    def test_la_pantalla_no_se_apaga_durante_un_viaje(self):
        self._assert_js_ok(ESCENARIO_PANTALLA_JS)

    def test_rechazo_sin_detalle_informa_de_la_base(self):
        self._assert_js_ok(ESCENARIO_ERROR_BASE_JS)

    def test_ordenes_rechazo_y_parada_con_salida_pendiente(self):
        self._assert_js_ok(ESCENARIO_PARADA_PENDIENTE_JS)

    def test_yolo_ignora_espacio_y_mantiene_wasd_en_listo(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_TECLADO_ESPACIO_Y_WASD_JS)

    def test_configuracion_y_teclado_en_campo_voz_y_resalte(self) -> None:
        escenario = """
        enviarSesion({ fase: "listo" }, { disponible: true, malla_vigente: true, grabando: false, videos: [] });
        cambiarPestana("configuracion");
        assert.strictEqual(elementosPorId["vista-tripode"].classList.contains("oculta"), true);
        const enviadosAntes = wsControl.enviados.length;
        pulsarTecla("KeyW");
        pulsarTecla("Space");
        assert.strictEqual(wsControl.enviados.length, enviadosAntes);

        cambiarPestana("ordenes");
        const campoVoz = crearElemento("voz-orden-escrita");
        campoVoz.tagName = "INPUT";
        document.activeElement = campoVoz;

        const peticionesAntes = peticiones.length;
        pulsarTecla("KeyW");
        assert.strictEqual(wsControl.enviados.length, enviadosAntes);

        let prevenidoSinViaje = false;
        listeners["win:keydown"]({
          code: "Space", key: " ", repeat: false,
          ctrlKey: false, altKey: false, metaKey: false, shiftKey: false,
          preventDefault() { prevenidoSinViaje = true; },
        });
        assert.strictEqual(prevenidoSinViaje, false);
        assert.strictEqual(peticiones.length, peticionesAntes);

        aplicacion.navegacion = { activo: true, destino: "G11", mensaje: "En marcha." };
        const paradasAntes = peticiones.length;
        let prevenidoConViaje = false;
        listeners["win:keydown"]({
          code: "Space", key: " ", repeat: false,
          ctrlKey: false, altKey: false, metaKey: false, shiftKey: false,
          preventDefault() { prevenidoConViaje = true; },
        });
        assert.strictEqual(prevenidoConViaje, false);
        assert.strictEqual(peticiones.length, paradasAntes);

        pulsarTecla("Escape");
        assert.strictEqual(peticiones[peticiones.length - 1].ruta, "/api/base/parar");

        aplicacion.navegacion = null;
        aplicacion.ultimoDibujoCamara.tripode = tiempoActual;
        aplicacion.geometriaTripode = {
          version_malla: 1,
          casillas: { G11: [[1, 2], [3, 4], [5, 6]] },
        };
        aplicacion.salidaPendiente = { cancelada: false, casilla: "G11" };
        pintarCasillas();
        assert.strictEqual(elementosPorId["casilla-destino"].getAttribute("points"), "1,2 3,4 5,6");
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_css_oculta_hidden_y_campo_voz_no_mayusculas(self) -> None:
        html = RUTA_PANEL_HTML.read_text(encoding="utf-8")
        self.assertIn("[hidden]", html)
        self.assertRegex(
            html,
            r"\.oculta[^{]*\[hidden\][^{]*\{[^}]*display:\s*none\s*!important;",
        )
        self.assertNotIn(".navegacion .campo-lugar", html)
        self.assertIn(".voz-fila-principal .campo-lugar", html)
        self.assertIn("text-transform: none;", html)
        self.assertIn(".voz-panel-flotante", html)
        self.assertIn('rel="icon"', html)

    def test_viaje_quita_foco_y_limpia_propuesta_en_parar_viaje_y_desconexion(
        self,
    ) -> None:
        escenario = """
        enviarSesion({ fase: "listo" }, { disponible: true, malla_vigente: true, grabando: false, videos: [] });
        cambiarPestana("ordenes");
        let limpiadas = 0;
        let anuladas = 0;
        let detenidasVoz = 0;
        let detenidasCamara = 0;
        aplicacion.panelVoz = {
          limpiarPropuesta() { limpiadas += 1; },
          anularOrden() { anuladas += 1; },
          detener() { detenidasVoz += 1; },
          recargarEstado() {},
        };
        aplicacion.panelConfiguracion = {
          detenerCamara() { detenidasCamara += 1; },
          recargar() {},
        };

        let blurCasilla = 0;
        elementosPorId["campo-casilla"].blur = () => { blurCasilla += 1; };
        document.activeElement = elementosPorId["campo-casilla"];
        irACasilla("G11");
        assert.strictEqual(blurCasilla, 1);
        assert.strictEqual(limpiadas, 1);

        pararViaje();
        assert.strictEqual(limpiadas, 2);
        document.activeElement = null;
        aplicacion.salidaPendiente = null;
        activarTeclaBase("KeyW");
        assert.strictEqual(anuladas, 1);
        alternarPausa();
        aplicacion.estado.fase = "pausado";
        activarTeclaBase("KeyW");
        alternarPausa();
        assert.strictEqual(anuladas, 4);

        wsControl.onclose({ code: 1006 });
        assert.strictEqual(detenidasVoz, 1);
        assert.strictEqual(detenidasCamara, 1);
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_fallo_o_rechazo_de_modulos_opcionales_no_bloquea_parar_ni_desconexion(
        self,
    ) -> None:
        escenario = """
        let rechazosNoCapturados = 0;
        process.on("unhandledRejection", () => { rechazosNoCapturados += 1; });

        const ordenEventos = [];
        const fetchOriginal = global.fetch;
        global.fetch = (ruta, opciones) => {
          ordenEventos.push("fetch:" + ruta);
          return fetchOriginal(ruta, opciones);
        };

        aplicacion.panelVoz = {
          limpiarPropuesta() {
            ordenEventos.push("limpiarPropuesta");
            throw new Error("fallo voz");
          },
          detener() {
            throw new Error("fallo detener voz");
          },
          recargarEstado() {
            return Promise.reject(new Error("rechazo recargarEstado"));
          },
        };
        aplicacion.panelConfiguracion = {
          detenerCamara() {
            throw new Error("fallo detenerCamara");
          },
          recargar() {
            return Promise.reject(new Error("rechazo recargar"));
          },
        };

        enviarSesion({ fase: "listo" }, { disponible: true, malla_vigente: true, grabando: false, videos: [] });
        cambiarPestana("ordenes");
        ordenEventos.length = 0;

        pararViaje();
        assert.strictEqual(ordenEventos[0], "fetch:/api/base/parar");
        assert.strictEqual(ordenEventos[1], "limpiarPropuesta");

        ordenEventos.length = 0;
        irACasilla("G11");
        assert.strictEqual(ordenEventos[0], "fetch:/api/base/ir");
        assert.strictEqual(ordenEventos[1], "limpiarPropuesta");

        cambiarPestana("configuracion");
        assert.strictEqual(aplicacion.pestanaActiva, "configuracion");

        aplicacion.teclasBaseActivas.add("KeyW");
        wsControl.onclose({ code: 1006 });
        assert.strictEqual(aplicacion.teclasBaseActivas.size, 0);
        assert.notStrictEqual(aplicacion.temporizadorReconexionControl, null);

        aplicacion.panelVoz = {};
        aplicacion.panelConfiguracion = {};
        enviarSesion({ fase: "listo" });
        cambiarPestana("ordenes");
        const peticionesAntes = peticiones.length;
        pararViaje();
        assert.strictEqual(peticiones[peticionesAntes].ruta, "/api/base/parar");

        setTimeout(() => {
          assert.strictEqual(rechazosNoCapturados, 0);
          console.log("JS_OK");
        }, 0);
        dispararTemporizadores();
        """
        self._assert_js_ok(escenario)

    def test_reconectar_avisa_en_cualquier_pestana_y_solo_al_pulsar(self) -> None:
        escenario = """
        const aviso = elementosPorId["aviso-reconexion"];
        const boton = elementosPorId["boton-reconectar"];
        enviarSesion({ fase: "pausado" });
        assert.strictEqual(aviso.classList.contains("visible"), false);
        const caido = { disponible: true, en_curso: false, mensaje: "Revisa el cable." };
        enviarEstado({ fase: "pausado", reconexion: caido });
        assert.strictEqual(aviso.classList.contains("visible"), true);
        assert.strictEqual(elementosPorId["texto-reconexion"].textContent, "Revisa el cable.");
        assert.strictEqual(boton.disabled, false);
        assert.strictEqual(peticiones.length, 0);
        boton.listeners.click({ currentTarget: { blur() {} } });
        assert.strictEqual(peticiones[0].ruta, "/api/reconectar");
        const enCurso = { disponible: false, en_curso: true, mensaje: "Reconectando…" };
        enviarEstado({ fase: "pausado", reconexion: enCurso });
        assert.strictEqual(boton.disabled, true);
        enviarEstado({ fase: "pausado", reconexion: { disponible: false, mensaje: "" } });
        assert.strictEqual(aviso.classList.contains("visible"), false);
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_selector_agarre_oculto_listo_o_sin_servidor(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_MODELO_JS)

    def test_brazo_ensena_lo_que_toca_en_cada_estado(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_BRAZO_ESTADOS_JS)

    def test_brazo_ordenes_errores_y_doble_clic(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_BRAZO_ORDENES_JS)

    def test_parar_antes_de_que_se_acepte_el_gesto(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_BRAZO_PARAR_EN_VUELO_JS)

    def test_p_corta_el_gesto_con_otra_accion_en_curso_o_escribiendo(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_BRAZO_P_NO_SE_PIERDE_JS)

    def test_todo_lo_que_para_la_base_corta_el_gesto(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_BRAZO_CORTES_JS)

    def test_escape_pausa_el_brazo_si_nada_se_mueve_solo(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_ESCAPE_PAUSA_JS)

    def test_brazo_sostenido_dice_que_p_recupera_el_leader(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_BRAZO_SOSTENIDO_JS)

    def test_progreso_de_recoger(self):
        self._assert_js_ok(UTILES_BRAZO_JS + ESCENARIO_RECOGIDA_JS)

    def test_ordenes_avisa_aruco_robot_deformado_y_desaparece(self):
        self._assert_js_ok(ESCENARIO_ORDENES_ARUCO_DEFORMADO_JS)

    def test_salir_de_admin_con_avisos_pendientes(self):
        escenario = """
        enviarSesion({ fase: "pausado" }, null, { activo: true });
        const aviso = "El leader no responde. Sujeta el brazo y aparta las manos.";
        const estado = { ...estadoBase, fase: "pausado", necesita_reposo: true,
          reconexion: { disponible: true, mensaje: aviso } };
        const brazo = { mensaje: "Enséñame el gesto con el leader." };
        const navegacion = { activo: false, mensaje: "Pulsa P y pliégalo con el leader." };
        wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado, brazo, navegacion }) });
        assert.ok(!elementos.botonReposo.hidden);
        assert.strictEqual(elementos.textoReconexion.textContent, aviso);
        mostrarErrorViaje(navegacion.mensaje);
        aplicarModoAdmin({ activo: false });
        assert.strictEqual(elementos.textoReconexion.textContent, "Sujeta el brazo y aparta las manos.");
        for (const id of ["mensaje-brazo", "error-viaje", "estado-viaje", "ordenes-estado-base"]) {
          assert.doesNotMatch(elementosPorId[id].textContent, /leader|seguimiento|pulsa p\\b/i);
        }
        assert.ok(!elementos.botonReposo.hidden);
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_aviso_reposo_visible_en_ambos_modos(self):
        escenario = """
        enviarSesion({ fase: "pausado" });
        const aviso = "Antes de llevar a reposo, comprueba que el brazo no toque el suelo ni choque al plegarse. Si se engancha, pulsa Parar o Escape.";
        for (const activo of [true, false]) {
          aplicarModoAdmin({ activo });
          enviarEstado({ fase: "pausado", necesita_reposo: true });
          assert.ok(!elementos.botonReposo.hidden);
          assert.ok(elementos.ordenesEstadoBase.textContent.includes(aviso));
          enviarEstado({ fase: "pausado", necesita_reposo: false });
          assert.ok(!elementos.ordenesEstadoBase.textContent.includes(aviso));
        }
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_aviso_desplegado_pendiente_al_salir_de_admin(self):
        escenario = """
        enviarSesion({ fase: "pausado" }, null, { activo: true });
        const estado = { ...estadoBase, fase: "pausado", necesita_reposo: true };
        const brazo = { mensaje: "El brazo está desplegado. Pulsa P y pliégalo con el leader." };
        wsControl.onmessage({ data: JSON.stringify({ tipo: "estado", estado, brazo }) });
        const mensaje = elementosPorId["mensaje-brazo"];
        assert.strictEqual(mensaje.textContent, brazo.mensaje);
        aplicarModoAdmin({ activo: false });
        assert.match(mensaje.textContent, /Llevar a reposo/);
        assert.doesNotMatch(mensaje.textContent, /administrador|leader|pulsa p\\b/i);
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_reposo_solo_desplegado_y_paradas(self):
        escenario = """
        enviarSesion({ fase: "pausado" }, null, { activo: false });
        const reposo = elementos.botonReposo;
        assert.ok(reposo.hidden);
        enviarEstado({ fase: "listo", brazo: "sostenido" });
        assert.doesNotMatch(elementos.ordenesEstadoBase.textContent, /leader|seguimiento|pulsa p\\b/i);
        const fuera = { fase: "pausado", necesita_reposo: true };
        enviarEstado({ ...fuera, reconexion: { en_curso: true } });
        assert.ok(reposo.disabled);
        enviarEstado(fuera);
        assert.ok(!reposo.hidden && !reposo.disabled);
        assert.deepStrictEqual(peticiones, []);
        reposo.listeners.click();
        assert.ok(reposo.hidden);
        assert.strictEqual(peticiones[0].ruta, "/api/brazo/reposo");
        assert.deepStrictEqual(JSON.parse(peticiones.shift().opciones.body), { version_base: 7 });
        pulsarTecla("Escape");
        elementos.botonPararViaje.listeners.click();
        document.hidden = true;
        listeners["doc:visibilitychange"]();
        document.hidden = false;
        cambiarPestana("configuracion");
        assert.deepStrictEqual(peticiones.map(peticion => peticion.ruta),
          Array(4).fill("/api/base/parar"));
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_dos_caras_usuario_y_admin_sin_recargar(self):
        escenario = """
        assert.strictEqual(aplicacion.pestanaActiva, "ordenes");
        assert.strictEqual(elementosPorId["pestana-agarre"].hidden, true);
        assert.strictEqual(elementosPorId["pestana-yolo"].hidden, true);
        assert.strictEqual(elementosPorId["vista-ordenes"].classList.contains("oculta"), false);
        assert.strictEqual(elementosPorId["vista-agarre"].classList.contains("oculta"), true);

        const brazoConAgarre = {
          agarre: { modelo: "pi05", motivo: null },
          aprendido: true,
          ensenando: false,
          moviendo: false,
          segundos: 0,
          mensaje: "El brazo mantiene la postura.",
        };
        enviarSesion({ fase: "listo", brazo: "sostenido" }, null, { activo: false, pin_creado: false });
        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "estado",
            estado: { ...estadoBase, fase: "listo", brazo: "sostenido" },
            version_base: 7,
            brazo: brazoConAgarre,
            navegacion: { activo: false },
            admin: { activo: false, pin_creado: false },
          }),
        });
        assert.strictEqual(elementosPorId["bloque-agarre"].hidden, true);
        assert.strictEqual(elementosPorId["bloque-soltar"].hidden, true);
        assert.strictEqual(elementosPorId["mensaje-brazo"].textContent, brazoConAgarre.mensaje);

        cambiarPestana("agarre");
        cambiarPestana("yolo");
        assert.strictEqual(aplicacion.pestanaActiva, "ordenes");

        pulsarTecla("KeyP");
        assert.strictEqual(peticiones.length, 1);
        assert.strictEqual(peticiones[0].ruta, "/api/activar");
        peticiones.length = 0;

        cambiarPestana("configuracion");
        assert.strictEqual(aplicacion.pestanaActiva, "configuracion");
        peticiones.length = 0;

        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "estado",
            estado: { ...estadoBase, fase: "listo" },
            version_base: 7,
            brazo: brazoConAgarre,
            navegacion: { activo: false },
            admin: { activo: true, pin_creado: true },
          }),
        });
        assert.strictEqual(elementosPorId["pestana-agarre"].hidden, false);
        assert.strictEqual(elementosPorId["pestana-yolo"].hidden, false);
        assert.strictEqual(elementosPorId["bloque-agarre"].hidden, false);
        assert.strictEqual(elementosPorId["bloque-soltar"].hidden, false);
        assert.strictEqual(peticiones.length, 0);

        aplicarModoAdmin({ activo: false, pin_creado: true });
        assert.strictEqual(aplicacion.pestanaActiva, "configuracion");
        assert.strictEqual(elementosPorId["pestana-agarre"].hidden, true);
        assert.strictEqual(elementosPorId["pestana-yolo"].hidden, true);
        assert.strictEqual(elementosPorId["bloque-agarre"].hidden, true);
        assert.strictEqual(elementosPorId["bloque-soltar"].hidden, true);
        assert.strictEqual(peticiones.length, 0);

        aplicarModoAdmin({ activo: true, pin_creado: true });
        cambiarPestana("agarre");
        assert.strictEqual(aplicacion.pestanaActiva, "agarre");
        peticiones.length = 0;

        aplicarModoAdmin({ activo: false, pin_creado: true });
        assert.strictEqual(aplicacion.pestanaActiva, "ordenes");
        assert.strictEqual(peticiones.length, 0);
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_pasar_a_configuracion_para_viaje_y_escape_en_configuracion_para_con_foco(
        self,
    ):
        escenario = """
        enviarSesion({ fase: "listo" });
        aplicacion.navegacion = { activo: true, destino: "G11" };
        cambiarPestana("configuracion");
        assert.strictEqual(aplicacion.pestanaActiva, "configuracion");
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/base/parar"]);
        peticiones.length = 0;

        for (const idCampo of ["admin-pin", "ia-nombre"]) {
          let desenfocado = 0;
          const campo = {
            id: idCampo,
            tagName: "INPUT",
            blur() { desenfocado += 1; document.activeElement = null; },
          };

          document.activeElement = campo;
          aplicacion.navegacion = { activo: true, destino: "G11" };
          aplicacion.brazo = null;
          pulsarTecla("Escape", { repeat: true });
          assert.strictEqual(peticiones.length, 0);

          document.activeElement = campo;
          desenfocado = 0;
          pulsarTecla("Escape");
          assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/base/parar"], idCampo + " viaje");
          assert.strictEqual(desenfocado, 1);
          peticiones.length = 0;

          document.activeElement = campo;
          aplicacion.navegacion = { activo: false };
          aplicacion.brazo = { moviendo: true };
          pulsarTecla("Escape");
          assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/base/parar"], idCampo + " gesto");
          assert.strictEqual(desenfocado, 2);
          peticiones.length = 0;

          document.activeElement = campo;
          aplicacion.brazo = { moviendo: false };
          pulsarTecla("Escape");
          assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/pausar"], idCampo + " quieto");
          assert.strictEqual(desenfocado, 3);
          peticiones.length = 0;
        }
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_brazo_oculta_vla_jepa_si_no_esta_disponible(self):
        escenario = (
            UTILES_BRAZO_JS
            + """
        const jepa = elementosPorId["modelo-vla_jepa"];
        const pi = elementosPorId["modelo-pi05"];
        informar({ ...gestoNuevo, agarre: { modelo: "pi05", motivo: null, vla_jepa: false } });
        assert.strictEqual(jepa.hidden, true);
        assert.strictEqual(jepa.disabled, true);
        assert.strictEqual(pi.hidden, undefined);
        informar({ ...gestoNuevo, agarre: { modelo: "pi05", motivo: null, vla_jepa: true } });
        assert.strictEqual(jepa.hidden, false);
        assert.strictEqual(jepa.disabled, false);
        console.log("JS_OK");
        """
        )
        self._assert_js_ok(escenario)

    def test_modelos_ocupado_bloquea_viaje_y_grabacion_pero_permite_reposo_y_escape(
        self,
    ):
        escenario = """
        enviarSesion({ fase: "listo", necesita_reposo: true }, { disponible: true, grabando: false }, { activo: true, pin_creado: true });
        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "estado",
            version_base: 7,
            estado: { ...estadoBase, fase: "listo", necesita_reposo: true },
            navegacion: { activo: false },
            yolo: { disponible: true, grabando: false },
            brazo: { agarre: { modelo: "pi05", motivo: null, vla_jepa: false }, moviendo: false, ensenando: false, aprendido: true, segundos: 0, mensaje: "" },
            admin: { activo: true, pin_creado: true },
            modelos_ocupado: "Se está descargando un modelo y satura la wifi del robot. Espera a que acabe.",
          }),
        });
        assert.strictEqual(elementosPorId["boton-deposito"].disabled, true);
        assert.strictEqual(elementosPorId["boton-principal"].disabled, true);
        assert.strictEqual(elementosPorId["yolo-boton-grabar"].disabled, true);
        assert.strictEqual(elementosPorId["boton-reposo"].disabled, false);
        assert.strictEqual(elementosPorId["boton-parar-viaje"].disabled, false);

        cambiarPestana("ordenes");
        peticiones.length = 0;
        elementosPorId["boton-reposo"].listeners.click();
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/brazo/reposo"]);
        peticiones.length = 0;

        cambiarPestana("agarre");
        peticiones.length = 0;
        let desenfocado = 0;
        document.activeElement = {
          id: "campo-origen-modelo",
          tagName: "INPUT",
          blur() { desenfocado += 1; document.activeElement = null; },
        };
        aplicacion.navegacion = { activo: true, destino: "G11" };
        pulsarTecla("Escape");
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/base/parar"]);
        assert.strictEqual(desenfocado, 1);
        console.log("JS_OK");
        """
        self._assert_js_ok(escenario)

    def test_panel_con_modelos_recupera_descarga_al_recargar_y_oculta_sin_admin(self):
        codigo_modelos = (
            RUTA_PANEL_HTML.with_name("modelos_panel.js").read_text(encoding="utf-8")
            + "\nwindow.montarModelos = montarModelos;\n"
        )
        escenario = (
            codigo_modelos
            + """
        const barra = crearElemento("barra-modelos");
        barra.hidden = true;
        elementos.barraModelos = barra;
        iniciarModulosOpcionales();

        enviarSesion({ fase: "listo", carpeta_dataset: "/tmp/demos" }, null, { activo: false, pin_creado: true });
        assert.strictEqual(barra.hidden, true);
        assert.deepStrictEqual(peticiones, []);

        enviarSesion({ fase: "listo", carpeta_dataset: "/tmp/demos" }, null, { activo: true, pin_creado: true });
        assert.strictEqual(barra.hidden, false);
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/modelos"]);
        assert.strictEqual(peticiones[0].opciones.method, "GET");

        resolversFetch.shift().resolve({
          ok: true,
          json: async () => ({
            disponible: true,
            carpeta_demos: "/tmp/demos",
            elegido: "last",
            modelos: [{ id: "last", nombre: "pi0.5 (el nuestro)" }],
            tarea: "añadiendo",
            hecho: 3_200_000_000,
            total: 9_400_000_000,
            aviso: "",
          }),
        });
        (async () => {
          for (let vuelta = 0; vuelta < 6; vuelta += 1) await Promise.resolve();
          const nodos = [];
          const visitar = (nodo) => { nodos.push(nodo); for (const h of nodo.children || []) visitar(h); };
          visitar(barra);
          const progreso = nodos.find((n) => n.id === "texto-progreso-modelo");
          assert.strictEqual(progreso.textContent, "3,2 de 9,4 GB");
          console.log("JS_OK");
        })();
        """
        )
        self._assert_js_ok(escenario)

    def test_puesta_en_marcha_parar_escape_y_espacio_paran_aprendizaje_y_calculo(self):
        codigo_puesta = (
            RUTA_PANEL_HTML.with_name("puesta_en_marcha_panel.js").read_text(
                encoding="utf-8"
            )
            + "\nwindow.montarPuestaEnMarcha = montarPuestaEnMarcha;\n"
        )
        escenario = (
            codigo_puesta
            + """
        const bloque = crearElemento("bloque-puesta-en-marcha");
        bloque.hidden = true;
        elementos.bloquePuestaEnMarcha = bloque;
        iniciarModulosOpcionales();

        enviarSesion({ fase: "listo" }, { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } }, { activo: false, pin_creado: true });
        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "estado",
            version_base: 7,
            estado: { ...estadoBase, fase: "listo" },
            navegacion: { activo: false },
            yolo: { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } },
            admin: { activo: false, pin_creado: true },
            puesta_en_marcha: {
              ia: false,
              hoja_aprendida: false,
              hoja: { activo: false, fase: "inactivo", progreso: 0, aviso: "" },
            },
          }),
        });
        assert.strictEqual(bloque.hidden, false);

        const buscar = (id) => {
          const cola = [bloque];
          while (cola.length) {
            const actual = cola.shift();
            if (actual.id === id) return actual;
            for (const h of actual.children || []) cola.push(h);
          }
          return null;
        };

        buscar("puesta-boton-ia").listeners.click();
        assert.strictEqual(aplicacion.pestanaActiva, "configuracion");
        cambiarPestana("ordenes");
        peticiones.length = 0;

        buscar("puesta-boton-aprender").listeners.click();
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/hoja/aprender"]);
        assert.deepStrictEqual(JSON.parse(peticiones[0].opciones.body), { version_base: 7 });
        peticiones.length = 0;

        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "estado",
            version_base: 7,
            estado: { ...estadoBase, fase: "pausado" },
            navegacion: { activo: false },
            yolo: { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } },
            admin: { activo: false, pin_creado: true },
            puesta_en_marcha: {
              ia: true,
              hoja_aprendida: false,
              hoja: { activo: true, fase: "calculando", progreso: 95, aviso: "Calculando la forma de la hoja del robot…" },
            },
          }),
        });
        assert.strictEqual(viajeEnCurso(), true);
        assert.strictEqual(buscar("puesta-boton-parar").hidden, false);

        buscar("puesta-boton-parar").listeners.click();
        pulsarTecla("Escape");
        pulsarTecla("Space");
        assert.deepStrictEqual(
          peticiones.map((p) => p.ruta),
          ["/api/base/plegar", "/api/base/parar", "/api/base/plegar"]
        );

        peticiones.length = 0;
        cambiarPestana("configuracion");
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/base/parar"]);
        peticiones.length = 0;
        pulsarTecla("Escape");
        assert.deepStrictEqual(peticiones.map((p) => p.ruta), ["/api/base/parar"]);
        console.log("JS_OK");
        """
        )
        self._assert_js_ok(escenario)

    def test_demos_guardadas_solo_admin_bloqueadas_al_grabar_y_version_en_sesion(self):
        codigo_demos = (
            RUTA_PANEL_HTML.with_name("demos_panel.js").read_text(encoding="utf-8")
            + "\nwindow.montarDemos = montarDemos;\n"
        )
        escenario = (
            codigo_demos
            + """
        let versionRecibida = "";
        aplicacion.panelConfiguracion = {
          actualizarVersion(version) { versionRecibida = version; },
          actualizarAdmin() {},
          recargar() {},
          detenerCamara() {},
        };
        const panelDemos = crearElemento("panel-demos");
        panelDemos.hidden = true;
        elementos.panelDemos = panelDemos;
        iniciarModulosOpcionales();

        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "sesion",
            cliente_id: "c1",
            estado: { ...estadoBase, fase: "listo", episodios_guardados: 2 },
            version_base: 7,
            admin: { activo: false, pin_creado: true },
            version: "2026.12.30",
          }),
        });
        assert.strictEqual(versionRecibida, "2026.12.30");
        assert.strictEqual(panelDemos.hidden, true);

        wsControl.onmessage({
          data: JSON.stringify({
            tipo: "estado",
            version_base: 7,
            estado: { ...estadoBase, fase: "listo", episodios_guardados: 2 },
            admin: { activo: true, pin_creado: true },
            demos_ocupado: true,
          }),
        });
        assert.strictEqual(panelDemos.hidden, false);
        assert.strictEqual(elementos.botonPrincipal.disabled, true);
        console.log("JS_OK");
        """
        )
        self._assert_js_ok(escenario)


# --- Entrada ---

if __name__ == "__main__":
    unittest.main()
