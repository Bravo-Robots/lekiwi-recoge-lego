"use strict";

// --- Constantes ---

const TOTAL_MARCADORES_SUELO = 4;
const PROGRESO_MAXIMO = 100;
const FASES_CON_MOTIVO = new Set(["error", "sin_cambios", "detenido"]);

const TEXTO_TITULO = "Puesta en marcha";
const TEXTO_SUELO = "Los cuatro marcadores del suelo a la vista";
const TEXTO_IA = "Una IA puesta";
const TEXTO_SIN_IA =
  "Sin una IA, el robot no recoge piezas. ¿No tienes ninguna? Cierra LeKiwi y, con clic derecho en su icono, elige «Poner una IA gratuita».";
const TEXTO_HOJA = "Marcador del robot aprendido";
const TEXTO_INSTRUCCION_HOJA =
  "El robot da una vuelta despacio y vuelve. Deja un metro libre y sin cables que le estorben";
const TEXTO_ERROR_CONEXION = "No se pudo iniciar el aprendizaje.";

// --- Internas ---

function crearNodo(etiqueta, propiedades, texto) {
  const nodo = document.createElement(etiqueta);
  if (propiedades) Object.assign(nodo, propiedades);
  if (texto !== undefined) nodo.textContent = texto;
  return nodo;
}

function crearBoton(id, clase, texto) {
  return crearNodo(
    "button",
    { id, type: "button", className: "boton-accion " + clase },
    texto
  );
}

function agregarHijos(padre, hijos) {
  for (const hijo of hijos) padre.appendChild(hijo);
}

function escribirSiCambia(nodo, texto) {
  if (nodo.textContent !== texto) nodo.textContent = texto;
}

function describirFaltaSuelo(yolo) {
  if (!yolo) return "Trípode no conectado";
  if (!yolo.disponible) {
    return yolo.error ? `Trípode no disponible: ${yolo.error}` : "Trípode no disponible";
  }
  if (yolo.malla?.estado === "recalibrando") return "Recalibrando la malla…";
  const vistos = Number(yolo.malla?.referencias || 0);
  return `Se ven ${vistos} de ${TOTAL_MARCADORES_SUELO}`;
}

function crearFilaSuelo() {
  const item = crearNodo("li", { id: "puesta-item-suelo", className: "puesta-item" });
  const estado = crearNodo("span", { id: "puesta-estado-suelo", className: "puesta-estado" });
  const detalle = crearNodo("span", { id: "puesta-detalle-suelo", className: "puesta-detalle" });
  agregarHijos(item, [estado, detalle]);
  return { item, estado, detalle };
}

function crearFilaIa(alIrConfiguracion) {
  const item = crearNodo("li", { id: "puesta-item-ia", className: "puesta-item" });
  const estado = crearNodo("span", { id: "puesta-estado-ia", className: "puesta-estado" });
  const aviso = crearNodo("span", { id: "puesta-aviso-ia", className: "puesta-detalle" }, TEXTO_SIN_IA);
  const boton = crearBoton("puesta-boton-ia", "accion-primaria", "Ir a Configuración");
  boton.addEventListener("click", () => alIrConfiguracion());
  agregarHijos(item, [estado, aviso, boton]);
  return { item, estado, aviso, boton };
}

function crearBloqueProgresoHoja() {
  const bloque = crearNodo("div", { id: "puesta-progreso-hoja", className: "modelos-progreso", hidden: true });
  const contenedor = crearNodo("div", { id: "puesta-barra-contenedor", className: "barra-progreso-contenedor" });
  const relleno = crearNodo("div", { id: "puesta-barra-relleno", className: "barra-progreso-relleno" });
  const texto = crearNodo("span", { id: "puesta-texto-progreso", className: "puesta-detalle" });
  contenedor.setAttribute("role", "progressbar");
  contenedor.setAttribute("aria-valuemin", "0");
  contenedor.setAttribute("aria-valuemax", String(PROGRESO_MAXIMO));
  contenedor.setAttribute("aria-valuenow", "0");
  texto.setAttribute("role", "status");
  texto.setAttribute("aria-live", "polite");
  contenedor.appendChild(relleno);
  agregarHijos(bloque, [contenedor, texto]);
  return { bloque, contenedor, relleno, texto };
}

