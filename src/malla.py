"""Malla del suelo: pasa de píxeles de la cámara del trípode a centímetros y al revés.

Ejes vistos desde el trípode: origen en el centro del ArUco 3, x hacia el ArUco 2 (derecha),
y hacia el fondo, z hacia arriba. Ángulos en grados, positivos hacia la izquierda.
"""

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np

# --- Constantes ---

IDS_SUELO = (3, 2, 1, 0)
ID_CAJA = 4
ID_ROBOT = 10
IDS_CONOCIDOS = (*IDS_SUELO, ID_CAJA, ID_ROBOT)
LADO_SUELO_CM = 9.0
LADO_ROBOT_CM = 11.0

ANCHO_IMAGEN = 1920
ALTO_IMAGEN = 1080
CENTRO_IMAGEN = ((ANCHO_IMAGEN - 1) / 2, (ALTO_IMAGEN - 1) / 2)
FOCAL_INICIAL = 1400.0

AMPLIACION = 2
# La hoja del robot está combada: con la tolerancia por defecto casi nunca se lee.
PRECISION_CONTORNO = 0.05
MARGEN_CELDA = 0.25
CORRECCION_BITS = 1.0
# Con el paso de fábrica (10) no se lee el ArUco del robot si el brazo roza su margen blanco.
PASO_VENTANA_UMBRAL = 4

RUIDO_PIXEL = 1.0  # esquinas de ArUcos pequeños vistos de lado: medio píxel ya mueve la escala un 2 %
RUIDO_CINTA_CM = 0.5
PESO_ANCLA = 1000.0
INDICE_MARCADORES = 8
ITERACIONES_MAXIMAS = 200
INTENTOS_PASO = 12
MEJORA_MINIMA = 1e-10

PRESENCIA_MINIMA = 0.5
TEMBLOR_MAXIMO_PX = 2.0
ERROR_MAXIMO_PX = 1.0
DESACUERDO_CINTA_CM = 3.0
TOLERANCIA_LADO = 0.4
DUPLICADO_MAXIMO_PX = 10.0
REFERENCIAS_MINIMAS = 2
REFERENCIAS_MINIMAS_RECOLOCACION = 3
DESPLAZAMIENTO_MAXIMO_PX = 4.0
ERROR_RECOLOCACION_MAXIMO_PX = 2.5
ANGULO_RECTO_GRADOS = 90.0
ESTADOS_MALLA = ("vigente", "recolocada", "faltan_arucos", "arucos_movidos")

ESQUINAS_UNIDAD = np.array([[-0.5, 0.5], [0.5, 0.5], [0.5, -0.5], [-0.5, -0.5]])


# --- Tipos ---


class MallaNoCalibrable(Exception):
    pass


@dataclass(frozen=True)
class Postura:
    x: float
    y: float
    angulo: float


@dataclass(frozen=True)
class Malla:
    focal: float
    distorsion: float
    giro: list
    traslacion: list
    centros: dict
    error_pixeles: float
    angulos: dict = field(default_factory=dict)

    def a_pixel(self, puntos) -> np.ndarray:
        """Puntos (x, y, z) en cm a píxeles de la imagen original."""
        puntos = np.asarray(puntos, float).reshape(-1, 3)
        return cv2.projectPoints(
            puntos, np.array(self.giro), np.array(self.traslacion), *self._optica()
        )[0][:, 0]

    def a_suelo(self, pixeles, altura: float = 0.0) -> np.ndarray:
        """Píxeles a (x, y) en cm sobre el plano horizontal que está a `altura` cm del suelo."""
        pixeles = np.asarray(pixeles, float).reshape(-1, 1, 2)
        normalizados = cv2.undistortPoints(pixeles, *self._optica())[:, 0]
        rotacion = cv2.Rodrigues(np.array(self.giro))[0]
        camara = self.camara()
        rayos = np.c_[normalizados, np.ones(len(normalizados))] @ rotacion
        return (camara + rayos * ((altura - camara[2]) / rayos[:, 2:]))[:, :2]

    def camara(self) -> np.ndarray:
        return -cv2.Rodrigues(np.array(self.giro))[0].T @ np.array(self.traslacion)

    def _optica(self):
        return _optica(self.focal, self.distorsion)


@dataclass(frozen=True)
class Situacion:
    estado: str
    malla: Malla
    referencias: int


# --- Internas ---


def _optica(focal, distorsion):
    matriz = np.array(
        [[focal, 0, CENTRO_IMAGEN[0]], [0, focal, CENTRO_IMAGEN[1]], [0, 0, 1.0]]
    )
    return matriz, np.array([distorsion, 0.0, 0.0, 0.0])


def _girar(puntos, angulo):
    coseno, seno = np.cos(angulo), np.sin(angulo)
    return puntos @ np.array([[coseno, seno], [-seno, coseno]])


