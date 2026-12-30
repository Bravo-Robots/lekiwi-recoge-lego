"use strict";

// --- Constantes ---

const RUTA_DEMOS = "/api/demos";
const RUTA_BORRAR = "/api/demos/borrar";
const RUTA_DESHACER = "/api/demos/deshacer";
const RUTA_NUEVO = "/api/demos/nuevo";
const RUTA_VOLVER = "/api/demos/volver";

const COLUMNAS_TABLA = 5;
const MENSAJE_SIN_CONEXION = "No se pudo conectar con el servidor.";
const MENSAJE_SIN_DEMOS = "Todavía no hay demos guardadas.";
const AVISO_TARDANZA = "Esto puede tardar unos segundos; mientras tanto no se puede grabar.";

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

function enfocar(nodo) {
  if (nodo && typeof nodo.focus === "function") nodo.focus();
}

function formatearSegundos(valor) {
  return `${Number(valor || 0).toFixed(1)} s`;
}

function textoResumenConteo(cantidad, ocupado) {
  if (ocupado) return "Actualizando demos…";
  return cantidad === 1 ? "1 demo" : `${cantidad} demos`;
}

function crearCabeceraTabla() {
  const cabecera = crearNodo("thead");
  const fila = crearNodo("tr");
  for (const titulo of ["#", "Pieza", "Color", "Segundos", "Acción"]) {
    fila.appendChild(crearNodo("th", null, titulo));
  }
  cabecera.appendChild(fila);
  return cabecera;
}

function crearNodosPanel() {
  const desplegable = crearNodo("details", { id: "desplegable-demos", className: "desplegable" });
  const resumen = crearNodo("summary");
  const resumenConteo = crearNodo("span", { id: "demos-resumen-conteo" }, "0 demos");
  resumenConteo.setAttribute("role", "status");
  agregarHijos(resumen, [crearNodo("span", null, "Demos guardadas"), resumenConteo]);
  const contenido = crearNodo("div", { className: "demos-contenido" });
  const barraAcciones = crearNodo("div", { className: "modelos-fila" });
  const botonDeshacer = crearBoton("boton-deshacer-demo", "accion-pausa", "Deshacer último borrado");
  botonDeshacer.hidden = true;
  const botonNuevo = crearBoton("boton-nuevo-dataset", "accion-descartar", "Empezar dataset nuevo");
  agregarHijos(barraAcciones, [botonDeshacer, botonNuevo]);
  const bloqueApartados = crearNodo("div", { id: "bloque-apartados", className: "modelos-fila", hidden: true });
  const etiquetaApartados = crearNodo("label", { htmlFor: "selector-apartados" }, "Datasets apartados");
  const selectorApartados = crearNodo("select", { id: "selector-apartados", className: "campo-lugar" });
  const botonVolver = crearBoton("boton-volver-apartado", "accion-primaria", "Volver a este dataset");
  agregarHijos(bloqueApartados, [etiquetaApartados, selectorApartados, botonVolver]);
  return {
    desplegable,
    resumen,
    resumenConteo,
    contenido,
    barraAcciones,
    botonDeshacer,
    botonNuevo,
    bloqueApartados,
    selectorApartados,
    botonVolver,
  };
}

function crearNodosConfirmacionYTabla() {
  const bloqueConfirmar = crearNodo("div", { id: "bloque-confirmar-demo", className: "ultima-demo alerta", hidden: true });
  const textoConfirmar = crearNodo("span", { id: "texto-confirmar-demo" });
  const botonConfirmar = crearBoton("boton-confirmar-demo", "accion-detener", "Sí, confirmar");
  const botonCancelar = crearBoton("boton-cancelar-demo", "accion-pausa", "Cancelar");
  agregarHijos(bloqueConfirmar, [textoConfirmar, botonConfirmar, botonCancelar]);
  const estado = crearNodo("div", { id: "estado-demos", className: "modelos-estado" });
  estado.setAttribute("role", "status");
  estado.setAttribute("aria-live", "polite");
  const envoltorioTabla = crearNodo("div", { className: "yolo-lista-contenedor" });
  const tabla = crearNodo("table", { id: "tabla-demos-guardadas", className: "tabla-videos-yolo" });
  tabla.setAttribute("aria-label", "Demos guardadas");
  const cuerpoTabla = crearNodo("tbody", { id: "lista-demos-guardadas" });
  agregarHijos(tabla, [crearCabeceraTabla(), cuerpoTabla]);
  envoltorioTabla.appendChild(tabla);
  return { bloqueConfirmar, textoConfirmar, botonConfirmar, botonCancelar, estado, envoltorioTabla, cuerpoTabla };
}

