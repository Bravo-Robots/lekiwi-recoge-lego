import math
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np
import pytest

import centrado_pieza as centrado
from centrado_pieza import VistaPieza

# --- Constantes ---

ALTO = centrado.ALTO_REFERENCIA
ANCHO = centrado.ANCHO_REFERENCIA
VELOCIDAD_BASE_CM_S = 10.0
FRECUENCIA_HZ = 15.0
PERIODO_S = 1.0 / FRECUENCIA_HZ
RETRASO_TOTAL_S = 0.3
LIMITE_SOBREPICO_CM = 1.0
LIMITE_TIEMPO_MS = 10.0
REPETICIONES_TIEMPO = 25
TOLERANCIA_ANGULAR_GRADOS = 5
TOLERANCIA_FOTOS_GRADOS = 25
DATOS_PRUEBA = Path(__file__).with_name("datos_prueba")
IZQUIERDA_RECORTE = 260
PIEZA_DEMASIADO_ANCHA = (388, 411, 180, 38)

# Colores RGB representativos medidos en las piezas y el fondo del LeKiwi.
COLOR_PARED_RGB = (205, 210, 214)
COLOR_MUEBLE_RGB = (38, 36, 32)
COLOR_RODAPIE_RGB = (112, 86, 62)
COLOR_SUELO_RGB = (182, 166, 146)
COLOR_REFLEJO_RGB = (212, 208, 202)
COLOR_PINZA_RGB = (232, 108, 48)
COLOR_BLANCA_RGB = (238, 238, 240)
REFLEJO_SATURADO_RGB = (255, 255, 255)
FRANJA_REFLEJO = (407, 394, 96, 26)
PIEZA_CENTRADA = (388, 411, 76, 38)
AZUL_CONTIGUA = (464, 411, 76, 38)
REFLEJO_LATERAL = (456, 397, 60, 20)
MORADA_BAJO_REFLEJO = (388, 446, 76, 35)
BLANCA_LEJANA = (388, 372, 56, 28)
SOMBRA_BLANCA_RGB = (130, 125, 108)
CONTACTO_SUELO_RGB = (80, 75, 60)
ALTO_SOMBRA = 7
BALANCE_CALIDO = (1.2, 1.0, 0.8)
BALANCE_FRIO = (0.8, 1.0, 1.2)

COLORES_PIEZA_RGB = {
    "verde": (33, 131, 64),
    "azul": (12, 86, 139),
    "morado": (147, 38, 80),
    "amarillo": (210, 156, 62),
    "naranja": (239, 110, 80),
}

COLORES_INGLES = {
    "verde": "green",
    "azul": "blue",
    "morado": "purple",
    "amarillo": "yellow",
    "naranja": "orange",
}


# --- Internas ---


def _escena_vacia() -> np.ndarray:
    imagen = np.empty((ALTO, ANCHO, 3), dtype=np.uint8)
    imagen[:285, :] = COLOR_PARED_RGB
    imagen[80:305, :170] = COLOR_MUEBLE_RGB
    imagen[285:312, :] = COLOR_RODAPIE_RGB
    imagen[312:, :] = COLOR_SUELO_RGB
    imagen[330:440, 200:340] = COLOR_REFLEJO_RGB
    imagen[:165, 310:375] = COLOR_PINZA_RGB
    imagen[:165, 405:470] = COLOR_PINZA_RGB
    return imagen


