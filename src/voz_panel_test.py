from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

# --- Constantes ---

RUTA_VOZ_JS = Path(__file__).resolve().with_name("voz_panel.js")
TIMEOUT_NODE_SEGUNDOS = 10

PREAMBULO_DOM_VOZ_JS = r"""
const assert = require("assert");
const escuchasDocumento = {};
const escuchasVentana = {};
const temporizadores = new Map();
let siguienteTemporizador = 1;
let tiempoActual = 10000;
let innerHtmlUsado = false;
let pistasDetenidas = 0;
let contextosCerrados = 0;
let ultimoProcesador = null;

Date.now = () => tiempoActual;

function crearListaClases() {
  const clases = new Set();
  return {
    add: (...lista) => lista.forEach((item) => clases.add(item)),
    remove: (...lista) => lista.forEach((item) => clases.delete(item)),
    contains: (item) => clases.has(item),
  };
}

function crearNodo(etiqueta) {
  let textoInterno = "";
  const atributos = {};
  return {
    tagName: etiqueta.toUpperCase(),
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
    className: "",
    children: [],
    classList: crearListaClases(),
    escuchas: {},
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
    click() {
      if (this.escuchas.click) {
        return this.escuchas.click();
      }
      return undefined;
    },
  };
}

function recorrerNodos(raiz, acumulado = []) {
  acumulado.push(raiz);
  for (const hijo of raiz.children || []) {
    recorrerNodos(hijo, acumulado);
  }
  return acumulado;
}

function buscarBoton(raiz, texto) {
  return recorrerNodos(raiz).find(
    (nodo) => nodo.tagName === "BUTTON" && nodo.textContent === texto
  );
}

function simularAudio(amplitud) {
  const datos = new Float32Array(256);
  datos.fill(amplitud);
  ultimoProcesador.onaudioprocess({
    inputBuffer: { getChannelData: () => datos },
  });
}

global.document = {
  hidden: false,
  createElement: (etiqueta) => crearNodo(etiqueta),
  addEventListener: (tipo, manejador) => {
    escuchasDocumento[tipo] = manejador;
  },
};
global.window = {
  addEventListener: (tipo, manejador) => {
    escuchasVentana[tipo] = manejador;
  },
  AudioContext: class AudioContextFalso {
    constructor() {
      this.sampleRate = 16000;
      this.destination = {};
    }
    createMediaStreamSource() {
      return { connect() {}, disconnect() {} };
    }
    createScriptProcessor() {
      ultimoProcesador = {
        connect() {},
        disconnect() {},
        onaudioprocess: null,
      };
      return ultimoProcesador;
    }
    close() {
      contextosCerrados += 1;
      return Promise.resolve();
    }
  },
};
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
global.Blob = class BlobFalso {
  constructor(partes) {
    this.partes = partes;
  }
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
  const lista = Array.from(temporizadores.values());
  temporizadores.clear();
  for (const entrada of lista) {
    entrada.manejador();
  }
}
"""


# --- Internas ---