function construirEstructura(contenedor) {
  contenedor.textContent = "";
  const nodos = { ...crearNodosPanel(), ...crearNodosConfirmacionYTabla() };
  agregarHijos(nodos.contenido, [
    nodos.barraAcciones,
    nodos.bloqueApartados,
    nodos.bloqueConfirmar,
    nodos.estado,
    nodos.envoltorioTabla,
  ]);
  agregarHijos(nodos.desplegable, [nodos.resumen, nodos.contenido]);
  contenedor.appendChild(nodos.desplegable);
  return nodos;
}

function crearEstadoInicial() {
  return {
    admin: false,
    bloqueado: false,
    enviando: false,
    cargando: false,
    ocupadoServidor: false,
    demos: [],
    apartados: [],
    puedeDeshacer: false,
    conteoExterno: null,
    confirmacion: null,
    focoPrevio: null,
  };
}

function accionesDeshabilitadas(estado) {
  return !estado.admin || estado.bloqueado || estado.enviando || estado.ocupadoServidor;
}

function cerrarConfirmacion(nodos, estado, devolverFoco) {
  const foco = estado.focoPrevio;
  estado.confirmacion = null;
  estado.focoPrevio = null;
  nodos.bloqueConfirmar.hidden = true;
  escribirSiCambia(nodos.textoConfirmar, "");
  if (devolverFoco) enfocar(foco);
}

function abrirConfirmacion(nodos, estado, configuracion) {
  if (accionesDeshabilitadas(estado)) return;
  estado.confirmacion = configuracion;
  estado.focoPrevio = configuracion.origen || null;
  nodos.textoConfirmar.textContent = configuracion.pregunta;
  nodos.botonConfirmar.textContent = configuracion.textoConfirmar;
  nodos.bloqueConfirmar.hidden = false;
  enfocar(nodos.botonCancelar);
}

function pintarApartados(nodos, estado) {
  const apartados = estado.apartados;
  nodos.bloqueApartados.hidden = apartados.length === 0;
  const anterior = nodos.selectorApartados.value;
  nodos.selectorApartados.textContent = "";
  for (const apartado of apartados) {
    const sufijo = apartado.demos === 1 ? "1 demo" : `${apartado.demos} demos`;
    const etiqueta = `${apartado.nombre} (${sufijo})`;
    nodos.selectorApartados.appendChild(crearNodo("option", { value: apartado.nombre }, etiqueta));
  }
  const nombres = new Set(apartados.map((item) => item.nombre));
  if (nombres.has(anterior)) {
    nodos.selectorApartados.value = anterior;
  } else if (apartados.length > 0) {
    nodos.selectorApartados.value = apartados[0].nombre;
  }
}

function crearFilaDemo(demo, deshabilitado, alPedirBorrado) {
  const fila = crearNodo("tr");
  const valores = [
    `#${demo.numero}`,
    String(demo.pieza || ""),
    String(demo.color || ""),
    formatearSegundos(demo.segundos),
  ];
  for (const texto of valores) {
    fila.appendChild(crearNodo("td", null, texto));
  }
  const celdaAccion = crearNodo("td");
  const boton = crearBoton("", "accion-descartar", "Borrar");
  boton.disabled = deshabilitado;
  boton.setAttribute("aria-label", `Borrar demo #${demo.numero}`);
  boton.addEventListener("click", () => alPedirBorrado(demo, boton));
  celdaAccion.appendChild(boton);
  fila.appendChild(celdaAccion);
  return fila;
}

function pintarTablaDemos(nodos, estado, alPedirBorrado) {
  nodos.cuerpoTabla.textContent = "";
  const deshabilitado = accionesDeshabilitadas(estado);
  if (estado.demos.length === 0) {
    const fila = crearNodo("tr");
    const celda = crearNodo("td", { colSpan: COLUMNAS_TABLA }, MENSAJE_SIN_DEMOS);
    fila.appendChild(celda);
    nodos.cuerpoTabla.appendChild(fila);
    return;
  }
  for (const demo of estado.demos) {
    nodos.cuerpoTabla.appendChild(crearFilaDemo(demo, deshabilitado, alPedirBorrado));
  }
}

