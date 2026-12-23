from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

# --- Constantes ---

RUTA_PANEL_JS = Path(__file__).resolve().with_name("configuracion_panel.js")
TIMEOUT_NODE_SEGUNDOS = 10

PREAMBULO_DOM_JS = r"""
const assert = require("assert");
const escuchasDocumento = {};
const escuchasVentana = {};
const elementosPorId = {};
const intervalos = new Map();
let siguienteIntervalo = 1;
let innerHtmlUsado = false;

function crearListaClases() {
  const clases = new Set();
  return {
    add: (...lista) => lista.forEach((item) => clases.add(item)),
    remove: (...lista) => lista.forEach((item) => clases.delete(item)),
    toggle: (item, forzar) => (
      forzar === undefined
        ? (clases.has(item) ? clases.delete(item) : clases.add(item))
        : (forzar ? clases.add(item) : clases.delete(item))
    ),
    contains: (item) => clases.has(item),
  };
}

function crearNodo(etiqueta) {
  let textoInterno = "";
  let identificador = "";
  const atributos = {};
  const nodo = {
    tagName: etiqueta.toUpperCase(),
    get id() { return identificador; },
    set id(valor) {
      identificador = String(valor);
      if (identificador) {
        elementosPorId[identificador] = this;
      }
    },
    get textContent() { return textoInterno; },
    set textContent(valor) {
      textoInterno = String(valor);
      this.children = [];
    },
    get innerHTML() { return ""; },
    set innerHTML(_valor) {
      innerHtmlUsado = true;
      throw new Error("No se permite usar innerHTML");
    },
    value: "",
    type: "",
    placeholder: "",
    disabled: false,
    className: "",
    htmlFor: "",
    files: [],
    srcObject: null,
    videoWidth: 320,
    videoHeight: 240,
    children: [],
    classList: crearListaClases(),
    escuchas: {},
    enfocado: false,
    clics: 0,
    appendChild(hijo) {
      this.children.push(hijo);
      return hijo;
    },
    addEventListener(tipo, manejador) {
      this.escuchas[tipo] = manejador;
    },
    setAttribute(nombre, valor) {
      atributos[nombre] = String(valor);
    },
    getAttribute(nombre) {
      return atributos[nombre] || null;
    },
    focus() {
      this.enfocado = true;
    },
    click() {
      this.clics += 1;
      if (this.escuchas.click) {
        return this.escuchas.click();
      }
      return undefined;
    },
    play() {
      return Promise.resolve();
    },
    getContext() {
      return { drawImage() {} };
    },
    toBlob(callback) {
      callback({ size: 128, name: "camara.jpg" });
    },
  };
  return nodo;
}

function recorrerNodos(raiz, acumulado = []) {
  acumulado.push(raiz);
  for (const hijo of raiz.children || []) {
    recorrerNodos(hijo, acumulado);
  }
  return acumulado;
}

function buscarBotonPorTexto(raiz, texto) {
  return recorrerNodos(raiz).find(
    (nodo) => nodo.tagName === "BUTTON" && nodo.textContent === texto
  );
}

global.document = {
  hidden: false,
  createElement: (etiqueta) => crearNodo(etiqueta),
  getElementById: (id) => elementosPorId[id] || null,
  addEventListener: (tipo, manejador) => {
    escuchasDocumento[tipo] = manejador;
  },
};
global.window = {
  addEventListener: (tipo, manejador) => {
    escuchasVentana[tipo] = manejador;
  },
};
global.confirm = () => {
  throw new Error("No se permite usar window.confirm()");
};
global.FormData = class FormDataFalso {
  constructor() {
    this.entradas = [];
  }
  append(clave, valor, nombre) {
    this.entradas.push({ clave, valor, nombre });
  }
};
global.setInterval = (manejador, milisegundos) => {
  const id = siguienteIntervalo++;
  intervalos.set(id, { manejador, milisegundos });
  return id;
};
global.clearInterval = (id) => {
  intervalos.delete(id);
};
"""


# --- Internas ---


def _ejecutar_guion_node(codigo_prueba: str) -> None:
    ruta_node = shutil.which("node")
    if ruta_node is None:
        pytest.skip("Node.js no está disponible en el entorno")
    guion = (
        PREAMBULO_DOM_JS
        + f"\nconst {{ montarConfiguracion }} = require({str(RUTA_PANEL_JS)!r});\n"
        + "(async () => {\n"
        + codigo_prueba
        + "\n})().catch((error) => { console.error(error); process.exit(1); });\n"
    )
    resultado = subprocess.run(
        [ruta_node, "-e", guion],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_NODE_SEGUNDOS,
        check=False,
    )
    assert resultado.returncode == 0, resultado.stderr or resultado.stdout


# --- Pruebas ---


