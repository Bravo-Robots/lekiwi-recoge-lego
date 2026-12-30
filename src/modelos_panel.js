"use strict";

// --- Constantes ---

const ID_FABRICA = "last";
const OPCION_ANADIR = "__anadir__";
const TEXTO_ANADIR = "+ Añadir modelo…";
const EJEMPLO_MODELO = "usuario/mi-agarre";
const BYTES_POR_GB = 1e9;
const PORCENTAJE_MAXIMO = 100;
const INTERVALO_CONSULTA_MS = 500;
const MENSAJE_CAMBIANDO = "Cargando el modelo, puede tardar unos minutos";
const MENSAJE_DESCARGANDO = "Añadiendo el modelo…";
const MENSAJE_PREPARANDO = "Preparando la descarga…";
const MENSAJE_QUITADO = "Modelo quitado de la lista.";
const MENSAJE_DEMOS_ABIERTA = "Carpeta de demos abierta.";
const MENSAJE_SIN_CONEXION = "No se pudo conectar con el servidor.";
const RUTA_ESTADO = "/api/modelos";
const RUTA_ANADIR = "/api/modelos/anadir";
const RUTA_ELEGIR = "/api/modelos/elegir";
const RUTA_QUITAR = "/api/modelos/quitar";
const RUTA_ABRIR_DEMOS = "/api/demos/abrir";

// --- Internas ---

function crearNodo(etiqueta, propiedades, texto) {
  const nodo = document.createElement(etiqueta);
  if (propiedades) Object.assign(nodo, propiedades);
  if (texto !== undefined) nodo.textContent = texto;
  return nodo;
}

function crearBoton(id, clase, texto) {
  return crearNodo("button", { id, type: "button", className: "boton-accion " + clase }, texto);
}

function agregarHijos(padre, hijos) {
  for (const hijo of hijos) padre.appendChild(hijo);
}

function escribirSiCambia(nodo, texto) {
  // Reescribir el mismo texto haría que el lector de pantalla lo repita.
  if (nodo.textContent !== texto) nodo.textContent = texto;
}

function formatearGigabytes(bytes) {
  return (Number(bytes || 0) / BYTES_POR_GB).toFixed(1).replace(".", ",");
}

function textoProgreso(hecho, total) {
  if (!total || total <= 0) return MENSAJE_PREPARANDO;
  return `${formatearGigabytes(hecho)} de ${formatearGigabytes(total)} GB`;
}

function crearNodosPanel() {
  return {
    grupoModelos: crearNodo("div", { className: "modelos-grupo", hidden: true }),
    selector: crearNodo("select", { id: "selector-modelo-agarre", className: "campo-lugar" }),
    botonUsar: crearBoton("boton-usar-modelo", "accion-primaria", "Usar"),
    botonQuitar: crearBoton("boton-quitar-modelo", "accion-descartar", "Quitar"),
    bloqueAnadir: crearNodo("div", { className: "modelos-fila", hidden: true }),
    campoOrigen: crearNodo("input", {
      id: "campo-origen-modelo",
      className: "campo-lugar",
      type: "text",
      placeholder: EJEMPLO_MODELO,
    }),
    botonConfirmarAnadir: crearBoton("boton-confirmar-anadir", "accion-primaria", "Añadir"),
    botonCancelarAnadir: crearBoton("boton-cancelar-anadir", "accion-pausa", "Cancelar"),
    bloqueConfirmarQuitar: crearNodo("div", { className: "modelos-fila", hidden: true }),
    textoConfirmarQuitar: crearNodo("span", { id: "texto-confirmar-quitar" }),
    botonConfirmarQuitar: crearBoton("boton-confirmar-quitar", "accion-detener", "Sí, quitar"),
    botonCancelarQuitar: crearBoton("boton-cancelar-quitar", "accion-pausa", "Cancelar"),
    bloqueProgreso: crearNodo("div", { className: "modelos-progreso", hidden: true }),
    barraContenedor: crearNodo("div", { id: "barra-modelo-contenedor", className: "barra-progreso-contenedor" }),
    barraRelleno: crearNodo("div", { id: "barra-modelo-relleno", className: "barra-progreso-relleno" }),
    textoProgreso: crearNodo("span", { id: "texto-progreso-modelo" }),
    botonAbrirDemos: crearBoton("boton-abrir-demos", "accion-pausa", "Abrir carpeta de demos"),
    rutaDemos: crearNodo("span", { id: "ruta-carpeta-demos", className: "ruta-demos" }),
    estado: crearNodo("div", { id: "estado-modelos", className: "modelos-estado" }),
  };
}