function pintarControles(nodos, estado) {
  const deshabilitado = accionesDeshabilitadas(estado);
  const total = estado.conteoExterno !== null ? estado.conteoExterno : estado.demos.length;
  escribirSiCambia(nodos.resumenConteo, textoResumenConteo(total, estado.enviando || estado.ocupadoServidor));
  nodos.botonDeshacer.hidden = !estado.puedeDeshacer;
  nodos.botonDeshacer.disabled = deshabilitado;
  nodos.botonNuevo.disabled = deshabilitado || estado.demos.length === 0;
  nodos.selectorApartados.disabled = deshabilitado;
  nodos.botonVolver.disabled = deshabilitado || estado.apartados.length === 0;
  nodos.botonConfirmar.disabled = deshabilitado;
  for (const fila of nodos.cuerpoTabla.children) {
    const ultima = fila.children && fila.children[fila.children.length - 1];
    const boton = ultima && ultima.children && ultima.children[0];
    if (boton && boton.tagName === "BUTTON") boton.disabled = deshabilitado;
  }
}

function crearOperaciones(nodos, estado, acciones) {
  async function pedir(ruta, cuerpo) {
    try {
      return await acciones.pedir(ruta, cuerpo);
    } catch (_error) {
      return { error: MENSAJE_SIN_CONEXION };
    }
  }

  function pedirBorrado(demo, botonOrigen) {
    abrirConfirmacion(nodos, estado, {
      origen: botonOrigen,
      pregunta: `¿Borrar la demo #${demo.numero} (${demo.pieza} ${demo.color}, ${formatearSegundos(demo.segundos)})? Podrás deshacerlo mientras no grabes otra.`,
      textoConfirmar: "Sí, borrar",
      ruta: RUTA_BORRAR,
      cuerpo: { numero: demo.numero },
      mensajeEspera: `Borrando la demo #${demo.numero}… ${AVISO_TARDANZA}`,
      mensajeExito: () => `Demo #${demo.numero} borrada.`,
    });
  }

  async function cargar() {
    if (!estado.admin || estado.cargando) return;
    estado.cargando = true;
    const respuesta = await pedir(RUTA_DEMOS);
    estado.cargando = false;
    if (!estado.admin || !respuesta) return;
    if (respuesta.error) {
      escribirSiCambia(nodos.estado, respuesta.error);
      return;
    }
    estado.demos = Array.isArray(respuesta.demos) ? respuesta.demos : [];
    estado.apartados = Array.isArray(respuesta.apartados) ? respuesta.apartados : [];
    estado.puedeDeshacer = Boolean(respuesta.puede_deshacer);
    estado.ocupadoServidor = Boolean(respuesta.ocupado);
    estado.conteoExterno = estado.demos.length;
    pintarApartados(nodos, estado);
    pintarTablaDemos(nodos, estado, pedirBorrado);
    pintarControles(nodos, estado);
  }

  async function ejecutarCambio(orden) {
    if (accionesDeshabilitadas(estado)) return;
    cerrarConfirmacion(nodos, estado, false);
    estado.enviando = true;
    escribirSiCambia(nodos.estado, orden.mensajeEspera);
    pintarControles(nodos, estado);
    const respuesta = await pedir(orden.ruta, orden.cuerpo);
    estado.enviando = false;
    if (!estado.admin) return;
    if (respuesta?.error) {
      escribirSiCambia(nodos.estado, respuesta.error);
      pintarControles(nodos, estado);
      return;
    }
    escribirSiCambia(nodos.estado, orden.mensajeExito(respuesta || {}));
    pintarControles(nodos, estado);
    await cargar();
  }

  return { cargar, ejecutarCambio, pedirBorrado };
}