def _ejecutar_guion_node(codigo_prueba: str) -> None:
    ruta_node = shutil.which("node")
    if ruta_node is None:
        pytest.skip("Node.js no está disponible en el entorno")
    guion = (
        PREAMBULO_DOM_VOZ_JS
        + f"\nconst {{ montarVoz }} = require({str(RUTA_VOZ_JS)!r});\n"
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


def test_voz_panel_sin_resaltar_ni_botones_confirmacion() -> None:
    codigo = RUTA_VOZ_JS.read_text(encoding="utf-8")
    assert "resaltar" not in codigo
    _ejecutar_guion_node(
        """
        const contenedor = document.createElement("div");
        montarVoz(contenedor, {
          enviar: async (ruta) =>
            ruta === "/api/voz/estado"
              ? { disponible: false, motivo: "Falta instalar vosk." }
              : {},
          plan: () => {},
          parar: () => {},
        });
        await Promise.resolve();
        await Promise.resolve();
        assert.strictEqual(innerHtmlUsado, false);
        assert.strictEqual(buscarBoton(contenedor, "🎤 Hablar").disabled, true);
        assert.strictEqual(buscarBoton(contenedor, "Ir"), undefined);
        assert.strictEqual(buscarBoton(contenedor, "Girar"), undefined);
        assert.strictEqual(buscarBoton(contenedor, "Cancelar"), undefined);
        const nodos = recorrerNodos(contenedor);
        const alerta = nodos.find((nodo) => nodo.getAttribute("role") === "alert");
        assert.strictEqual(alerta.textContent, "Falta instalar vosk.");
        assert.ok(nodos.some((n) => n.textContent.includes("Escape, Espacio ni Parar")));
        """
    )


def test_globo_ayuda_se_abre_y_cierra() -> None:
    _ejecutar_guion_node(
        """
        const contenedor = document.createElement("div");
        const controlador = montarVoz(contenedor, {
          enviar: async () => ({ disponible: true, motivo: "" }),
          plan: () => {},
          parar: () => {},
        });
        await Promise.resolve();
        await Promise.resolve();
        const botonAyuda = buscarBoton(contenedor, "?");
        const globo = recorrerNodos(contenedor).find(
          (nodo) => nodo.getAttribute("role") === "tooltip"
        );
        assert.strictEqual(globo.hidden, true);
        botonAyuda.escuchas.focus();
        assert.strictEqual(globo.hidden, false);
        assert.ok(globo.textContent.includes("A: árbol"));
        controlador.limpiarPropuesta();
        assert.strictEqual(globo.hidden, true);
        botonAyuda.escuchas.mouseenter();
        assert.strictEqual(globo.hidden, false);
        controlador.detener();
        assert.strictEqual(globo.hidden, true);
        """
    )


@pytest.mark.parametrize(
    ("canal", "respuesta", "accion_esperada", "mensaje_esperado"),
    [
        (
            "texto",
            {
                "texto": "ve a G11",
                "orden": {
                    "accion": "plan",
                    "pasos": [{"accion": "ir", "casilla": "G11"}],
                    "resumen": "G11",
                },
                "origen": "reglas",
            },
            [{"tipo": "plan", "pasos": [{"accion": "ir", "casilla": "G11"}]}],
            "→ G11",
        ),
        (
            "texto",
            {
                "texto": "ve a G11",
                "orden": {
                    "accion": "plan",
                    "pasos": [{"accion": "ir", "casilla": "G11"}],
                    "resumen": "G11",
                },
                "motivo": "Sin IA: solo entiendo órdenes simples.",
                "origen": "reglas",
            },
            [{"tipo": "plan", "pasos": [{"accion": "ir", "casilla": "G11"}]}],
            "→ G11 — Sin IA: solo entiendo órdenes simples.",
        ),
        (
            "texto",
            {
                "texto": "muévete a H7 mientras giras a la derecha 90º",
                "orden": {
                    "accion": "plan",
                    "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                    "resumen": "H7 girando 90° a la derecha",
                },
                "origen": "reglas",
            },
            [
                {
                    "tipo": "plan",
                    "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                }
            ],
            "→ H7 girando 90° a la derecha",
        ),
        (
            "texto",
            {
                "texto": "muévete a H7 mientras giras a la derecha 90º",
                "orden": {
                    "accion": "plan",
                    "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                    "resumen": "H7 girando 90° a la derecha",
                },
                "origen": "ia",
            },
            [
                {
                    "tipo": "plan",
                    "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                }
            ],
            "→ H7 girando 90° a la derecha (IA)",
        ),
        (
            "texto",
            {"texto": "para", "orden": {"accion": "parar"}},
            [{"tipo": "parar"}],
            "→ Parando",
        ),
        (
            "texto",
            {"texto": "quieto", "orden": {"accion": "parar"}, "origen": "ia"},
            [{"tipo": "parar"}],
            "→ Parando (IA)",
        ),
        (
            "texto",
            {
                "texto": "nada",
                "orden": {"accion": "plan", "pasos": [], "resumen": ""},
                "origen": "ia",
                "motivo": "Plan vacío.",
            },
            [],
            "Plan vacío.",
        ),
        (
            "voz",
            {
                "texto": "gato once",
                "orden": {
                    "accion": "plan",
                    "pasos": [{"accion": "ir", "casilla": "G11"}],
                    "resumen": "G11",
                },
                "origen": "reglas",
            },
            [{"tipo": "plan", "pasos": [{"accion": "ir", "casilla": "G11"}]}],
            "gato once → G11",
        ),
        (
            "voz",
            {
                "texto": "ponte a noventa",
                "orden": {
                    "accion": "plan",
                    "pasos": [{"accion": "orientar", "rumbo": 90}],
                    "resumen": "Orientar a 90°",
                },
                "origen": "ia",
            },
            [{"tipo": "plan", "pasos": [{"accion": "orientar", "rumbo": 90}]}],
            "ponte a noventa → Orientar a 90° (IA)",
        ),
        (
            "voz",
            {"texto": "para", "orden": {"accion": "parar"}},
            [{"tipo": "parar"}],
            "para → Parando",
        ),
    ],
)
def test_ejecucion_directa_y_formato_mensaje(
    canal: str,
    respuesta: dict[str, Any],
    accion_esperada: list[dict[str, Any]],
    mensaje_esperado: str,
) -> None:
    carga = json.dumps(respuesta, ensure_ascii=False)
    esperada = json.dumps(accion_esperada, ensure_ascii=False)
    mensaje = json.dumps(mensaje_esperado, ensure_ascii=False)
    disparo = (
        """
        const campo = recorrerNodos(contenedor).find((n) => n.id === "voz-orden-escrita");
        campo.value = "orden";
        await buscarBoton(contenedor, "Enviar texto").click();
        """
        if canal == "texto"
        else """
        await buscarBoton(contenedor, "🎤 Hablar").click();
        simularAudio(0.2);
        tiempoActual += 1200;
        simularAudio(0.0);
        await Promise.resolve();
        await Promise.resolve();
        """
    )
    _ejecutar_guion_node(
        f"""
        const llamadas = [];
        let controlador = null;
        const contenedor = document.createElement("div");
        controlador = montarVoz(contenedor, {{
          enviar: async (ruta) => ruta === "/api/voz/estado" ? {{ disponible: true }} : {carga},
          plan: (pasos) => {{ llamadas.push({{ tipo: "plan", pasos }}); controlador.limpiarPropuesta(); }},
          parar: () => {{ llamadas.push({{ tipo: "parar" }}); controlador.limpiarPropuesta(); }},
        }});
        await Promise.resolve();
        await Promise.resolve();
        {disparo}
        const estadoTexto = recorrerNodos(contenedor).find((n) => n.getAttribute("role") === "status");
        assert.deepStrictEqual(llamadas, {esperada});
        assert.strictEqual(estadoTexto.textContent, {mensaje});
        """
    )


def test_opciones_ejecutan_plan_directamente_y_se_invalidan_al_limpiar() -> None:
    _ejecutar_guion_node(
        """
        const planes = [];
        const contenedor = document.createElement("div");
        const controlador = montarVoz(contenedor, {
          enviar: async (ruta) => ruta === "/api/voz/estado" ? { disponible: true } : {
            texto: "ge once", orden: null, opciones: ["G11", "B11"], motivo: "Elige una opción.",
          },
          plan: (pasos) => planes.push(pasos),
          parar: () => {},
        });
        await Promise.resolve();
        await Promise.resolve();
        await buscarBoton(contenedor, "🎤 Hablar").click();
        simularAudio(0.2);
        tiempoActual += 1200;
        simularAudio(0.0);
        await Promise.resolve();
        await Promise.resolve();
        const opcionG11 = buscarBoton(contenedor, "G11");
        controlador.limpiarPropuesta();
        opcionG11.click();
        assert.deepStrictEqual(planes, []);

        await buscarBoton(contenedor, "🎤 Hablar").click();
        simularAudio(0.2);
        tiempoActual += 1200;
        simularAudio(0.0);
        await Promise.resolve();
        await Promise.resolve();
        const opcionB11 = buscarBoton(contenedor, "B11");
        opcionB11.click();
        opcionB11.click();
        const estadoTexto = recorrerNodos(contenedor).find((n) => n.getAttribute("role") === "status");
        assert.deepStrictEqual(planes, [[{ accion: "ir", casilla: "B11" }]]);
        assert.strictEqual(estadoTexto.textContent, "ge once → B11");
        """
    )


@pytest.mark.parametrize("orden_llegada", ["primero_para", "primero_plan"])
def test_orden_nueva_no_aborta_parada_anterior_con_abort_signal(
    orden_llegada: str,
) -> None:
    _ejecutar_guion_node(
        f"""
        const eventos = [];
        const pendientes = [];
        const contenedor = document.createElement("div");
        montarVoz(contenedor, {{
          enviar: (ruta, cuerpo, signal) => ruta === "/api/voz/estado"
            ? Promise.resolve({{ disponible: true }})
            : new Promise((resolve, reject) => {{
                if (signal) {{
                  signal.addEventListener("abort", () => {{
                    eventos.push("abort:" + cuerpo.texto);
                    reject(new Error("Abortado"));
                  }});
                }}
                pendientes.push(() => resolve(
                  cuerpo.texto === "para"
                    ? {{ texto: "para", orden: {{ accion: "parar" }} }}
                    : {{
                        texto: "ve a G11",
                        orden: {{
                          accion: "plan",
                          pasos: [{{ accion: "ir", casilla: "G11" }}],
                          resumen: "G11",
                        }},
                      }}
                ));
              }}),
          plan: (pasos) => eventos.push("plan:" + pasos[0].casilla),
          parar: () => eventos.push("parar"),
        }});
        await Promise.resolve();
        await Promise.resolve();
        const campo = recorrerNodos(contenedor).find((n) => n.id === "voz-orden-escrita");
        const boton = buscarBoton(contenedor, "Enviar texto");
        campo.value = "para";
        boton.click();
        campo.value = "ve a G11";
        boton.click();
        if ({json.dumps(orden_llegada)} === "primero_para") {{
          pendientes[0]();
          await Promise.resolve();
          pendientes[1]();
        }} else {{
          pendientes[1]();
          await Promise.resolve();
          pendientes[0]();
        }}
        await Promise.resolve();
        await Promise.resolve();
        assert.ok(!eventos.includes("abort:para"));
        assert.strictEqual(eventos[eventos.length - 1], "parar");
        """
    )


@pytest.mark.parametrize(
    ("bloqueo", "orden", "acciones_esperadas", "mensaje_esperado"),
    [
        (
            "sin conexión con la base",
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "G11"}],
                "resumen": "G11",
            },
            [],
            "No puedo moverme: sin conexión con la base",
        ),
        (
            "viaje en curso",
            {
                "accion": "plan",
                "pasos": [{"accion": "girar", "grados": -90}],
                "resumen": "Girar 90° a la derecha",
            },
            [],
            "No puedo moverme: viaje en curso",
        ),
        (
            "sin conexión con la base",
            {"accion": "parar"},
            ["parar"],
            "→ Parando",
        ),
        (
            "",
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                "resumen": "H7 girando 90° a la derecha",
            },
            ["plan"],
            "→ H7 girando 90° a la derecha",
        ),
    ],
)
def test_motivo_bloqueo_impide_mover_y_no_bloquea_parar(
    bloqueo: str,
    orden: dict[str, Any],
    acciones_esperadas: list[str],
    mensaje_esperado: str,
) -> None:
    carga = json.dumps({"texto": "orden", "orden": orden, "origen": "reglas"})
    _ejecutar_guion_node(
        f"""
        const llamadas = [];
        const contenedor = document.createElement("div");
        montarVoz(contenedor, {{
          enviar: async (ruta) => ruta === "/api/voz/estado" ? {{ disponible: true }} : {carga},
          plan: () => llamadas.push("plan"),
          parar: () => llamadas.push("parar"),
          motivoBloqueo: () => {json.dumps(bloqueo)},
        }});
        await Promise.resolve();
        await Promise.resolve();
        const campo = recorrerNodos(contenedor).find((n) => n.id === "voz-orden-escrita");
        campo.value = "orden";
        await buscarBoton(contenedor, "Enviar texto").click();
        const estadoTexto = recorrerNodos(contenedor).find((n) => n.getAttribute("role") === "status");
        assert.deepStrictEqual(llamadas, {json.dumps(acciones_esperadas)});
        assert.strictEqual(estadoTexto.textContent, {json.dumps(mensaje_esperado)});
        """
    )


