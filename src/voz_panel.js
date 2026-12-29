"use strict";

// --- Constantes ---

const RUTA_VOZ_ESTADO = "/api/voz/estado";
const RUTA_VOZ_RECONOCER = "/api/voz/reconocer";
const RUTA_VOZ_INTERPRETAR = "/api/voz/interpretar";

const ORIGEN_IA = "ia";
const TAMANO_BUFFER_AUDIO = 4096;
const CANALES_AUDIO = 1;
const UMBRAL_VOZ_RMS = 0.02;
const SILENCIO_CORTE_MS = 1000;
const MAX_GRABACION_MS = 8000;
const MAX_ESPERA_HABLA_MS = 5000;
// El servidor espera a la IA hasta 20 s: rendirse antes tira órdenes ya entendidas.
const PLAZO_MAXIMO_EJECUCION_MS = 22000;
const ORDEN_ANULADA = "Orden anulada: has tomado tú el mando. Repítela cuando quieras.";
const ESCALA_INT16 = 32767;
const MIN_MUESTRA = -1;
const MAX_MUESTRA = 1;

const AVISO_SEGURIDAD_VOZ = "La voz no sustituye a Escape, Espacio ni Parar.";
const AYUDA_CORTA_FONETICA =
  "Más fiable: di una palabra por la letra, p. ej. «gato once» = G11";
const MENSAJE_PLAZO_AGOTADO =
  "La respuesta ha tardado demasiado. Repite la orden.";