def _esquinas_suelo(marcadores):
    colocados = [
        _girar(ESQUINAS_UNIDAD * LADO_SUELO_CM, angulo) + (x, y)
        for x, y, angulo in marcadores
    ]
    return np.c_[np.vstack(colocados), np.zeros(4 * len(colocados))]


def _semilla(observadas):
    matriz, _ = _optica(FOCAL_INICIAL, 0.0)
    cercano = np.c_[ESQUINAS_UNIDAD * LADO_SUELO_CM, np.zeros(4)]
    _, giro, traslacion = cv2.solvePnP(
        cercano, observadas[0], matriz, None, flags=cv2.SOLVEPNP_IPPE_SQUARE
    )
    plano = matriz @ np.c_[cv2.Rodrigues(giro)[0][:, :2], traslacion]
    marcadores = []
    for esquinas in observadas:
        suelo = cv2.perspectiveTransform(esquinas[None], np.linalg.inv(plano))[0]
        lado = suelo[1] - suelo[0]
        marcadores += [*suelo.mean(0), np.arctan2(lado[1], lado[0])]
    return np.r_[FOCAL_INICIAL, 0.0, giro.ravel(), traslacion.ravel(), marcadores]


def _residuos(parametros, observadas, medidas):
    marcadores = parametros[INDICE_MARCADORES:].reshape(-1, 3)
    proyectadas = cv2.projectPoints(
        _esquinas_suelo(marcadores),
        parametros[2:5],
        parametros[5:8],
        *_optica(*parametros[:2]),
    )[0][:, 0]
    centros = dict(zip(IDS_SUELO, marcadores[:, :2], strict=True))
    cinta = [
        (np.linalg.norm(centros[a] - centros[b]) - distancia) / RUIDO_CINTA_CM
        for (a, b), distancia in medidas.items()
    ]
    ancla = marcadores[0] * PESO_ANCLA
    return np.r_[
        ((proyectadas - np.vstack(observadas)) / RUIDO_PIXEL).ravel(), cinta, ancla
    ]


def _jacobiano(funcion, parametros):
    pasos = np.diag(1e-6 * np.maximum(1.0, np.abs(parametros)))
    return np.stack(
        [
            (funcion(parametros + paso) - funcion(parametros - paso)) / (2 * paso.max())
            for paso in pasos
        ],
        axis=1,
    )


def _mejor_paso(funcion, parametros, amortiguacion):
    residuos = funcion(parametros)
    jacobiano = _jacobiano(funcion, parametros)
    normal = jacobiano.T @ jacobiano
    for _ in range(INTENTOS_PASO):
        paso = np.linalg.solve(
            normal + amortiguacion * np.diag(np.diag(normal)), -jacobiano.T @ residuos
        )
        nuevos = funcion(parametros + paso)
        if nuevos @ nuevos < residuos @ residuos:
            return (
                parametros + paso,
                1 - (nuevos @ nuevos) / (residuos @ residuos),
                amortiguacion / 5,
            )
        amortiguacion *= 4
    return parametros, 0.0, amortiguacion


def _ajustar(funcion, parametros):
    amortiguacion = 1e-3
    for _ in range(ITERACIONES_MAXIMAS):
        parametros, mejora, amortiguacion = _mejor_paso(
            funcion, parametros, amortiguacion
        )
        if mejora < MEJORA_MINIMA:
            return parametros
    raise MallaNoCalibrable(
        "El ajuste no converge. Repite con los cuatro ArUcos bien visibles."
    )


def _alinear_eje_x(parametros):
    """Gira los ejes para que el ArUco 2 quede sobre el eje x."""
    marcadores = parametros[INDICE_MARCADORES:].reshape(-1, 3)
    centros = marcadores[:, :2]
    angulo = np.arctan2(centros[1][1], centros[1][0])
    vertical = cv2.Rodrigues(np.array([0.0, 0.0, angulo]))[0]
    giro = cv2.Rodrigues(cv2.Rodrigues(parametros[2:5])[0] @ vertical)[0].ravel()
    angulos = (marcadores[:, 2] - angulo + np.pi) % (2 * np.pi) - np.pi
    return giro, _girar(centros, -angulo), np.degrees(angulos)


def _observar_suelo(vistas):
    observadas = []
    for i in IDS_SUELO:
        tomas = [vista[i] for vista in vistas if i in vista]
        if not tomas or len(tomas) < PRESENCIA_MINIMA * len(vistas):
            raise MallaNoCalibrable(
                f"El ArUco {i} del suelo no se ve bien ({len(tomas)} de {len(vistas)} fotos)."
            )
        mediana = np.median(tomas, axis=0)
        if (
            np.linalg.norm(np.mean(tomas, axis=1) - mediana.mean(0), axis=1).max()
            > TEMBLOR_MAXIMO_PX
        ):
            raise MallaNoCalibrable(
                f"El ArUco {i} o el trípode se han movido durante la calibración."
            )
        observadas.append(mediana)
    return observadas