def _dibujar_pieza(
    imagen: np.ndarray,
    color_rgb: tuple[int, int, int],
    geometria: tuple[int, int, int, int],
) -> None:
    centro_u, base_v, ancho, alto = geometria
    izquierda = max(0, centro_u - ancho // 2)
    derecha = min(ANCHO, izquierda + ancho)
    arriba = max(0, base_v - alto)
    imagen[arriba:base_v, izquierda:derecha] = color_rgb


def _escena_real(foto: str) -> np.ndarray:
    ruta = DATOS_PRUEBA / f"orientacion_{foto}.png"
    recorte = cv2.cvtColor(cv2.imread(str(ruta)), cv2.COLOR_BGR2RGB)
    alto, ancho = recorte.shape[:2]
    return cv2.copyMakeBorder(
        recorte,
        ALTO - alto,
        0,
        IZQUIERDA_RECORTE,
        ANCHO - IZQUIERDA_RECORTE - ancho,
        cv2.BORDER_REPLICATE,
    )


def _escena_girada(tamano: str, angulo: float) -> np.ndarray:
    imagen = _escena_vacia()
    medidas = (centrado.ANCHO_PIEZA_CM, centrado.LARGO_PIEZA_CM[tamano])
    lateral, avance = cv2.boxPoints(((0, 0), medidas, -angulo)).T
    distancia = centrado.CONSTANTE_PROFUNDIDAD / (
        centrado.OBJETIVO_V - centrado.HORIZONTE_V
    )
    altura = centrado.CONSTANTE_PROFUNDIDAD / (distancia + avance - avance.min())
    columnas = centrado.OBJETIVO_U - lateral * centrado.PENDIENTE_ESCALA_U * altura
    base = np.column_stack((columnas, centrado.HORIZONTE_V + altura))
    techo = np.column_stack(
        (columnas, centrado.HORIZONTE_V + altura * centrado.RATIO_TECHO)
    )
    vertices = np.rint(np.vstack((base, techo))).astype(np.int32)
    cv2.fillConvexPoly(imagen, cv2.convexHull(vertices), COLORES_PIEZA_RGB["verde"])
    return imagen


def _aplicar_brillo(imagen: np.ndarray, factor: float) -> np.ndarray:
    escalada = imagen.astype(np.float32) * factor
    return np.clip(escalada, 0, 255).astype(np.uint8)


def _aplicar_balance(
    imagen: np.ndarray, factores: tuple[float, float, float]
) -> np.ndarray:
    salida = imagen.astype(np.float32)
    for canal, factor in enumerate(factores):
        salida[:, :, canal] *= factor
    return np.clip(salida, 0, 255).astype(np.uint8)


def _rotar_tono(imagen: np.ndarray, delta_hsv: int) -> np.ndarray:
    hsv = cv2.cvtColor(imagen, cv2.COLOR_RGB2HSV).astype(np.int16)
    hsv[:, :, 0] = (hsv[:, :, 0] + delta_hsv) % 180
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)


def _sobrepico_eje(inicial: float, actual: float) -> float:
    if inicial > 0.0 and actual < 0.0:
        return -actual
    if inicial < 0.0 and actual > 0.0:
        return actual
    return 0.0


def _avanzar_planta(
    estado: tuple[float, float],
    orden_ejecutada: tuple[float, float],
    escala_real: float,
) -> tuple[float, float]:
    paso = VELOCIDAD_BASE_CM_S * escala_real * PERIODO_S
    return estado[0] - orden_ejecutada[0] * paso, estado[1] - orden_ejecutada[1] * paso


def _simular_lazo(
    desvio_inicial: tuple[float, float],
    retraso_s: float = RETRASO_TOTAL_S,
    configuracion: tuple[float, float, int] = (0.25, 1.0, 0),
) -> tuple[float | None, float, float]:
    ruido_cm, escala_real, semilla = configuracion
    generador = np.random.default_rng(semilla)
    cola = deque([(0.0, 0.0)] * round(retraso_s / PERIODO_S))
    estado = desvio_inicial
    sobrepico, tiempo_convergencia, distancias = 0.0, None, []
    for paso in range(150):
        medida = tuple(
            valor + float(generador.normal(0.0, ruido_cm)) for valor in estado
        )
        orden_x, orden_y, giro = centrado.orden(medida)
        assert giro == 0.0
        cola.append((orden_x, orden_y))
        estado = _avanzar_planta(estado, cola.popleft(), escala_real)
        distancias.append(math.hypot(*estado))
        sobrepico = max(
            sobrepico,
            _sobrepico_eje(desvio_inicial[0], estado[0]),
            _sobrepico_eje(desvio_inicial[1], estado[1]),
        )
        if tiempo_convergencia is None and centrado.centrada(estado):
            tiempo_convergencia = paso * PERIODO_S
    return tiempo_convergencia, sobrepico, max(distancias[-30:])


def _verificar_solo_color(imagen: np.ndarray, esperado: str) -> None:
    assert centrado.buscar(imagen, esperado) is not None
    for otro in COLORES_PIEZA_RGB:
        if otro != esperado:
            assert centrado.buscar(imagen, otro) is None


# --- Pruebas ---


@pytest.mark.parametrize("color", tuple(COLORES_PIEZA_RGB))
def test_buscar_detecta_color_en_espanol_e_ingles_sin_falsos_positivos(color):
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB[color], (388, 411, 74, 38))
    vista_es = centrado.buscar(imagen, color, "2x4")
    vista_en = centrado.buscar(imagen, COLORES_INGLES[color].upper(), "2x4")
    assert vista_es is not None
    assert vista_en == vista_es
    assert vista_es.color == color
    assert abs(vista_es.u - 388.0) <= 2.0
    assert abs(vista_es.v - 411.0) <= 2.0
    for ausente in (*COLORES_PIEZA_RGB, "blanco", "white"):
        if ausente != color:
            assert centrado.buscar(imagen, ausente) is None


