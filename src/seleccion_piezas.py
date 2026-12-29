"""Selección en la malla y asociación de detecciones entre observaciones."""

import math

import malla_vista
from numeros_pieza import MISMA_PIEZA_CM, MISMO_SITIO_CM
from piezas_malla import MEMORIA_S, PiezaNoVista, elegir_pieza, ordenar_por_distancia
from plan_ordenes import DEPOSITO_DESTINO, LADOS_PANTALLA, PUNTOS_CARDINALES
from viaje import (
    DESFASE_CAJA_GRADOS,
    desplazado,
    punto_de,
    separacion_al_tramo,
)

# --- Constantes ---

# Zona de exclusión para el agarre.
BORDE_CERCANO_CM = 8
BORDE_LEJANO_CM = 45
SEMIANCHO_CAJA_CM = 20
# shortcut: pasar las medidas de la caja a Configuración al hacer el instalador.
FRENTE_CAJA_CM = 23
ANCHO_CAJA_CM = 14
ALTURA_CAJA_CM = 6.4
HOLGURA_CAJA_CM = 3
MARGEN_CAIDA_CM = 25
EMPUJE_CM = 2 * MISMA_PIEZA_CM
# Hasta lo más alto del brazo recogido.
ALTURA_ROBOT_CM = 28
# La base con sus ruedas y dos puntos del brazo recogido: cm por delante del centro,
# radio con media pieza 2x6 y altura a la que empieza. De más, por recordar una que ya
# no está solo se pierde un viaje; de menos, se olvida una que sí está.
PARTES_ROBOT = ((3, 20, 0), (15, 10, 10), (25, 10, 10))
# La que va a coger la ve su propia cámara: ahí el margen haría confundirla con otra.
SOLO_BASE = ((0, 14, 0),)
# Desde aquí suelta: hay sitio para llegar un poco desviado.
JUNTO_A_CAJA_CM = 30


# --- Internas ---


def _ejes_caja(punto, caja):
    rumbo = math.radians(caja.angulo + DESFASE_CAJA_GRADOS)
    x, y = punto[0] - caja.x, punto[1] - caja.y
    fondo = x * math.cos(rumbo) + y * math.sin(rumbo)
    lateral = y * math.cos(rumbo) - x * math.sin(rumbo)
    return fondo, lateral


def _distancia_a_caja(pieza, caja):
    if caja is None:
        return math.inf
    fondo, lateral = _ejes_caja(pieza.punto, caja)
    return math.hypot(
        max(BORDE_CERCANO_CM - fondo, fondo - BORDE_LEJANO_CM, 0),
        max(abs(lateral) - SEMIANCHO_CAJA_CM, 0),
    )


def _cruza_caja(suelo, alto):
    """Intersección del rayo del trípode con la caja entre el suelo y el borde."""
    lado = ANCHO_CAJA_CM / 2 + HOLGURA_CAJA_CM
    limites = (
        (FRENTE_CAJA_CM - HOLGURA_CAJA_CM, BORDE_LEJANO_CM + HOLGURA_CAJA_CM),
        (-lado, lado),
    )
    inicio, fin = 0.0, 1.0
    for desde, hasta, (menor, mayor) in zip(suelo, alto, limites, strict=True):
        if desde == hasta and not menor <= desde <= mayor:
            return False
        if desde == hasta:
            continue
        extremos = [(borde - desde) / (hasta - desde) for borde in (menor, mayor)]
        inicio, fin = max(inicio, min(extremos)), min(fin, max(extremos))
    return inicio <= fin


def _junto_a_caja(pieza, lectura):
    if lectura.caja is None:
        return False
    suelo = _ejes_caja(pieza.punto, lectura.caja)
    fondo, lateral = suelo
    distancia = math.hypot(
        max(FRENTE_CAJA_CM - fondo, fondo - BORDE_LEJANO_CM, 0),
        max(abs(lateral) - ANCHO_CAJA_CM / 2, 0),
    )
    if distancia > MARGEN_CAIDA_CM:
        return False
    alto = _hacia(pieza.punto, lectura.calculada.camara(), ALTURA_CAJA_CM)
    return not _cruza_caja(suelo, _ejes_caja(alto, lectura.caja))


