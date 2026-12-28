"""Recogida de piezas una a una, al ritmo del control de navegación."""

import math
from dataclasses import replace
from enum import Enum

import seleccion_piezas
from ajuste_frontal import AjusteFrontal
from odometria import Seguimiento
from piezas_malla import MEMORIA_S, PiezaNoVista
from plan_ordenes import DEPOSITO_DESTINO
from tripode import DESPLAZAMIENTO_CAJA_MAXIMO_CM, LECTURAS_ALERTA_CAJA
from viaje import (
    EDAD_MAXIMA_S,
    PARADA,
    RADIO_LLEGADA_CM,
    TOLERANCIA_LLEGADA_GRADOS,
    Completado,
    FinViaje,
    RobotSinSituar,
    ViajeRechazado,
)

# --- Constantes ---

IR_A_CAJA = {"accion": "ir", "casilla": DEPOSITO_DESTINO}
MIRAR_A_CAJA = {"accion": "mirar", "casilla": DEPOSITO_DESTINO}
MAXIMO_FALLOS_SEGUIDOS = 6
PAUSA_SIN_AGARRE_S = 1.0
PLAZO_DATOS_S = 2 * MEMORIA_S
MAXIMO_INTENTOS = 2
# Una lectura suelta de la pinza no basta para dar la pieza por perdida.
PLAZO_SIN_PIEZA_S = 0.5
MAXIMO_REGRESOS = 2
SIN_SITUAR = "No puedo situar al robot o a la caja."
SIN_VER_ROBOT = "Para soltar en la caja hay que ver el ArUco del robot."
SIN_ENSENAR = "Todavía no me has enseñado a soltar la pieza."


# --- Tipos ---


class _Fase(Enum):
    BUSCAR = "yendo", "Buscando piezas"
    IR = "yendo", "Yendo a la pieza"
    CONFIRMAR = "cogiendo", "Comprobando que sigue ahí"
    CENTRAR = "cogiendo", "Centrándome en la pieza"
    COGER = "cogiendo", "Cogiendo la pieza"
    REINTENTAR = "cogiendo", "Buscando la pieza tras el intento"
    PAUSA = "cogiendo", "Delante de la pieza, sin agarre"
    GIRAR = "llevando", "Girando hacia la caja"
    LLEVAR = "llevando", "Yendo a la caja"
    EN_CAJA = "soltando", "Ante la caja"
    SOLTAR = "soltando", "Soltando la pieza"
    COMPROBAR = "soltando", "Comprobando la entrega"

    def __init__(self, fase, nombre):
        self.fase = fase
        self.nombre = nombre


# --- Internas ---


def _valida(lectura, ahora):
    if lectura is None or not 0 <= ahora - lectura.instante <= EDAD_MAXIMA_S:
        return False
    if lectura.robot is None or lectura.caja_dudosa:
        return False
    return all(
        math.isfinite(valor)
        for postura in (lectura.robot, lectura.caja)
        if postura is not None
        for valor in (postura.x, postura.y, postura.angulo)
    )


def _se_ha_movido(robot, antes):
    giro = abs(math.remainder(robot.angulo - antes.angulo, 360))
    distancia = math.hypot(robot.x - antes.x, robot.y - antes.y)
    return distancia > RADIO_LLEGADA_CM or giro > TOLERANCIA_LLEGADA_GRADOS


def _color(color, plural=False):
    femenino = color[:-1] + "a" if color.endswith("o") else color
    if not plural or not femenino:
        return femenino
    return femenino + ("es" if femenino == "azul" else "s")


# --- API pública ---