def test_montaje_accesibilidad_y_sin_innerhtml() -> None:
    _ejecutar_guion_node(
        """
        const peticiones = [];
        const contenedor = document.createElement("div");
        montarConfiguracion(contenedor, async (ruta, cuerpo) => {
          peticiones.push({ ruta, cuerpo });
          return {
            activa: "c1",
            conexiones: [
              {
                id: "c1",
                nombre: "<img src=x onerror=alert(1)>",
                tipo: "ollama",
                direccion: "http://127.0.0.1:11434/v1",
                modelo: "llama3.2",
                tiene_clave: true,
              },
            ],
            tipos: [
              { id: "ollama", etiqueta: "Ollama", direccion: "http://127.0.0.1:11434/v1" },
              { id: "lmstudio", etiqueta: "LM Studio", direccion: "http://127.0.0.1:1234/v1" },
              { id: "otra", etiqueta: "Otra", direccion: "" },
            ],
          };
        });
        await Promise.resolve();
        await Promise.resolve();

        assert.strictEqual(innerHtmlUsado, false);
        assert.strictEqual(peticiones[0].ruta, "/api/configuracion/ia/listar");

        const todos = recorrerNodos(contenedor);
        const etiquetas = todos.filter((nodo) => nodo.tagName === "LABEL");
        assert.ok(etiquetas.length >= 7);
        for (const etiqueta of etiquetas) {
          assert.ok(etiqueta.htmlFor, "Cada etiqueta debe tener htmlFor");
          assert.ok(elementosPorId[etiqueta.htmlFor], "Falta control para " + etiqueta.htmlFor);
        }

        assert.strictEqual(elementosPorId["ia-clave"].type, "password");
        assert.strictEqual(elementosPorId["ia-clave"].value, "");
        assert.strictEqual(
          elementosPorId["ia-nombre"].value,
          "<img src=x onerror=alert(1)>"
        );
        const alerta = todos.find((nodo) => nodo.getAttribute("role") === "alert");
        assert.ok(alerta, "Debe existir un nodo de error con role=alert");
        """
    )


def test_cambio_tipo_probar_guardar_y_borrado_inline_sin_confirm() -> None:
    _ejecutar_guion_node(
        """
        const llamadas = [];
        const contenedor = document.createElement("div");
        montarConfiguracion(contenedor, async (ruta, cuerpo) => {
          llamadas.push({ ruta, cuerpo });
          if (ruta === "/api/configuracion/ia/listar") {
            return { activa: null, conexiones: [] };
          }
          if (ruta === "/api/configuracion/ia/probar") {
            return {
              ok: true,
              modelos: ["modelo-uno", "modelo-dos"],
              direccion: "http://127.0.0.1:1234/api/v1",
              aviso: "",
            };
          }
          if (ruta === "/api/configuracion/ia/guardar") {
            const conexion = {
              id: "nueva-1",
              nombre: cuerpo.nombre,
              tipo: cuerpo.tipo,
              direccion: cuerpo.direccion,
              modelo: cuerpo.modelo,
              tiene_clave: Boolean(cuerpo.clave),
            };
            return { activa: "nueva-1", conexiones: [conexion], conexion, aviso: "" };
          }
          if (ruta === "/api/configuracion/ia/borrar") {
            return { activa: null, conexiones: [] };
          }
          return {};
        });
        await Promise.resolve();
        await Promise.resolve();

        elementosPorId["ia-tipo"].value = "lmstudio";
        elementosPorId["ia-tipo"].escuchas.change();
        assert.strictEqual(
          elementosPorId["ia-direccion"].value,
          "http://127.0.0.1:1234/v1"
        );

        await buscarBotonPorTexto(contenedor, "Probar").click();
        assert.strictEqual(
          elementosPorId["ia-direccion"].value,
          "http://127.0.0.1:1234/api/v1"
        );
        assert.strictEqual(elementosPorId["ia-modelo"].value, "modelo-uno");
        assert.strictEqual(elementosPorId["ia-modelo-lista"].children.length, 3);

        elementosPorId["ia-modelo"].value = "modelo-manual";
        elementosPorId["ia-nombre"].value = "LM local";
        await buscarBotonPorTexto(contenedor, "Guardar").click();
        assert.strictEqual(elementosPorId["ia-conexion-activa"].value, "nueva-1");

        await buscarBotonPorTexto(contenedor, "Borrar").click();
        const botonConfirmar = buscarBotonPorTexto(contenedor, "Confirmar borrado");
        assert.strictEqual(botonConfirmar.enfocado, true);
        await botonConfirmar.click();
        assert.strictEqual(
          llamadas.filter((item) => item.ruta === "/api/configuracion/ia/borrar").length,
          1
        );
        """
    )


