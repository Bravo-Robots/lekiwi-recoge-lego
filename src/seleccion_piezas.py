"""Selección en la malla y asociación de detecciones entre observaciones."""

import math

import malla_vista
from numeros_pieza import MISMA_PIEZA_CM, MISMO_SITIO_CM
from piezas_malla import MEMORIA_S, PiezaNoVista, elegir_pieza, ordenar_por_distancia
from plan_ordenes import DEPOSITO_DESTINO, LADOS_PANTALLA, PUNTOS_CARDINALES
from viaje import DESFASE_CAJA_GRADOS, punto_de, separacion_al_tramo

# --- Constantes ---

# shortcut: medir desde el centro del ArUco 4 hasta los bordes de la caja real.
BORDE_CERCANO_CM = 8
BORDE_LEJANO_CM = 45
SEMIANCHO_CAJA_CM = 20
EMPUJE_CM = 2 * MISMA_PIEZA_CM
# Suelo a lo más alto del brazo recogido, y radio de la base más media pieza 2x6.
ALTURA_ROBOT_CM = 28
RADIO_TAPADO_CM = 14


# --- Internas ---


def _en_caja(pieza, caja):
    if caja is None:
        return False
    rumbo = math.radians(caja.angulo + DESFASE_CAJA_GRADOS)
    x, y = pieza.x - caja.x, pieza.y - caja.y
    fondo = x * math.cos(rumbo) + y * math.sin(rumbo)
    lateral = y * math.cos(rumbo) - x * math.sin(rumbo)
    return (
        BORDE_CERCANO_CM <= fondo <= BORDE_LEJANO_CM
        and abs(lateral) <= SEMIANCHO_CAJA_CM
    )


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


def _cercanas(piezas, objetivo, margen):
    candidatas = [pieza for pieza in piezas if _misma(pieza, objetivo, margen)]
    return ordenar_por_distancia(candidatas, objetivo.punto)


def _tapada(pieza, lectura):
    """Si el robot está entre la cámara del trípode y la pieza."""
    *camara, altura = lectura.calculada.camara()
    fraccion = ALTURA_ROBOT_CM / altura
    fin = [
        desde + fraccion * (hasta - desde)
        for desde, hasta in zip(pieza.punto, camara, strict=True)
    ]
    separacion, _ = separacion_al_tramo(pieza.punto, fin, punto_de(lectura.robot))
    return separacion <= RADIO_TAPADO_CM


# --- API pública ---


class MemoriaSuelo:
    """Las piezas del suelo, contando las que ahora mismo tapa el robot."""

    def __init__(self):
        # Desde cuándo debería verse y no se ve; None si se ve o está tapada.
        self._ausente_desde = {}

    def completar(self, suelo, lectura, ahora):
        _, conocidas = emparejar(suelo, tuple(self._ausente_desde))
        actuales = dict.fromkeys(suelo)
        for pieza, desde in zip(conocidas, self._ausente_desde.values(), strict=True):
            if pieza in actuales:
                continue
            if _tapada(pieza, lectura):
                actuales[pieza] = None
            elif desde is None or ahora - desde < MEMORIA_S:
                actuales[pieza] = ahora if desde is None else desde
        self._ausente_desde = actuales
        return [pieza for pieza, desde in actuales.items() if desde is None]

    def olvidar(self, pieza):
        self._ausente_desde.pop(pieza, None)


def origen(paso, lectura):
    robot = lectura.robot
    if paso.get("respecto") == DEPOSITO_DESTINO:
        return lectura.caja.x, lectura.caja.y
    if "respecto" in paso:
        return malla_vista.centro_casilla(lectura.calculada, paso["respecto"])
    return robot.x, robot.y


def en_suelo(piezas, caja):
    return [pieza for pieza in piezas if not _en_caja(pieza, caja)]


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


def suplantada(objetivo, vistas):
    """No se ve la pieza de ese número y pegada a su sitio se ve otra."""
    if any(pieza.numero == objetivo.numero for pieza in vistas):
        return False
    return any(_cerca(pieza, objetivo) for pieza in vistas)
