from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

# --- Constantes ---

RUTA_MODELOS_JS = Path(__file__).resolve().with_name("modelos_panel.js")
TIMEOUT_NODE_SEGUNDOS = 10

PREAMBULO_DOM_JS = r"""
const assert = require("assert");
const elementosPorId = {};
const temporizadores = new Map();
let siguienteTemporizador = 1;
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
    placeholder: "",
    disabled: false,
    hidden: false,
    className: "",
    htmlFor: "",
    style: {},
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
  for (let vuelta = 0; vuelta < 6; vuelta += 1) await Promise.resolve();
}

global.document = {
  createElement: (etiqueta) => crearNodo(etiqueta),
  getElementById: (id) => elementosPorId[id],
};
global.setTimeout = (manejador, ms) => {
  const id = siguienteTemporizador++;
  temporizadores.set(id, { manejador, ms });
  return id;
};
global.clearTimeout = (id) => {
  temporizadores.delete(id);
};
function dispararTemporizadores() {
  const pendientes = Array.from(temporizadores.values());
  temporizadores.clear();
  for (const entrada of pendientes) entrada.manejador();
}
"""


# --- Internas ---


def _ejecutar_node(codigo_prueba: str) -> None:
    ruta_node = shutil.which("node")
    if ruta_node is None:
        pytest.skip("Node.js no está disponible en el entorno")
    guion = (
        PREAMBULO_DOM_JS
        + f"\nconst {{ montarModelos }} = require({str(RUTA_MODELOS_JS)!r});\n"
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


def test_sin_admin_no_se_muestra_ni_consulta_al_servidor() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const contenedor = document.createElement("section");
        contenedor.hidden = true;
        const panel = montarModelos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            return { disponible: true, elegido: "last", modelos: [], tarea: null, hecho: 0, total: 0, aviso: "" };
          },
        });
        panel.actualizarAdmin(false);
        panel.recargar();
        await vaciarMicrotareas();
        assert.strictEqual(contenedor.hidden, true);
        assert.deepStrictEqual(llamadas, []);
        """
    )


def test_servidor_remoto_oculta_modelos_propios_pero_mantiene_demos() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const contenedor = document.createElement("section");
        const panel = montarModelos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            if (ruta === "/api/modelos") {
              return { disponible: false, carpeta_demos: "/home/u/lekiwi-datasets/agarre_lego" };
            }
            return { error: "Todavía no has grabado ninguna demo." };
          },
        });
        panel.actualizarAdmin(true);
        await vaciarMicrotareas();
        assert.strictEqual(contenedor.hidden, false);
        assert.strictEqual(contenedor.children[0].hidden, true);
        assert.strictEqual(elementosPorId["ruta-carpeta-demos"].textContent, "/home/u/lekiwi-datasets/agarre_lego");
        elementosPorId["boton-abrir-demos"].click();
        await vaciarMicrotareas();
        assert.strictEqual(llamadas[1].ruta, "/api/demos/abrir");
        assert.strictEqual(elementosPorId["estado-modelos"].textContent, "Todavía no has grabado ninguna demo.");
        """
    )