const PALABRAS_FONETICAS_DEFECTO = [
  ["A", "árbol"], ["B", "bolsa"], ["C", "casa"], ["D", "ducha"],
  ["E", "elefante"], ["F", "foca"], ["G", "gato"], ["H", "hotel"],
  ["I", "isla"], ["J", "jamón"], ["K", "kiwi"], ["L", "lámpara"],
  ["M", "mesa"], ["N", "naranja"], ["O", "oso"], ["P", "puerta"],
  ["Q", "química"], ["R", "ratón"], ["S", "sol"], ["T", "torre"],
  ["U", "universo"], ["V", "vaca"], ["W", "web"], ["X", "taxi"],
  ["Y", "yema"], ["Z", "zapato"],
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

function calcularRms(muestras) {
  let suma = 0;
  for (let indice = 0; indice < muestras.length; indice += 1) {
    const valor = muestras[indice];
    suma += valor * valor;
  }
  return muestras.length > 0 ? Math.sqrt(suma / muestras.length) : 0;
}

function convertirAPcm16(trozos) {
  let total = 0;
  for (const bloque of trozos) {
    total += bloque.length;
  }
  const salida = new Int16Array(total);
  let posicion = 0;
  for (const bloque of trozos) {
    for (let indice = 0; indice < bloque.length; indice += 1) {
      const acotado = Math.max(MIN_MUESTRA, Math.min(MAX_MUESTRA, bloque[indice]));
      salida[posicion] = Math.round(acotado * ESCALA_INT16);
      posicion += 1;
    }
  }
  return salida;
}

function establecerVisible(nodo, visible) {
  nodo.hidden = !visible;
  if (visible) {
    nodo.classList.remove("oculta");
  } else {
    nodo.classList.add("oculta");
  }
}

function actualizarPanelFlotante(estado) {
  const nodos = estado.nodos;
  const hayContenido = Boolean(
    nodos.transcripcion.textContent ||
      nodos.error.textContent ||
      !nodos.bloqueOpciones.hidden
  );
  establecerVisible(nodos.panelFlotante, hayContenido);
}

function cerrarGloboAyuda(estado) {
  if (estado.nodos.globoAyudaFonetica) {
    establecerVisible(estado.nodos.globoAyudaFonetica, false);
  }
}

function esPlanValido(orden) {
  return (
    orden.accion === "plan" &&
    Array.isArray(orden.pasos) &&
    orden.pasos.length > 0 &&
    orden.pasos.every(
      (paso) => paso && typeof paso === "object" && typeof paso.accion === "string"
    )
  );
}

function formatearResumenDefecto(pasos) {
  return pasos.map((paso) => paso.casilla || paso.accion).join(" → ");
}

function formatearMensajeEjecucion(objetivo, origen) {
  const prefijo = origen.esVoz && origen.texto ? `${origen.texto} ` : "";
  const sufijoIa = origen.desdeIa ? " (IA)" : "";
  const aviso = !origen.desdeIa && origen.aviso ? ` — ${origen.aviso}` : "";
  return `${prefijo}→ ${objetivo}${sufijoIa}${aviso}`;
}

function limpiarOpciones(estado) {
  estado.idOpcionesActivas += 1;
  estado.nodos.bloqueOpciones.textContent = "";
  establecerVisible(estado.nodos.bloqueOpciones, false);
  actualizarPanelFlotante(estado);
}

function lanzarOrden(estado, mensaje, ejecutar) {
  limpiarOpciones(estado);
  estado.nodos.transcripcion.textContent = mensaje;
  actualizarPanelFlotante(estado);
  estado.ejecutandoOrden = true;
  try {
    ejecutar();
  } finally {
    estado.ejecutandoOrden = false;
  }
}

function bloquearMovimientoSiProcede(estado) {
  const bloqueo = String(estado.acciones.motivoBloqueo() || "").trim();
  if (!bloqueo) {
    return false;
  }
  limpiarOpciones(estado);
  estado.nodos.transcripcion.textContent = `No puedo moverme: ${bloqueo}`;
  actualizarPanelFlotante(estado);
  return true;
}

function ejecutarOrdenReconocida(estado, orden, origen) {
  if (orden.accion === "parar") {
    detenerGrabacion(estado, false);
    invalidarPeticionEnCurso(estado);
    lanzarOrden(
      estado,
      formatearMensajeEjecucion("Parando", { ...origen, aviso: "" }),
      () => estado.acciones.parar()
    );
    return true;
  }
  if (!esPlanValido(orden)) {
    return false;
  }
  if (!panelVozVisible(estado) || bloquearMovimientoSiProcede(estado)) {
    return true;
  }
  const resumen =
    typeof orden.resumen === "string" && orden.resumen.trim()
      ? orden.resumen.trim()
      : formatearResumenDefecto(orden.pasos);
  lanzarOrden(estado, formatearMensajeEjecucion(resumen, origen), () =>
    estado.acciones.plan(orden.pasos)
  );
  return true;
}

function mostrarOpcionesAlternativas(estado, opciones, origen) {
  limpiarOpciones(estado);
  const idOpciones = estado.idOpcionesActivas;
  for (const destino of opciones) {
    const boton = crearBoton(destino, "boton-opcion", () => {
      if (estado.idOpcionesActivas !== idOpciones) {
        return;
      }
      estado.idOpcionesActivas += 1;
      ejecutarOrdenReconocida(
        estado,
        {
          accion: "plan",
          pasos: [{ accion: "ir", casilla: destino }],
          resumen: destino,
        },
        {
          texto: origen.texto,
          esVoz: origen.esVoz,
          desdeIa: false,
        }
      );
    });
    estado.nodos.bloqueOpciones.appendChild(boton);
  }
  establecerVisible(estado.nodos.bloqueOpciones, true);
  actualizarPanelFlotante(estado);
}

function aplicarResultadoReconocimiento(estado, respuesta, esVoz) {
  const texto = typeof respuesta.texto === "string" ? respuesta.texto.trim() : "";
  const orden = respuesta.orden || null;
  const desdeIa = respuesta.origen === ORIGEN_IA;
  const aviso = typeof respuesta.motivo === "string" ? respuesta.motivo.trim() : "";
  const opciones = Array.isArray(respuesta.opciones) ? respuesta.opciones : [];
  if (orden && ejecutarOrdenReconocida(estado, orden, { texto, esVoz, desdeIa, aviso })) {
    return;
  }
  const detalle = respuesta.motivo ? respuesta.motivo : "";
  let mensaje = detalle || "No se ha entendido la orden.";
  if (esVoz) {
    const encabezado = texto ? `Has dicho: «${texto}».` : "No se ha entendido voz.";
    mensaje = detalle ? `${encabezado} ${detalle}` : encabezado;
  }
  estado.nodos.transcripcion.textContent = mensaje;
  if (opciones.length > 0) {
    mostrarOpcionesAlternativas(estado, opciones, { texto, esVoz });
  } else {
    limpiarOpciones(estado);
  }
  actualizarPanelFlotante(estado);
}

function limpiarEsperaPeticion(estado) {
  if (estado.temporizadorEspera !== null) {
    clearTimeout(estado.temporizadorEspera);
    estado.temporizadorEspera = null;
  }
  estado.controladorAborto = null;
  if (!estado.grabacion) {
    establecerVisible(estado.nodos.botonCancelar, false);
  }
}

function invalidarPeticionEnCurso(estado, mensaje) {
  estado.idPeticionActiva += 1;
  limpiarEsperaPeticion(estado);
  if (mensaje !== undefined) {
    estado.nodos.transcripcion.textContent = mensaje;
  }
  actualizarPanelFlotante(estado);
}

function cancelarPeticionEnCurso(estado, mensaje) {
  const abortador = estado.controladorAborto;
  invalidarPeticionEnCurso(estado, mensaje);
  if (abortador && typeof abortador.abort === "function") {
    abortador.abort();
  }
}

function resolverRespuestaTardia(estado, respuesta, esVoz) {
  if (!respuesta || !respuesta.orden || respuesta.orden.accion !== "parar") {
    return;
  }
  const texto = typeof respuesta.texto === "string" ? respuesta.texto.trim() : "";
  ejecutarOrdenReconocida(estado, respuesta.orden, {
    texto,
    esVoz,
    desdeIa: respuesta.origen === ORIGEN_IA,
  });
}

function iniciarEsperaPeticion(estado, idLocal) {
  const abortador = typeof AbortController === "function" ? new AbortController() : null;
  estado.controladorAborto = abortador;
  estado.nodos.error.textContent = "";
  estado.nodos.transcripcion.textContent = "Consultando…";
  establecerVisible(estado.nodos.botonCancelar, true);
  actualizarPanelFlotante(estado);
  estado.temporizadorEspera = setTimeout(() => {
    if (estado.idPeticionActiva === idLocal) {
      estado.idPeticionActiva += 1;
      limpiarEsperaPeticion(estado);
      estado.nodos.transcripcion.textContent = MENSAJE_PLAZO_AGOTADO;
      actualizarPanelFlotante(estado);
    }
  }, PLAZO_MAXIMO_EJECUCION_MS);
  return abortador;
}

function procesarRespuestaRecibida(estado, respuesta, contexto) {
  const invalidada = estado.idPeticionActiva !== contexto.idLocal;
  const vencida = Date.now() - contexto.inicio > PLAZO_MAXIMO_EJECUCION_MS;
  if (invalidada || vencida) {
    if (!invalidada) {
      limpiarEsperaPeticion(estado);
      estado.nodos.transcripcion.textContent = MENSAJE_PLAZO_AGOTADO;
      actualizarPanelFlotante(estado);
    }
    resolverRespuestaTardia(estado, respuesta, contexto.esVoz);
    return;
  }
  limpiarEsperaPeticion(estado);
  if (!respuesta) {
    estado.nodos.transcripcion.textContent = "";
    actualizarPanelFlotante(estado);
    return;
  }
  if (respuesta.error) {
    estado.nodos.transcripcion.textContent = "";
    estado.nodos.error.textContent = respuesta.error;
    actualizarPanelFlotante(estado);
    return;
  }
  aplicarResultadoReconocimiento(estado, respuesta, contexto.esVoz);
}

async function procesarRespuestaServidor(estado, peticion) {
  invalidarPeticionEnCurso(estado, "");
  const idLocal = estado.idPeticionActiva;
  const inicio = Date.now();
  const abortador = iniciarEsperaPeticion(estado, idLocal);
  try {
    const respuesta = await estado.acciones.enviar(
      peticion.ruta,
      peticion.cuerpo,
      abortador ? abortador.signal : undefined
    );
    procesarRespuestaRecibida(estado, respuesta, {
      idLocal,
      inicio,
      esVoz: peticion.esVoz,
    });
  } catch (error) {
    if (estado.idPeticionActiva !== idLocal) {
      return;
    }
    limpiarEsperaPeticion(estado);
    estado.nodos.transcripcion.textContent = "";
    estado.nodos.error.textContent =
      (error && error.message) || "No se pudo interpretar la orden.";
    actualizarPanelFlotante(estado);
  }
}

async function enviarAudioReconocimiento(estado, trozos, frecuencia) {
  const pcm = convertirAPcm16(trozos);
  const carga = new Blob([pcm.buffer], { type: "application/octet-stream" });
  const ruta = `${RUTA_VOZ_RECONOCER}?hz=${Math.round(frecuencia)}`;
  await procesarRespuestaServidor(estado, { ruta, cuerpo: carga, esVoz: true });
}

async function enviarTextoEscrito(estado) {
  const texto = estado.nodos.campoTexto.value.trim();
  if (!texto) {
    return;
  }
  estado.nodos.campoTexto.value = "";
  detenerGrabacion(estado, false);
  limpiarOpciones(estado);
  await procesarRespuestaServidor(estado, {
    ruta: RUTA_VOZ_INTERPRETAR,
    cuerpo: { texto },
    esVoz: false,
  });
}

function detenerPistasFlujo(flujo) {
  if (!flujo || typeof flujo.getTracks !== "function") {
    return;
  }
  for (const pista of flujo.getTracks()) {
    pista.stop();
  }
}

function cerrarContextoAudio(contextoAudio) {
  if (contextoAudio && typeof contextoAudio.close === "function") {
    contextoAudio.close().catch(() => {});
  }
}

function liberarMicrofono(estado) {
  estado.idIntentoMicrofono += 1;
  estado.esperandoPermisoMicrofono = false;
  const sesion = estado.grabacion;
  estado.grabacion = null;
  estado.nodos.botonHablar.textContent = "🎤 Hablar";
  estado.nodos.botonHablar.setAttribute("aria-pressed", "false");
  if (!estado.controladorAborto) {
    establecerVisible(estado.nodos.botonCancelar, false);
  }
  if (!sesion) {
    return null;
  }
  if (sesion.procesador && typeof sesion.procesador.disconnect === "function") {
    sesion.procesador.disconnect();
  }
  if (sesion.fuente && typeof sesion.fuente.disconnect === "function") {
    sesion.fuente.disconnect();
  }
  detenerPistasFlujo(sesion.flujo);
  cerrarContextoAudio(sesion.contextoAudio);
  return sesion;
}

function detenerGrabacion(estado, enviarAudio) {
  const sesion = liberarMicrofono(estado);
  if (!sesion || !enviarAudio) {
    return;
  }
  if (!sesion.hablo) {
    estado.nodos.transcripcion.textContent = "No se detectó voz.";
    return;
  }
  enviarAudioReconocimiento(estado, sesion.trozos, sesion.contextoAudio.sampleRate);
}

function procesarBloqueAudio(estado, sesion, evento) {
  if (estado.grabacion !== sesion) {
    return;
  }
  const bloque = evento.inputBuffer.getChannelData(0).slice();
  const ahora = Date.now();
  sesion.trozos.push(bloque);
  if (calcularRms(bloque) > UMBRAL_VOZ_RMS) {
    sesion.hablo = true;
    sesion.ultimoSonido = ahora;
  }
  const silencioSuperado = sesion.hablo && ahora - sesion.ultimoSonido >= SILENCIO_CORTE_MS;
  const duracionSuperada = ahora - sesion.inicio >= MAX_GRABACION_MS;
  const esperaSinVoz = !sesion.hablo && ahora - sesion.inicio >= MAX_ESPERA_HABLA_MS;
  if (silencioSuperado || duracionSuperada || esperaSinVoz) {
    detenerGrabacion(estado, true);
  }
}

async function alternarHablar(estado) {
  if (estado.grabacion) {
    detenerGrabacion(estado, true);
    return;
  }
  if (estado.esperandoPermisoMicrofono) {
    detenerGrabacion(estado, false);
    return;
  }
  if (!estado.disponible) {
    return;
  }
  cerrarGloboAyuda(estado);
  cancelarPeticionEnCurso(estado, "");
  limpiarOpciones(estado);
  estado.nodos.error.textContent = "";
  const dispositivos =
    typeof navigator !== "undefined" ? navigator.mediaDevices : null;
  const ConstructorAudio =
    typeof window !== "undefined"
      ? window.AudioContext || window.webkitAudioContext
      : null;
  if (!dispositivos || typeof dispositivos.getUserMedia !== "function" || !ConstructorAudio) {
    estado.nodos.error.textContent = "Este navegador no permite grabar audio.";
    actualizarPanelFlotante(estado);
    return;
  }
  await iniciarCapturaMicrofono(estado, dispositivos, ConstructorAudio);
}

function conectarFlujoMicrofono(estado, flujo, ConstructorAudio) {
  let contextoAudio = null;
  let fuente = null;
  let procesador = null;
  try {
    contextoAudio = new ConstructorAudio();
    fuente = contextoAudio.createMediaStreamSource(flujo);
    procesador = contextoAudio.createScriptProcessor(
      TAMANO_BUFFER_AUDIO,
      CANALES_AUDIO,
      CANALES_AUDIO
    );
    const sesion = {
      flujo,
      contextoAudio,
      fuente,
      procesador,
      trozos: [],
      inicio: Date.now(),
      ultimoSonido: Date.now(),
      hablo: false,
    };
    estado.grabacion = sesion;
    procesador.onaudioprocess = (evento) => procesarBloqueAudio(estado, sesion, evento);
    fuente.connect(procesador);
    procesador.connect(contextoAudio.destination);
    estado.nodos.botonHablar.textContent = "● Escuchando…";
    estado.nodos.botonHablar.setAttribute("aria-pressed", "true");
    establecerVisible(estado.nodos.botonCancelar, true);
  } catch (error) {
    if (procesador && typeof procesador.disconnect === "function") {
      procesador.disconnect();
    }
    if (fuente && typeof fuente.disconnect === "function") {
      fuente.disconnect();
    }
    detenerPistasFlujo(flujo);
    cerrarContextoAudio(contextoAudio);
    throw error;
  }
}

async function iniciarCapturaMicrofono(estado, dispositivos, ConstructorAudio) {
  const intentoLocal = estado.idIntentoMicrofono + 1;
  estado.idIntentoMicrofono = intentoLocal;
  estado.esperandoPermisoMicrofono = true;
  estado.nodos.botonHablar.textContent = "Esperando micrófono…";
  estado.nodos.botonHablar.setAttribute("aria-pressed", "true");
  establecerVisible(estado.nodos.botonCancelar, true);
  try {
    const flujo = await dispositivos.getUserMedia({ audio: true, video: false });
    if (estado.idIntentoMicrofono !== intentoLocal || document.hidden) {
      detenerPistasFlujo(flujo);
      return;
    }
    estado.esperandoPermisoMicrofono = false;
    conectarFlujoMicrofono(estado, flujo, ConstructorAudio);
  } catch (error) {
    if (estado.idIntentoMicrofono !== intentoLocal) {
      return;
    }
    liberarMicrofono(estado);
    estado.nodos.error.textContent =
      (error && error.message) || "No hay micrófono o no se concedió permiso.";
    actualizarPanelFlotante(estado);
  }
}

async function comprobarDisponibilidadVoz(estado) {
  try {
    const datos = await estado.acciones.enviar(RUTA_VOZ_ESTADO, {});
    if (!datos) {
      return;
    }
    estado.disponible = Boolean(datos.disponible);
    estado.nodos.botonHablar.disabled = !estado.disponible;
    if (!estado.disponible && datos.motivo) {
      estado.nodos.botonHablar.title = datos.motivo;
      estado.nodos.error.textContent = datos.motivo;
    } else {
      estado.nodos.botonHablar.title = "";
      estado.nodos.error.textContent = "";
    }
    actualizarPanelFlotante(estado);
  } catch (error) {
    estado.disponible = false;
    estado.nodos.botonHablar.disabled = true;
    estado.nodos.error.textContent =
      (error && error.message) || "No se pudo comprobar el servicio de voz.";
    actualizarPanelFlotante(estado);
  }
}

function panelVozVisible(estado) {
  if (document.hidden) {
    return false;
  }
  if (typeof estado.acciones.estaVisible === "function") {
    return Boolean(estado.acciones.estaVisible());
  }
  return true;
}

function registrarEventosSalidaYTeclado(estado) {
  const alOcultar = () => {
    if (document.hidden) {
      detenerGrabacion(estado, false);
      cancelarPeticionEnCurso(estado, "");
      limpiarOpciones(estado);
    }
  };
  const alSalir = () => {
    detenerGrabacion(estado, false);
    cancelarPeticionEnCurso(estado, "");
    limpiarOpciones(estado);
  };
  const alTecla = (evento) => {
    if (evento.key === "Escape") {
      detenerGrabacion(estado, false);
      cancelarPeticionEnCurso(estado, "");
      limpiarOpciones(estado);
    }
  };
  document.addEventListener("visibilitychange", alOcultar);
  document.addEventListener("keydown", alTecla);
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("pagehide", alSalir);
    window.addEventListener("beforeunload", alSalir);
  }
}