def _extrema(piezas, paso, malla):
    lado = paso["lado"]
    rumbo = (
        PUNTOS_CARDINALES[lado]
        if lado in PUNTOS_CARDINALES
        else malla_vista.rumbo_derecha(malla) + LADOS_PANTALLA[lado]
    )
    angulo = math.radians(rumbo)
    eje_x, eje_y = round(math.cos(angulo)), round(math.sin(angulo))
    centro_x, centro_y = (
        max(eje) / 2 for eje in zip(*malla.centros.values(), strict=True)
    )

    def proyeccion(pieza):
        return (pieza.x - centro_x) * eje_x + (pieza.y - centro_y) * eje_y

    candidatas = (pieza for pieza in piezas if pieza.cumple(paso))
    extrema = max(candidatas, key=proyeccion, default=None)
    if extrema and paso.get("cuantas") == "todas" and proyeccion(extrema) <= 0:
        return None
    return extrema


def _cerca(pieza, otra, margen=MISMA_PIEZA_CM):
    # YOLO confunde el tamaño o el color, pero en el mismo sitio no caben dos.
    if pieza.etiqueta != otra.etiqueta:
        margen = MISMO_SITIO_CM
    return math.dist(pieza.punto, otra.punto) <= margen


def _misma(pieza, otra, margen=MISMA_PIEZA_CM):
    if pieza.numero != otra.numero:
        return False
    return _cerca(pieza, otra, margen)


def _sustituye(nueva, pieza):
    """El número es único: si se ve en otro sitio, es que la han movido."""
    mismo_numero = pieza.numero is not None and nueva.numero == pieza.numero
    return mismo_numero or _cerca(nueva, pieza)


def _cercanas(piezas, objetivo, margen):
    candidatas = [pieza for pieza in piezas if _misma(pieza, objetivo, margen)]
    return ordenar_por_distancia(candidatas, objetivo.punto)


def _hacia(punto, camara, altura):
    """Por dónde pasa, a esa altura, la línea que va del suelo a la cámara."""
    *planta, cota = camara
    fraccion = altura / cota
    return tuple(
        desde + fraccion * (hasta - desde)
        for desde, hasta in zip(punto, planta, strict=True)
    )


def _tapada(pieza, lectura, partes=PARTES_ROBOT):
    """Si el robot está entre la cámara del trípode y la pieza."""
    camara, robot = lectura.calculada.camara(), lectura.robot
    alto = _hacia(pieza.punto, camara, ALTURA_ROBOT_CM)
    for delante, radio, altura in partes:
        bajo = _hacia(pieza.punto, camara, altura)
        parte = desplazado(punto_de(robot), robot.angulo, delante)
        if separacion_al_tramo(bajo, alto, parte)[0] <= radio:
            return True
    return False


def _en_el_aire(pieza, lectura):
    """Al soltarla en la caja se ve en alto, y parece que está en el suelo de detrás."""
    if lectura.caja is None:
        return False
    separacion = math.dist(punto_de(lectura.robot), punto_de(lectura.caja))
    return separacion <= JUNTO_A_CAJA_CM and _tapada(pieza, lectura)


def _es_exceptuada(pieza, excluidas):
    tamano = pieza.etiqueta.partition(" ")[0]
    if pieza.color in excluidas or tamano in excluidas:
        return True
    return pieza.numero is not None and pieza.numero in excluidas


# --- API pública ---


