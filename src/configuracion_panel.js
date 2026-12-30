"use strict";

// --- Constantes ---

const RUTA_IA_LISTAR = "/api/configuracion/ia/listar";
const RUTA_IA_GUARDAR = "/api/configuracion/ia/guardar";
const RUTA_IA_ACTIVAR = "/api/configuracion/ia/activar";
const RUTA_IA_BORRAR = "/api/configuracion/ia/borrar";
const RUTA_IA_PROBAR = "/api/configuracion/ia/probar";
const RUTA_IA_QR = "/api/configuracion/ia/qr";
const RUTA_ADMIN_ENTRAR = "/api/admin/entrar";
const RUTA_ADMIN_SALIR = "/api/admin/salir";
const RUTA_INFORME = "/api/configuracion/informe";

const TEXTO_AYUDA_LOCAL =
  "Prepara un informe de diagnóstico para revisar y copiar. No se envía a ningún sitio.";

const PIN_MINIMO = 4;
const PIN_MAXIMO = 8;
const EXPRESION_PIN = /^[0-9]{4,8}$/;
const TEXTO_AVISO_PIN =
  "El PIN evita entrar sin querer en las opciones avanzadas; no pretende ser seguridad fuerte.";
const TEXTO_OLVIDO_PIN =
  "Si olvidas el PIN, cierra LeKiwi, haz clic derecho en su icono y elige «He olvidado el PIN».";

const MAX_BYTES_IMAGEN_QR = 5 * 1024 * 1024;
const INTERVALO_ESCANEO_QR_MS = 600;
const CALIDAD_CAPTURA_JPEG = 0.9;
const ANCHO_CAPTURA_DEFECTO = 640;
const ALTO_CAPTURA_DEFECTO = 480;
const CLAVE_TIPO_OTRA = "otra";

const TIPOS_DEFECTO = [
  { id: "ollama", etiqueta: "Ollama", direccion: "http://127.0.0.1:11434/v1" },
  { id: "lmstudio", etiqueta: "LM Studio", direccion: "http://127.0.0.1:1234/v1" },
  { id: "llamacpp", etiqueta: "llama.cpp", direccion: "http://127.0.0.1:8080/v1" },
  { id: "vllm", etiqueta: "vLLM", direccion: "http://127.0.0.1:8000/v1" },
  { id: "otra", etiqueta: "Otra", direccion: "" },
];

// --- Internas ---

function crearElemento(etiqueta, clase, texto) {
  const nodo = document.createElement(etiqueta);
  if (clase) {
    nodo.className = clase;
  }
  if (texto !== undefined) {
    nodo.textContent = texto;
  }
  return nodo;
}

function crearBoton(texto, clase, alPulsar) {
  const boton = crearElemento("button", clase, texto);
  boton.type = "button";
  boton.addEventListener("click", alPulsar);
  return boton;
}

function crearGrupoCampo(identificador, textoEtiqueta, control) {
  const fila = crearElemento("div", "campo-lugar-bloque");
  const etiqueta = crearElemento("label", "", textoEtiqueta);
  etiqueta.htmlFor = identificador;
  control.id = identificador;
  fila.appendChild(etiqueta);
  fila.appendChild(control);
  return fila;
}

function crearInput(tipo, marcador) {
  const campo = crearElemento("input", "campo-lugar");
  campo.type = tipo;
  campo.autocomplete = "off";
  if (marcador) {
    campo.placeholder = marcador;
  }
  return campo;
}

function extraerMensajeError(error, respaldo) {
  if (error && typeof error.message === "string" && error.message) {
    return error.message;
  }
  return respaldo;
}

function mostrarMensaje(nodo, texto) {
  nodo.textContent = texto || "";
}

function poblarOpcionesSelect(selector, opciones, valorActual) {
  selector.textContent = "";
  for (const opcion of opciones) {
    const elemento = crearElemento("option", "", opcion.etiqueta);
    elemento.value = opcion.valor;
    selector.appendChild(elemento);
  }
  if (valorActual !== undefined) {
    selector.value = valorActual;
  }
}

function buscarConexionPorId(conexiones, conexionId) {
  for (const conexion of conexiones) {
    if (conexion.id === conexionId) {
      return conexion;
    }
  }
  return null;
}

function buscarTipoPorId(tipos, tipoId) {
  for (const tipo of tipos) {
    if (tipo.id === tipoId) {
      return tipo;
    }
  }
  return null;
}

function actualizarIndicadorClave(estado) {
  const actual = buscarConexionPorId(estado.conexiones, estado.conexionEditadaId);
  const tieneClave = Boolean(actual && actual.tiene_clave);
  estado.nodos.estadoClave.textContent = tieneClave
    ? "Clave guardada: sí (deja el campo vacío para conservarla si no cambia la dirección)"
    : "Clave guardada: no";
  estado.nodos.campoClave.placeholder = tieneClave
    ? "Vacío para conservar la clave guardada"
    : "Opcional (Bearer token)";
}