@pytest.mark.parametrize(
    ("evento_invalidacion", "mensaje_esperado"),
    [
        ("cancelar", ""),
        ("limpiarPropuesta", ""),
        (
            "anularOrden",
            "Orden anulada: has tomado tú el mando. Repítela cuando quieras.",
        ),
        ("escape", ""),
        ("detener", ""),
        ("ocultar", ""),
        ("noVisible", "Consultando…"),
        ("temporizador", "La respuesta ha tardado demasiado. Repite la orden."),
        ("reloj23s", "La respuesta ha tardado demasiado. Repite la orden."),
    ],
)
def test_invalidacion_descarta_movimiento_y_permite_parar(
    evento_invalidacion: str, mensaje_esperado: str
) -> None:
    _ejecutar_guion_node(
        f"""
        const acciones = [];
        const pendientes = [];
        let visible = true;
        const contenedor = document.createElement("div");
        const controlador = montarVoz(contenedor, {{
          enviar: (ruta) => ruta === "/api/voz/estado"
            ? Promise.resolve({{ disponible: true }})
            : new Promise((resolve) => pendientes.push(resolve)),
          plan: () => acciones.push("plan"),
          parar: () => acciones.push("parar"),
          estaVisible: () => visible,
        }});
        await Promise.resolve();
        await Promise.resolve();
        const campo = recorrerNodos(contenedor).find((n) => n.id === "voz-orden-escrita");
        const estadoTexto = recorrerNodos(contenedor).find((n) => n.getAttribute("role") === "status");
        const activarEvento = (nombre) => {{
          if (nombre === "cancelar") buscarBoton(contenedor, "Cancelar voz").click();
          if (nombre === "limpiarPropuesta") controlador.limpiarPropuesta();
          // La segunda tecla no puede borrar el aviso de la primera.
          if (nombre === "anularOrden") {{ controlador.anularOrden(); controlador.anularOrden(); }}
          if (nombre === "escape") escuchasDocumento.keydown({{ key: "Escape" }});
          if (nombre === "detener") controlador.detener();
          if (nombre === "ocultar") {{ document.hidden = true; escuchasDocumento.visibilitychange(); }}
          if (nombre === "noVisible") visible = false;
          if (nombre === "temporizador") dispararTemporizadores();
          if (nombre === "reloj23s") tiempoActual += 23000;
        }};
        campo.value = "gira";
        buscarBoton(contenedor, "Enviar texto").click();
        activarEvento({json.dumps(evento_invalidacion)});
        pendientes.shift()({{
          texto: "gira",
          orden: {{ accion: "plan", pasos: [{{ accion: "girar", grados: -90 }}], resumen: "Girar 90° a la derecha" }},
          origen: "ia",
        }});
        await Promise.resolve();
        await Promise.resolve();
        assert.deepStrictEqual(acciones, []);
        if ({json.dumps(evento_invalidacion)} !== "noVisible") {{
          assert.strictEqual(estadoTexto.textContent, {json.dumps(mensaje_esperado)});
        }}
        document.hidden = false;
        visible = true;
        campo.value = "para";
        buscarBoton(contenedor, "Enviar texto").click();
        activarEvento({json.dumps(evento_invalidacion)});
        pendientes.shift()({{ texto: "para", orden: {{ accion: "parar" }}, origen: "ia" }});
        await Promise.resolve();
        await Promise.resolve();
        assert.deepStrictEqual(acciones, ["parar"]);
        """
    )


