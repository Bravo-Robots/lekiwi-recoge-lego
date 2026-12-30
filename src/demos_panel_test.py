from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

# --- Constantes ---

RUTA_DEMOS_JS = Path(__file__).resolve().with_name("demos_panel.js")
TIMEOUT_NODE_SEGUNDOS = 10

PREAMBULO_DOM_JS = r"""
const assert = require("assert");
const elementosPorId = {};
let innerHtmlUsado = false;
let confirmUsado = false;

global.confirm = () => {
  confirmUsado = true;
  throw new Error("No se permite usar window.confirm()");
};

function crearNodo(etiqueta) {
  let textoInterno = "";
  let identificador = "";
  const atributos = {};
  return {
    tagName: etiqueta.toUpperCase(),
    get id() { return identificador; },
    set id(valor) {
      identificador = String(valor);
      if (identificador) elementosPorId[identificador] = this;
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
    open: false,
    colSpan: 1,
    disabled: false,
    hidden: false,
    className: "",
    htmlFor: "",
    children: [],
    escuchas: {},
    enfocado: false,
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
      if (!this.disabled && this.escuchas.click) return this.escuchas.click();
      return undefined;
    },
  };
}

function recorrer(raiz, acumulado = []) {
  acumulado.push(raiz);
  for (const hijo of raiz.children || []) recorrer(hijo, acumulado);
  return acumulado;
}

async function vaciarMicrotareas() {
  for (let vuelta = 0; vuelta < 8; vuelta += 1) await Promise.resolve();
}

global.document = {
  createElement: (etiqueta) => crearNodo(etiqueta),
  getElementById: (id) => elementosPorId[id],
};
"""


# --- Internas ---


def _ejecutar_node(codigo_prueba: str) -> None:
    ruta_node = shutil.which("node")
    if ruta_node is None:
        pytest.skip("Node.js no está disponible en el entorno")
    guion = (
        PREAMBULO_DOM_JS
        + f"\nconst {{ montarDemos }} = require({str(RUTA_DEMOS_JS)!r});\n"
        + "(async () => {\n"
        + codigo_prueba
        + "\nassert.strictEqual(innerHtmlUsado, false);\n"
        + "assert.strictEqual(confirmUsado, false);\n"
        + "})().catch((error) => { console.error(error); process.exit(1); });\n"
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


def test_sin_admin_permanece_oculto_y_no_pide_demos() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const contenedor = document.createElement("section");
        contenedor.hidden = true;
        const panel = montarDemos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            return { demos: [], apartados: [], puede_deshacer: false };
          },
        });
        panel.actualizarAdmin(false);
        panel.recargar();
        await vaciarMicrotareas();
        assert.strictEqual(contenedor.hidden, true);
        assert.deepStrictEqual(llamadas, []);
        """
    )


def test_lista_plegable_borrar_con_confirmacion_deshacer_y_xss() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const textoXss = '<img src=x onerror=alert(1)>';
        let estadoServidor = {
          demos: [
            { numero: 0, pieza: "2x2", color: textoXss, lugar: "malla", segundos: 4.25 },
            { numero: 1, pieza: "2x4", color: "verde", lugar: "malla", segundos: 6.1 },
          ],
          apartados: [{ nombre: "agarre_lego_20261230-100000", demos: 5 }],
          puede_deshacer: false,
          ocupado: false,
        };
        let resolverBorrado = null;
        const contenedor = document.createElement("section");
        const panel = montarDemos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            if (ruta === "/api/demos") return estadoServidor;
            if (ruta === "/api/demos/borrar") {
              return new Promise((resolver) => { resolverBorrado = resolver; });
            }
            if (ruta === "/api/demos/deshacer") {
              estadoServidor = { ...estadoServidor, puede_deshacer: false };
              return { aceptada: true };
            }
            return { aceptada: true };
          },
        });

        panel.actualizarAdmin(true);
        assert.strictEqual(contenedor.hidden, false);
        assert.deepStrictEqual(llamadas, []);

        const desplegable = elementosPorId["desplegable-demos"];
        desplegable.open = true;
        desplegable.escuchas.toggle();
        await vaciarMicrotareas();

        assert.strictEqual(llamadas.length, 1);
        assert.strictEqual(llamadas[0].ruta, "/api/demos");
        assert.strictEqual(elementosPorId["estado-demos"].getAttribute("aria-live"), "polite");
        const etiquetas = recorrer(contenedor).filter((n) => n.tagName === "LABEL");
        assert.ok(etiquetas.some((n) => n.htmlFor === "selector-apartados"));

        const filas = elementosPorId["lista-demos-guardadas"].children;
        assert.strictEqual(filas.length, 2);
        assert.strictEqual(filas[0].children[0].textContent, "#0");
        assert.strictEqual(filas[0].children[1].textContent, "2x2");
        assert.strictEqual(filas[0].children[2].textContent, textoXss);
        assert.strictEqual(filas[0].children[3].textContent, "4.3 s");

        const botonBorrar0 = filas[0].children[4].children[0];
        botonBorrar0.click();
        assert.strictEqual(elementosPorId["bloque-confirmar-demo"].hidden, false);
        assert.strictEqual(elementosPorId["boton-cancelar-demo"].enfocado, true);

        elementosPorId["boton-cancelar-demo"].click();
        assert.strictEqual(elementosPorId["bloque-confirmar-demo"].hidden, true);
        assert.strictEqual(botonBorrar0.enfocado, true);
        assert.strictEqual(llamadas.length, 1);

        botonBorrar0.click();
        elementosPorId["boton-confirmar-demo"].click();
        assert.match(elementosPorId["estado-demos"].textContent, /tardar unos segundos/i);
        assert.strictEqual(elementosPorId["boton-nuevo-dataset"].disabled, true);
        assert.strictEqual(elementosPorId["boton-volver-apartado"].disabled, true);

        estadoServidor = {
          ...estadoServidor,
          demos: [{ numero: 0, pieza: "2x4", color: "verde", lugar: "malla", segundos: 6.1 }],
          puede_deshacer: true,
        };
        resolverBorrado({ aceptada: true });
        await vaciarMicrotareas();

        assert.deepStrictEqual(llamadas[1], { ruta: "/api/demos/borrar", cuerpo: { numero: 0 } });
        assert.strictEqual(elementosPorId["boton-deshacer-demo"].hidden, false);
        elementosPorId["boton-deshacer-demo"].click();
        await vaciarMicrotareas();
        assert.deepStrictEqual(llamadas[3], { ruta: "/api/demos/deshacer", cuerpo: {} });
        """
    )