function cargarFormularioDesdeConexion(estado, conexion) {
  const tipoInicial = estado.tipos[0];
  estado.conexionEditadaId = conexion ? conexion.id : null;
  estado.nodos.campoNombre.value = conexion ? conexion.nombre : "";
  estado.nodos.selectorTipo.value = conexion ? conexion.tipo : tipoInicial.id;
  estado.nodos.campoDireccion.value = conexion
    ? conexion.direccion
    : tipoInicial.direccion;
  estado.nodos.campoClave.value = "";
  estado.nodos.campoModelo.value = conexion ? conexion.modelo : "";
  poblarModelosDetectados(estado, conexion && conexion.modelo ? [conexion.modelo] : []);
  estado.nodos.botonBorrar.disabled = !conexion;
  ocultarConfirmacionBorrado(estado);
  actualizarIndicadorClave(estado);
}

function poblarModelosDetectados(estado, modelos) {
  const opciones = [{ valor: "", etiqueta: "Elegir modelo detectado…" }];
  for (const modelo of modelos) {
    opciones.push({ valor: modelo, etiqueta: modelo });
  }
  const actual = estado.nodos.campoModelo.value.trim();
  const seleccionado = modelos.includes(actual) ? actual : "";
  poblarOpcionesSelect(estado.nodos.selectorModelo, opciones, seleccionado);
}

function actualizarSelectorConexiones(estado) {
  const opciones = estado.conexiones.length
    ? estado.conexiones.map((item) => ({ valor: item.id, etiqueta: item.nombre }))
    : [{ valor: "", etiqueta: "Sin conexiones guardadas" }];
  poblarOpcionesSelect(
    estado.nodos.selectorActiva,
    opciones,
    estado.activa || ""
  );
  estado.nodos.selectorActiva.disabled = estado.conexiones.length === 0;
}

function aplicarEstadoServidor(estado, datos) {
  if (Array.isArray(datos.tipos) && datos.tipos.length > 0) {
    estado.tipos = datos.tipos;
    const opcionesTipo = estado.tipos.map((item) => ({
      valor: item.id,
      etiqueta: item.etiqueta,
    }));
    poblarOpcionesSelect(
      estado.nodos.selectorTipo,
      opcionesTipo,
      estado.nodos.selectorTipo.value || estado.tipos[0].id
    );
  }
  estado.conexiones = Array.isArray(datos.conexiones) ? datos.conexiones : [];
  estado.activa = datos.activa || null;
  actualizarSelectorConexiones(estado);
  const objetivo =
    buscarConexionPorId(estado.conexiones, estado.conexionEditadaId) ||
    buscarConexionPorId(estado.conexiones, estado.activa);
  cargarFormularioDesdeConexion(estado, objetivo);
}

function ocultarConfirmacionBorrado(estado) {
  estado.nodos.bloqueConfirmarBorrado.classList.add("oculta");
  estado.nodos.bloqueConfirmarBorrado.hidden = true;
}

function mostrarConfirmacionBorrado(estado) {
  const actual = buscarConexionPorId(estado.conexiones, estado.conexionEditadaId);
  if (!actual) {
    return;
  }
  estado.nodos.textoConfirmarBorrado.textContent =
    `¿Borrar la conexión «${actual.nombre}»?`;
  estado.nodos.bloqueConfirmarBorrado.hidden = false;
  estado.nodos.bloqueConfirmarBorrado.classList.remove("oculta");
  estado.nodos.botonConfirmarBorrado.focus();
}

function construirCuerpoGuardar(estado) {
  const cuerpo = {
    nombre: estado.nodos.campoNombre.value.trim(),
    tipo: estado.nodos.selectorTipo.value || CLAVE_TIPO_OTRA,
    direccion: estado.nodos.campoDireccion.value.trim(),
    clave: estado.nodos.campoClave.value,
    modelo: estado.nodos.campoModelo.value.trim(),
  };
  if (estado.conexionEditadaId) {
    cuerpo.id = estado.conexionEditadaId;
  }
  return cuerpo;
}

async function ejecutarPeticionIA(estado, ruta, cuerpo) {
  mostrarMensaje(estado.nodos.error, "");
  try {
    const respuesta = await estado.enviar(ruta, cuerpo);
    if (!respuesta) {
      return null;
    }
    if (respuesta.error) {
      mostrarMensaje(estado.nodos.error, respuesta.error);
      return null;
    }
    return respuesta;
  } catch (error) {
    mostrarMensaje(
      estado.nodos.error,
      extraerMensajeError(error, "No se pudo completar la petición.")
    );
    return null;
  }
}

async function cargarConfiguracionInicial(estado) {
  const datos = await ejecutarPeticionIA(estado, RUTA_IA_LISTAR, {});
  if (datos) {
    aplicarEstadoServidor(estado, datos);
  }
}

async function activarConexionSeleccionada(estado) {
  const seleccion = estado.nodos.selectorActiva.value;
  if (!seleccion) {
    return;
  }
  const datos = await ejecutarPeticionIA(estado, RUTA_IA_ACTIVAR, { id: seleccion });
  if (!datos) {
    return;
  }
  estado.conexionEditadaId = seleccion;
  aplicarEstadoServidor(estado, datos);
  mostrarMensaje(estado.nodos.estadoTexto, "Conexión activa actualizada.");
}

async function guardarFormulario(estado) {
  const datos = await ejecutarPeticionIA(
    estado,
    RUTA_IA_GUARDAR,
    construirCuerpoGuardar(estado)
  );
  if (!datos) {
    return;
  }
  estado.conexionEditadaId = datos.conexion ? datos.conexion.id : null;
  aplicarEstadoServidor(estado, datos);
  const texto = datos.aviso
    ? `Conexión guardada. ${datos.aviso}`
    : "Conexión guardada correctamente.";
  mostrarMensaje(estado.nodos.estadoTexto, texto);
}

