"""Recogida de piezas una a una, al ritmo del control de navegación."""

import math
from contextlib import suppress
from dataclasses import replace
from enum import Enum

import ajuste_caja
import seleccion_piezas
from ajuste_frontal import (
    ALCANCE_BARRIDO_CM,
    DESVIO_MAXIMO_CM,
    AjusteFrontal,
    la_ve,
)
from malla_vista import FUERA
from odometria import Seguimiento
from piezas_malla import MEMORIA_S, PiezaNoVista
from plan_ordenes import DEPOSITO_DESTINO
from tripode import DESPLAZAMIENTO_CAJA_MAXIMO_CM, LECTURAS_ALERTA_CAJA
from viaje import (
    DESVIOS_PIEZA_GRADOS,
    EDAD_MAXIMA_S,
    PARADA,
    RADIO_LLEGADA_CM,
    SEPARACION_PIEZA_CM,
    TOLERANCIA_LLEGADA_GRADOS,
    AntePieza,
    Completado,
    FinViaje,
    RobotSinSituar,
    ViajeRechazado,
    desplazado,
    punto_de,
    rumbo_hacia,
)

# --- Constantes ---

IR_A_CAJA = {"accion": "ir", "casilla": DEPOSITO_DESTINO}
MIRAR_A_CAJA = {"accion": "mirar", "casilla": DEPOSITO_DESTINO}
PAUSA_SIN_AGARRE_S = 1.0
PLAZO_DATOS_S = 2 * MEMORIA_S
# Girando ante la caja, el brazo puede tapar un rato el ArUco del robot.
PLAZO_TAPADO_S = 10
MAXIMO_INTENTOS = 3
# Con menos, ponerse justo enfrente de la punta no cambia nada.
GIRO_PIEZA_MINIMO = 20
MEDIA_VUELTA = 180
CUARTO_DE_VUELTA = 90
CUADRADA = "2x2"
MAXIMO_FALLOS_SEGUIDOS = 3 * MAXIMO_INTENTOS
# Una lectura suelta de la pinza no basta para dar la pieza por perdida.
PLAZO_SIN_PIEZA_S = 0.5
MAXIMO_REGRESOS = 2
MAXIMO_CAIDAS = 2
SIN_CAJA = (
    "No sé dónde está la caja: no veo su ArUco. Si el robot está encima, "
    "apártalo («ve a G7») y repite la orden."
)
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
    APROXIMAR = "llevando", "Acercándome al ArUco 4"
    AJUSTAR_CAJA = "llevando", "Leyendo el ArUco 4"
    LLEVAR = "llevando", "Yendo a la caja"
    EN_CAJA = "soltando", "Ante la caja"
    SOLTAR = "soltando", "Soltando la pieza"
    APARTAR = "soltando", "Apartándome de la caja"
    COMPROBAR = "soltando", "Comprobando la entrega"

    def __init__(self, fase, nombre):
        self.fase = fase
        self.nombre = nombre


CON_LA_PINZA_VACIA = (_Fase.BUSCAR, _Fase.CONFIRMAR, _Fase.CENTRAR, _Fase.REINTENTAR)
HACIA_CAJA = (_Fase.GIRAR, _Fase.APROXIMAR, _Fase.AJUSTAR_CAJA, _Fase.LLEVAR)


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