@pytest.mark.parametrize(
    "interrupcion", ["limpiarPropuesta", "paraEscrita", "planEscrito"]
)
def test_interrupcion_durante_grabacion_descarta_audio(interrupcion: str) -> None:
    _ejecutar_guion_node(
        f"""
        const acciones = [];
        const envios = [];
        const contenedor = document.createElement("div");
        const controlador = montarVoz(contenedor, {{
          enviar: (ruta, cuerpo) => {{
            if (ruta === "/api/voz/estado") return Promise.resolve({{ disponible: true }});
            envios.push(ruta);
            if (cuerpo && cuerpo.texto === "para") {{
              return Promise.resolve({{ texto: "para", orden: {{ accion: "parar" }} }});
            }}
            if (cuerpo && cuerpo.texto === "ve a G11") {{
              return Promise.resolve({{
                texto: "ve a G11",
                orden: {{ accion: "plan", pasos: [{{ accion: "ir", casilla: "G11" }}], resumen: "G11" }},
              }});
            }}
            return Promise.resolve({{
              texto: "gira",
              orden: {{ accion: "plan", pasos: [{{ accion: "girar", grados: -90 }}], resumen: "Girar 90° a la derecha" }},
            }});
          }},
          plan: (pasos) => acciones.push("plan:" + pasos[0].accion),
          parar: () => acciones.push("parar"),
        }});
        await Promise.resolve();
        await Promise.resolve();
        await buscarBoton(contenedor, "🎤 Hablar").click();
        simularAudio(0.3);
        const campo = recorrerNodos(contenedor).find((n) => n.id === "voz-orden-escrita");
        if ({json.dumps(interrupcion)} === "limpiarPropuesta") controlador.limpiarPropuesta();
        if ({json.dumps(interrupcion)} === "paraEscrita") {{
          campo.value = "para";
          await buscarBoton(contenedor, "Enviar texto").click();
        }}
        if ({json.dumps(interrupcion)} === "planEscrito") {{
          campo.value = "ve a G11";
          await buscarBoton(contenedor, "Enviar texto").click();
        }}
        tiempoActual += 1200;
        simularAudio(0.0);
        await Promise.resolve();
        await Promise.resolve();
        assert.strictEqual(pistasDetenidas, 1);
        assert.ok(!acciones.includes("plan:girar"));
        assert.ok(!envios.some((ruta) => ruta.startsWith("/api/voz/reconocer")));
        """
    )


