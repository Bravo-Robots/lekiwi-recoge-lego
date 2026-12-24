"""Pruebas del gesto de soltar, sin robot."""

import json
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

import gesto_soltar
from gesto_soltar import (
    ARTICULACIONES,
    NATURAL,
    crear_gesto,
    escribir_gesto,
    leer_gesto,
)
from grabacion_motor import (
    CAMBIO_MAXIMO,
    DURACION_AUTONOMA_MAXIMA,
    PINZA,
    VELOCIDAD_BRAZO,
    FalloBrazo,
)

# --- Constantes ---

CERRADO_CON_PIEZA = 1.2
APERTURA = 35.0
PLEGADO = (1.5, -102.5, 95.5, 72.0, 0.0, 1.0)
SOBRE_LA_CAJA = (5.0, 10.0, 20.0, 60.0, 3.0, 1.0)
ABIERTO = (*SOBRE_LA_CAJA[:-1], APERTURA)
A_MEDIAS = (*SOBRE_LA_CAJA[:-1], 12.0)
REABIERTO = (*PLEGADO[:-1], 12.0)
VUELTAS = [(giro, *SOBRE_LA_CAJA[1:]) for giro in (60.0, -60.0) * 4]

# --- Internas ---


def _con(punto, **cambios):
    indices = {"giro": 0, "hombro": 1, "codo": 2, "pinza": 5}
    nuevo = list(punto)
    for nombre, valor in cambios.items():
        nuevo[indices[nombre]] = valor
    return tuple(nuevo)


def _recorrer(*hitos, ciclos=30):
    """Pasa por los hitos en línea recta, a unos cuatro por ciclo, como al teleoperar."""
    tramos = [
        np.linspace(inicio, fin, ciclos, endpoint=False)
        for inicio, fin in pairwise(hitos)
    ]
    return np.vstack([*tramos, hitos[-1]])


def _ensenanza(caja=SOBRE_LA_CAJA):
    abierta = _con(caja, pinza=APERTURA)
    return _recorrer(
        PLEGADO, PLEGADO, caja, caja, abierta, abierta, _con(caja, hombro=-40), PLEGADO
    )


def _partida(**cambios):
    return dict(zip(ARTICULACIONES, _con(PLEGADO, **cambios)))


def _filas(posturas):
    return np.array(
        [[postura[clave] for clave in ARTICULACIONES] for postura in posturas]
    )


def _cambiar_uno(datos, valor):
    (_, *resto), *puntos = datos["puntos"]
    return [[valor, *resto], *puntos]


def _repetir(gesto, partida):
    """Las órdenes del gesto, con un brazo que llega a todas."""
    ordenes = []
    ordenes.extend(gesto.trayectoria(partida, lambda: dict(ordenes[-1])))
    return ordenes


def _ensenar(puntos):
    ensenanza = gesto_soltar.Ensenanza()
    for punto in puntos:
        postura = dict(zip(ARTICULACIONES, punto))
        ensenanza.anotar(postura, postura)
    return ensenanza.terminar()


# --- Pruebas ---


def test_ningun_ciclo_pasa_de_la_velocidad():
    partida = _partida(giro=-12.0, pinza=CERRADO_CON_PIEZA)
    camino = _filas([partida, *_repetir(crear_gesto(_ensenanza()), partida)])
    pasos = np.abs(np.diff(camino, axis=0))
    assert pasos.max() <= VELOCIDAD_BRAZO + 1e-9
    assert VELOCIDAD_BRAZO < CAMBIO_MAXIMO


def test_acaba_exactamente_en_la_natural():
    assert (
        _filas(_repetir(crear_gesto(_ensenanza()), _partida()))[-1] == NATURAL
    ).all()


def test_empieza_plegando_antes_de_extender():
    camino = _filas(_repetir(crear_gesto(_ensenanza()), _partida(giro=15.0)))
    plegado = np.abs(camino[:, 0] - NATURAL[0]).argmin()
    assert np.abs(camino[: plegado + 1, 1] - NATURAL[1]).max() < 1


def test_la_pinza_no_cambia_hasta_soltar_y_vuelve_cerrada():
    gesto = crear_gesto(_ensenanza())
    camino = _filas(_repetir(gesto, _partida(pinza=CERRADO_CON_PIEZA)))
    movida = np.flatnonzero(camino[:, -1] != CERRADO_CON_PIEZA)[0]
    caja = np.array(SOBRE_LA_CAJA) - gesto_soltar.CAIDA
    assert np.abs(camino[movida, :-1] - caja[:-1]).max() < 1
    assert camino[:, -1].max() == pytest.approx(APERTURA, abs=1)
    assert camino[-1, -1] == NATURAL[-1]