class Recogida:
    marcha = 1.0

    def __init__(self, paso, lectura, ahora, mundo):
        self._paso = paso
        self._mundo = mundo
        self._brazo = mundo.brazo
        self._solo_deposito = paso["accion"] == "depositar"
        self._depositar = paso.get("depositar", True)
        self._sin_agarre = self._solo_recorrido()
        cantidad = paso.get("cuantas", 1)
        self._total = None if cantidad == "todas" else cantidad
        self._hechas = 0
        self._fallidas = []
        self._visitadas = []
        self._suelo = seleccion_piezas.MemoriaSuelo()
        self._gestos_fallidos = []
        self._regresos = 0
        self._ante_caja = None
        self._sin_pieza_desde = None
        self._cancelada = False
        self._viaje = None
        self._ajuste = None
        self._pieza = None
        self._motivo_ausencia = None
        self._cambiar(_Fase.BUSCAR, ahora)
        self._validar_inicio(lectura, ahora)
        self._fallos_seguidos = 0
        self._alertas = 0
        self._ultima_alerta = None
        self._sin_situar_desde = None
        self._malla = lectura.calculada
        self._caja = lectura.caja
        if self._solo_deposito:
            self._girar_a_caja(lectura, ahora)

    def _solo_recorrido(self):
        if self._solo_deposito:
            return False
        motivo = self._brazo.disponible()
        if motivo and getattr(self._brazo, "agarre_configurado", False):
            raise ViajeRechazado(motivo)
        return motivo is not None

    def _validar_brazo(self):
        estado = self._brazo.estado()
        if estado.fase == "moviendo":
            raise ViajeRechazado("El brazo está en movimiento.")
        # Sin agarre solo se recorre: da igual cómo esté la pinza.
        if self._sin_agarre:
            return
        if self._solo_deposito and not estado.lleva_pieza:
            raise ViajeRechazado("No llevo ninguna pieza en la pinza.")
        if not self._solo_deposito and estado.lleva_pieza:
            raise ViajeRechazado("Ya llevo una pieza en la pinza.")
        if self._depositar and not self._brazo.panel()["aprendido"]:
            raise ViajeRechazado(SIN_ENSENAR)

    def _validar_inicio(self, lectura, ahora):
        self._validar_brazo()
        if not _valida(lectura, ahora):
            raise RobotSinSituar(SIN_SITUAR)
        self._necesita_caja = (
            self._depositar or self._paso.get("respecto") == DEPOSITO_DESTINO
        )
        if self._necesita_caja and lectura.caja is None:
            raise ViajeRechazado("No sé dónde está la caja.")
        try:
            seleccion_piezas.origen(self._paso, lectura)
        except ValueError as error:
            raise ViajeRechazado(str(error)) from error

    def _cambiar(self, fase, ahora):
        self._fase = fase
        self._desde = ahora
        self._sin_piezas_desde = None
        self._sin_datos_desde = None
        self._pausa_desde = None

    def _resumen_hechas(self):
        plural = self._hechas != 1
        color = _color(self._paso.get("color", ""), plural)
        cantidad = f"{self._hechas} pieza{'s' if plural else ''} {color}".strip()
        if self._sin_agarre:
            pronombre = "las" if plural else "la"
            texto = f"He pasado por {cantidad}. Todavía no sé agarrar{pronombre}."
            return texto + self._resumen_gestos()
        if self._depositar:
            return f"He dejado {cantidad} en la caja."
        return f"He cogido {cantidad}."

    def _resumen_gestos(self):
        if not self._gestos_fallidos:
            return ""
        fallos, motivo = len(self._gestos_fallidos), self._gestos_fallidos[-1]
        if fallos == self._hechas:
            return f" En la caja no he hecho el gesto. {motivo}"
        return f" En la caja me ha faltado el gesto {fallos} de {self._hechas} veces. {motivo}"

    def _resumen(self, agotadas=False):
        if agotadas and not (self._hechas or self._fallidas):
            if self._motivo_ausencia:
                return self._motivo_ausencia
            rasgos = self._paso.get("tamano", ""), _color(self._paso.get("color", ""))
            return " ".join(filter(None, ("No veo ninguna pieza", *rasgos))) + "."
        texto = self._resumen_hechas()
        if self._fallidas:
            sitios = ", ".join(pieza.casilla for pieza in self._fallidas)
            cuales = (
                f"la pieza {self._paso['numero']}"
                if "numero" in self._paso
                else str(len(self._fallidas))
            )
            texto += f" No he podido con {cuales} ({sitios})."
        if (
            agotadas
            and self._total
            and self._hechas + len(self._fallidas) < self._total
        ):
            texto += " No veo más de las que me has pedido."
        return texto

    def _cerrar_pieza(self, hecha, ahora):
        if hecha:
            self._hechas += 1
            self._fallos_seguidos = 0
        else:
            self._fallidas.append(self._pieza)
        if self._sin_agarre or not hecha:
            self._visitadas.append(self._pieza)
        if self._hechas == self._total or (not hecha and "numero" in self._paso):
            raise Completado(self._resumen())
        self._pieza = None
        self._cambiar(_Fase.BUSCAR, ahora)

    def _ir(self, objetivo, lectura, ahora):
        self._pieza = objetivo
        try:
            self._viaje = self._mundo.viajar(objetivo, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado:
            self._cerrar_pieza(False, ahora)
            return
        self._cambiar(_Fase.IR, ahora)

    def _pausar_observacion(self, ahora):
        if self._pausa_desde is None:
            self._pausa_desde = ahora

    def _observar(self, lectura, ahora):
        piezas = self._mundo.piezas()
        if piezas is None:
            self._pausar_observacion(ahora)
            if self._sin_datos_desde is None:
                self._sin_datos_desde = ahora
            if ahora - self._sin_datos_desde >= PLAZO_DATOS_S:
                raise FinViaje(
                    "La cámara no da datos de las piezas. " + self._resumen()
                )
            return
        self._sin_datos_desde = None
        if self._pausa_desde is not None and self._sin_piezas_desde is not None:
            self._sin_piezas_desde += ahora - self._pausa_desde
        self._pausa_desde = None
        if "numero" not in self._paso:
            # Si no se pide por número, que baile no la convierte en otra pieza.
            piezas = [replace(pieza, numero=None) for pieza in piezas]
        suelo = seleccion_piezas.en_suelo(piezas, lectura.caja)
        suelo = self._suelo.completar(suelo, lectura, ahora)
        self._evaluar_suelo(suelo, lectura, ahora)

    def _buscar_pieza(self, suelo, lectura):
        libres, asociadas = seleccion_piezas.emparejar(suelo, self._visitadas)
        try:
            elegida = seleccion_piezas.seleccionar(libres, self._paso, lectura)
        except PiezaNoVista as error:
            self._motivo_ausencia = str(error)
            return None, asociadas
        self._motivo_ausencia = None
        return elegida, asociadas

    def _evaluar_suelo(self, suelo, lectura, ahora):
        if self._fase == _Fase.BUSCAR:
            elegida, asociadas = self._buscar_pieza(suelo, lectura)
            if elegida:
                self._visitadas = asociadas
                self._intentos = 0
                self._ir(elegida, lectura, ahora)
                return
        elif self._localizar(suelo, lectura, ahora):
            self._sin_piezas_desde = None
            return
        if self._sin_piezas_desde is None:
            self._sin_piezas_desde = ahora
        if ahora - self._sin_piezas_desde >= MEMORIA_S:
            if self._fase == _Fase.BUSCAR:
                raise Completado(self._resumen(agotadas=True))
            self._cerrar_pieza(self._fase == _Fase.COMPROBAR, ahora)

    def _localizar(self, suelo, lectura, ahora):
        entorno = None if self._fase == _Fase.CONFIRMAR else self._vecinas
        vista = seleccion_piezas.localizar(suelo, self._pieza, entorno)
        if not vista:
            return False
        if self._fase == _Fase.CONFIRMAR:
            if self._sin_agarre:
                self._cambiar(_Fase.PAUSA, ahora)
            else:
                self._pieza = vista
                self._vecinas = seleccion_piezas.vecinas(suelo, vista)
                self._intentos += 1
                self._ajuste = AjusteFrontal(vista.etiqueta, ahora)
                self._cambiar(_Fase.CENTRAR, ahora)
            return True
        if ahora - self._desde >= MEMORIA_S:
            self._pieza = vista
            es_otra = "numero" in self._paso and vista.numero != self._paso["numero"]
            if es_otra or self._intentos >= MAXIMO_INTENTOS:
                self._cerrar_pieza(False, ahora)
            else:
                self._ir(vista, lectura, ahora)
        return True

    def _centrar(self, lectura, ahora):
        situacion = replace(lectura, caja=lectura.caja or self._caja)
        orden = self._ajuste.actualizar(self._brazo.vista_frontal(), situacion, ahora)
        if orden is not None:
            return orden
        self._brazo.coger(self._pieza.etiqueta)
        self._cambiar(_Fase.COGER, ahora)
        return PARADA

    def _tras_coger(self, lleva, lectura, ahora):
        if not lleva and not self._sin_agarre:
            self._fallos_seguidos += 1
            if self._fallos_seguidos >= MAXIMO_FALLOS_SEGUIDOS:
                self._cerrar_pieza(False, ahora)
                raise FinViaje(
                    "Demasiados intentos sin coger una pieza. " + self._resumen()
                )
            self._cambiar(_Fase.REINTENTAR, ahora)
            return
        if lleva:
            self._suelo.olvidar(self._pieza)
        if not self._depositar:
            self._cerrar_pieza(True, ahora)
            return
        self._girar_a_caja(lectura, ahora)

    def _girar_a_caja(self, lectura, ahora):
        # Junto a la caja hay que ver el ArUco, y de cara a la cámara lo tapa el brazo:
        # si girase allí, se perdería a medias.
        try:
            self._viaje = self._mundo.viajar(MIRAR_A_CAJA, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado:
            self._llevar(lectura, ahora)
            return
        self._cambiar(_Fase.GIRAR, ahora)

    def _llevar(self, lectura, ahora):
        try:
            self._viaje = self._mundo.viajar(IR_A_CAJA, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado as error:
            raise FinViaje(f"No puedo llegar a la caja. {error}") from error
        self._cambiar(_Fase.LLEVAR, ahora)

    def _avanzar(self, lectura, ahora):
        self._viaje.marcha = self.marcha
        try:
            return self._viaje.actualizar(lectura, ahora)
        except Completado:
            self._viaje = None
        if self._fase == _Fase.IR:
            self._cambiar(_Fase.CONFIRMAR, ahora)
        elif self._fase == _Fase.LLEVAR:
            self._ante_caja = lectura.robot
            self._cambiar(_Fase.EN_CAJA, ahora)
        return PARADA

    def _volver_a_caja(self, lectura, ahora):
        if self._regresos == MAXIMO_REGRESOS:
            raise FinViaje("Algo me mueve cuando voy a soltar la pieza en la caja.")
        self._regresos += 1
        self._llevar(lectura, ahora)

    def _soltar(self, lectura, ahora):
        if lectura.seguimiento.estimado:
            return
        if _se_ha_movido(lectura.robot, self._ante_caja):
            self._volver_a_caja(lectura, ahora)
            return
        self._regresos = 0
        try:
            self._brazo.soltar()
        except Exception as error:
            if not self._sin_agarre:
                raise FinViaje(f"No he podido soltar la pieza. {error}") from error
            # Con la pinza vacía el gesto es una prueba: no vale cortar el recorrido.
            self._gestos_fallidos.append(str(error))
            self._cerrar_pieza(True, ahora)
            return
        self._cambiar(_Fase.SOLTAR, ahora)

    def _tras_soltar(self, estado, ahora):
        if self._sin_agarre:
            self._cerrar_pieza(True, ahora)
            return
        if estado.lleva_pieza:
            raise FinViaje("No he podido soltar la pieza.")
        if self._solo_deposito:
            raise Completado("He dejado 1 pieza en la caja.")
        self._cambiar(_Fase.COMPROBAR, ahora)

    def _situados(self, lectura, ahora):
        if not _valida(lectura, ahora):
            self._alertas = 0
            return False
        if lectura.calculada is not self._malla:
            raise FinViaje("Cambió la malla.")
        if lectura.caja is None or self._caja is None:
            self._alertas = 0
            return not self._necesita_caja
        cambio = math.hypot(
            lectura.caja.x - self._caja.x, lectura.caja.y - self._caja.y
        )
        if cambio <= DESPLAZAMIENTO_CAJA_MAXIMO_CM:
            self._alertas = 0
            return True
        if lectura.instante != self._ultima_alerta and not lectura.caja_recordada:
            self._ultima_alerta = lectura.instante
            self._alertas += 1
        if self._alertas >= LECTURAS_ALERTA_CAJA:
            raise FinViaje("Cambió la posición de la caja.")
        return False

    def _esperar_situarse(self, ahora, motivo):
        if self._fase == _Fase.EN_CAJA:
            return
        self._pausar_observacion(ahora)
        if self._sin_situar_desde is None:
            self._sin_situar_desde = ahora
        if ahora - self._sin_situar_desde >= PLAZO_DATOS_S:
            raise FinViaje(motivo)

    def _vigilar_pinza(self, estado, ahora):
        llevando = self._fase in (_Fase.GIRAR, _Fase.LLEVAR, _Fase.EN_CAJA)
        if self._sin_agarre or estado.lleva_pieza or not llevando:
            self._sin_pieza_desde = None
            return
        if self._sin_pieza_desde is None:
            self._sin_pieza_desde = ahora
        if ahora - self._sin_pieza_desde >= PLAZO_SIN_PIEZA_S:
            raise FinViaje("Ya no llevo la pieza en la pinza.")

    def _actualizar_fase(self, lectura, ahora):
        if self._fase == _Fase.EN_CAJA and ahora - self._desde >= PLAZO_DATOS_S:
            raise FinViaje(f"No he podido confirmar el depósito. {SIN_VER_ROBOT}")
        estado = self._brazo.estado()
        if estado.fase == "moviendo":
            return PARADA
        # Un fallo de antes no cuenta: para llegar aquí se ha recuperado el brazo con P.
        if estado.fase == "fallo" and self._fase in (_Fase.COGER, _Fase.SOLTAR):
            raise FinViaje(estado.motivo or "El brazo ha fallado.")
        self._vigilar_pinza(estado, ahora)
        if self._viaje:
            return self._avanzar(lectura, ahora)
        if not self._situados(lectura, ahora):
            self._esperar_situarse(ahora, SIN_SITUAR)
            return PARADA
        if self._fase == _Fase.CENTRAR:
            self._sin_situar_desde = None
            return self._centrar(lectura, ahora)
        try:
            self._en_parada(estado, lectura, ahora)
            self._sin_situar_desde = None
        except RobotSinSituar as error:
            self._esperar_situarse(ahora, str(error))
        return PARADA

    def _en_parada(self, estado, lectura, ahora):
        match self._fase:
            case _Fase.BUSCAR | _Fase.CONFIRMAR | _Fase.COMPROBAR | _Fase.REINTENTAR:
                self._observar(lectura, ahora)
            case _Fase.PAUSA if ahora - self._desde >= PAUSA_SIN_AGARRE_S:
                self._tras_coger(False, lectura, ahora)
            case _Fase.COGER if estado.fase == "hecho":
                self._tras_coger(estado.lleva_pieza, lectura, ahora)
            case _Fase.GIRAR if self._sin_pieza_desde is None:
                self._llevar(lectura, ahora)
            case _Fase.EN_CAJA if self._sin_pieza_desde is None:
                self._soltar(lectura, ahora)
            case _Fase.SOLTAR if estado.fase == "hecho":
                self._tras_soltar(estado, ahora)
            case _Fase.COGER | _Fase.SOLTAR:
                raise FinViaje("El brazo se ha parado sin terminar.")

    @property
    def destino(self):
        return self._viaje.destino if self._viaje else self._fase.nombre

    @property
    def casilla(self):
        return self._viaje.casilla if self._viaje else self.progreso["casilla"]

    @property
    def distancia(self):
        return self._viaje.distancia if self._viaje else None

    @property
    def perdida(self):
        return self._viaje.perdida if self._viaje else None

    @property
    def seguimiento(self):
        return self._viaje.seguimiento if self._viaje else Seguimiento()

    @property
    def tramo(self):
        return self._viaje.tramo if self._viaje else self._fase

    @property
    def progreso(self):
        pieza = self._pieza
        nombre = None
        if pieza:
            nombre = pieza.etiqueta.removesuffix(pieza.color) + _color(pieza.color)
        return {
            "hechas": self._hechas,
            "total": self._total,
            "pieza": nombre,
            "casilla": pieza.casilla if pieza else None,
            "fase": self._fase.fase,
        }

    def actualizar(self, lectura, ahora):
        if self._cancelada:
            return PARADA
        try:
            return self._actualizar_fase(lectura, ahora)
        except Completado:
            self._cancelada = True
            raise
        except Exception:
            self.cancelar()
            raise

    def cancelar(self):
        if not self._cancelada:
            self._brazo.cancelar()
            self._cancelada = True