function configurarAccesibilidad(nodos) {
  nodos.botonUsar.hidden = true;
  nodos.botonQuitar.hidden = true;
  nodos.campoOrigen.setAttribute("autocomplete", "off");
  nodos.campoOrigen.setAttribute("spellcheck", "false");
  nodos.barraContenedor.setAttribute("role", "progressbar");
  nodos.barraContenedor.setAttribute("aria-valuemin", "0");
  nodos.barraContenedor.setAttribute("aria-valuemax", String(PORCENTAJE_MAXIMO));
  nodos.barraContenedor.setAttribute("aria-valuenow", "0");
  nodos.estado.setAttribute("role", "status");
  nodos.estado.setAttribute("aria-live", "polite");
}

function construirEstructura(contenedor) {
  contenedor.textContent = "";
  const nodos = crearNodosPanel();
  configurarAccesibilidad(nodos);
  const filaSelector = crearNodo("div", { className: "modelos-fila" });
  const etiquetaSelector = crearNodo("label", { htmlFor: nodos.selector.id }, "Modelo de agarre");
  agregarHijos(filaSelector, [etiquetaSelector, nodos.selector, nodos.botonUsar, nodos.botonQuitar]);
  const etiquetaOrigen = crearNodo("label", { htmlFor: nodos.campoOrigen.id }, "Modelo o carpeta");
  agregarHijos(nodos.bloqueAnadir, [
    etiquetaOrigen, nodos.campoOrigen, nodos.botonConfirmarAnadir, nodos.botonCancelarAnadir,
  ]);
  agregarHijos(nodos.bloqueConfirmarQuitar, [
    nodos.textoConfirmarQuitar, nodos.botonConfirmarQuitar, nodos.botonCancelarQuitar,
  ]);
  nodos.barraContenedor.appendChild(nodos.barraRelleno);
  agregarHijos(nodos.bloqueProgreso, [nodos.barraContenedor, nodos.textoProgreso]);
  agregarHijos(nodos.grupoModelos, [
    filaSelector, nodos.bloqueAnadir, nodos.bloqueConfirmarQuitar, nodos.bloqueProgreso,
  ]);
  const filaDemos = crearNodo("div", { className: "modelos-fila modelos-demos" });
  agregarHijos(filaDemos, [nodos.botonAbrirDemos, nodos.rutaDemos]);
  agregarHijos(contenedor, [nodos.grupoModelos, filaDemos, nodos.estado]);
  return nodos;
}

function crearEstadoInicial() {
  return {
    admin: false,
    bloqueado: false,
    enviando: false,
    cargando: false,
    datos: null,
    claveLista: "",
    idPendienteQuitar: "",
    ultimoAvisoServidor: "",
    temporizador: null,
  };
}

function pintarOpciones(nodos, datos, seleccionActual) {
  const modelos = Array.isArray(datos.modelos) ? datos.modelos : [];
  nodos.selector.textContent = "";
  for (const modelo of modelos) {
    nodos.selector.appendChild(crearNodo("option", { value: modelo.id }, modelo.nombre));
  }
  nodos.selector.appendChild(crearNodo("option", { value: OPCION_ANADIR }, TEXTO_ANADIR));
  const idsValidos = new Set(modelos.map((modelo) => modelo.id));
  idsValidos.add(OPCION_ANADIR);
  nodos.selector.value = idsValidos.has(seleccionActual) ? seleccionActual : datos.elegido || ID_FABRICA;
}

function pintarProgreso(nodos, datos) {
  const descargando = datos.tarea === "añadiendo";
  nodos.bloqueProgreso.hidden = !descargando;
  if (!descargando) return;
  const porcentaje = datos.total > 0
    ? Math.min(PORCENTAJE_MAXIMO, (datos.hecho / datos.total) * PORCENTAJE_MAXIMO)
    : 0;
  nodos.barraRelleno.style.width = `${porcentaje}%`;
  nodos.barraContenedor.setAttribute("aria-valuenow", String(Math.round(porcentaje)));
  escribirSiCambia(nodos.textoProgreso, textoProgreso(datos.hecho, datos.total));
}