def test_las_esperas_al_ensenar_no_se_repiten():
    con_esperas = np.repeat(_ensenanza(), 5, axis=0)
    corto, largo = map(_ensenar, (_ensenanza(), con_esperas))
    assert largo.segundos == pytest.approx(corto.segundos, abs=0.1)
    assert corto.segundos < DURACION_AUTONOMA_MAXIMA / 2


def test_lejos_de_la_natural_no_empieza():
    with pytest.raises(ValueError, match="lejos de la postura natural"):
        _repetir(crear_gesto(_ensenanza()), _partida(hombro=-70.0))


@pytest.mark.parametrize(
    ("puntos", "motivo"),
    [
        (_ensenanza()[60:], "Empieza con el brazo"),
        (_ensenanza()[:-20], "Acaba con el brazo"),
        (
            _recorrer(_con(PLEGADO, pinza=20), SOBRE_LA_CAJA, PLEGADO),
            "Empieza con la pi",
        ),
        (np.vstack([_ensenanza(), _con(PLEGADO, pinza=20)]), "Cierra la pinza"),
        (_recorrer(PLEGADO, SOBRE_LA_CAJA, PLEGADO), "No has abierto"),
        (_ensenanza(_con(PLEGADO, hombro=-75)), "casi plegado"),
        (_ensenanza(_con(SOBRE_LA_CAJA, giro=115)), "tope .giro del hombro"),
        (np.vstack([_ensenanza()] * 4), "más de una vez"),
        (_recorrer(PLEGADO, *VUELTAS, ABIERTO, SOBRE_LA_CAJA, PLEGADO), "muy largo"),
        (_recorrer(PLEGADO, *VUELTAS * 3, ABIERTO, PLEGADO), "muy largo"),
        ([PLEGADO, SOBRE_LA_CAJA, ABIERTO, PLEGADO], "perdido parte"),
        (
            _recorrer(PLEGADO, ABIERTO, SOBRE_LA_CAJA, PLEGADO, REABIERTO, PLEGADO),
            "más de una vez",
        ),
        (
            _recorrer(PLEGADO, SOBRE_LA_CAJA, A_MEDIAS, REABIERTO, ABIERTO, PLEGADO),
            "casi plegado",
        ),
        ([*_ensenanza()[:50], [np.nan] * 6, PLEGADO], "tope"),
    ],
)
def test_un_gesto_que_no_vale_dice_que_repetir(puntos, motivo):
    with pytest.raises(ValueError, match=motivo):
        crear_gesto(puntos)


def test_el_rebote_del_gatillo_no_se_repite_al_retirar():
    puntos = _recorrer(PLEGADO, SOBRE_LA_CAJA, ABIERTO, A_MEDIAS, ABIERTO, PLEGADO)
    pinza = _filas(_repetir(crear_gesto(puntos), _partida()))[:, -1]
    assert (np.diff(pinza[pinza.argmax() :]) <= 0).all()


def test_abrir_mientras_se_pliega_no_vale():
    plegandose = _con(PLEGADO, hombro=-80, pinza=16)
    with pytest.raises(ValueError, match="casi plegado"):
        crear_gesto(_recorrer(PLEGADO, SOBRE_LA_CAJA, plegandose, PLEGADO))


def test_si_la_pinza_no_se_abre_no_se_retira():
    gesto = crear_gesto(
        _recorrer(PLEGADO, SOBRE_LA_CAJA, _con(ABIERTO, pinza=15), PLEGADO)
    )
    ordenes = []

    def _frenada():
        return ordenes[-1] | {PINZA: 5.2}

    with pytest.raises(FalloBrazo, match="no se ha abierto"):
        ordenes.extend(gesto.trayectoria(_partida(), _frenada))
    caja = np.array(SOBRE_LA_CAJA) - gesto_soltar.CAIDA
    assert np.abs(_filas(ordenes)[-1, :-1] - caja[:-1]).max() < 1


