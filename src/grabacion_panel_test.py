from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

# --- Constantes ---

RUTA_PANEL_HTML = Path(__file__).resolve().with_name("grabacion_panel.html")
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
  "pestana-agarre", "pestana-yolo", "vista-agarre", "vista-yolo", "lienzo-tripode",
  "yolo-aviso", "yolo-estado-base", "yolo-contenedor-luz", "yolo-contenedor-uso",
  "yolo-boton-grabar", "yolo-cronometro", "yolo-imagenes", "yolo-error-accion",
  "yolo-recuento", "yolo-lista-videos",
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

function enviarSesion(cambios, yolo) {
  const paquete = {
    tipo: "sesion",
    cliente_id: "c1",
    estado: { ...estadoBase, ...cambios },
  };
  if (arguments.length >= 2) {
    paquete.yolo = yolo;
  }
  wsControl.onmessage({ data: JSON.stringify(paquete) });
}

function enviarEstado(cambios, yolo) {
  const paquete = {
    tipo: "estado",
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

assert.strictEqual(aplicacion.pestanaActiva, "agarre");
assert.strictEqual(socketsTripode().length, 0);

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
  enviarSesion({ fase: "listo" }, yoloListo);
  cambiarPestana("yolo");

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
  enviarSesion({ fase: "listo" }, yoloBase);
  cambiarPestana("yolo");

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

ESCENARIO_YOLO_TECLADO_ESPACIO_Y_WASD_JS = """
enviarSesion({ fase: "listo" }, {
  disponible: true,
  error: null,
  malla_vigente: true,
  grabando: false,
  actual: null,
  videos: [],
});
cambiarPestana("yolo");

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


# --- Internas ---


def _extraer_script_panel() -> str:
    html = RUTA_PANEL_HTML.read_text(encoding="utf-8")
    coincidencia = re.search(r"<script>(.*)</script>", html, re.DOTALL)
    if not coincidencia:
        raise AssertionError(
            "No se encontró el bloque <script> en grabacion_panel.html"
        )
    return coincidencia.group(1)


def _ejecutar_prueba_js(caso_js: str) -> subprocess.CompletedProcess[str]:
    codigo_panel = _extraer_script_panel()
    guion = PREAMBULO_DOM_JS.replace("__CODIGO_PANEL__", codigo_panel) + "\n" + caso_js
    return subprocess.run(
        ["node", "-e", guion],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_NODE_SEGUNDOS,
        check=False,
    )


# --- Pruebas ---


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

    def test_cambio_pestana_y_websocket_tripode_solo_visible_en_yolo(self) -> None:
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

    def test_yolo_ignora_espacio_y_mantiene_wasd_en_listo(self) -> None:
        self._assert_js_ok(ESCENARIO_YOLO_TECLADO_ESPACIO_Y_WASD_JS)


# --- Entrada ---

if __name__ == "__main__":
    unittest.main()