function pintarBotones(nodos, estado) {
  const datos = estado.datos;
  const ocupado = Boolean(datos && datos.tarea);
  const deshabilitado = !estado.admin || estado.bloqueado || ocupado || estado.enviando;
  const seleccionado = nodos.selector.value;
  const enAnadir = seleccionado === OPCION_ANADIR;
  nodos.selector.disabled = deshabilitado;
  nodos.botonUsar.hidden = !datos?.disponible || enAnadir || ocupado || seleccionado === datos.elegido;
  nodos.botonUsar.disabled = deshabilitado;
  nodos.botonQuitar.hidden = !datos?.disponible || enAnadir || ocupado || seleccionado === ID_FABRICA;
  nodos.botonQuitar.disabled = deshabilitado;
  nodos.botonConfirmarAnadir.disabled = deshabilitado;
  nodos.botonConfirmarQuitar.disabled = deshabilitado;
  nodos.botonAbrirDemos.disabled = !estado.admin || estado.enviando;
}

function actualizarMensajeServidor(nodos, estado, tareaAnterior) {
  const datos = estado.datos;
  if (datos.tarea === "añadiendo") {
    escribirSiCambia(nodos.estado, MENSAJE_DESCARGANDO);
    return;
  }
  if (datos.tarea === "cambiando") {
    escribirSiCambia(nodos.estado, MENSAJE_CAMBIANDO);
    return;
  }
  const aviso = datos.aviso || "";
  if (tareaAnterior || (aviso && aviso !== estado.ultimoAvisoServidor)) {
    escribirSiCambia(nodos.estado, aviso);
  }
  estado.ultimoAvisoServidor = aviso;
}

function enfocar(nodo) {
  if (typeof nodo.focus === "function") nodo.focus();
}

function detenerConsulta(estado) {
  if (estado.temporizador !== null) clearTimeout(estado.temporizador);
  estado.temporizador = null;
}

function cerrarFormularios(nodos, estado, devolverFoco) {
  nodos.bloqueAnadir.hidden = true;
  nodos.bloqueConfirmarQuitar.hidden = true;
  estado.idPendienteQuitar = "";
  if (nodos.selector.value === OPCION_ANADIR && estado.datos?.elegido) {
    nodos.selector.value = estado.datos.elegido;
  }
  pintarBotones(nodos, estado);
  if (devolverFoco) enfocar(nodos.selector);
}

function abrirConfirmacionQuitar(nodos, estado) {
  const identificador = nodos.selector.value;
  const modelo = (estado.datos?.modelos || []).find((item) => item.id === identificador);
  if (!modelo || identificador === ID_FABRICA) return;
  estado.idPendienteQuitar = identificador;
  nodos.bloqueAnadir.hidden = true;
  nodos.textoConfirmarQuitar.textContent =
    `¿Quitar «${modelo.nombre}» de la lista? El archivo original de Hugging Face o de tu carpeta no se borra.`;
  nodos.bloqueConfirmarQuitar.hidden = false;
  enfocar(nodos.botonCancelarQuitar);
}

function aplicarEstadoServidor(nodos, estado, datos) {
  const tareaAnterior = estado.datos?.tarea || null;
  estado.datos = datos;
  nodos.grupoModelos.hidden = !datos.disponible;
  if (datos.carpeta_demos) escribirSiCambia(nodos.rutaDemos, datos.carpeta_demos);
  if (datos.disponible) {
    const clave = JSON.stringify(datos.modelos || []);
    const seleccion = tareaAnterior && !datos.tarea ? datos.elegido : nodos.selector.value || datos.elegido;
    if (clave !== estado.claveLista || (tareaAnterior && !datos.tarea)) {
      estado.claveLista = clave;
      pintarOpciones(nodos, datos, seleccion);
    }
    pintarProgreso(nodos, datos);
    actualizarMensajeServidor(nodos, estado, tareaAnterior);
  }
  pintarBotones(nodos, estado);
}

function vincularSelector(nodos, estado) {
  nodos.selector.addEventListener("change", () => {
    nodos.bloqueConfirmarQuitar.hidden = true;
    estado.idPendienteQuitar = "";
    const anadiendo = nodos.selector.value === OPCION_ANADIR;
    nodos.bloqueAnadir.hidden = !anadiendo;
    if (anadiendo) {
      nodos.campoOrigen.value = "";
      enfocar(nodos.campoOrigen);
    }
    pintarBotones(nodos, estado);
  });
  nodos.campoOrigen.addEventListener("keydown", (evento) => {
    if (evento.code === "Enter" || evento.key === "Enter") {
      evento.preventDefault();
      nodos.botonConfirmarAnadir.click();
    }
  });
  nodos.botonCancelarAnadir.addEventListener("click", () => cerrarFormularios(nodos, estado, true));
  nodos.botonQuitar.addEventListener("click", () => abrirConfirmacionQuitar(nodos, estado));
  nodos.botonCancelarQuitar.addEventListener("click", () => cerrarFormularios(nodos, estado, true));
}