def test_buscar_ignora_escena_vacia_y_pinza():
    imagen = _escena_vacia()
    for color in (*COLORES_PIEZA_RGB, "blanco", "white", "gris"):
        assert centrado.buscar(imagen, color) is None


@pytest.mark.parametrize("tamano", ["2x4", "2x6"])
@pytest.mark.parametrize("angulo", [0, 90, 45, -45])
def test_orientacion_de_punta_costado_y_diagonales(tamano, angulo):
    imagen = _escena_girada(tamano, angulo)
    medida = centrado.orientacion(imagen, "verde", tamano)
    assert medida is not None
    assert -90 < medida <= 90
    assert medida == pytest.approx(angulo, abs=TOLERANCIA_ANGULAR_GRADOS)


@pytest.mark.parametrize("angulo", [-12, 12])
def test_orientacion_conserva_extremos_casi_de_punta(angulo):
    medida = centrado.orientacion(_escena_girada("2x4", angulo), "verde", "2x4")
    assert medida == pytest.approx(angulo, abs=TOLERANCIA_ANGULAR_GRADOS)


# Referencias aproximadas a partir de las fotos y los giros del centrado.
@pytest.mark.parametrize(
    "foto,pieza,esperado",
    [
        ("165252", "2x6 azul", -57),
        ("170030", "2x6 naranja", 85),
        ("170531", "2x4 blanco", 57),
        ("171133", "2x4 blanco", -80),
        ("171158", "2x4 blanco", -80),
        ("171223", "2x4 blanco", 90),
        ("171251", "2x4 blanco", -65),
        ("171319", "2x4 blanco", -69),
        ("171342", "2x4 blanco", -65),
    ],
)
def test_orientacion_real_con_pivotes_y_reflejos(foto, pieza, esperado):
    tamano, color = pieza.split()
    medida = centrado.orientacion(_escena_real(foto), color, tamano)
    assert medida is not None
    assert -90 < medida <= 90
    error = (medida - esperado + 90) % 180 - 90
    assert abs(error) <= TOLERANCIA_FOTOS_GRADOS


def test_orientacion_ignora_pieza_cuadrada():
    imagen = _escena_girada("2x2", 45)
    assert centrado.buscar(imagen, "verde", "2x2") is not None
    assert centrado.orientacion(imagen, "verde", "2x2") is None


def test_orientacion_sin_pieza():
    assert centrado.orientacion(_escena_vacia(), "verde", "2x4") is None


def test_orientacion_descarta_encaje_incompatible():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["verde"], PIEZA_DEMASIADO_ANCHA)
    assert centrado.buscar(imagen, "verde", "2x4") is not None
    assert centrado.orientacion(imagen, "verde", "2x4") is None


def test_buscar_blanca_centrada():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_BLANCA_RGB, PIEZA_CENTRADA)
    vista = centrado.buscar(imagen, "blanco", "2x4")
    assert vista is not None
    assert vista.color == "blanco"
    assert vista == centrado.buscar(imagen, "white")
    assert vista == centrado.buscar(imagen, "blanca")
    assert vista.v == centrado.OBJETIVO_V
    assert centrado.centrada(centrado.desvio(vista))


@pytest.mark.parametrize("balance", [BALANCE_CALIDO, BALANCE_FRIO])
def test_buscar_blanca_con_cambio_de_luz(balance):
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_BLANCA_RGB, PIEZA_CENTRADA)
    vista = centrado.buscar(_aplicar_balance(imagen, balance), "blanco", "2x4")
    assert vista is not None
    assert centrado.centrada(centrado.desvio(vista))


@pytest.mark.parametrize(
    "rgb, geometria",
    [(COLOR_REFLEJO_RGB, PIEZA_CENTRADA), (REFLEJO_SATURADO_RGB, FRANJA_REFLEJO)],
)
def test_buscar_descarta_reflejo_brillante_sin_blanca(rgb, geometria):
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, rgb, geometria)
    assert centrado.buscar(imagen, "blanco", "2x4") is None


def test_buscar_descarta_reflejo_junto_a_morada():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_REFLEJO_RGB, PIEZA_CENTRADA)
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["morado"], MORADA_BAJO_REFLEJO)
    assert centrado.buscar(imagen, "blanco", "2x4") is None