def test_doble_clic_y_doble_enter_envian_una_sola_orden() -> None:
    _ejecutar_guion_node(
        """
        const planes = [];
        let envios = 0;
        const contenedor = document.createElement("div");
        montarVoz(contenedor, {
          enviar: async (ruta, cuerpo) => {
            if (ruta === "/api/voz/estado") return { disponible: true };
            envios += 1;
            return cuerpo.texto === "ve a G11"
              ? {
                  texto: "ve a G11",
                  orden: { accion: "plan", pasos: [{ accion: "ir", casilla: "G11" }], resumen: "G11" },
                }
              : {
                  texto: "gira",
                  orden: { accion: "plan", pasos: [{ accion: "girar", grados: -90 }], resumen: "Girar 90° a la derecha" },
                };
          },
          plan: (pasos) => planes.push(pasos),
          parar: () => {},
        });
        await Promise.resolve();
        await Promise.resolve();
        const campo = recorrerNodos(contenedor).find((n) => n.id === "voz-orden-escrita");
        const botonEnviar = buscarBoton(contenedor, "Enviar texto");
        campo.value = "ve a G11";
        await Promise.all([botonEnviar.click(), botonEnviar.click()]);
        assert.strictEqual(envios, 1);
        assert.deepStrictEqual(planes, [[{ accion: "ir", casilla: "G11" }]]);
        campo.value = "gira";
        const tecla = { key: "Enter", repeat: false, preventDefault() {}, stopPropagation() {} };
        await Promise.all([
          campo.escuchas.keydown(tecla),
          campo.escuchas.keydown(tecla),
          campo.escuchas.keydown({ ...tecla, repeat: true }),
        ]);
        assert.strictEqual(envios, 2);
        assert.deepStrictEqual(planes[1], [{ accion: "girar", grados: -90 }]);
        """
    )


