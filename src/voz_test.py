"""Pruebas de voz: parada prioritaria, IA-primero sin reglas de lenguaje y respaldo sin IA."""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from voz import (
    AVISO_SIN_IA,
    CARPETA_MODELO_DEFECTO,
    DEPOSITO_DESTINO,
    MAX_BYTES_AUDIO,
    ORIGEN_IA,
    ORIGEN_REGLAS,
    PALABRAS_FONETICAS,
    VOCABULARIO_VOSK,
    ConfiguracionVoz,
    ResultadoReconocimiento,
    construir_rutas_voz,
    evaluar_reconocimiento,
)

# --- Constantes ---

TOKEN_PRUEBA = "token-voz-valido"
CABECERA_TOKEN = "x-token-sesion"
FRECUENCIA_PRUEBA = 16000
AUDIO_PCM_CORTO = bytes(3200)


# --- Internas ---


def _validador_token(peticion: Request) -> JSONResponse | None:
    if peticion.headers.get(CABECERA_TOKEN) != TOKEN_PRUEBA:
        return JSONResponse({"error": "Token inválido"}, status_code=403)
    return None


def _cabeceras_validas() -> dict[str, str]:
    return {CABECERA_TOKEN: TOKEN_PRUEBA}


def _crear_cliente(
    carpeta_modelo: Path,
    reconocedor: Any = None,
    interpretar_con_ia: Any = None,
    en_movimiento: Any = None,
) -> TestClient:
    rutas = construir_rutas_voz(
        _validador_token,
        interpretar_con_ia=interpretar_con_ia,
        configuracion=ConfiguracionVoz(
            carpeta_modelo=carpeta_modelo,
            reconocedor=reconocedor,
        ),
        en_movimiento=en_movimiento,
    )
    return TestClient(Starlette(routes=rutas))


# --- Pruebas IA-primero (sin camino rápido ni reglas de lenguaje) ---


@pytest.mark.parametrize(
    "frase",
    [
        "ve a G11",
        "gira 90 a la derecha",
        "ve al depósito",
        "ponte a 90º",
        "gira hasta llegar a los 180º",
        "muévete a H7 mientras giras a la derecha 90º",
        "no gires, ve a G11",
        "ve a G11, espera 5 segundos y vuelve",
        "un poco más",
        "ahora al otro lado",
        "repítelo",
        "no vayas a G11",
        "ayer fuiste a G11",
        "¿vas a ir a G11?",
    ],
)
def test_con_ia_activa_todo_va_a_la_ia_tal_cual(tmp_path: Path, frase: str) -> None:
    recibidas: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        recibidas.append(texto)
        return {
            "accion": "plan",
            "pasos": [{"accion": "ir", "casilla": "G11"}],
            "motivo": "",
        }

    cliente = _crear_cliente(tmp_path, interpretar_con_ia=_ia_falsa)
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": frase},
    )
    assert respuesta.status_code == 200
    assert recibidas == [frase]
    assert respuesta.json()["origen"] == ORIGEN_IA
    assert respuesta.json()["orden"] == {
        "accion": "plan",
        "pasos": [{"accion": "ir", "casilla": "G11"}],
        "resumen": "G11",
    }


def test_con_ia_activa_solo_valida_datos_no_la_frase(tmp_path: Path) -> None:
    cliente = _crear_cliente(
        tmp_path,
        interpretar_con_ia=lambda _t: {
            "accion": "plan",
            "pasos": [{"accion": "mover", "avance_cm": 10, "lateral_cm": 0}],
            "motivo": "",
        },
    )
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "un poco más"},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["origen"] == ORIGEN_IA
    assert respuesta.json()["orden"] == {
        "accion": "plan",
        "pasos": [{"accion": "mover", "avance_cm": 10, "lateral_cm": 0}],
        "resumen": "Avanzar 10 cm",
    }

    cliente_invalido = _crear_cliente(
        tmp_path,
        interpretar_con_ia=lambda _t: {
            "accion": "plan",
            "pasos": [{"accion": "ir", "casilla": "Depósito", "giro": -90}],
            "motivo": "",
        },
    )
    invalido = cliente_invalido.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "ve al depósito girando 90"},
    )
    assert invalido.status_code == 200
    assert invalido.json()["orden"] is None
    assert "Depósito" in invalido.json()["motivo"]