def test_desplegable_anadir_descarga_y_xss_con_textcontent() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const nombrePeligroso = '<img src=x onerror=alert(1)>';
        let paso = 0;
        const estados = [
          {
            disponible: true,
            carpeta_demos: "/tmp/demos",
            elegido: "last",
            modelos: [
              { id: "last", nombre: "pi0.5 (el nuestro)" },
              { id: "20261230120000", nombre: nombrePeligroso },
            ],
            tarea: null,
            hecho: 0,
            total: 0,
            aviso: "",
          },
          {
            disponible: true,
            carpeta_demos: "/tmp/demos",
            elegido: "last",
            modelos: [
              { id: "last", nombre: "pi0.5 (el nuestro)" },
              { id: "20261230120000", nombre: nombrePeligroso },
            ],
            tarea: "añadiendo",
            hecho: 3_200_000_000,
            total: 9_400_000_000,
            aviso: "",
          },
          {
            disponible: true,
            carpeta_demos: "/tmp/demos",
            elegido: "last",
            modelos: [
              { id: "last", nombre: "pi0.5 (el nuestro)" },
              { id: "20261230120000", nombre: nombrePeligroso },
              { id: "20261230120500", nombre: "usuario/mi-agarre" },
            ],
            tarea: null,
            hecho: 0,
            total: 0,
            aviso: "Añadido. Elígelo en la lista para usarlo.",
          },
        ];
        const contenedor = document.createElement("section");
        const panel = montarModelos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            if (ruta === "/api/modelos") return estados[Math.min(paso++, estados.length - 1)];
            return { aceptada: true };
          },
        });
        panel.actualizarAdmin(true);
        await vaciarMicrotareas();

        const selector = elementosPorId["selector-modelo-agarre"];
        assert.deepStrictEqual(
          selector.children.map((opcion) => opcion.textContent),
          ["pi0.5 (el nuestro)", nombrePeligroso, "+ Añadir modelo…"]
        );
        assert.strictEqual(elementosPorId["boton-quitar-modelo"].hidden, true);
        assert.strictEqual(elementosPorId["estado-modelos"].getAttribute("aria-live"), "polite");
        const etiquetas = recorrer(contenedor).filter((nodo) => nodo.tagName === "LABEL");
        assert.ok(etiquetas.some((nodo) => nodo.htmlFor === "selector-modelo-agarre"));
        assert.ok(etiquetas.some((nodo) => nodo.htmlFor === "campo-origen-modelo"));

        selector.value = "__anadir__";
        selector.escuchas.change();
        const campo = elementosPorId["campo-origen-modelo"];
        assert.strictEqual(campo.placeholder, "usuario/mi-agarre");
        assert.strictEqual(campo.enfocado, true);

        campo.value = "usuario/mi-agarre";
        elementosPorId["boton-confirmar-anadir"].click();
        await vaciarMicrotareas();
        assert.deepStrictEqual(llamadas[1], {
          ruta: "/api/modelos/anadir",
          cuerpo: { origen: "usuario/mi-agarre" },
        });
        assert.strictEqual(elementosPorId["texto-progreso-modelo"].textContent, "3,2 de 9,4 GB");
        assert.strictEqual(elementosPorId["barra-modelo-contenedor"].getAttribute("role"), "progressbar");
        assert.strictEqual(elementosPorId["barra-modelo-contenedor"].getAttribute("aria-valuenow"), "34");
        assert.strictEqual(selector.disabled, true);
        assert.strictEqual(temporizadores.size, 1);

        dispararTemporizadores();
        await vaciarMicrotareas();
        assert.strictEqual(elementosPorId["estado-modelos"].textContent, "Añadido. Elígelo en la lista para usarlo.");
        assert.strictEqual(temporizadores.size, 0);
        assert.strictEqual(selector.disabled, false);
        """
    )


def test_recargar_a_mitad_de_descarga_recupera_barra_y_cambiando_avisa() -> None:
    _ejecutar_node(
        """
        const contenedor = document.createElement("section");
        let respuestaActual = {
          disponible: true,
          carpeta_demos: "/tmp/demos",
          elegido: "last",
          modelos: [{ id: "last", nombre: "pi0.5 (el nuestro)" }],
          tarea: "añadiendo",
          hecho: 3_200_000_000,
          total: 9_400_000_000,
          aviso: "",
        };
        const panel = montarModelos(contenedor, {
          pedir: async () => respuestaActual,
        });
        panel.actualizarAdmin(true);
        await vaciarMicrotareas();
        assert.strictEqual(elementosPorId["texto-progreso-modelo"].textContent, "3,2 de 9,4 GB");
        assert.strictEqual(temporizadores.size, 1);

        respuestaActual = {
          ...respuestaActual,
          tarea: "cambiando",
          hecho: 0,
          total: 0,
        };
        dispararTemporizadores();
        await vaciarMicrotareas();
        assert.strictEqual(
          elementosPorId["estado-modelos"].textContent,
          "Cargando el modelo, puede tardar unos minutos"
        );
        panel.detener();
        assert.strictEqual(temporizadores.size, 0);
        """
    )


def test_quitar_solo_en_propios_con_confirmacion_en_pagina_y_bloqueo() -> None:
    _ejecutar_node(
        """
        const llamadas = [];
        const contenedor = document.createElement("section");
        const panel = montarModelos(contenedor, {
          pedir: async (ruta, cuerpo) => {
            llamadas.push({ ruta, cuerpo });
            if (ruta === "/api/modelos") {
              return {
                disponible: true,
                carpeta_demos: "/tmp/demos",
                elegido: "last",
                modelos: [
                  { id: "last", nombre: "pi0.5 (el nuestro)" },
                  { id: "20261230120000", nombre: "/modelos/mi-agarre" },
                ],
                tarea: null,
                hecho: 0,
                total: 0,
                aviso: "",
              };
            }
            return { aceptada: true };
          },
        });
        panel.actualizarAdmin(true);
        await vaciarMicrotareas();

        const selector = elementosPorId["selector-modelo-agarre"];
        assert.strictEqual(elementosPorId["boton-quitar-modelo"].hidden, true);
        assert.strictEqual(elementosPorId["boton-usar-modelo"].hidden, true);

        selector.value = "20261230120000";
        selector.escuchas.change();
        assert.strictEqual(elementosPorId["boton-quitar-modelo"].hidden, false);
        assert.strictEqual(elementosPorId["boton-usar-modelo"].hidden, false);

        panel.actualizarBloqueo(true);
        assert.strictEqual(selector.disabled, true);
        assert.strictEqual(elementosPorId["boton-usar-modelo"].disabled, true);
        assert.strictEqual(elementosPorId["boton-quitar-modelo"].disabled, true);
        panel.actualizarBloqueo(false);

        elementosPorId["boton-quitar-modelo"].click();
        const texto = elementosPorId["texto-confirmar-quitar"].textContent;
        assert.match(texto, /Hugging Face/);
        assert.match(texto, /no se borra/);
        assert.strictEqual(elementosPorId["boton-cancelar-quitar"].enfocado, true);

        elementosPorId["boton-cancelar-quitar"].click();
        assert.strictEqual(llamadas.length, 1);

        elementosPorId["boton-quitar-modelo"].click();
        elementosPorId["boton-confirmar-quitar"].click();
        await vaciarMicrotareas();
        assert.deepStrictEqual(llamadas[1], {
          ruta: "/api/modelos/quitar",
          cuerpo: { id: "20261230120000" },
        });
        """
    )