class VigilanciaCaja:
    """Solo cuentan como caída dos detecciones nuevas en un sitio antes libre."""

    def __init__(self, pieza, descartadas=(), recuperada=False):
        self.pieza = pieza
        self.recuperada = recuperada
        self._previas = list(descartadas)
        self._por_confirmar = []
        self._candidatas = []
        self._instante = -math.inf
        self.caida = None

    def _vistas(self, lectura):
        fuera = getattr(lectura, "piezas_fuera", None) or ()
        piezas = (*(lectura.piezas_nuevas or ()), *fuera)
        return [
            pieza
            for pieza in piezas
            if pieza.color == self.pieza.color
            and _junto_a_caja(pieza, lectura)
            and not localizar_caida(self._previas, pieza)
        ]

    def antes(self, lectura):
        if lectura.robot is None or lectura.instante <= self._instante:
            return
        self._instante = lectura.instante
        vistas = [
            pieza for pieza in self._vistas(lectura) if not _tapada(pieza, lectura)
        ]
        for pieza in vistas:
            if localizar_caida(self._por_confirmar, pieza):
                self._previas.append(pieza)
        self._por_confirmar.extend(vistas)

    def despues(self, lectura):
        if self.caida or lectura.instante <= self._instante:
            return
        self._instante = lectura.instante
        nuevas = [
            pieza for pieza in self._vistas(lectura) if not _tapada(pieza, lectura)
        ]
        for pieza in nuevas:
            if localizar_caida(self._candidatas, pieza):
                self.caida = pieza
                return
        self._candidatas.extend(nuevas)


class MemoriaSuelo:
    """Las piezas del suelo, contando las que ahora mismo tapa el robot."""

    def __init__(self, conocidas=(), partes=PARTES_ROBOT):
        self._partes = partes
        # Desde cuándo debería verse y no se ve; None si se ve o está tapada.
        self._ausente_desde = dict.fromkeys(conocidas)
        self._cogida = self._cogida_desde = None
        # Con una pieza en alto, lo nuevo que se ve puede ser esa misma pieza.
        self.congelada = False
        # La que está cogiendo el robot, si está con alguna.
        self.objetivo = None

    def _sigue_tapada(self, pieza, lectura):
        en_curso = self.objetivo is not None and _misma(pieza, self.objetivo)
        return _tapada(pieza, lectura, SOLO_BASE if en_curso else self._partes)

    def _de_fiar(self, pieza, nuevas, lectura):
        """Si ya había algo en ese sitio, solo ha cambiado de número."""
        habia = any(_cerca(pieza, otra) for otra in self._ausente_desde)
        return habia or pieza not in nuevas or not _en_el_aire(pieza, lectura)

    def _recien_cogida(self, pieza, ahora):
        """La cámara la sigue dando un rato después: que no vuelva como tapada."""
        if self._cogida is None:
            return False
        if self._cogida_desde is None:
            self._cogida_desde = ahora
        reciente = ahora - self._cogida_desde < MEMORIA_S
        return reciente and _misma(pieza, self._cogida)

    def completar(self, suelo, lectura, ahora):
        nuevas, conocidas = emparejar(suelo, tuple(self._ausente_desde))
        actuales = dict.fromkeys(suelo)
        for pieza, desde in zip(conocidas, self._ausente_desde.values(), strict=True):
            sustituida = any(
                _sustituye(nueva, pieza) or _misma(nueva, pieza, EMPUJE_CM)
                for nueva in nuevas
            )
            cogida = self._recien_cogida(pieza, ahora)
            if pieza in actuales or sustituida or cogida:
                continue
            if self._sigue_tapada(pieza, lectura):
                actuales[pieza] = None
            elif desde is None or ahora - desde < MEMORIA_S:
                actuales[pieza] = ahora if desde is None else desde
        if not self.congelada:
            self._ausente_desde = {
                pieza: desde
                for pieza, desde in actuales.items()
                if self._de_fiar(pieza, nuevas, lectura)
            }
        return [pieza for pieza, desde in actuales.items() if desde is None]

    def olvidar(self, pieza):
        cercanas = [otra for otra in self._ausente_desde if _cerca(otra, pieza)]
        iguales = [otra for otra in cercanas if otra.numero == pieza.numero]
        for otra in ordenar_por_distancia(iguales or cercanas, pieza.punto)[:1]:
            del self._ausente_desde[otra]
            # `pieza` llega sin número si se pidió por color; `otra` sí lo lleva.
            self._cogida, self._cogida_desde = otra, None