function vincularAcciones(nodos, estado, operaciones) {
  nodos.botonUsar.addEventListener("click", () => {
    operaciones.enviar(RUTA_ELEGIR, { id: nodos.selector.value }, () => {
      escribirSiCambia(nodos.estado, MENSAJE_CAMBIANDO);
      operaciones.cargar();
    });
  });
  nodos.botonConfirmarAnadir.addEventListener("click", () => {
    operaciones.enviar(RUTA_ANADIR, { origen: nodos.campoOrigen.value.trim() }, () => {
      cerrarFormularios(nodos, estado, false);
      operaciones.cargar();
    });
  });
  nodos.botonConfirmarQuitar.addEventListener("click", () => {
    operaciones.enviar(RUTA_QUITAR, { id: estado.idPendienteQuitar }, () => {
      cerrarFormularios(nodos, estado, false);
      if (estado.datos?.elegido) nodos.selector.value = estado.datos.elegido;
      escribirSiCambia(nodos.estado, MENSAJE_QUITADO);
      operaciones.cargar();
    });
  });
  nodos.botonAbrirDemos.addEventListener("click", () => {
    operaciones.enviar(RUTA_ABRIR_DEMOS, {}, () => {
      escribirSiCambia(nodos.estado, MENSAJE_DEMOS_ABIERTA);
    });
  });
}

function crearOperaciones(nodos, estado, acciones) {
  async function pedir(ruta, cuerpo) {
    try {
      return await acciones.pedir(ruta, cuerpo);
    } catch (_error) {
      return { error: MENSAJE_SIN_CONEXION };
    }
  }

  async function cargar() {
    if (!estado.admin || estado.cargando) return;
    estado.cargando = true;
    const respuesta = await pedir(RUTA_ESTADO);
    estado.cargando = false;
    if (!estado.admin || !respuesta) return;
    if (respuesta.error) return escribirSiCambia(nodos.estado, respuesta.error);
    aplicarEstadoServidor(nodos, estado, respuesta);
    detenerConsulta(estado);
    if (respuesta.tarea && estado.admin) {
      estado.temporizador = setTimeout(() => { estado.temporizador = null; cargar(); }, INTERVALO_CONSULTA_MS);
    }
  }

  async function enviar(ruta, cuerpo, alAceptar) {
    if (!estado.admin || estado.enviando) return;
    estado.enviando = true;
    pintarBotones(nodos, estado);
    const respuesta = await pedir(ruta, cuerpo);
    estado.enviando = false;
    pintarBotones(nodos, estado);
    if (!estado.admin) return;
    if (respuesta?.error) return escribirSiCambia(nodos.estado, respuesta.error);
    alAceptar();
  }

  return { cargar, enviar };
}

function limpiarAlSalirAdmin(nodos, estado) {
  detenerConsulta(estado);
  cerrarFormularios(nodos, estado, false);
  estado.datos = null;
  estado.claveLista = "";
  nodos.grupoModelos.hidden = true;
  nodos.bloqueProgreso.hidden = true;
  escribirSiCambia(nodos.estado, "");
}

// --- API pública ---

function montarModelos(contenedor, acciones) {
  const nodos = construirEstructura(contenedor);
  const estado = crearEstadoInicial();
  const operaciones = crearOperaciones(nodos, estado, acciones);
  vincularSelector(nodos, estado);
  vincularAcciones(nodos, estado, operaciones);
  return {
    actualizarAdmin(activo) {
      const ahora = Boolean(activo);
      const cambio = estado.admin !== ahora;
      estado.admin = ahora;
      contenedor.hidden = !ahora;
      if (!ahora) return limpiarAlSalirAdmin(nodos, estado);
      pintarBotones(nodos, estado);
      if (cambio || !estado.datos) operaciones.cargar();
    },
    actualizarCarpeta(ruta) {
      if (ruta) escribirSiCambia(nodos.rutaDemos, ruta);
    },
    actualizarBloqueo(bloqueado) {
      estado.bloqueado = Boolean(bloqueado);
      pintarBotones(nodos, estado);
    },
    recargar() {
      if (estado.admin) operaciones.cargar();
    },
    detener() {
      detenerConsulta(estado);
    },
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarModelos = montarModelos;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarModelos };
}