async function confirmarBorradoActual(estado) {
  const conexionId = estado.conexionEditadaId;
  ocultarConfirmacionBorrado(estado);
  if (!conexionId) {
    return;
  }
  const datos = await ejecutarPeticionIA(estado, RUTA_IA_BORRAR, { id: conexionId });
  if (!datos) {
    return;
  }
  estado.conexionEditadaId = null;
  aplicarEstadoServidor(estado, datos);
  mostrarMensaje(estado.nodos.estadoTexto, "Conexión borrada.");
}

async function probarFormulario(estado) {
  const cuerpo = {
    direccion: estado.nodos.campoDireccion.value.trim(),
    clave: estado.nodos.campoClave.value,
  };
  if (estado.conexionEditadaId) {
    cuerpo.id = estado.conexionEditadaId;
  }
  mostrarMensaje(estado.nodos.estadoTexto, "Probando conexión…");
  const datos = await ejecutarPeticionIA(estado, RUTA_IA_PROBAR, cuerpo);
  if (!datos) {
    mostrarMensaje(estado.nodos.estadoTexto, "");
    return;
  }
  if (typeof datos.direccion === "string" && datos.direccion) {
    estado.nodos.campoDireccion.value = datos.direccion;
  }
  const modelos = Array.isArray(datos.modelos) ? datos.modelos : [];
  poblarModelosDetectados(estado, modelos);
  if (modelos.length > 0 && !estado.nodos.campoModelo.value.trim()) {
    estado.nodos.campoModelo.value = modelos[0];
    estado.nodos.selectorModelo.value = modelos[0];
  }
  const resumen = `Conexión correcta (${modelos.length} modelos).`;
  mostrarMensaje(
    estado.nodos.estadoTexto,
    datos.aviso ? `${resumen} ${datos.aviso}` : resumen
  );
}

function aplicarCamposQR(estado, datos) {
  const campos = datos.campos || {};
  estado.conexionEditadaId = null;
  estado.nodos.campoNombre.value = campos.nombre || "";
  estado.nodos.selectorTipo.value = CLAVE_TIPO_OTRA;
  estado.nodos.campoDireccion.value = campos.direccion || "";
  estado.nodos.campoClave.value = campos.clave || "";
  estado.nodos.campoModelo.value = campos.modelo || "";
  poblarModelosDetectados(estado, campos.modelo ? [campos.modelo] : []);
  estado.nodos.botonBorrar.disabled = true;
  ocultarConfirmacionBorrado(estado);
  actualizarIndicadorClave(estado);
  const aviso = datos.aviso ? ` ${datos.aviso}` : "";
  mostrarMensaje(
    estado.nodos.estadoTexto,
    `QR leído: revisa los campos y pulsa Guardar o Probar.${aviso}`
  );
}

async function enviarImagenQR(estado, archivo) {
  if (!archivo) {
    return false;
  }
  if (typeof archivo.size === "number" && archivo.size > MAX_BYTES_IMAGEN_QR) {
    mostrarMensaje(estado.nodos.error, "La imagen supera el límite de 5 MB.");
    return false;
  }
  const formulario = new FormData();
  formulario.append("imagen", archivo, archivo.name || "qr.png");
  const datos = await ejecutarPeticionIA(estado, RUTA_IA_QR, formulario);
  if (!datos || !datos.campos) {
    return false;
  }
  aplicarCamposQR(estado, datos);
  return true;
}

function detenerPistasFlujo(flujo) {
  if (!flujo || typeof flujo.getTracks !== "function") {
    return;
  }
  for (const pista of flujo.getTracks()) {
    pista.stop();
  }
}

function detenerCamaraQR(estado) {
  estado.idIntentoCamara += 1;
  estado.esperandoPermisoCamara = false;
  if (estado.temporizadorCamara !== null) {
    clearInterval(estado.temporizadorCamara);
    estado.temporizadorCamara = null;
  }
  estado.escaneoEnCurso = false;
  if (estado.flujoCamara) {
    detenerPistasFlujo(estado.flujoCamara);
    estado.flujoCamara = null;
  }
  estado.nodos.videoCamara.srcObject = null;
  estado.nodos.bloqueCamara.classList.add("oculta");
  estado.nodos.bloqueCamara.hidden = true;
}

function capturarFotogramaBlob(video, lienzo) {
  const ancho = video.videoWidth || ANCHO_CAPTURA_DEFECTO;
  const alto = video.videoHeight || ALTO_CAPTURA_DEFECTO;
  lienzo.width = ancho;
  lienzo.height = alto;
  const contexto = lienzo.getContext("2d");
  if (!contexto) {
    return Promise.resolve(null);
  }
  contexto.drawImage(video, 0, 0, ancho, alto);
  return new Promise((resolver) => {
    lienzo.toBlob((blob) => resolver(blob), "image/jpeg", CALIDAD_CAPTURA_JPEG);
  });
}