function pedirDatasetNuevo(nodos, estado) {
  const total = estado.demos.length;
  abrirConfirmacion(nodos, estado, {
    origen: nodos.botonNuevo,
    pregunta: `¿Apartar el dataset actual (${total} demos) con fecha y empezar uno nuevo vacío? No se borra nada.`,
    textoConfirmar: "Sí, empezar nuevo",
    ruta: RUTA_NUEVO,
    cuerpo: {},
    mensajeEspera: `Apartando el dataset actual… ${AVISO_TARDANZA}`,
    mensajeExito: (datos) =>
      datos.apartado
        ? `Dataset anterior apartado en ${datos.apartado}. Listo para grabar uno nuevo.`
        : "Listo para grabar un dataset nuevo.",
  });
}

function pedirVolverApartado(nodos, estado) {
  const nombre = nodos.selectorApartados.value;
  if (!nombre) return;
  abrirConfirmacion(nodos, estado, {
    origen: nodos.botonVolver,
    pregunta: `¿Volver al dataset apartado «${nombre}»? Si el actual tiene demos, se apartará con fecha.`,
    textoConfirmar: "Sí, volver",
    ruta: RUTA_VOLVER,
    cuerpo: { nombre },
    mensajeEspera: `Recuperando el dataset ${nombre}… ${AVISO_TARDANZA}`,
    mensajeExito: (datos) =>
      datos.apartado
        ? `Dataset ${nombre} recuperado. El anterior quedó en ${datos.apartado}.`
        : `Dataset ${nombre} recuperado.`,
  });
}

function vincularEventos(nodos, estado, operaciones) {
  nodos.desplegable.addEventListener("toggle", () => {
    if (nodos.desplegable.open && estado.admin) operaciones.cargar();
  });
  nodos.botonDeshacer.addEventListener("click", () => {
    operaciones.ejecutarCambio({
      ruta: RUTA_DESHACER,
      cuerpo: {},
      mensajeEspera: `Deshaciendo el último borrado… ${AVISO_TARDANZA}`,
      mensajeExito: () => "Último borrado deshecho.",
    });
  });
  nodos.botonNuevo.addEventListener("click", () => pedirDatasetNuevo(nodos, estado));
  nodos.botonVolver.addEventListener("click", () => pedirVolverApartado(nodos, estado));
  nodos.botonConfirmar.addEventListener("click", () => {
    if (estado.confirmacion) operaciones.ejecutarCambio(estado.confirmacion);
  });
  nodos.botonCancelar.addEventListener("click", () => cerrarConfirmacion(nodos, estado, true));
}

function limpiarAlSalirAdmin(nodos, estado) {
  cerrarConfirmacion(nodos, estado, false);
  nodos.desplegable.open = false;
  estado.demos = [];
  estado.apartados = [];
  estado.puedeDeshacer = false;
  estado.ocupadoServidor = false;
  estado.conteoExterno = null;
  nodos.bloqueApartados.hidden = true;
  nodos.cuerpoTabla.textContent = "";
  escribirSiCambia(nodos.estado, "");
  pintarControles(nodos, estado);
}

// --- API pública ---

function montarDemos(contenedor, acciones) {
  const nodos = construirEstructura(contenedor);
  const estado = crearEstadoInicial();
  const operaciones = crearOperaciones(nodos, estado, acciones);
  vincularEventos(nodos, estado, operaciones);
  return {
    actualizarAdmin(activo) {
      const ahora = Boolean(activo);
      const cambio = estado.admin !== ahora;
      estado.admin = ahora;
      contenedor.hidden = !ahora;
      if (!ahora) return limpiarAlSalirAdmin(nodos, estado);
      pintarControles(nodos, estado);
      if (cambio && nodos.desplegable.open) operaciones.cargar();
    },
    actualizarBloqueo(bloqueado) {
      const ahora = Boolean(bloqueado);
      estado.bloqueado = ahora;
      if (ahora) cerrarConfirmacion(nodos, estado, false);
      pintarControles(nodos, estado);
    },
    actualizarConteo(total) {
      const numero = Number(total);
      if (!Number.isFinite(numero)) return;
      const cambio = estado.conteoExterno !== numero;
      estado.conteoExterno = numero;
      pintarControles(nodos, estado);
      if (cambio && estado.admin && nodos.desplegable.open && !estado.enviando) {
        operaciones.cargar();
      }
    },
    recargar() {
      if (estado.admin && nodos.desplegable.open) operaciones.cargar();
    },
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarDemos = montarDemos;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarDemos };
}