def _comprobar(calculada, medidas):
    if (
        not np.isfinite([calculada.focal, calculada.error_pixeles]).all()
        or calculada.focal <= 0
    ):
        raise MallaNoCalibrable("El ajuste ha dado valores imposibles.")
    if calculada.camara()[2] <= 0 or calculada.traslacion[2] <= 0:
        raise MallaNoCalibrable("El ajuste coloca la cámara bajo el suelo.")
    for (a, b), cinta in medidas.items():
        distancia = np.linalg.norm(
            np.subtract(calculada.centros[a], calculada.centros[b])
        )
        if abs(distancia - cinta) > DESACUERDO_CINTA_CM:
            raise MallaNoCalibrable(
                f"La medida {a}-{b} no cuadra: cinta {cinta:.1f} cm, malla {distancia:.1f} cm."
            )
    if calculada.error_pixeles > ERROR_MAXIMO_PX:
        raise MallaNoCalibrable(
            f"Error de ajuste demasiado alto: {calculada.error_pixeles:.2f} px."
        )


def _agrupar(identificadores, esquinas):
    grupos = {}
    for identificador, cuadro in zip(identificadores, esquinas, strict=True):
        if identificador in IDS_CONOCIDOS:
            grupos.setdefault(int(identificador), []).append(
                (cuadro[0].astype(float) + 0.5) / AMPLIACION - 0.5
            )
    return grupos


def _correspondencias(malla, visibles, usar_esquinas):
    if not usar_esquinas:
        suelo = np.array([[*malla.centros[i], 0] for i in visibles], float)
        return suelo, np.array([cuadro.mean(0) for cuadro in visibles.values()], float)
    marcadores = [(*malla.centros[i], np.radians(malla.angulos[i])) for i in visibles]
    return _esquinas_suelo(marcadores), np.vstack(list(visibles.values()))


def _recolocar(malla, suelo, pixeles):
    try:
        encontrada, giro, traslacion = cv2.solvePnP(
            suelo, pixeles, *malla._optica(), flags=cv2.SOLVEPNP_ITERATIVE
        )
    except cv2.error:
        return None
    if not encontrada:
        return None
    nueva = replace(
        malla, giro=giro.ravel().tolist(), traslacion=traslacion.ravel().tolist()
    )
    profundidades = suelo @ cv2.Rodrigues(giro)[0][2] + nueva.traslacion[2]
    if not (nueva.camara()[2] > 0 and np.all(profundidades > 0)):
        return None
    residuos = nueva.a_pixel(suelo) - pixeles
    error = np.sqrt(np.mean(np.sum(residuos**2, axis=1)))
    if error <= ERROR_RECOLOCACION_MAXIMO_PX:
        return replace(nueva, error_pixeles=float(error))
    return None


# --- API pública ---


def detectar(imagen) -> dict:
    """Esquinas en píxeles de cada marcador conocido. Si uno sale en dos sitios, se descarta."""
    ajustes = cv2.aruco.DetectorParameters()
    ajustes.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    ajustes.polygonalApproxAccuracyRate = PRECISION_CONTORNO
    ajustes.perspectiveRemoveIgnoredMarginPerCell = MARGEN_CELDA
    ajustes.errorCorrectionRate = CORRECCION_BITS
    ajustes.adaptiveThreshWinSizeStep = PASO_VENTANA_UMBRAL
    diccionario = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    ampliada = cv2.resize(
        imagen, None, fx=AMPLIACION, fy=AMPLIACION, interpolation=cv2.INTER_CUBIC
    )
    esquinas, identificadores, _ = cv2.aruco.ArucoDetector(
        diccionario, ajustes
    ).detectMarkers(ampliada)
    encontrados = {}
    for identificador, cuadros in (
        _agrupar(np.ravel(identificadores), esquinas).items() if len(esquinas) else ()
    ):
        centros = np.mean(cuadros, axis=1)
        if np.linalg.norm(centros - centros[0], axis=1).max() <= DUPLICADO_MAXIMO_PX:
            encontrados[identificador] = max(
                cuadros, key=lambda c: cv2.contourArea(c.astype(np.float32))
            )
    return encontrados