function construirCampoOrdenEscrita(estado) {
  const campoTexto = crearElemento("input", "campo-lugar");
  campoTexto.id = "voz-orden-escrita";
  campoTexto.type = "text";
  campoTexto.autocomplete = "off";
  campoTexto.setAttribute("aria-label", "Escribir orden");
  campoTexto.placeholder = "ej. ve a G once o frase libre";
  campoTexto.addEventListener("keydown", (evento) => {
    if (evento.key === "Enter" && !evento.repeat) {
      evento.preventDefault();
      if (typeof evento.stopPropagation === "function") {
        evento.stopPropagation();
      }
      enviarTextoEscrito(estado);
    }
  });
  const botonEnviarTexto = crearBoton(
    "Enviar texto",
    "boton-accion accion-pausa",
    () => enviarTextoEscrito(estado)
  );
  Object.assign(estado.nodos, { campoTexto, botonEnviarTexto });
  return [campoTexto, botonEnviarTexto];
}

function formatearListaFonetica(lista) {
  return lista.map(([letra, palabra]) => `${letra}: ${palabra}`).join(" · ");
}

function construirAyudaFonetica(estado) {
  const envoltura = crearElemento("span", "voz-ayuda-corta");
  const botonAyuda = crearElemento("button", "voz-boton-ayuda", "?");
  botonAyuda.type = "button";
  botonAyuda.setAttribute("aria-label", "Lista completa de palabras por letra");
  const globo = crearElemento(
    "div",
    "voz-panel-flotante oculta",
    [AYUDA_CORTA_FONETICA, formatearListaFonetica(PALABRAS_FONETICAS_DEFECTO), AVISO_SEGURIDAD_VOZ].join(" — ")
  );
  globo.hidden = true;
  globo.setAttribute("role", "tooltip");
  const mostrar = () => establecerVisible(globo, true);
  const ocultar = () => establecerVisible(globo, false);
  botonAyuda.addEventListener("mouseenter", mostrar);
  botonAyuda.addEventListener("mouseleave", ocultar);
  botonAyuda.addEventListener("focus", mostrar);
  botonAyuda.addEventListener("blur", ocultar);
  botonAyuda.addEventListener("click", () => establecerVisible(globo, globo.hidden));
  envoltura.appendChild(botonAyuda);
  estado.nodos.globoAyudaFonetica = globo;
  estado.nodos.botonAyudaFonetica = botonAyuda;
  return [envoltura, globo];
}