async function intentarLeerFotogramaCamara(estado) {
  if (!estado.flujoCamara || estado.escaneoEnCurso) {
    return;
  }
  estado.escaneoEnCurso = true;
  try {
    const blob = await capturarFotogramaBlob(
      estado.nodos.videoCamara,
      estado.nodos.lienzoCamara
    );
    if (!blob || !estado.flujoCamara) {
      return;
    }
    const formulario = new FormData();
    formulario.append("imagen", blob, "camara.jpg");
    const respuesta = await estado.enviar(RUTA_IA_QR, formulario).catch(() => null);
    if (respuesta && respuesta.campos && estado.flujoCamara) {
      detenerCamaraQR(estado);
      aplicarCamposQR(estado, respuesta);
    }
  } finally {
    estado.escaneoEnCurso = false;
  }
}

async function iniciarCamaraQR(estado) {
  if (estado.esperandoPermisoCamara) {
    detenerCamaraQR(estado);
    return;
  }
  detenerCamaraQR(estado);
  mostrarMensaje(estado.nodos.error, "");
  const dispositivos =
    typeof navigator !== "undefined" ? navigator.mediaDevices : null;
  if (!dispositivos || typeof dispositivos.getUserMedia !== "function") {
    mostrarMensaje(
      estado.nodos.error,
      "Este navegador no permite acceder a la cámara web."
    );
    return;
  }
  const intentoLocal = estado.idIntentoCamara + 1;
  estado.idIntentoCamara = intentoLocal;
  estado.esperandoPermisoCamara = true;
  estado.nodos.bloqueCamara.hidden = false;
  estado.nodos.bloqueCamara.classList.remove("oculta");
  let flujo = null;
  try {
    flujo = await dispositivos.getUserMedia({
      video: { facingMode: "environment" },
      audio: false,
    });
    if (estado.idIntentoCamara !== intentoLocal || document.hidden) {
      detenerPistasFlujo(flujo);
      return;
    }
    estado.esperandoPermisoCamara = false;
    estado.flujoCamara = flujo;
    estado.nodos.videoCamara.srcObject = flujo;
    if (typeof estado.nodos.videoCamara.play === "function") {
      await estado.nodos.videoCamara.play().catch(() => {});
    }
    if (estado.idIntentoCamara !== intentoLocal) {
      detenerCamaraQR(estado);
      return;
    }
    estado.temporizadorCamara = setInterval(
      () => intentarLeerFotogramaCamara(estado),
      INTERVALO_ESCANEO_QR_MS
    );
  } catch (error) {
    if (flujo) {
      detenerPistasFlujo(flujo);
    }
    if (estado.idIntentoCamara !== intentoLocal) {
      return;
    }
    detenerCamaraQR(estado);
    mostrarMensaje(
      estado.nodos.error,
      extraerMensajeError(error, "No se pudo abrir la cámara web.")
    );
  }
}

function construirBloqueSelector(estado) {
  const tarjeta = crearElemento("section", "tarjeta");
  tarjeta.appendChild(crearElemento("div", "titulo-seccion", "Conexión de IA activa"));
  const selectorActiva = crearElemento("select", "campo-lugar");
  selectorActiva.addEventListener("change", () => activarConexionSeleccionada(estado));
  tarjeta.appendChild(
    crearGrupoCampo("ia-conexion-activa", "Conexión activa:", selectorActiva)
  );
  const botonNueva = crearBoton("Nueva conexión", "boton-accion accion-pausa", () => {
    cargarFormularioDesdeConexion(estado, null);
    mostrarMensaje(estado.nodos.estadoTexto, "Introduce los datos de la nueva conexión.");
  });
  tarjeta.appendChild(botonNueva);
  estado.nodos.selectorActiva = selectorActiva;
  return tarjeta;
}

function enlazarEventosCampos(estado) {
  const { selectorTipo, campoDireccion, selectorModelo, campoModelo } = estado.nodos;
  selectorTipo.addEventListener("change", () => {
    const tipo = buscarTipoPorId(estado.tipos, selectorTipo.value);
    if (tipo && tipo.direccion) {
      campoDireccion.value = tipo.direccion;
    }
  });
  selectorModelo.addEventListener("change", () => {
    if (selectorModelo.value) {
      campoModelo.value = selectorModelo.value;
    }
  });
}

function construirCamposFormulario(estado, tarjeta) {
  const campoNombre = crearInput("text", "ej. Ollama local");
  const selectorTipo = crearElemento("select", "campo-lugar");
  const campoDireccion = crearInput("url", "http://127.0.0.1:11434/v1");
  const campoClave = crearInput("password", "Opcional (Bearer token)");
  const estadoClave = crearElemento("div", "ia-estado-clave");
  const selectorModelo = crearElemento("select", "campo-lugar");
  const campoModelo = crearInput("text", "Escribe o elige un modelo");

  poblarOpcionesSelect(
    selectorTipo,
    estado.tipos.map((item) => ({ valor: item.id, etiqueta: item.etiqueta })),
    estado.tipos[0].id
  );
  tarjeta.appendChild(crearGrupoCampo("ia-nombre", "Nombre:", campoNombre));
  tarjeta.appendChild(crearGrupoCampo("ia-tipo", "Tipo:", selectorTipo));
  tarjeta.appendChild(crearGrupoCampo("ia-direccion", "Dirección base:", campoDireccion));
  tarjeta.appendChild(crearGrupoCampo("ia-clave", "Clave API:", campoClave));
  tarjeta.appendChild(estadoClave);
  tarjeta.appendChild(crearGrupoCampo("ia-modelo-lista", "Modelos:", selectorModelo));
  tarjeta.appendChild(crearGrupoCampo("ia-modelo", "Modelo:", campoModelo));
  Object.assign(estado.nodos, {
    campoNombre,
    selectorTipo,
    campoDireccion,
    campoClave,
    estadoClave,
    selectorModelo,
    campoModelo,
  });
  enlazarEventosCampos(estado);
}