def _partes_que_tapan(paso):
    # Por número no se arriesga a dar con una igual que esté al lado.
    if "numero" in paso:
        return seleccion_piezas.SOLO_BASE
    return seleccion_piezas.PARTES_ROBOT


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
        self._apartadas = []
        self._recuperar = None
        self._vigilancia = None
        self._sin_confirmar = False
        self._descartadas = []
        self._fuera_de_caja = []
        self._suelo = seleccion_piezas.MemoriaSuelo(
            self._a_buscar(mundo.tapadas), _partes_que_tapan(paso)
        )
        self._gestos_fallidos = []
        self._caidas = []
        self._en_pinza = None
        self._ultimos_desvios = None
        self._regresos = 0
        self._ante_caja = None
        self._aviso_caja = False
        self._ajuste_caja = None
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
            raise ViajeRechazado(SIN_CAJA)
        try:
            seleccion_piezas.origen(self._paso, lectura)
        except ValueError as error:
            raise ViajeRechazado(str(error)) from error

    def _cambiar(self, fase, ahora):
        self._fase = fase
        if fase not in (_Fase.LLEVAR, _Fase.EN_CAJA):
            self._correccion = None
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
        if self._sin_confirmar:
            cayeron = "todas cayeron" if plural else "cayó"
            return f"He soltado {cantidad}. No puedo confirmar si {cayeron} dentro de la caja."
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

    def _resumen_caida(self):
        tamano, _, color = self._caidas[-1].partition(" ")
        texto = f"Se me ha caído la {tamano} {_color(color)} y no la veo."
        if self._hechas or self._fallidas or self._fuera_de_caja:
            texto = f"{self._resumen()} {texto}"
        return texto

    def _resumen_fuera(self):
        if len(self._fuera_de_caja) == 1:
            color = _color(self._fuera_de_caja[0])
            return f"La {color} se me ha caído fuera de la caja."
        return f"Se me han caído {len(self._fuera_de_caja)} piezas fuera de la caja."

    def _con_aviso_caja(self, mensaje):
        return f"{mensaje} {ajuste_caja.SIN_LECTURA}" if self._aviso_caja else mensaje

    def _resumen(self, agotadas=False):
        if agotadas and self._caidas:
            return self._resumen_caida()
        if self._fuera_de_caja and not (self._hechas or self._fallidas):
            return self._resumen_fuera()
        if agotadas and not (self._hechas or self._fallidas or self._caidas):
            if any(pieza.cumple(self._paso) for pieza in self._apartadas):
                return "Solo veo las que me has dicho que deje."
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
        intentadas = self._hechas + len(self._fallidas) + len(self._fuera_de_caja)
        if agotadas and self._total and intentadas < self._total:
            texto += " No veo más de las que me has pedido."
        if self._fuera_de_caja:
            texto += " " + self._resumen_fuera()
        return texto

    def _olvidar_si_no_esta(self):
        """Tras intentarlo, una tapada que tampoco ve el robot es que ya no está."""
        if not self._intentos or self._sin_agarre:
            return
        if not la_ve(self._brazo.vista_frontal(), self._pieza.etiqueta):
            self._mundo.olvidar(self._pieza)

    def _cerrar_pieza(self, hecha, ahora):
        if self._recuperar and not hecha:
            self._perdida_en_caja(ahora)
            return
        if hecha:
            self._hechas += 1
            self._fallos_seguidos = 0
            self._caidas = [
                otra for otra in self._caidas if otra != self._pieza.etiqueta
            ]
        else:
            self._fallidas.append(self._pieza)
            self._olvidar_si_no_esta()
        if self._sin_agarre or not hecha:
            self._visitadas.append(self._pieza)
        if self._hechas == self._total or (not hecha and "numero" in self._paso):
            raise Completado(self._resumen())
        self._pieza = None
        self._cambiar(_Fase.BUSCAR, ahora)

    def _queda_probar_de_lado(self):
        """Sin saber cómo está puesta, repetir el mismo ángulo por tercera vez no ayuda."""
        if self._pieza.etiqueta.startswith(CUADRADA):
            return False
        de_frente = self._ultimos_desvios == DESVIOS_PIEZA_GRADOS
        return de_frente and self._intentos == MAXIMO_INTENTOS - 1

    def _desvios(self):
        """Si ya ha fallado, primero por una de las puntas: no hay que girar la muñeca."""
        giro = self._ajuste.orientacion() if self._intentos else None
        if giro is None and self._queda_probar_de_lado():
            return CUARTO_DE_VUELTA, -CUARTO_DE_VUELTA, *DESVIOS_PIEZA_GRADOS
        if giro is None or abs(giro) < GIRO_PIEZA_MINIMO:
            return DESVIOS_PIEZA_GRADOS
        otra_punta = giro - math.copysign(MEDIA_VUELTA, giro)
        return giro, otra_punta, *DESVIOS_PIEZA_GRADOS

    def _ir(self, objetivo, lectura, ahora):
        self._pieza = objetivo
        desvios = self._desvios()
        destino = AntePieza(objetivo, desvios=desvios)
        try:
            self._viaje = self._mundo.viajar(destino, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado:
            self._cerrar_pieza(False, ahora)
            return
        self._ultimos_desvios = desvios
        self._cambiar(_Fase.IR, ahora)

    def _pausar_observacion(self, ahora):
        if self._pausa_desde is None:
            self._pausa_desde = ahora

    def _sin_apartar(self, piezas):
        """Quita las que ha pedido dejar, aunque luego les baile el número o el color."""
        permitidas = seleccion_piezas.sin_exceptuadas(piezas, self._paso)
        for pieza in piezas:
            if pieza not in permitidas and not self._apartada(pieza):
                self._apartadas.append(pieza)
        return [pieza for pieza in permitidas if not self._apartada(pieza)]

    def _apartada(self, pieza):
        if self._recuperar and seleccion_piezas.coincide_con_caida(
            pieza, self._recuperar
        ):
            return False
        if seleccion_piezas.localizar_caida(self._descartadas, pieza):
            return True
        return any(
            math.dist(pieza.punto, otra.punto) <= seleccion_piezas.MISMO_SITIO_CM
            for otra in self._apartadas
        )

    def _a_buscar(self, piezas):
        if self._recuperar:
            caida = seleccion_piezas.localizar_caida(piezas, self._recuperar)
            if caida:
                conocida = replace(
                    caida, etiqueta=self._recuperar.etiqueta, numero=None
                )
                piezas = [conocida if pieza is caida else pieza for pieza in piezas]
        piezas = self._sin_apartar(piezas)
        if "numero" in self._paso:
            return piezas
        # Si no se pide por número, que baile no la convierte en otra pieza.
        return [replace(pieza, numero=None) for pieza in piezas]

    def _caida_en_caja(self, lectura, ahora):
        caida = self._vigilancia.caida
        self._descartadas.append(caida)
        if (
            self._vigilancia.recuperada
            or caida.casilla == FUERA
            or "numero" in self._paso
            or not seleccion_piezas.en_suelo([caida], lectura.caja)
        ):
            self._perdida_en_caja(ahora)
            return
        self._recuperar = replace(caida, etiqueta=self._pieza.etiqueta, numero=None)
        self._cambiar(_Fase.BUSCAR, ahora)

    def _observar(self, lectura, ahora):
        if self._fase == _Fase.COMPROBAR and lectura.instante > self._desde:
            self._vigilancia.despues(lectura)
            if self._vigilancia.caida:
                self._caida_en_caja(lectura, ahora)
                return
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
        suelo = self._a_buscar(seleccion_piezas.en_suelo(piezas, lectura.caja))
        self._suelo.objetivo = None if self._fase == _Fase.BUSCAR else self._pieza
        suelo = self._suelo.completar(suelo, lectura, ahora)
        # La memoria puede guardar una apartada de cuando se vio de otro color.
        suelo = [pieza for pieza in suelo if not self._apartada(pieza)]
        self._evaluar_suelo(suelo, lectura, ahora)

    def _buscar_pieza(self, suelo, lectura):
        if self._recuperar:
            caida = seleccion_piezas.localizar_caida(suelo, self._recuperar)
            return caida, self._visitadas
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
            self._sin_verla(suelo, lectura, ahora)

    def _sin_verla(self, suelo, lectura, ahora):
        if self._fase == _Fase.BUSCAR and self._recuperar:
            self._perdida_en_caja(ahora)
            return
        if self._fase == _Fase.BUSCAR:
            raise Completado(self._resumen(agotadas=True))
        if self._la_ve_el_robot(suelo, lectura.robot):
            cambia_de_sitio = self._desvios() != DESVIOS_PIEZA_GRADOS
            if self._fase == _Fase.REINTENTAR and cambia_de_sitio:
                self._ir(self._pieza, lectura, ahora)
            else:
                self._empezar_a_centrar(self._pieza, suelo, ahora)
            return
        self._cerrar_pieza(self._fase == _Fase.COMPROBAR, ahora)

    def _confundible(self, pieza, robot):
        """Es la pedida, vista en otro sitio, o una igual a la vista del robot."""
        if "numero" in self._paso and pieza.numero == self._paso["numero"]:
            return True
        # Al centrarse la base se mueve: lo que tiene delante puede ser ya otra.
        delante = desplazado(punto_de(robot), robot.angulo, SEPARACION_PIEZA_CM)
        cerca = min(math.dist(pieza.punto, p) for p in (self._pieza.punto, delante))
        return pieza.color == self._pieza.color and cerca <= 2 * DESVIO_MAXIMO_CM

    def _la_ve_el_robot(self, suelo, robot):
        """La cámara frontal no lee números: no vale si puede ser otra parecida."""
        delante = self._fase in (_Fase.CONFIRMAR, _Fase.REINTENTAR)
        if self._sin_agarre or not delante or self._intentos >= MAXIMO_INTENTOS:
            return False
        otras = *suelo, *self._apartadas
        if any(self._confundible(pieza, robot) for pieza in otras):
            return False
        return la_ve(self._brazo.vista_frontal(), self._pieza.etiqueta)

    def _hay_parecida(self, pieza, suelo):
        """Otra de su color tan cerca que, girando, la cámara puede dar con ella."""
        return any(
            0 < math.dist(pieza.punto, otra.punto) <= ALCANCE_BARRIDO_CM
            for otra in (*suelo, *self._apartadas)
            if otra.color == pieza.color
        )

    def _empezar_a_centrar(self, pieza, suelo, ahora):
        self._pieza = pieza
        self._vecinas = seleccion_piezas.vecinas(suelo, pieza)
        self._intentos += 1
        self._ajuste = AjusteFrontal(
            pieza.etiqueta, ahora, barrer=not self._hay_parecida(pieza, suelo)
        )
        self._cambiar(_Fase.CENTRAR, ahora)

    def _localizar(self, suelo, lectura, ahora):
        entorno = None if self._fase == _Fase.CONFIRMAR else self._vecinas
        vista = seleccion_piezas.localizar(suelo, self._pieza, entorno)
        if not vista:
            return False
        if self._fase == _Fase.CONFIRMAR:
            if self._sin_agarre:
                self._cambiar(_Fase.PAUSA, ahora)
            else:
                self._empezar_a_centrar(vista, suelo, ahora)
            return True
        if ahora - self._desde >= MEMORIA_S:
            self._pieza = vista
            es_otra = "numero" in self._paso and vista.numero != self._paso["numero"]
            if es_otra or self._intentos >= MAXIMO_INTENTOS:
                self._cerrar_pieza(False, ahora)
            else:
                self._ir(vista, lectura, ahora)
        return True

    def _puede_estar_torcido(self, lectura):
        """Si no se ve su ArUco, o se quedó girado buscándola."""
        if lectura.seguimiento.estimado:
            return True
        robot = lectura.robot
        giro = rumbo_hacia(robot, self._pieza.punto) - robot.angulo
        return abs(math.remainder(giro, 2 * MEDIA_VUELTA)) > TOLERANCIA_LLEGADA_GRADOS

    def _centrar(self, lectura, ahora):
        situacion = replace(lectura, caja=lectura.caja or self._caja)
        orden = self._ajuste.actualizar(self._brazo.vista_frontal(), situacion, ahora)
        if orden is not None:
            return orden
        sin_verla = self._ajuste.no_la_ha_visto()
        self._registrar("sin verla" if sin_verla else "voy a coger", lectura)
        ultimo = self._intentos >= MAXIMO_INTENTOS
        if sin_verla and self._recuperar:
            self._perdida_en_caja(ahora)
            return PARADA
        if sin_verla and (not ultimo or self._puede_estar_torcido(lectura)):
            # A ciegas no la coge: vuelve a colocarse o, si era el último, la deja.
            self._cambiar(_Fase.REINTENTAR, ahora)
            return PARADA
        self._en_pinza = None
        self._brazo.coger(self._pieza.etiqueta)
        self._cambiar(_Fase.COGER, ahora)
        return PARADA

    def _anotar(self, momento, lectura):
        robot = lectura.robot
        if momento == "ante la caja":
            datos = {
                "momento": momento,
                "correccion_grados": self._correccion,
                "robot": (robot.x, robot.y, robot.angulo),
            }
            self._mundo.anotar(self._ajuste_caja.vista, datos)
            return
        datos = {
            "momento": momento,
            "pieza": self._pieza.etiqueta,
            "numero": self._pieza.numero,
            "intento": self._intentos,
            "giro_pieza": self._ajuste.orientacion(),
            "pieza_cm": self._pieza.punto,
            "robot": (robot.x, robot.y, robot.angulo),
            "robot_estimado": lectura.seguimiento.estimado,
            "brazo": self._brazo.estado().motivo,
        }
        self._mundo.anotar(self._brazo.vista_frontal(), datos)

    def _registrar(self, momento, lectura):
        # Un registro que falla no puede dejar al robot parado con la pieza cogida.
        with suppress(Exception):
            self._anotar(momento, lectura)

    def _tras_coger(self, lleva, lectura, ahora):
        if not self._sin_agarre:
            self._registrar("cogida" if lleva else "no la he cogido", lectura)
        if not lleva and not self._sin_agarre:
            if motivo := self._brazo.disponible():
                raise FinViaje(motivo)
            if self._recuperar:
                self._perdida_en_caja(ahora)
                return
            self._fallos_seguidos += 1
            if self._fallos_seguidos >= MAXIMO_FALLOS_SEGUIDOS:
                self._cerrar_pieza(False, ahora)
                raise FinViaje(
                    "Demasiados intentos sin coger una pieza. " + self._resumen()
                )
            self._cambiar(_Fase.REINTENTAR, ahora)
            return
        if lleva:
            if self._recuperar:
                self._descartadas.pop()
            self._vigilancia = seleccion_piezas.VigilanciaCaja(
                self._pieza, self._descartadas, self._recuperar is not None
            )
            self._recuperar = None
            self._suelo.olvidar(self._pieza)
            self._mundo.olvidar(self._pieza)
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
            destino = ajuste_caja.aproximacion(lectura.caja)
            self._viaje = self._mundo.viajar(destino, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado:
            self._aviso_caja = True
            self._entrar(lectura, ahora)
            return
        self._cambiar(_Fase.APROXIMAR, ahora)

    def _orientar_ante_caja(self, lectura, ahora):
        if self._sin_pieza_desde is not None:
            return PARADA
        if self._vigilancia:
            self._vigilancia.antes(lectura)
        vista = self._brazo.vista_frontal()
        orden = self._ajuste_caja.actualizar(vista, lectura, ahora)
        if orden is not None:
            return orden
        correccion = self._ajuste_caja.correccion
        entrada = ajuste_caja.corregir(lectura, correccion)
        self._entrar(entrada, ahora)
        self._correccion = None if correccion and entrada is lectura else correccion
        self._aviso_caja |= self._correccion is None
        self._registrar("ante la caja", lectura)
        self._ajuste_caja = None
        return PARADA

    def _entrar(self, lectura, ahora):
        try:
            self._viaje = self._mundo.viajar(IR_A_CAJA, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado as error:
            raise FinViaje(f"No puedo llegar a la caja. {error}") from error
        self._cambiar(_Fase.LLEVAR, ahora)

    def _avanzar(self, lectura, ahora):
        if self._fase in HACIA_CAJA and self._vigilancia and lectura:
            self._vigilancia.antes(lectura)
        self._viaje.marcha = self.marcha
        try:
            return self._viaje.actualizar(lectura, ahora)
        except Completado:
            self._viaje = None
        if self._fase == _Fase.IR:
            self._cambiar(_Fase.CONFIRMAR, ahora)
        elif self._fase == _Fase.APROXIMAR:
            self._ajuste_caja = ajuste_caja.AjusteCaja(
                lectura, ahora, self._mundo.reloj
            )
            self._cambiar(_Fase.AJUSTAR_CAJA, ahora)
        elif self._fase == _Fase.LLEVAR:
            self._ante_caja = lectura.robot
            self._cambiar(_Fase.EN_CAJA, ahora)
        elif self._fase == _Fase.APARTAR:
            self._cambiar(_Fase.COMPROBAR, ahora)
        return PARADA

    def _volver_a_caja(self, lectura, ahora):
        if self._regresos == MAXIMO_REGRESOS:
            raise FinViaje("Algo me mueve cuando voy a soltar la pieza en la caja.")
        self._regresos += 1
        self._entrar(lectura, ahora)

    def _soltar(self, lectura, ahora):
        if lectura.seguimiento.estimado:
            return
        if _se_ha_movido(lectura.robot, self._ante_caja):
            self._volver_a_caja(lectura, ahora)
            return
        self._regresos = 0
        if self._vigilancia:
            self._vigilancia.antes(lectura)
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

    def _apartarse(self, lectura, ahora):
        """Desde el ArUco 4 el robot tapa casi media zona donde puede haber caído."""
        # shortcut: con la caja entre el robot y la cámara sigue tapando la mitad.
        destino = replace(
            ajuste_caja.aproximacion(lectura.caja), radio_cm=RADIO_LLEGADA_CM
        )
        try:
            self._viaje = self._mundo.viajar(destino, lectura, ahora)
        except RobotSinSituar:
            raise
        except ViajeRechazado:
            self._sin_confirmar = True
            self._cambiar(_Fase.COMPROBAR, ahora)
            return
        self._cambiar(_Fase.APARTAR, ahora)

    def _tras_soltar(self, estado, lectura, ahora):
        if self._sin_agarre:
            self._cerrar_pieza(True, ahora)
            return
        if estado.lleva_pieza:
            raise FinViaje("No he podido soltar la pieza.")
        if self._solo_deposito:
            raise Completado("He dejado 1 pieza en la caja.")
        self._apartarse(lectura, ahora)

    def _situados(self, lectura, ahora):
        if (
            self._fase == _Fase.AJUSTAR_CAJA
            and lectura is not None
            and (lectura.robot is None or lectura.seguimiento.estimado)
        ):
            return False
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
        plazo = PLAZO_DATOS_S
        if self._fase == _Fase.AJUSTAR_CAJA:
            self._ajuste_caja.interrumpir(ahora)
            plazo = PLAZO_TAPADO_S
        if ahora - self._sin_situar_desde >= plazo:
            raise FinViaje(motivo)

    def _vigilar_pinza(self, estado, ahora):
        llevando = self._fase in HACIA_CAJA or self._fase == _Fase.EN_CAJA
        if self._sin_agarre or estado.lleva_pieza or not llevando:
            self._sin_pieza_desde = None
            return
        if self._sin_pieza_desde is None:
            self._sin_pieza_desde = ahora
        if ahora - self._sin_pieza_desde >= PLAZO_SIN_PIEZA_S:
            self._volver_a_buscarla(ahora)

    def _perdida_en_caja(self, ahora):
        self._fuera_de_caja.append(self._pieza.color)
        self._recuperar = None
        if self._total == 1 or "numero" in self._paso:
            raise FinViaje(self._con_aviso_caja(self._resumen()))
        self._pieza = None
        self._cambiar(_Fase.BUSCAR, ahora)

    def _volver_a_buscarla(self, ahora):
        # Por número no se puede: al caer en otro sitio, recibe uno nuevo.
        sin_buscar = self._solo_deposito or "numero" in self._paso
        agotadas = len(self._caidas) == MAXIMO_CAIDAS
        if sin_buscar or agotadas:
            resumen = (
                f" {self._resumen()}" if self._hechas or self._fuera_de_caja else ""
            )
            raise FinViaje("Se me ha caído la pieza de la pinza." + resumen)
        self._caidas.append(self._pieza.etiqueta)
        self._en_pinza = self._pieza, self._vecinas
        self._viaje = None
        self._cambiar(_Fase.BUSCAR, ahora)

    def _la_sigue_llevando(self, estado):
        conocida = self._pieza or self._en_pinza
        buscando = self._fase in CON_LA_PINZA_VACIA and conocida is not None
        return buscando and estado.lleva_pieza and not self._sin_agarre

    def _retomar_entrega(self, lectura, ahora):
        """La caída, o el agarre fallido, fue una mala lectura de la pinza."""
        if self._en_pinza:
            self._pieza, self._vecinas = self._en_pinza
            self._en_pinza = None
            self._caidas.pop()
        self._tras_coger(True, lectura, ahora)

    def _actualizar_fase(self, lectura, ahora):
        if self._fase == _Fase.EN_CAJA and ahora - self._desde >= PLAZO_DATOS_S:
            raise FinViaje(f"No he podido confirmar el depósito. {SIN_VER_ROBOT}")
        estado = self._brazo.estado()
        if estado.fase == "moviendo":
            return PARADA
        # Un fallo de antes no cuenta: para llegar aquí se ha recuperado el brazo con P.
        if estado.fase == "fallo" and self._fase in (_Fase.COGER, _Fase.SOLTAR):
            if self._fase == _Fase.SOLTAR or not estado.recuperable:
                raise FinViaje(estado.motivo or "El brazo ha fallado.")
            if self._brazo.plegar():
                return PARADA
        self._vigilar_pinza(estado, ahora)
        lectura = ajuste_caja.corregir(lectura, self._correccion)
        if self._viaje:
            return self._avanzar(lectura, ahora)
        if not self._situados(lectura, ahora):
            self._esperar_situarse(ahora, SIN_SITUAR)
            return PARADA
        try:
            orden = self._en_parada(estado, lectura, ahora)
            self._sin_situar_desde = None
            return orden
        except RobotSinSituar as error:
            self._esperar_situarse(ahora, str(error))
        return PARADA

    def _en_parada(self, estado, lectura, ahora):
        match self._fase:
            case _ if self._la_sigue_llevando(estado):
                self._retomar_entrega(lectura, ahora)
            case _Fase.CENTRAR:
                return self._centrar(lectura, ahora)
            case _Fase.AJUSTAR_CAJA:
                return self._orientar_ante_caja(lectura, ahora)
            case _Fase.BUSCAR | _Fase.CONFIRMAR | _Fase.COMPROBAR | _Fase.REINTENTAR:
                self._observar(lectura, ahora)
            case _Fase.PAUSA if ahora - self._desde >= PAUSA_SIN_AGARRE_S:
                self._tras_coger(False, lectura, ahora)
            case _Fase.COGER if estado.fase == "hecho" or estado.recuperable:
                self._tras_coger(estado.lleva_pieza, lectura, ahora)
            case _Fase.GIRAR if self._sin_pieza_desde is None:
                self._llevar(lectura, ahora)
            case _Fase.EN_CAJA if self._sin_pieza_desde is None:
                self._soltar(lectura, ahora)
            case _Fase.SOLTAR if estado.fase == "hecho":
                self._tras_soltar(estado, lectura, ahora)
            case _Fase.COGER | _Fase.SOLTAR:
                raise FinViaje("El brazo se ha parado sin terminar.")
        return PARADA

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
        except Completado as fin:
            self._cancelada = True
            raise Completado(self._con_aviso_caja(str(fin))) from fin
        except Exception:
            self.cancelar()
            raise

    def cancelar(self):
        if not self._cancelada:
            self._brazo.cancelar()
            self._cancelada = True