def test_qr_imagen_no_guarda_ni_prueba_solo() -> None:
    _ejecutar_guion_node(
        """
        const rutas = [];
        const contenedor = document.createElement("div");
        montarConfiguracion(contenedor, async (ruta, cuerpo) => {
          rutas.push(ruta);
          if (ruta === "/api/configuracion/ia/listar") {
            return { activa: null, conexiones: [] };
          }
          if (ruta === "/api/configuracion/ia/qr") {
            assert.ok(cuerpo instanceof FormData);
            return {
              campos: {
                nombre: "QR Ollama",
                direccion: "http://127.0.0.1:11434/v1",
                clave: "clave-del-qr",
                modelo: "qwen2.5",
              },
              aviso: "",
            };
          }
          return {};
        });
        await Promise.resolve();
        await Promise.resolve();

        const entrada = elementosPorId["ia-qr-archivo"];
        entrada.files = [{ size: 256, name: "qr.png" }];
        await entrada.escuchas.change();

        assert.strictEqual(elementosPorId["ia-nombre"].value, "QR Ollama");
        assert.strictEqual(elementosPorId["ia-direccion"].value, "http://127.0.0.1:11434/v1");
        assert.strictEqual(elementosPorId["ia-clave"].value, "clave-del-qr");
        assert.strictEqual(elementosPorId["ia-modelo"].value, "qwen2.5");
        assert.deepStrictEqual(rutas, [
          "/api/configuracion/ia/listar",
          "/api/configuracion/ia/qr",
        ]);
        """
    )


def test_camara_qr_se_apaga_al_leer_cancelar_y_salir() -> None:
    _ejecutar_guion_node(
        """
        let pistasDetenidas = 0;
        Object.defineProperty(global, "navigator", {
          configurable: true,
          value: {
            mediaDevices: {
              getUserMedia: async () => ({
                getTracks: () => [
                  { stop: () => { pistasDetenidas += 1; } },
                ],
              }),
            },
          },
        });
        let responderQR = false;
        const contenedor = document.createElement("div");
        const controlador = montarConfiguracion(contenedor, async (ruta) => {
          if (ruta === "/api/configuracion/ia/listar") {
            return { activa: null, conexiones: [] };
          }
          if (ruta === "/api/configuracion/ia/qr" && responderQR) {
            return {
              campos: {
                nombre: "Desde cámara",
                direccion: "http://127.0.0.1:8000/v1",
                clave: "",
                modelo: "llama3",
              },
              aviso: "",
            };
          }
          return null;
        });
        await Promise.resolve();
        await Promise.resolve();

        await buscarBotonPorTexto(contenedor, "Leer QR con la cámara web").click();
        await buscarBotonPorTexto(contenedor, "Cancelar cámara").click();
        assert.strictEqual(pistasDetenidas, 1);

        await buscarBotonPorTexto(contenedor, "Leer QR con la cámara web").click();
        responderQR = true;
        await buscarBotonPorTexto(contenedor, "Capturar QR ahora").click();
        assert.strictEqual(pistasDetenidas, 2);
        assert.strictEqual(elementosPorId["ia-nombre"].value, "Desde cámara");

        await buscarBotonPorTexto(contenedor, "Leer QR con la cámara web").click();
        controlador.detenerCamara();
        assert.strictEqual(pistasDetenidas, 3);

        await buscarBotonPorTexto(contenedor, "Leer QR con la cámara web").click();
        document.hidden = true;
        escuchasDocumento.visibilitychange();
        assert.strictEqual(pistasDetenidas, 4);
        """
    )


def test_carrera_getusermedia_camara_qr() -> None:
    _ejecutar_guion_node(
        """
        let pistasDetenidas = 0;
        const pendientes = [];
        const crearFlujo = () => ({
          getTracks: () => [{ stop: () => { pistasDetenidas += 1; } }],
        });
        Object.defineProperty(global, "navigator", {
          configurable: true,
          value: {
            mediaDevices: {
              getUserMedia: () => new Promise((resolve) => pendientes.push(resolve)),
            },
          },
        });
        const contenedor = document.createElement("div");
        const controlador = montarConfiguracion(contenedor, async () => ({
          activa: null,
          conexiones: [],
        }));
        await Promise.resolve();
        await Promise.resolve();

        const botonCamara = buscarBotonPorTexto(contenedor, "Leer QR con la cámara web");
        const botonCancelar = buscarBotonPorTexto(contenedor, "Cancelar cámara");

        botonCamara.click();
        botonCancelar.click();
        pendientes.shift()(crearFlujo());
        await Promise.resolve();
        assert.strictEqual(pistasDetenidas, 1);

        botonCamara.click();
        botonCamara.click();
        pendientes.shift()(crearFlujo());
        await Promise.resolve();
        assert.strictEqual(pistasDetenidas, 2);

        botonCamara.click();
        controlador.detenerCamara();
        pendientes.shift()(crearFlujo());
        await Promise.resolve();
        assert.strictEqual(pistasDetenidas, 3);
        """
    )
