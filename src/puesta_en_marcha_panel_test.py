from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

# --- Constantes ---

RUTA_PANEL_JS = Path(__file__).resolve().with_name("puesta_en_marcha_panel.js")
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
    type: "",
    disabled: false,
    hidden: false,
    className: "",
    style: {},
    children: [],
    classList: crearListaClases(),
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

async function vaciarMicrotareas() {
  for (let vuelta = 0; vuelta < 6; vuelta += 1) await Promise.resolve();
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
        + f"\nconst {{ montarPuestaEnMarcha }} = require({str(RUTA_PANEL_JS)!r});\n"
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


def test_se_oculta_cuando_todo_esta_listo_y_muestra_lo_que_falta() -> None:
    _ejecutar_node(
        """
        let fueAConfiguracion = 0;
        const contenedor = document.createElement("section");
        contenedor.hidden = true;
        const panel = montarPuestaEnMarcha(contenedor, {
          irAConfiguracion: () => { fueAConfiguracion += 1; },
          aprender: async () => ({ aceptada: true }),
          parar: () => {},
        });

        panel.actualizar({ yolo: null, puestaEnMarcha: null, bloqueado: false, conectado: true });
        assert.strictEqual(contenedor.hidden, true);

        panel.actualizar({
          yolo: { disponible: true, malla_vigente: false, malla: { estado: "sin_malla", referencias: 2 } },
          puestaEnMarcha: { ia: false, hoja_aprendida: false, hoja: { activo: false, fase: "inactivo", progreso: 0, aviso: "" } },
          bloqueado: false,
          conectado: true,
        });
        assert.strictEqual(contenedor.hidden, false);
        assert.strictEqual(elementosPorId["puesta-detalle-suelo"].textContent, "Se ven 2 de 4");
        assert.strictEqual(
          elementosPorId["puesta-aviso-ia"].textContent,
          "Sin una IA, el robot no recoge piezas. ¿No tienes ninguna? Cierra LeKiwi y, con clic derecho en su icono, elige «Poner una IA gratuita»."
        );
        assert.strictEqual(elementosPorId["puesta-boton-ia"].hidden, false);
        assert.strictEqual(
          elementosPorId["puesta-texto-hoja"].textContent,
          "El robot da una vuelta despacio y vuelve. Deja un metro libre y sin cables que le estorben"
        );
        assert.strictEqual(elementosPorId["puesta-boton-aprender"].hidden, false);

        elementosPorId["puesta-boton-ia"].click();
        assert.strictEqual(fueAConfiguracion, 1);

        panel.actualizar({
          yolo: { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } },
          puestaEnMarcha: { ia: true, hoja_aprendida: true, hoja: { activo: false, fase: "completado", progreso: 100, aviso: "" } },
          bloqueado: false,
          conectado: true,
        });
        assert.strictEqual(contenedor.hidden, true);
        """
    )


def test_vuelve_a_ofrecer_aprender_si_se_mueve_el_marcador_del_robot() -> None:
    _ejecutar_node(
        """
        const contenedor = document.createElement("section");
        const panel = montarPuestaEnMarcha(contenedor, {
          irAConfiguracion: () => {},
          aprender: async () => ({ aceptada: true }),
          parar: () => {},
        });
        const pintar = (movido) => panel.actualizar({
          yolo: { disponible: true, malla_vigente: true, aruco_robot_movido: movido },
          puestaEnMarcha: { ia: true, hoja_aprendida: true, hoja: { activo: false, fase: "inactivo" } },
          bloqueado: false,
          conectado: true,
        });

        pintar(true);
        assert.strictEqual(contenedor.hidden, false);
        assert.strictEqual(elementosPorId["puesta-boton-aprender"].hidden, false);
        assert.ok(elementosPorId["puesta-estado-hoja"].textContent.startsWith("○"));

        pintar(false);
        assert.strictEqual(contenedor.hidden, true);
        """
    )


def test_aprender_muestra_progreso_foco_en_parar_y_motivo_con_textcontent() -> None:
    _ejecutar_node(
        """
        let llamadasAprender = 0;
        let llamadasParar = 0;
        const avisoPeligroso = '<img src=x onerror=alert(1)> No se ve bien el ArUco 10';
        const contenedor = document.createElement("section");
        const panel = montarPuestaEnMarcha(contenedor, {
          irAConfiguracion: () => {},
          aprender: async () => {
            llamadasAprender += 1;
            return { error: avisoPeligroso };
          },
          parar: () => { llamadasParar += 1; },
        });

        panel.actualizar({
          yolo: { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } },
          puestaEnMarcha: { ia: true, hoja_aprendida: false, hoja: { activo: false, fase: "inactivo", progreso: 0, aviso: "" } },
          bloqueado: false,
          conectado: true,
        });
        assert.strictEqual(elementosPorId["puesta-aviso-hoja"].getAttribute("aria-live"), "polite");
        assert.strictEqual(elementosPorId["puesta-texto-progreso"].getAttribute("aria-live"), "polite");

        elementosPorId["puesta-boton-aprender"].click();
        await vaciarMicrotareas();
        assert.strictEqual(llamadasAprender, 1);
        assert.strictEqual(elementosPorId["puesta-aviso-hoja"].textContent, avisoPeligroso);

        panel.actualizar({
          yolo: { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } },
          puestaEnMarcha: {
            ia: true,
            hoja_aprendida: false,
            hoja: { activo: true, fase: "girando", progreso: 45, aviso: "Girando despacio…" },
          },
          bloqueado: true,
          conectado: true,
        });
        assert.strictEqual(elementosPorId["puesta-boton-aprender"].hidden, true);
        assert.strictEqual(elementosPorId["puesta-boton-parar"].hidden, false);
        assert.strictEqual(elementosPorId["puesta-boton-parar"].disabled, false);
        assert.strictEqual(elementosPorId["puesta-boton-parar"].enfocado, true);
        assert.strictEqual(elementosPorId["puesta-progreso-hoja"].hidden, false);
        assert.strictEqual(elementosPorId["puesta-barra-contenedor"].getAttribute("role"), "progressbar");
        assert.strictEqual(elementosPorId["puesta-barra-contenedor"].getAttribute("aria-valuenow"), "45");
        assert.strictEqual(elementosPorId["puesta-texto-progreso"].textContent, "45 % · Girando despacio…");
        assert.strictEqual(elementosPorId["puesta-aviso-hoja"].textContent, "");

        elementosPorId["puesta-boton-parar"].click();
        assert.strictEqual(llamadasParar, 1);

        panel.actualizar({
          yolo: { disponible: true, malla_vigente: true, malla: { estado: "vigente", referencias: 4 } },
          puestaEnMarcha: {
            ia: true,
            hoja_aprendida: false,
            hoja: { activo: false, fase: "error", progreso: 0, aviso: "No se ha guardado la hoja." },
          },
          bloqueado: false,
          conectado: true,
        });
        assert.strictEqual(elementosPorId["puesta-aviso-hoja"].textContent, "No se ha guardado la hoja.");
        """
    )


def test_bloqueo_deshabilita_aprender_sin_ocultar_la_guia() -> None:
    _ejecutar_node(
        """
        const contenedor = document.createElement("section");
        const panel = montarPuestaEnMarcha(contenedor, {
          irAConfiguracion: () => {},
          aprender: async () => ({ aceptada: true }),
          parar: () => {},
        });
        panel.actualizar({
          yolo: { disponible: false, error: "<script>alert(1)</script>" },
          puestaEnMarcha: { ia: true, hoja_aprendida: false, hoja: { activo: false, fase: "inactivo", progreso: 0, aviso: "" } },
          bloqueado: true,
          conectado: true,
        });
        assert.strictEqual(contenedor.hidden, false);
        assert.strictEqual(elementosPorId["puesta-boton-aprender"].disabled, true);
        assert.strictEqual(
          elementosPorId["puesta-detalle-suelo"].textContent,
          "Trípode no disponible: <script>alert(1)</script>"
        );
        """
    )