function construirConfirmacionBorrado(estado, tarjeta) {
  const bloqueConfirmar = crearElemento("div", "ultima-demo alerta oculta");
  bloqueConfirmar.hidden = true;
  const textoConfirmar = crearElemento("span", "", "");
  const botonConfirmar = crearBoton(
    "Confirmar borrado",
    "boton-accion accion-detener",
    () => confirmarBorradoActual(estado)
  );
  const botonCancelar = crearBoton("Cancelar", "boton-accion accion-pausa", () =>
    ocultarConfirmacionBorrado(estado)
  );
  bloqueConfirmar.appendChild(textoConfirmar);
  bloqueConfirmar.appendChild(botonConfirmar);
  bloqueConfirmar.appendChild(botonCancelar);
  tarjeta.appendChild(bloqueConfirmar);
  Object.assign(estado.nodos, {
    bloqueConfirmarBorrado: bloqueConfirmar,
    textoConfirmarBorrado: textoConfirmar,
    botonConfirmarBorrado: botonConfirmar,
  });
}

function construirAccionesFormulario(estado, tarjeta) {
  const filaAcciones = crearElemento("div", "rejilla-acciones");
  const botonProbar = crearBoton("Probar", "boton-accion accion-primaria", () =>
    probarFormulario(estado)
  );
  const botonGuardar = crearBoton("Guardar", "boton-accion accion-guardar", () =>
    guardarFormulario(estado)
  );
  const botonBorrar = crearBoton("Borrar", "boton-accion accion-descartar", () =>
    mostrarConfirmacionBorrado(estado)
  );
  botonBorrar.disabled = true;
  filaAcciones.appendChild(botonProbar);
  filaAcciones.appendChild(botonGuardar);
  filaAcciones.appendChild(botonBorrar);
  tarjeta.appendChild(filaAcciones);
  Object.assign(estado.nodos, { botonProbar, botonGuardar, botonBorrar });
  construirConfirmacionBorrado(estado, tarjeta);
}

function construirBloqueQR(estado) {
  const tarjeta = crearElemento("section", "tarjeta");
  tarjeta.appendChild(crearElemento("div", "titulo-seccion", "Importar desde código QR"));
  const entradaArchivo = crearElemento("input", "oculta");
  entradaArchivo.type = "file";
  entradaArchivo.accept = "image/*";
  entradaArchivo.id = "ia-qr-archivo";
  entradaArchivo.addEventListener("change", async () => {
    const archivo = entradaArchivo.files && entradaArchivo.files[0];
    entradaArchivo.value = "";
    await enviarImagenQR(estado, archivo);
  });

  const filaBotones = crearElemento("div", "rejilla-acciones");
  const botonImagen = crearBoton(
    "Leer QR desde una imagen",
    "boton-accion accion-pausa",
    () => entradaArchivo.click()
  );
  const botonCamara = crearBoton(
    "Leer QR con la cámara web",
    "boton-accion accion-pausa",
    () => iniciarCamaraQR(estado)
  );
  filaBotones.appendChild(botonImagen);
  filaBotones.appendChild(botonCamara);
  tarjeta.appendChild(entradaArchivo);
  tarjeta.appendChild(filaBotones);
  construirVisorCamaraQR(estado, tarjeta);
  Object.assign(estado.nodos, { entradaArchivo, botonImagen, botonCamara });
  return tarjeta;
}

function construirVisorCamaraQR(estado, tarjeta) {
  const bloqueCamara = crearElemento("div", "oculta");
  bloqueCamara.hidden = true;
  const videoCamara = crearElemento("video", "");
  videoCamara.autoplay = true;
  videoCamara.playsInline = true;
  videoCamara.muted = true;
  const lienzoCamara = crearElemento("canvas", "oculta");
  const filaCamara = crearElemento("div", "rejilla-acciones");
  const botonCapturar = crearBoton(
    "Capturar QR ahora",
    "boton-accion accion-primaria",
    () => intentarLeerFotogramaCamara(estado)
  );
  const botonCancelarCamara = crearBoton(
    "Cancelar cámara",
    "boton-accion accion-detener",
    () => detenerCamaraQR(estado)
  );
  filaCamara.appendChild(botonCapturar);
  filaCamara.appendChild(botonCancelarCamara);
  bloqueCamara.appendChild(videoCamara);
  bloqueCamara.appendChild(lienzoCamara);
  bloqueCamara.appendChild(filaCamara);
  tarjeta.appendChild(bloqueCamara);
  Object.assign(estado.nodos, {
    bloqueCamara,
    videoCamara,
    lienzoCamara,
    botonCapturar,
    botonCancelarCamara,
  });
}

function registrarCierreCamaraAlSalir(estado) {
  const alOcultar = () => {
    if (document.hidden) {
      detenerCamaraQR(estado);
    }
  };
  const alSalir = () => detenerCamaraQR(estado);
  document.addEventListener("visibilitychange", alOcultar);
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("pagehide", alSalir);
    window.addEventListener("beforeunload", alSalir);
  }
}