def calibrar(vistas: list, medidas: dict | None = None) -> Malla:
    """Calcula la malla con varias detecciones seguidas. `medidas`: {(3, 2): cm de centro a centro}."""
    observadas = _observar_suelo(vistas)
    medidas = medidas or {}
    parametros = _ajustar(
        lambda p: _residuos(p, observadas, medidas), _semilla(observadas)
    )
    giro, centros, angulos = _alinear_eje_x(parametros)
    malla = Malla(
        focal=float(parametros[0]),
        distorsion=float(parametros[1]),
        giro=giro.tolist(),
        traslacion=parametros[5:8].tolist(),
        centros={
            i: centro.tolist() for i, centro in zip(IDS_SUELO, centros, strict=True)
        },
        angulos=dict(zip(IDS_SUELO, angulos.tolist(), strict=True)),
        error_pixeles=float(
            np.sqrt(
                np.mean((_residuos(parametros, observadas, {})[:-3] * RUIDO_PIXEL) ** 2)
            )
        ),
    )
    _comprobar(malla, medidas)
    return malla


def postura(malla: Malla, esquinas, altura: float = 0.0) -> Postura:
    """Centro del marcador y hacia dónde mira su borde superior (el frente, en el del robot)."""
    suelo = malla.a_suelo(esquinas, altura)
    frente = suelo[:2].mean(0) - suelo[2:].mean(0)
    return Postura(
        *suelo.mean(0).tolist(), float(np.degrees(np.arctan2(frente[1], frente[0])))
    )


def altura_marcador(malla: Malla, esquinas, lado: float) -> float:
    """Altura a la que un marcador horizontal tendría su tamaño real. Orientativa si la hoja está combada."""
    suelo = malla.a_suelo(esquinas)
    aparente = np.linalg.norm(suelo - np.roll(suelo, 1, axis=0), axis=1).mean()
    return float(malla.camara()[2] * (1 - lado / aparente))


def es_creible(malla: Malla, esquinas, marcador: tuple) -> bool:
    """Si el cuadro mide lo que debe un marcador de (lado, altura) en cm. Descarta lecturas falsas."""
    lado, altura = marcador
    suelo = malla.a_suelo(esquinas, altura)
    lados = np.linalg.norm(suelo - np.roll(suelo, 1, axis=0), axis=1)
    return bool(np.all(np.abs(lados / lado - 1) < TOLERANCIA_LADO))


def deformacion(malla: Malla, esquinas, altura: float = 0.0) -> float:
    """Grados medios que se apartan de 90 las esquinas del cuadro proyectado a `altura`."""
    suelo = malla.a_suelo(esquinas, altura)
    lados = np.roll(suelo, -1, axis=0) - suelo
    longitudes = np.linalg.norm(lados, axis=1)
    if not np.all(np.isfinite(longitudes)) or np.any(longitudes == 0):
        return ANGULO_RECTO_GRADOS
    unitarios = lados / longitudes[:, None]
    cosenos = np.clip(
        np.sum(-np.roll(unitarios, 1, axis=0) * unitarios, axis=1), -1.0, 1.0
    )
    angulos = np.degrees(np.arccos(cosenos))
    return float(np.mean(np.abs(angulos - ANGULO_RECTO_GRADOS)))


def situar(malla: Malla, vistos: dict) -> Situacion:
    """Conserva la malla vigente o ajusta la cámara con todas las referencias visibles."""
    visibles = {i: vistos[i] for i in IDS_SUELO if i in vistos}
    referencias = len(visibles)
    if vigente(malla, visibles):
        return Situacion("vigente", malla, referencias)
    usar_esquinas = all(i in malla.angulos for i in IDS_SUELO)
    minimo = REFERENCIAS_MINIMAS_RECOLOCACION if usar_esquinas else len(IDS_SUELO)
    if referencias < minimo:
        return Situacion("faltan_arucos", malla, referencias)
    nueva = _recolocar(malla, *_correspondencias(malla, visibles, usar_esquinas))
    if nueva is None:
        return Situacion("arucos_movidos", malla, referencias)
    return Situacion("recolocada", nueva, referencias)


def vigente(malla: Malla, vistos: dict) -> bool:
    """Falso si el trípode se ha movido o no se ven marcadores del suelo suficientes para saberlo."""
    referencias = sum(i in vistos for i in IDS_SUELO)
    return (
        referencias >= REFERENCIAS_MINIMAS
        and desplazamiento(malla, vistos) <= DESPLAZAMIENTO_MAXIMO_PX
    )


def desplazamiento(malla: Malla, vistos: dict) -> float:
    """Píxeles que se han movido los marcadores del suelo: si crece, el trípode se ha tocado."""
    distancias = [
        np.linalg.norm(vistos[i].mean(0) - malla.a_pixel([*malla.centros[i], 0])[0])
        for i in IDS_SUELO
        if i in vistos
    ]
    return float(np.median(distancias)) if distancias else float("nan")


def guardar(malla: Malla, ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(asdict(malla), indent=2) + "\n")


def cargar(ruta: Path) -> Malla:
    datos = json.loads(ruta.read_text())
    datos["centros"] = {int(i): centro for i, centro in datos["centros"].items()}
    datos["angulos"] = {int(i): valor for i, valor in datos.get("angulos", {}).items()}
    return Malla(**datos)
