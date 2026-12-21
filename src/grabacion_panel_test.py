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
  const elemento = {
    id,
    textContent: "",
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
global.setTimeout = () => 1;
global.clearTimeout = () => {};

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

function enviarSesion(cambios) {
  wsControl.onmessage({
    data: JSON.stringify({
      tipo: "sesion",
      cliente_id: "c1",
      estado: { ...estadoBase, ...cambios },
    }),
  });
}

function enviarEstado(cambios) {
  wsControl.onmessage({
    data: JSON.stringify({
      tipo: "estado",
      estado: { ...estadoBase, ...cambios },
    }),
  });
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


# --- Entrada ---

if __name__ == "__main__":
    unittest.main()