def test_buscar_blanca_con_reflejo_lateral_pegado():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_BLANCA_RGB, PIEZA_CENTRADA)
    _dibujar_pieza(imagen, COLOR_REFLEJO_RGB, REFLEJO_LATERAL)
    vista = centrado.buscar(imagen, "blanco", "2x4")
    assert vista is not None
    assert abs(vista.u - centrado.OBJETIVO_U) <= 1
    assert vista.v == centrado.OBJETIVO_V


def test_buscar_blanca_entre_ocho_y_diez_centimetros():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_BLANCA_RGB, BLANCA_LEJANA)
    vista = centrado.buscar(imagen, "blanco", "2x4")
    assert vista is not None
    assert vista.v == BLANCA_LEJANA[1]
    assert 8 < math.hypot(*centrado.desvio(vista)) < 10


def test_buscar_blanca_pegada_a_azul():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_BLANCA_RGB, PIEZA_CENTRADA)
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["azul"], AZUL_CONTIGUA)
    vista = centrado.buscar(imagen, "blanco", "2x4")
    assert vista is not None
    assert vista.caja[2] <= AZUL_CONTIGUA[0] - AZUL_CONTIGUA[2] // 2
    assert centrado.centrada(centrado.desvio(vista))


def test_buscar_recupera_base_de_blanca_en_sombra():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLOR_BLANCA_RGB, PIEZA_CENTRADA)
    centro, base, ancho, _ = PIEZA_CENTRADA
    _dibujar_pieza(imagen, SOMBRA_BLANCA_RGB, (centro, base, ancho, ALTO_SOMBRA))
    _dibujar_pieza(imagen, CONTACTO_SUELO_RGB, (centro, base, ancho, 1))
    vista = centrado.buscar(imagen, "blanco", "2x4")
    assert vista is not None
    assert abs(vista.v - centrado.OBJETIVO_V) <= 1
    assert vista.caja[3] == vista.v


def test_buscar_descarta_pinza_naranja_descendida_al_horizonte():
    imagen = _escena_vacia()
    imagen[250:360, 350:425] = COLOR_PINZA_RGB
    assert centrado.buscar(imagen, "naranja") is None


def test_buscar_no_confunde_naranja_sobreexpuesta_con_amarillo():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["naranja"], (388, 420, 110, 42))
    imagen[378:398, 342:434] = (255, 212, 85)
    assert centrado.buscar(imagen, "amarillo") is None
    assert centrado.buscar(imagen, "naranja") is not None


@pytest.mark.parametrize("calidez", [0.2, 0.25, 0.3])
def test_buscar_separa_la_amarilla_de_la_madera_con_luz_calida(calidez):
    balance = (1.0 + calidez, 1.0, 1.0 - calidez)
    vacia = _escena_vacia()
    imagen = vacia.copy()
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["amarillo"], (388, 411, 76, 38))
    vista = centrado.buscar(_aplicar_balance(imagen, balance), "amarillo", "2x4")
    assert vista is not None
    assert centrado.centrada(centrado.desvio(vista))
    assert centrado.buscar(_aplicar_balance(vacia, balance), "amarillo") is None


def test_buscar_ve_la_amarilla_apagada_sobre_suelo_azulado():
    imagen = _escena_vacia()
    imagen[312:, :] = (140, 160, 195)
    _dibujar_pieza(imagen, (180, 155, 85), (388, 411, 76, 38))
    vista = centrado.buscar(imagen, "amarillo", "2x4")
    assert vista is not None
    assert centrado.centrada(centrado.desvio(vista))


def test_buscar_no_confunde_blanca_con_luz_fria_con_azul():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, (230, 232, 236), (388, 412, 76, 38))
    fria = _aplicar_balance(imagen, (0.88, 1.0, 1.12))
    assert centrado.buscar(fria, "azul") is None


def test_buscar_elige_mas_cercana_y_desempata_por_tamano():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["azul"], (220, 411, 38, 34))
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["azul"], (388, 411, 118, 40))
    sin_tamano = centrado.buscar(imagen, "azul")
    pequena = centrado.buscar(imagen, "azul", "2x2")
    grande = centrado.buscar(imagen, "azul", "2x6")
    assert sin_tamano is not None and abs(sin_tamano.u - 388.0) <= 5.0
    assert grande is not None and abs(grande.u - 388.0) <= 5.0
    assert pequena is not None and abs(pequena.u - 220.0) <= 5.0


def test_buscar_acepta_otra_resolucion_y_rechaza_entrada_invalida():
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, COLORES_PIEZA_RGB["verde"], (388, 411, 78, 38))
    reducida = cv2.resize(imagen, (320, 240), interpolation=cv2.INTER_AREA)
    vista = centrado.buscar(reducida, "verde", "2x4")
    assert vista is not None
    assert abs(vista.u - 388.0) <= 4.0
    with pytest.raises(ValueError):
        centrado.buscar(np.zeros((480, 640), dtype=np.uint8), "verde")