def test_carrera_microfono_y_limite_8s() -> None:
    _ejecutar_guion_node(
        """
        const pendientes = [];
        Object.defineProperty(global, "navigator", {
          configurable: true,
          value: {
            mediaDevices: {
              getUserMedia: () => new Promise((resolve) => pendientes.push(resolve)),
            },
          },
        });
        const crearFlujo = () => ({
          getTracks: () => [{ stop: () => { pistasDetenidas += 1; } }],
        });
        const contenedor = document.createElement("div");
        const controlador = montarVoz(contenedor, {
          enviar: async (ruta) => ruta === "/api/voz/estado" ? { disponible: true } : {},
          plan: () => {},
          parar: () => {},
        });
        await Promise.resolve();
        await Promise.resolve();
        const botonHablar = buscarBoton(contenedor, "🎤 Hablar");
        botonHablar.click();
        controlador.limpiarPropuesta();
        pendientes.shift()(crearFlujo());
        await Promise.resolve();
        assert.strictEqual(pistasDetenidas, 1);

        botonHablar.click();
        pendientes.shift()(crearFlujo());
        await Promise.resolve();
        simularAudio(0.2);
        tiempoActual += 8100;
        simularAudio(0.2);
        assert.strictEqual(pistasDetenidas, 2);
        assert.strictEqual(contextosCerrados, 1);
        """
    )