def test_con_ia_activa_pregunta_de_ia_se_devuelve_tal_cual(tmp_path: Path) -> None:
    cliente = _crear_cliente(
        tmp_path,
        interpretar_con_ia=lambda _t: {
            "accion": "ninguna",
            "pasos": [],
            "motivo": "¿A la derecha o a la izquierda?",
        },
    )
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "gira 90 grados"},
    )
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["origen"] == ORIGEN_IA
    assert datos["orden"] is None
    assert datos["opciones"] == []
    assert datos["motivo"] == "¿A la derecha o a la izquierda?"


def test_voz_hablada_con_ia_manda_libre_cerrada_y_alternativas_sin_botones(
    tmp_path: Path,
) -> None:
    recibidos: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        recibidos.append(texto)
        return {
            "accion": "plan",
            "pasos": [{"accion": "ir", "casilla": "G11"}],
            "motivo": "",
        }

    cliente = _crear_cliente(
        tmp_path,
        reconocedor=lambda _pcm, _hz: ResultadoReconocimiento(
            texto="ge once",
            texto_libre="ve a gato once",
            alternativas=("ge once", "be once", "de once"),
            confianza=0.4,
        ),
        interpretar_con_ia=_ia_falsa,
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["origen"] == ORIGEN_IA
    assert datos["opciones"] == []
    assert datos["orden"] == {
        "accion": "plan",
        "pasos": [{"accion": "ir", "casilla": "G11"}],
        "resumen": "G11",
    }
    assert len(recibidos) == 1
    assert recibidos[0].startswith("ve a gato once")
    assert "Vosk cerrada: ge once" in recibidos[0]
    assert "be once; de once" in recibidos[0]


@pytest.mark.parametrize(
    "frase",
    [
        "ve para G11",
        "muévete para la derecha 20 cm",
        "échate para atrás",
        "ve a G11 y para",
        "ve hasta G11 y luego párate",
        "no pares, sigue a G11",
    ],
)
def test_quieto_para_en_medio_va_a_la_ia(tmp_path: Path, frase: str) -> None:
    recibidas: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        recibidas.append(texto)
        return {
            "accion": "plan",
            "pasos": [{"accion": "ir", "casilla": "G11"}],
            "motivo": "",
        }

    cliente = _crear_cliente(
        tmp_path, interpretar_con_ia=_ia_falsa, en_movimiento=lambda: False
    )
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": frase},
    )
    assert respuesta.status_code == 200
    assert recibidas == [frase]
    assert respuesta.json()["origen"] == ORIGEN_IA
    assert respuesta.json()["orden"]["accion"] == "plan"


@pytest.mark.parametrize(
    "frase",
    ["para", "¡para ya!", "para el robot", "detente", "frena ahora"],
)
def test_quieto_frase_que_empieza_por_parada_frena_local(
    tmp_path: Path, frase: str
) -> None:
    llamadas: list[str] = []
    cliente = _crear_cliente(
        tmp_path,
        interpretar_con_ia=lambda t: (llamadas.append(t), {"accion": "ninguna"})[1],
        en_movimiento=lambda: False,
    )
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": frase},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] == {"accion": "parar"}
    assert respuesta.json()["origen"] == ORIGEN_REGLAS
    assert llamadas == []


def test_quieto_voz_cerrada_para_con_libre_larga_va_a_ia(tmp_path: Path) -> None:
    recibidas: list[str] = []
    cliente = _crear_cliente(
        tmp_path,
        reconocedor=lambda _pcm, _hz: ResultadoReconocimiento(
            texto="para", texto_libre="ve para G11"
        ),
        interpretar_con_ia=lambda t: (
            recibidas.append(t),
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "G11"}],
                "motivo": "",
            },
        )[1],
        en_movimiento=lambda: False,
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    assert len(recibidas) == 1
    assert respuesta.json()["origen"] == ORIGEN_IA