def test_una_sola_imagen_no_basta_para_dar_la_pinza_por_abierta():
    gesto = crear_gesto(_ensenanza())
    repetida = _partida(pinza=APERTURA)
    with pytest.raises(FalloBrazo, match="no se ha abierto"):
        list(gesto.trayectoria(_partida(), lambda: repetida))


def test_guarda_donde_ha_estado_el_brazo_y_no_lo_que_pedia_el_leader():
    ensenanza = gesto_soltar.Ensenanza()
    for punto in _ensenanza():
        postura = dict(zip(ARTICULACIONES, punto))
        leader = {clave: valor + 30 for clave, valor in postura.items()}
        ensenanza.anotar(postura, leader | {PINZA: postura[PINZA]})
    camino = _filas(_repetir(ensenanza.terminar(), _partida()))
    assert camino[:, 1].max() == pytest.approx(SOBRE_LA_CAJA[1] - 1, abs=1)


def test_quieto_no_acumula_puntos():
    ensenanza = gesto_soltar.Ensenanza()
    for _ in range(1000):
        ensenanza.anotar(_partida(), _partida())
    assert len(ensenanza._puntos) == 1


def test_sin_haber_visto_nada_no_vale():
    with pytest.raises(ValueError, match="No he visto"):
        gesto_soltar.Ensenanza().terminar()


def test_ida_y_vuelta_al_archivo(tmp_path):
    ruta = tmp_path / "nueva" / "soltar.json"
    assert leer_gesto(ruta) is None
    gesto = crear_gesto(_ensenanza())
    escribir_gesto(gesto, ruta)
    leido = leer_gesto(ruta)
    assert (leido.suelta, leido.abierta) == (gesto.suelta, gesto.abierta)
    assert np.abs(leido.puntos - gesto.puntos).max() <= 0.005 + 1e-9
    assert [archivo.name for archivo in ruta.parent.iterdir()] == ["soltar.json"]


def test_si_falla_la_escritura_queda_el_gesto_anterior(tmp_path, monkeypatch):
    ruta = tmp_path / "soltar.json"
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    antes = ruta.read_bytes()

    def _sin_disco(*_):
        raise OSError("disco lleno")

    monkeypatch.setattr(gesto_soltar.os, "fsync", _sin_disco)
    with pytest.raises(OSError, match="disco lleno"):
        escribir_gesto(crear_gesto(_ensenanza(_con(SOBRE_LA_CAJA, giro=20))), ruta)
    assert ruta.read_bytes() == antes


@pytest.mark.parametrize(
    "cambiar",
    [
        lambda datos: "",
        lambda datos: "[]",
        lambda datos: "null",
        lambda datos: json.dumps(datos)[:200],
        lambda datos: json.dumps(datos | {"version": 2}),
        lambda datos: json.dumps(datos | {"articulaciones": ["codo"]}),
        lambda datos: json.dumps(datos | {"puntos": []}),
        lambda datos: json.dumps(datos | {"puntos": [[1, 2]]}),
        lambda datos: json.dumps(datos | {"puntos": [[1], [1, 2]]}),
        lambda datos: json.dumps(datos | {"puntos": {"a": 1}}),
        lambda datos: json.dumps(datos | {"puntos": datos["puntos"][:100]}),
        lambda datos: json.dumps(
            datos | {"puntos": [*datos["puntos"][:50], [None] * 6, *datos["puntos"]]}
        ),
        lambda datos: json.dumps({"version": 1}),
        lambda datos: json.dumps(datos | {"version": True}),
        lambda datos: json.dumps(datos | {"puntos": _cambiar_uno(datos, "1.5")}),
        lambda datos: json.dumps(datos | {"puntos": _cambiar_uno(datos, 10**350)}),
        lambda datos: json.dumps(datos) + " " * gesto_soltar.BYTES_MAXIMOS,
    ],
)
def test_un_archivo_danado_se_dice_y_no_se_usa(tmp_path, cambiar):
    ruta = tmp_path / "soltar.json"
    escribir_gesto(crear_gesto(_ensenanza()), ruta)
    ruta.write_text(cambiar(json.loads(ruta.read_text())))
    with pytest.raises(ValueError, match="dañado"):
        leer_gesto(ruta)


def test_un_archivo_ilegible_se_dice(tmp_path):
    ruta = tmp_path / "soltar.json"
    ruta.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ValueError, match="dañado"):
        leer_gesto(ruta)
    with pytest.raises(ValueError, match="dañado"):
        leer_gesto(Path(tmp_path))