function crearEstadoInicial(enviar, alCambiarAdmin) {
  return {
    enviar,
    alCambiarAdmin: typeof alCambiarAdmin === "function" ? alCambiarAdmin : null,
    tipos: TIPOS_DEFECTO.slice(),
    conexiones: [],
    activa: null,
    conexionEditadaId: null,
    admin: { activo: false, pin_creado: false },
    adminInicializado: false,
    flujoCamara: null,
    idIntentoCamara: 0,
    esperandoPermisoCamara: false,
    temporizadorCamara: null,
    escaneoEnCurso: false,
    textoInforme: "",
    preparandoInforme: false,
    nodos: {},
  };
}

function aplicarEstadoAdmin(estado, admin) {
  if (!admin || typeof admin !== "object") {
    return;
  }
  const activo = Boolean(admin.activo);
  const pinCreado = Boolean(admin.pin_creado);
  if (
    estado.adminInicializado &&
    estado.admin.activo === activo &&
    estado.admin.pin_creado === pinCreado
  ) {
    return;
  }
  estado.adminInicializado = true;
  estado.admin = { activo, pin_creado: pinCreado };
  estado.nodos.bloqueAdminEntrar.hidden = activo;
  estado.nodos.bloqueAdminEntrar.classList.toggle("oculta", activo);
  estado.nodos.bloqueAdminSalir.hidden = !activo;
  estado.nodos.bloqueAdminSalir.classList.toggle("oculta", !activo);
  estado.nodos.grupoPinConfirmar.hidden = pinCreado;
  estado.nodos.grupoPinConfirmar.classList.toggle("oculta", pinCreado);
  estado.nodos.etiquetaPin.textContent = pinCreado
    ? "PIN:"
    : `Nuevo PIN (${PIN_MINIMO} a ${PIN_MAXIMO} cifras):`;
  estado.nodos.botonEntrarAdmin.textContent = pinCreado
    ? "Entrar en modo admin"
    : "Crear PIN y entrar";
}

function construirCuerpoAdmin(estado) {
  const pin = estado.nodos.campoPin.value.trim();
  if (!EXPRESION_PIN.test(pin)) {
    return {
      error: `El PIN debe tener entre ${PIN_MINIMO} y ${PIN_MAXIMO} cifras.`,
    };
  }
  const cuerpo = {
    pin,
    recordar: Boolean(estado.nodos.casillaRecordar.checked),
  };
  if (!estado.admin.pin_creado) {
    const confirmacion = estado.nodos.campoPinConfirmar.value.trim();
    if (pin !== confirmacion) {
      return { error: "Los dos PIN no coinciden." };
    }
    cuerpo.confirmacion = confirmacion;
  }
  return { cuerpo };
}

async function enviarAccionAdmin(estado, ruta, cuerpo) {
  mostrarMensaje(estado.nodos.errorAdmin, "");
  mostrarMensaje(estado.nodos.estadoAdmin, "");
  try {
    const respuesta = await estado.enviar(ruta, cuerpo);
    if (!respuesta) {
      return null;
    }
    if (respuesta.error) {
      mostrarMensaje(estado.nodos.errorAdmin, respuesta.error);
      return null;
    }
    return respuesta;
  } catch (error) {
    mostrarMensaje(
      estado.nodos.errorAdmin,
      extraerMensajeError(error, "No se pudo completar la petición.")
    );
    return null;
  }
}

async function entrarModoAdmin(estado) {
  const resultado = construirCuerpoAdmin(estado);
  if (resultado.error) {
    mostrarMensaje(estado.nodos.estadoAdmin, "");
    mostrarMensaje(estado.nodos.errorAdmin, resultado.error);
    return;
  }
  estado.nodos.campoPin.value = "";
  estado.nodos.campoPinConfirmar.value = "";
  const datos = await enviarAccionAdmin(
    estado,
    RUTA_ADMIN_ENTRAR,
    resultado.cuerpo
  );
  if (!datos || !datos.admin) {
    return;
  }
  aplicarEstadoAdmin(estado, datos.admin);
  mostrarMensaje(estado.nodos.estadoAdmin, "Modo admin activado.");
  if (estado.alCambiarAdmin) {
    estado.alCambiarAdmin(datos.admin);
  }
}

async function salirModoAdmin(estado) {
  const datos = await enviarAccionAdmin(estado, RUTA_ADMIN_SALIR, {});
  if (!datos || !datos.admin) {
    return;
  }
  aplicarEstadoAdmin(estado, datos.admin);
  mostrarMensaje(
    estado.nodos.estadoAdmin,
    datos.aviso || "Has salido del modo admin."
  );
  if (estado.alCambiarAdmin) {
    estado.alCambiarAdmin(datos.admin);
  }
}

function crearInputPin(marcador, estado) {
  const campo = crearInput("password", marcador);
  campo.inputMode = "numeric";
  campo.maxLength = PIN_MAXIMO;
  campo.addEventListener("keydown", (evento) => {
    if (evento.key === "Enter") {
      evento.preventDefault();
      entrarModoAdmin(estado);
    }
  });
  return campo;
}

function crearFilaRecordarAdmin() {
  const fila = crearElemento("div", "campo-lugar-bloque");
  const casilla = crearElemento("input", "casilla-admin");
  casilla.type = "checkbox";
  casilla.id = "admin-recordar";
  const etiqueta = crearElemento("label", "", "Recordar en este equipo");
  etiqueta.htmlFor = "admin-recordar";
  fila.appendChild(casilla);
  fila.appendChild(etiqueta);
  return { fila, casilla };
}