def test_en_movimiento_o_excepcion_cualquier_parada_frena(tmp_path: Path) -> None:
    def _error_estado() -> bool:
        raise RuntimeError("estado no disponible")

    for consulta in (None, lambda: True, _error_estado):
        llamadas: list[str] = []

        def _ia_sin_usar(texto: str, registro: list[str] = llamadas) -> dict[str, Any]:
            registro.append(texto)
            return {"accion": "ninguna"}

        cliente = _crear_cliente(
            tmp_path,
            interpretar_con_ia=_ia_sin_usar,
            en_movimiento=consulta,
        )
        respuesta = cliente.post(
            "/api/voz/interpretar",
            headers=_cabeceras_validas(),
            json={"texto": "ve para G11"},
        )
        assert respuesta.status_code == 200
        assert respuesta.json()["orden"] == {"accion": "parar"}
        assert llamadas == []


def test_error_interprete_incluye_causa_junto_al_aviso_sin_ia(tmp_path: Path) -> None:
    class ErrorInterprete(RuntimeError):
        pass

    def _ia_clave_mal(_texto: str) -> dict[str, Any]:
        raise ErrorInterprete("La IA ha rechazado la clave.")

    cliente = _crear_cliente(tmp_path, interpretar_con_ia=_ia_clave_mal)
    compleja = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "ponte a 90 grados"},
    )
    assert compleja.status_code == 200
    assert AVISO_SIN_IA in compleja.json()["motivo"]
    assert "La IA ha rechazado la clave." in compleja.json()["motivo"]

    simple = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "ve a G11"},
    )
    assert simple.status_code == 200
    assert simple.json()["orden"]["pasos"] == [{"accion": "ir", "casilla": "G11"}]
    assert AVISO_SIN_IA in simple.json()["motivo"]
    assert "La IA ha rechazado la clave." in simple.json()["motivo"]


# --- Pruebas de parada prioritaria ---


@pytest.mark.parametrize(
    ("cerrado", "libre"),
    [
        ("para", "para el robot ahora mismo"),
        ("ge once", "para"),
        ("", "ah pará por dios ya"),
        ("quieto", "estate quieto"),
        ("frena", "frena ya mismo"),
        ("gira a la derecha", "para de girar"),
    ],
)
def test_parada_siempre_gana_y_no_espera_a_ia(
    tmp_path: Path, cerrado: str, libre: str
) -> None:
    llamadas_ia: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        llamadas_ia.append(texto)
        return {
            "accion": "plan",
            "pasos": [{"accion": "ir", "casilla": "G11"}],
            "motivo": "",
        }

    cliente = _crear_cliente(
        tmp_path,
        reconocedor=lambda _pcm, _hz: ResultadoReconocimiento(
            texto=cerrado, texto_libre=libre, confianza=0.1
        ),
        interpretar_con_ia=_ia_falsa,
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] == {"accion": "parar"}
    assert respuesta.json()["origen"] == ORIGEN_REGLAS
    assert llamadas_ia == []


def test_para_por_voz_no_recibe_409_mientras_ia_piensa(tmp_path: Path) -> None:
    ia_en_curso = threading.Event()
    liberar_ia = threading.Event()
    turno = [0]

    def _reconocedor(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        turno[0] += 1
        if turno[0] == 1:
            return ResultadoReconocimiento(texto="", texto_libre="ponte a 90 grados")
        return ResultadoReconocimiento(texto="para", texto_libre="para")

    def _ia_lenta(_texto: str) -> dict[str, Any]:
        ia_en_curso.set()
        liberar_ia.wait(timeout=3.0)
        return {
            "accion": "plan",
            "pasos": [{"accion": "orientar", "rumbo": 90}],
            "motivo": "",
        }

    cliente = _crear_cliente(
        tmp_path, reconocedor=_reconocedor, interpretar_con_ia=_ia_lenta
    )
    primera: list[Any] = []
    hilo = threading.Thread(
        target=lambda: primera.append(
            cliente.post(
                f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
                headers=_cabeceras_validas(),
                content=AUDIO_PCM_CORTO,
            )
        )
    )
    hilo.start()
    assert ia_en_curso.wait(timeout=2.0)

    segunda = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    liberar_ia.set()
    hilo.join(timeout=3.0)

    assert segunda.status_code == 200
    assert segunda.json()["orden"] == {"accion": "parar"}
    assert primera[0].status_code == 200


# --- Pruebas de respaldo sin IA o IA caída ---


@pytest.mark.parametrize(
    ("frase", "paso_esperado"),
    [
        ("ve a G once", {"accion": "ir", "casilla": "G11"}),
        ("gato once", {"accion": "ir", "casilla": "G11"}),
        ("G de gato once", {"accion": "ir", "casilla": "G11"}),
        ("al depósito", {"accion": "ir", "casilla": DEPOSITO_DESTINO}),
        ("gira 90 a la derecha", {"accion": "girar", "grados": -90}),
        ("media vuelta", {"accion": "girar", "grados": 180}),
    ],
)
def test_sin_ia_activa_o_caida_usa_respaldo_simple_con_aviso(
    tmp_path: Path, frase: str, paso_esperado: dict[str, Any]
) -> None:
    def _ia_caida(_texto: str) -> dict[str, Any]:
        raise RuntimeError("IA sin respuesta")

    for cliente in (
        _crear_cliente(tmp_path),
        _crear_cliente(tmp_path, interpretar_con_ia=_ia_caida),
    ):
        respuesta = cliente.post(
            "/api/voz/interpretar",
            headers=_cabeceras_validas(),
            json={"texto": frase},
        )
        assert respuesta.status_code == 200
        datos = respuesta.json()
        assert datos["origen"] == ORIGEN_REGLAS
        assert datos["orden"]["pasos"] == [paso_esperado]
        assert datos["motivo"] == AVISO_SIN_IA


def test_sin_ia_frase_compleja_avisa_que_solo_entiende_simples(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path)
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "ponte a 90 grados"},
    )
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["origen"] == ORIGEN_REGLAS
    assert datos["orden"] is None
    assert datos["motivo"] == AVISO_SIN_IA