def test_nuevo_dataset_volver_apartado_bloqueo_grabando_y_errores_tal_cual() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const contenedor = document.createElement("section");
        const panel = montarDemos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            if (ruta === "/api/demos") {
              return {
                demos: [{ numero: 0, pieza: "2x2", color: "azul", lugar: "malla", segundos: 5.0 }],
                apartados: [{ nombre: "agarre_lego_20261230-100000", demos: 3 }],
                puede_deshacer: false,
                ocupado: false,
              };
            }
            if (ruta === "/api/demos/nuevo") {
              return { aceptada: true, apartado: "agarre_lego_20261230-120000" };
            }
            if (ruta === "/api/demos/volver") {
              return { error: "El dataset está abierto o grabando. Cierra la grabación y repite." };
            }
            return { aceptada: true };
          },
        });

        panel.actualizarAdmin(true);
        elementosPorId["desplegable-demos"].open = true;
        elementosPorId["desplegable-demos"].escuchas.toggle();
        await vaciarMicrotareas();

        elementosPorId["boton-nuevo-dataset"].click();
        assert.strictEqual(elementosPorId["bloque-confirmar-demo"].hidden, false);
        panel.actualizarBloqueo(true);
        assert.strictEqual(elementosPorId["bloque-confirmar-demo"].hidden, true);
        assert.strictEqual(elementosPorId["boton-nuevo-dataset"].disabled, true);
        assert.strictEqual(elementosPorId["boton-volver-apartado"].disabled, true);
        assert.strictEqual(elementosPorId["selector-apartados"].disabled, true);
        assert.strictEqual(elementosPorId["lista-demos-guardadas"].children[0].children[4].children[0].disabled, true);

        panel.actualizarBloqueo(false);
        elementosPorId["boton-nuevo-dataset"].click();
        elementosPorId["boton-confirmar-demo"].click();
        await vaciarMicrotareas();
        assert.deepStrictEqual(llamadas[1], { ruta: "/api/demos/nuevo", cuerpo: {} });
        assert.match(elementosPorId["estado-demos"].textContent, /agarre_lego_20261230-120000/);

        elementosPorId["boton-volver-apartado"].click();
        elementosPorId["boton-confirmar-demo"].click();
        await vaciarMicrotareas();
        assert.deepStrictEqual(llamadas[3], {
          ruta: "/api/demos/volver",
          cuerpo: { nombre: "agarre_lego_20261230-100000" },
        });
        assert.strictEqual(
          elementosPorId["estado-demos"].textContent,
          "El dataset está abierto o grabando. Cierra la grabación y repite."
        );
        """
    )