function construirBloqueEntrarAdmin(estado) {
  const bloque = crearElemento("div", "bloque-admin-campos");
  const campoPin = crearInputPin("4 a 8 cifras", estado);
  const grupoPin = crearGrupoCampo("admin-pin", "Nuevo PIN (4 a 8 cifras):", campoPin);
  const campoPinConfirmar = crearInputPin("Repite el PIN", estado);
  const grupoPinConfirmar = crearGrupoCampo(
    "admin-pin-confirmar",
    "Repite el PIN:",
    campoPinConfirmar
  );
  const { fila: filaRecordar, casilla: casillaRecordar } = crearFilaRecordarAdmin();
  const botonEntrarAdmin = crearBoton(
    "Crear PIN y entrar",
    "boton-accion accion-primaria",
    () => entrarModoAdmin(estado)
  );
  botonEntrarAdmin.id = "admin-boton-entrar";
  bloque.appendChild(grupoPin);
  bloque.appendChild(grupoPinConfirmar);
  bloque.appendChild(filaRecordar);
  bloque.appendChild(botonEntrarAdmin);
  Object.assign(estado.nodos, {
    bloqueAdminEntrar: bloque,
    etiquetaPin: grupoPin.children[0],
    campoPin,
    grupoPinConfirmar,
    campoPinConfirmar,
    casillaRecordar,
    botonEntrarAdmin,
  });
  return bloque;
}

function construirBloqueSalirAdmin(estado) {
  const bloque = crearElemento("div", "bloque-admin-campos oculta");
  bloque.hidden = true;
  bloque.appendChild(crearElemento("div", "ia-estado-mensaje", "Modo admin activo."));
  const botonSalir = crearBoton(
    "Salir del modo admin",
    "boton-accion accion-pausa",
    () => salirModoAdmin(estado)
  );
  botonSalir.id = "admin-boton-salir";
  bloque.appendChild(botonSalir);
  Object.assign(estado.nodos, { bloqueAdminSalir: bloque, botonSalirAdmin: botonSalir });
  return bloque;
}

function construirBloqueAdmin(estado) {
  const tarjeta = crearElemento("section", "tarjeta");
  tarjeta.id = "bloque-modo-admin";
  tarjeta.appendChild(crearElemento("div", "titulo-seccion", "Modo admin"));
  tarjeta.appendChild(crearElemento("div", "ia-estado-mensaje", TEXTO_AVISO_PIN));
  tarjeta.appendChild(crearElemento("div", "ia-estado-mensaje", TEXTO_OLVIDO_PIN));
  tarjeta.appendChild(construirBloqueEntrarAdmin(estado));
  tarjeta.appendChild(construirBloqueSalirAdmin(estado));
  const estadoAdmin = crearElemento("div", "ia-estado-mensaje", "");
  estadoAdmin.id = "admin-estado";
  estadoAdmin.setAttribute("role", "status");
  const errorAdmin = crearElemento("div", "aviso-error-accion", "");
  errorAdmin.id = "admin-error";
  errorAdmin.setAttribute("role", "alert");
  tarjeta.appendChild(estadoAdmin);
  tarjeta.appendChild(errorAdmin);
  Object.assign(estado.nodos, { estadoAdmin, errorAdmin });
  aplicarEstadoAdmin(estado, estado.admin);
  return tarjeta;
}

function mostrarInformePreparado(estado, texto) {
  estado.textoInforme = texto;
  estado.nodos.textoInforme.textContent = texto;
  estado.nodos.textoInforme.hidden = false;
  estado.nodos.textoInforme.classList.remove("oculta");
  estado.nodos.botonCopiarInforme.hidden = false;
  estado.nodos.botonCopiarInforme.classList.remove("oculta");
  mostrarMensaje(
    estado.nodos.estadoAyuda,
    "Informe listo. Revísalo y pulsa Copiar si quieres compartirlo."
  );
  if (typeof estado.nodos.botonCopiarInforme.focus === "function") {
    estado.nodos.botonCopiarInforme.focus();
  }
}

async function prepararInforme(estado) {
  if (estado.preparandoInforme) {
    return;
  }
  estado.preparandoInforme = true;
  estado.nodos.botonPrepararInforme.disabled = true;
  mostrarMensaje(estado.nodos.errorAyuda, "");
  mostrarMensaje(estado.nodos.estadoAyuda, "Preparando informe…");
  try {
    const datos = await estado.enviar(RUTA_INFORME, {});
    if (!datos || datos.error || typeof datos.informe !== "string") {
      mostrarMensaje(estado.nodos.estadoAyuda, "");
      mostrarMensaje(
        estado.nodos.errorAyuda,
        (datos && datos.error) || "No se pudo preparar el informe."
      );
      return;
    }
    mostrarInformePreparado(estado, datos.informe);
  } catch (error) {
    mostrarMensaje(estado.nodos.estadoAyuda, "");
    mostrarMensaje(
      estado.nodos.errorAyuda,
      extraerMensajeError(error, "No se pudo preparar el informe.")
    );
  } finally {
    estado.preparandoInforme = false;
    estado.nodos.botonPrepararInforme.disabled = false;
  }
}