function construirControlesVoz(estado, contenedor) {
  const fila = crearElemento("div", "voz-fila-principal");
  const botonHablar = crearBoton("🎤 Hablar", "boton-accion accion-pausa", () =>
    alternarHablar(estado)
  );
  botonHablar.setAttribute("aria-pressed", "false");
  const botonCancelar = crearBoton(
    "Cancelar voz",
    "boton-accion accion-descartar oculta",
    () => {
      detenerGrabacion(estado, false);
      cancelarPeticionEnCurso(estado, "");
      limpiarOpciones(estado);
    }
  );
  botonCancelar.hidden = true;
  const [campoTexto, botonEnviarTexto] = construirCampoOrdenEscrita(estado);
  const [ayudaFonetica, globoAyuda] = construirAyudaFonetica(estado);

  fila.appendChild(botonHablar);
  fila.appendChild(botonCancelar);
  fila.appendChild(campoTexto);
  fila.appendChild(botonEnviarTexto);
  fila.appendChild(ayudaFonetica);

  const panelFlotante = crearElemento("div", "voz-panel-flotante oculta");
  panelFlotante.hidden = true;
  const transcripcion = crearElemento("div", "voz-transcripcion", "");
  transcripcion.setAttribute("role", "status");
  const bloqueOpciones = crearElemento("div", "voz-opciones oculta");
  bloqueOpciones.hidden = true;
  const error = crearElemento("div", "aviso-error-accion", "");
  error.setAttribute("role", "alert");

  panelFlotante.appendChild(transcripcion);
  panelFlotante.appendChild(bloqueOpciones);
  panelFlotante.appendChild(error);
  contenedor.appendChild(fila);
  contenedor.appendChild(globoAyuda);
  contenedor.appendChild(panelFlotante);
  Object.assign(estado.nodos, {
    botonHablar,
    botonCancelar,
    panelFlotante,
    transcripcion,
    bloqueOpciones,
    error,
  });
}