function crearFilaHoja(alAprender, alParar) {
  const item = crearNodo("li", { id: "puesta-item-hoja", className: "puesta-item puesta-item-hoja" });
  const cabecera = crearNodo("div", { className: "puesta-fila-cabecera" });
  const estado = crearNodo("span", { id: "puesta-estado-hoja", className: "puesta-estado" });
  const botonAprender = crearBoton("puesta-boton-aprender", "accion-primaria", "Aprender");
  const botonParar = crearBoton("puesta-boton-parar", "accion-detener", "Parar");
  botonParar.hidden = true;
  botonAprender.addEventListener("click", () => alAprender());
  botonParar.addEventListener("click", () => alParar());
  agregarHijos(cabecera, [estado, botonAprender, botonParar]);
  const instruccion = crearNodo("div", { id: "puesta-texto-hoja", className: "puesta-detalle" }, TEXTO_INSTRUCCION_HOJA);
  const progreso = crearBloqueProgresoHoja();
  const aviso = crearNodo("div", { id: "puesta-aviso-hoja", className: "aviso-error-accion" });
  aviso.setAttribute("role", "status");
  aviso.setAttribute("aria-live", "polite");
  agregarHijos(item, [cabecera, instruccion, progreso.bloque, aviso]);
  return { item, estado, botonAprender, botonParar, instruccion, progreso, aviso };
}

function construirEstructura(contenedor, acciones) {
  contenedor.textContent = "";
  const titulo = crearNodo("div", { className: "titulo-seccion" }, TEXTO_TITULO);
  const lista = crearNodo("ul", { id: "puesta-lista", className: "puesta-lista" });
  const suelo = crearFilaSuelo();
  const ia = crearFilaIa(acciones.irAConfiguracion);
  const hoja = crearFilaHoja(acciones.alAprender, acciones.parar);
  agregarHijos(lista, [suelo.item, ia.item, hoja.item]);
  agregarHijos(contenedor, [titulo, lista]);
  return { suelo, ia, hoja };
}

function pintarSuelo(nodos, yolo, sueloOk) {
  const marca = sueloOk ? "✓ " : "○ ";
  escribirSiCambia(nodos.suelo.estado, marca + TEXTO_SUELO);
  nodos.suelo.item.classList.toggle("puesta-ok", sueloOk);
  nodos.suelo.detalle.hidden = sueloOk;
  escribirSiCambia(nodos.suelo.detalle, sueloOk ? "" : describirFaltaSuelo(yolo));
}

function pintarIa(nodos, iaOk) {
  const marca = iaOk ? "✓ " : "○ ";
  escribirSiCambia(nodos.ia.estado, marca + TEXTO_IA);
  nodos.ia.item.classList.toggle("puesta-ok", iaOk);
  nodos.ia.aviso.hidden = iaOk;
  nodos.ia.boton.hidden = iaOk;
}

function pintarProgresoHoja(nodosHoja, hoja) {
  const activa = Boolean(hoja.activo);
  nodosHoja.progreso.bloque.hidden = !activa;
  if (!activa) return;
  const porcentaje = Math.max(0, Math.min(PROGRESO_MAXIMO, Number(hoja.progreso || 0)));
  nodosHoja.progreso.relleno.style.width = `${porcentaje}%`;
  nodosHoja.progreso.contenedor.setAttribute("aria-valuenow", String(Math.round(porcentaje)));
  const texto = hoja.aviso ? `${Math.round(porcentaje)} % · ${hoja.aviso}` : `${Math.round(porcentaje)} %`;
  escribirSiCambia(nodosHoja.progreso.texto, texto);
}