@pytest.mark.parametrize(
    "transformacion",
    [
        lambda imagen: _aplicar_brillo(imagen, 0.70),
        lambda imagen: _aplicar_brillo(imagen, 1.25),
        lambda imagen: _aplicar_balance(imagen, (1.10, 1.0, 0.90)),
        lambda imagen: _aplicar_balance(imagen, (0.90, 1.0, 1.10)),
        lambda imagen: _rotar_tono(imagen, 2),
        lambda imagen: _rotar_tono(imagen, -2),
    ],
)
def test_buscar_resiste_cambios_de_brillo_y_tono_sin_falsos_positivos(transformacion):
    for color, rgb in COLORES_PIEZA_RGB.items():
        imagen = _escena_vacia()
        _dibujar_pieza(imagen, rgb, (388, 411, 78, 38))
        _verificar_solo_color(transformacion(imagen), color)


def test_desvio_signos_y_escala_con_altura():
    en_objetivo = VistaPieza(388.0, 411.0, (350, 375, 426, 411), 2200, "verde")
    assert centrado.desvio(en_objetivo) == pytest.approx((0.0, 0.0), abs=1e-9)
    assert centrado.centrada(centrado.desvio(en_objetivo))

    lejos_izq = VistaPieza(363.0, 391.0, (340, 360, 386, 391), 1100, "verde")
    avance_lejos, lateral_izq = centrado.desvio(lejos_izq)
    assert avance_lejos > 0.0
    assert lateral_izq > 0.0

    cerca_der = VistaPieza(413.0, 431.0, (385, 390, 441, 431), 2400, "verde")
    avance_cerca, lateral_der = centrado.desvio(cerca_der)
    assert avance_cerca < 0.0
    assert lateral_der < 0.0
    # 25 px a menos altura (más lejos) suponen más centímetros que 25 px más cerca.
    assert abs(lateral_izq) > abs(lateral_der)


def test_centrada_y_orden_proporcional_con_tope():
    assert centrado.centrada((0.6, -0.7))
    assert not centrado.centrada((0.8, 0.8))

    pequena = centrado.orden((1.0, -2.0))
    assert pequena[2] == 0.0
    assert pequena[0] > 0.0 and pequena[1] < 0.0
    assert pequena[1] == pytest.approx(-2.0 * pequena[0])

    saturada = centrado.orden((10.0, -10.0))
    assert saturada[2] == 0.0
    assert math.hypot(saturada[0], saturada[1]) == pytest.approx(
        centrado.VELOCIDAD_MAXIMA
    )
    assert saturada[0] == pytest.approx(-saturada[1])


@pytest.mark.parametrize(
    "inicial,retraso_s,configuracion",
    [
        ((6.0, 0.0), 0.3, (0.0, 1.0, 1)),
        ((-6.0, 6.0), 0.3, (0.25, 1.0, 2)),
        ((6.0, -4.0), 0.3, (0.3, 1.2, 3)),
        ((5.0, 5.0), 0.3, (0.3, 0.8, 4)),
        ((6.0, -6.0), 0.35, (0.25, 1.2, 5)),
    ],
)
def test_lazo_cerrado_converge_sin_oscilar_ni_pasarse(
    inicial, retraso_s, configuracion
):
    tiempo_convergencia, sobrepico, max_cola = _simular_lazo(
        inicial, retraso_s, configuracion
    )
    assert tiempo_convergencia is not None and tiempo_convergencia <= 4.0
    assert sobrepico < LIMITE_SOBREPICO_CM
    assert max_cola < centrado.TOLERANCIA_CENTRADO_CM


@pytest.mark.parametrize(
    "color, rgb", [("verde", COLORES_PIEZA_RGB["verde"]), ("blanco", COLOR_BLANCA_RGB)]
)
def test_rendimiento_cpu_menor_de_10_ms(color, rgb):
    imagen = _escena_vacia()
    _dibujar_pieza(imagen, rgb, PIEZA_CENTRADA)
    centrado.buscar(imagen, color, "2x4")
    inicio = time.perf_counter()
    for _ in range(REPETICIONES_TIEMPO):
        assert centrado.buscar(imagen, color, "2x4") is not None
    media_ms = (time.perf_counter() - inicio) * 1000.0 / REPETICIONES_TIEMPO
    assert media_ms < LIMITE_TIEMPO_MS