// --- API pública ---

function montarVoz(contenedor, opciones) {
  const estado = {
    acciones: {
      enviar: opciones.enviar,
      plan: typeof opciones.plan === "function" ? opciones.plan : () => {},
      parar: opciones.parar || (() => {}),
      estaVisible: opciones.estaVisible || null,
      motivoBloqueo:
        typeof opciones.motivoBloqueo === "function"
          ? opciones.motivoBloqueo
          : () => "",
    },
    disponible: true,
    grabacion: null,
    idIntentoMicrofono: 0,
    esperandoPermisoMicrofono: false,
    ejecutandoOrden: false,
    idOpcionesActivas: 0,
    idPeticionActiva: 0,
    controladorAborto: null,
    temporizadorEspera: null,
    nodos: {},
  };
  contenedor.textContent = "";
  construirControlesVoz(estado, contenedor);
  registrarEventosSalidaYTeclado(estado);
  comprobarDisponibilidadVoz(estado);
  const limpiarPropuesta = (mensaje) => {
    cerrarGloboAyuda(estado);
    if (estado.ejecutandoOrden) {
      return;
    }
    detenerGrabacion(estado, false);
    limpiarOpciones(estado);
    invalidarPeticionEnCurso(estado, mensaje);
  };
  return {
    recargarEstado: () => comprobarDisponibilidadVoz(estado),
    limpiarPropuesta: () => limpiarPropuesta(""),
    anularOrden: () => limpiarPropuesta(estado.controladorAborto ? ORDEN_ANULADA : undefined),
    detener: () => {
      cerrarGloboAyuda(estado);
      detenerGrabacion(estado, false);
      limpiarOpciones(estado);
      cancelarPeticionEnCurso(estado, "");
    },
  };
}

if (typeof globalThis !== "undefined") {
  globalThis.montarVoz = montarVoz;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { montarVoz };
}