async function copiarInforme(estado) {
  if (!estado.textoInforme) {
    return;
  }
  mostrarMensaje(estado.nodos.errorAyuda, "");
  const portapapeles =
    typeof navigator !== "undefined" ? navigator.clipboard : null;
  if (!portapapeles || typeof portapapeles.writeText !== "function") {
    mostrarMensaje(
      estado.nodos.errorAyuda,
      "No se pudo copiar automáticamente. Selecciona el texto y cópialo a mano."
    );
    return;
  }
  try {
    await portapapeles.writeText(estado.textoInforme);
    mostrarMensaje(estado.nodos.estadoAyuda, "Informe copiado al portapapeles.");
  } catch (_error) {
    mostrarMensaje(
      estado.nodos.errorAyuda,
      "No se pudo copiar automáticamente. Selecciona el texto y cópialo a mano."
    );
  }
}

function construirBloqueAyuda(estado) {
  const tarjeta = crearElemento("section", "tarjeta");
  tarjeta.id = "bloque-pedir-ayuda";
  tarjeta.appendChild(crearElemento("div", "titulo-seccion", "Pedir ayuda"));
  tarjeta.appendChild(crearElemento("div", "ia-estado-mensaje", TEXTO_AYUDA_LOCAL));
  const filaBotones = crearElemento("div", "rejilla-acciones");
  const botonPreparar = crearBoton(
    "Preparar informe",
    "boton-accion accion-pausa",
    () => prepararInforme(estado)
  );
  botonPreparar.id = "ayuda-boton-preparar";
  const botonCopiar = crearBoton(
    "Copiar",
    "boton-accion accion-primaria oculta",
    () => copiarInforme(estado)
  );
  botonCopiar.id = "ayuda-boton-copiar";
  botonCopiar.hidden = true;
  filaBotones.appendChild(botonPreparar);
  filaBotones.appendChild(botonCopiar);
  const textoInforme = crearElemento("pre", "informe-texto oculta", "");
  textoInforme.id = "ayuda-texto-informe";
  textoInforme.hidden = true;
  textoInforme.tabIndex = 0;
  const estadoAyuda = crearElemento("div", "ia-estado-mensaje", "");
  estadoAyuda.id = "ayuda-estado";
  estadoAyuda.setAttribute("role", "status");
  estadoAyuda.setAttribute("aria-live", "polite");
  const errorAyuda = crearElemento("div", "aviso-error-accion", "");
  errorAyuda.id = "ayuda-error";
  errorAyuda.setAttribute("role", "alert");
  tarjeta.appendChild(filaBotones);
  tarjeta.appendChild(textoInforme);
  tarjeta.appendChild(estadoAyuda);
  tarjeta.appendChild(errorAyuda);
  Object.assign(estado.nodos, {
    botonPrepararInforme: botonPreparar,
    botonCopiarInforme: botonCopiar,
    textoInforme,
    estadoAyuda,
    errorAyuda,
  });
  return tarjeta;
}

function construirPieVersion(estado) {
  const pie = crearElemento("footer", "version-pie oculta", "");
  pie.id = "configuracion-version";
  pie.hidden = true;
  estado.nodos.pieVersion = pie;
  return pie;
}

function aplicarVersion(estado, version) {
  const limpia = typeof version === "string" ? version.trim() : "";
  const pie = estado.nodos.pieVersion;
  if (!pie) {
    return;
  }
  pie.textContent = limpia ? `Versión ${limpia}` : "";
  pie.hidden = !limpia;
  pie.classList.toggle("oculta", !limpia);
}

// --- API pública ---

function montarConfiguracion(contenedor, enviar, alCambiarAdmin) {
  const estado = crearEstadoInicial(enviar, alCambiarAdmin);
  contenedor.textContent = "";
  const formulario = crearElemento("section", "tarjeta");
  formulario.appendChild(
    crearElemento("div", "titulo-seccion", "Datos de la conexión")
  );
  construirCamposFormulario(estado, formulario);
  construirAccionesFormulario(estado, formulario);

  const estadoTexto = crearElemento("div", "ia-estado-mensaje", "");
  estadoTexto.setAttribute("role", "status");
  const error = crearElemento("div", "aviso-error-accion", "");
  error.setAttribute("role", "alert");
  formulario.appendChild(estadoTexto);
  formulario.appendChild(error);
  estado.nodos.estadoTexto = estadoTexto;
  estado.nodos.error = error;

  contenedor.appendChild(construirBloqueSelector(estado));
  contenedor.appendChild(formulario);
  contenedor.appendChild(construirBloqueQR(estado));
  contenedor.appendChild(construirBloqueAdmin(estado));
  contenedor.appendChild(construirBloqueAyuda(estado));
  contenedor.appendChild(construirPieVersion(estado));
  poblarModelosDetectados(estado, []);
  actualizarIndicadorClave(estado);
  registrarCierreCamaraAlSalir(estado);
  cargarConfiguracionInicial(estado);
  return {
    recargar: () => cargarConfiguracionInicial(estado),
    detenerCamara: () => detenerCamaraQR(estado),
    actualizarAdmin: (admin) => aplicarEstadoAdmin(estado, admin),
    actualizarVersion: (version) => aplicarVersion(estado, version),
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarConfiguracion = montarConfiguracion;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarConfiguracion };
}