def con_tapadas(piezas, tapadas):
    """Las que se ven y las que tapa el robot, sin repetir ninguna."""
    return *piezas, *(
        tapada
        for tapada in tapadas
        if not any(_sustituye(pieza, tapada) for pieza in piezas)
    )


def origen(paso, lectura):
    robot = lectura.robot
    if paso.get("respecto") == DEPOSITO_DESTINO:
        return lectura.caja.x, lectura.caja.y
    if "respecto" in paso:
        return malla_vista.centro_casilla(lectura.calculada, paso["respecto"])
    return robot.x, robot.y


def en_suelo(piezas, caja):
    return [pieza for pieza in piezas if _distancia_a_caja(pieza, caja) > 0]


def coincide_con_caida(pieza, caida):
    return (
        pieza.color == caida.color
        and math.dist(pieza.punto, caida.punto) <= MISMA_PIEZA_CM
    )


def localizar_caida(piezas, caida):
    cercanas = (pieza for pieza in piezas if coincide_con_caida(pieza, caida))
    return min(
        cercanas, key=lambda pieza: math.dist(pieza.punto, caida.punto), default=None
    )


def sin_exceptuadas(piezas, paso) -> list:
    excluidas = frozenset(paso.get("excepto") or ())
    if not excluidas:
        return list(piezas)
    return [pieza for pieza in piezas if not _es_exceptuada(pieza, excluidas)]


def emparejar(piezas, conocidas, objetivo=None):
    """Cada detección puede corresponder a una sola pieza conocida."""
    opciones = []
    asociadas = list(conocidas)
    for indice, conocida in enumerate(conocidas):
        candidatas = _cercanas(piezas, conocida, MISMA_PIEZA_CM)
        # Si dos centros se confunden, puede haber salido cualquiera de las dos.
        if objetivo and _misma(conocida, objetivo):
            alternativas = _cercanas(piezas, objetivo, MISMA_PIEZA_CM)
            candidatas.extend(
                pieza for pieza in alternativas if pieza not in candidatas
            )
        opciones.append((len(candidatas), indice, candidatas))
    libres = list(piezas)
    for _, indice, candidatas in sorted(opciones):
        coincidencia = next((pieza for pieza in candidatas if pieza in libres), None)
        if coincidencia:
            asociadas[indice] = coincidencia
            libres.remove(coincidencia)
    return libres, asociadas


def seleccionar(piezas, paso, lectura):
    if "lado" in paso:
        return _extrema(piezas, paso, lectura.calculada)
    try:
        return elegir_pieza(piezas, paso, origen(paso, lectura))
    except PiezaNoVista:
        if "numero" in paso:
            raise
        return None


def vecinas(piezas, objetivo):
    # Una vecina puede entrar en el radio de empuje por el ruido de posición.
    margen = EMPUJE_CM + MISMA_PIEZA_CM
    return [
        pieza
        for pieza in piezas
        if pieza is not objetivo and _cerca(pieza, objetivo, margen)
    ]


def localizar(piezas, objetivo, entorno=None):
    """Sin entorno se confirma la llegada. Tras el agarre se descuenta el entorno previo."""
    if entorno is not None:
        # Lo que quede en su sitio es la misma pieza aunque le hayan cambiado el número.
        libres, _ = emparejar(piezas, entorno, objetivo)
        restos = [pieza for pieza in libres if _cerca(pieza, objetivo, EMPUJE_CM)]
        return next(iter(ordenar_por_distancia(restos, objetivo.punto)), None)
    iguales = [pieza for pieza in piezas if pieza.numero == objetivo.numero]
    if objetivo.numero is not None and len(iguales) > 1:
        return None
    return next(iter(_cercanas(piezas, objetivo, MISMA_PIEZA_CM)), None)