function motivoHoja(hoja, errorLocal) {
  if (hoja.activo) return "";
  if (errorLocal) return errorLocal;
  if (FASES_CON_MOTIVO.has(hoja.fase) && hoja.aviso) return hoja.aviso;
  return "";
}

function hojaLista({ puestaEnMarcha, yolo }) {
  return Boolean(puestaEnMarcha.hoja_aprendida)
    && !puestaEnMarcha.hoja?.activo
    && !yolo?.aruco_robot_movido;
}

function pintarHoja(nodosHoja, datos, estado) {
  const hoja = datos.puestaEnMarcha.hoja || {};
  const activa = Boolean(hoja.activo);
  const hojaOk = hojaLista(datos);
  escribirSiCambia(nodosHoja.estado, (hojaOk ? "✓ " : "○ ") + TEXTO_HOJA);
  nodosHoja.item.classList.toggle("puesta-ok", hojaOk);
  nodosHoja.instruccion.hidden = hojaOk;
  nodosHoja.botonAprender.hidden = hojaOk || activa;
  nodosHoja.botonAprender.disabled = !datos.conectado || Boolean(datos.bloqueado) || estado.enviando;
  nodosHoja.botonParar.hidden = !activa;
  nodosHoja.botonParar.disabled = !datos.conectado;
  pintarProgresoHoja(nodosHoja, hoja);
  escribirSiCambia(nodosHoja.aviso, hojaOk ? "" : motivoHoja(hoja, estado.errorLocal));
}

function enfocarSiCambiaFase(nodosHoja, estabaActiva, activa) {
  if (!estabaActiva && activa && typeof nodosHoja.botonParar.focus === "function") {
    nodosHoja.botonParar.focus();
  }
}

// --- API pública ---

function montarPuestaEnMarcha(contenedor, acciones) {
  const estado = { enviando: false, errorLocal: "", activaAntes: false, ultimosDatos: null };
  let nodos = null;

  async function iniciarAprendizaje() {
    if (estado.enviando) return;
    estado.enviando = true;
    estado.errorLocal = "";
    repintar();
    try {
      const respuesta = await acciones.aprender();
      if (respuesta && respuesta.error) estado.errorLocal = respuesta.error;
    } catch (_error) {
      estado.errorLocal = TEXTO_ERROR_CONEXION;
    } finally {
      estado.enviando = false;
      repintar();
    }
  }

  function repintar() {
    const datos = estado.ultimosDatos;
    if (!datos || !datos.puestaEnMarcha) {
      contenedor.hidden = true;
      return;
    }
    const sueloOk = Boolean(datos.yolo?.disponible && datos.yolo?.malla_vigente);
    const iaOk = Boolean(datos.puestaEnMarcha.ia);
    const hoja = datos.puestaEnMarcha.hoja || {};
    const activa = Boolean(hoja.activo);
    const hojaOk = hojaLista(datos);
    if (activa) estado.errorLocal = "";
    contenedor.hidden = sueloOk && iaOk && hojaOk;
    if (!contenedor.hidden) {
      pintarSuelo(nodos, datos.yolo, sueloOk);
      pintarIa(nodos, iaOk);
      pintarHoja(nodos.hoja, datos, estado);
      enfocarSiCambiaFase(nodos.hoja, estado.activaAntes, activa);
    }
    estado.activaAntes = activa;
  }

  nodos = construirEstructura(contenedor, {
    irAConfiguracion: () => acciones.irAConfiguracion(),
    alAprender: iniciarAprendizaje,
    parar: () => acciones.parar(),
  });

  return {
    actualizar(datos) {
      estado.ultimosDatos = datos;
      repintar();
    },
    limpiarError() {
      estado.errorLocal = "";
      repintar();
    },
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarPuestaEnMarcha = montarPuestaEnMarcha;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarPuestaEnMarcha };
}