def test_respaldo_sin_ia_mantiene_opciones_por_letra_dudosa() -> None:
    ambiguo = evaluar_reconocimiento(
        ResultadoReconocimiento(
            texto="ge once",
            texto_libre="ge once",
            alternativas=("ge once", "be once", "de once"),
        )
    )
    assert ambiguo["orden"] is None
    assert ambiguo["opciones"] == ["G11", "B11", "D11"]
    assert AVISO_SIN_IA in ambiguo["motivo"]

    confianza_baja = evaluar_reconocimiento(
        ResultadoReconocimiento(
            texto="pe cinco", texto_libre="pe cinco", confianza=0.45
        )
    )
    assert confianza_baja["orden"] is None
    assert confianza_baja["opciones"] == ["P5"]
    assert AVISO_SIN_IA in confianza_baja["motivo"]


# --- Pruebas de Vosk y rutas HTTP ---


def test_vocabulario_vosk_incluye_unk_y_palabras_foneticas() -> None:
    assert VOCABULARIO_VOSK[-1] == "[unk]"
    assert set(PALABRAS_FONETICAS.values()) == {
        chr(c) for c in range(ord("A"), ord("Z") + 1)
    }
    for palabra in PALABRAS_FONETICAS:
        assert palabra in VOCABULARIO_VOSK


def test_audio_excesivo_frecuencia_y_token(tmp_path: Path) -> None:
    cliente = _crear_cliente(
        tmp_path,
        reconocedor=lambda _pcm, _hz: ResultadoReconocimiento(
            texto="para", texto_libre="para"
        ),
    )
    assert cliente.post("/api/voz/estado").status_code == 403
    assert (
        cliente.post("/api/voz/interpretar", json={"texto": "para"}).status_code == 403
    )
    assert (
        cliente.post(
            f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
            headers=_cabeceras_validas(),
            content=bytes(MAX_BYTES_AUDIO + 2),
        ).status_code
        == 413
    )
    assert (
        cliente.post(
            "/api/voz/reconocer?hz=1000",
            headers=_cabeceras_validas(),
            content=AUDIO_PCM_CORTO,
        ).status_code
        == 400
    )


def test_sin_modelo_informa_y_no_rompe(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "no-existe")
    estado = cliente.post("/api/voz/estado", headers=_cabeceras_validas())
    assert estado.status_code == 200
    assert estado.json()["disponible"] is False
    reconocer = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert reconocer.status_code == 503


def test_modelo_real_vosk_silencio() -> None:
    if importlib.util.find_spec("vosk") is None or not CARPETA_MODELO_DEFECTO.is_dir():
        pytest.skip("vosk o modelo real no disponible")
    cliente = _crear_cliente(CARPETA_MODELO_DEFECTO)
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=bytes(FRECUENCIA_PRUEBA * 2),
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] is None
