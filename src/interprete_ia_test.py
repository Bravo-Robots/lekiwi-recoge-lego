"""Pruebas del intérprete de IA contra un servidor falso en este equipo."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

import interprete_ia
from interprete_ia import INSTRUCCIONES, ErrorInterprete, interpretar_con_ia

# --- Constantes ---

CLAVE = "clave-de-prueba"
PLAN_G11 = '{"pasos": [{"accion": "ir", "casilla": "g11"}], "motivo": ""}'


# --- Tipos ---


class _Atencion(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        servidor = self.server
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        recibido = (self.path, dict(self.headers), json.loads(cuerpo))
        servidor.recibidos.append(recibido)
        servidor.recibido = recibido
        codigo = servidor.codigos.pop(0) if servidor.codigos else servidor.codigo
        self.send_response(codigo)
        if codigo == 302:
            self.send_header("Location", "/otra")
        self.end_headers()
        if codigo == 200:
            for trozo in servidor.trozos or [servidor.cuerpo]:
                self.wfile.write(trozo)
                time.sleep(servidor.pausa)

    def log_message(self, *_: Any) -> None:
        pass


# --- Internas ---


@pytest.fixture
def servidor():
    falso = HTTPServer(("127.0.0.1", 0), _Atencion)
    falso.codigo, falso.codigos = 200, []
    falso.recibido, falso.recibidos = None, []
    falso.trozos, falso.pausa, falso.cuerpo = None, 0, b""
    hilo = threading.Thread(target=falso.serve_forever, daemon=True)
    hilo.start()
    yield falso
    falso.shutdown()
    falso.server_close()
    hilo.join()


def _conexion(servidor: Any) -> dict[str, str]:
    direccion = f"http://127.0.0.1:{servidor.server_port}/v1"
    return {"direccion": direccion, "clave": CLAVE, "modelo": "modelo"}


@pytest.fixture
def ollama(servidor, monkeypatch) -> dict[str, str]:
    puerto = f":{servidor.server_port}"
    monkeypatch.setattr(interprete_ia, "PUERTO_OLLAMA", puerto)
    return _conexion(servidor)


def _responder(servidor: Any, contenido: Any) -> None:
    respuesta = {"choices": [{"message": {"content": contenido}}]}
    servidor.cuerpo = json.dumps(respuesta).encode()


# --- Pruebas ---


def test_prompt_incluye_alfabeto_fonetico_y_criterio_deduccion() -> None:
    assert "gato once" in INSTRUCCIONES
    assert "10 cm" in INSTRUCCIONES
    assert "15°" in INSTRUCCIONES
    assert "ultimo_plan" in INSTRUCCIONES


def test_a_ollama_le_pide_sitio_para_las_instrucciones_y_que_no_razone(
    servidor, ollama
) -> None:
    servidor.cuerpo = json.dumps({"message": {"content": PLAN_G11}}).encode()
    resultado = interpretar_con_ia(ollama, "llévalo a la ge once")
    assert resultado["pasos"] == [{"accion": "ir", "casilla": "G11"}]
    ruta, _, carga = servidor.recibido
    assert ruta == "/api/chat"
    assert carga["think"] is False and carga["format"] == "json"
    assert carga["options"]["temperature"] == 0
    # Con menos de tres letras por ficha, y dejando sitio a la situación y la respuesta.
    assert carga["options"]["num_ctx"] > len(INSTRUCCIONES) / 3 + 2000


def test_despertar_no_llama_a_las_demas_ias(servidor) -> None:
    # «Ollama» viene marcado de fábrica: el tipo guardado no dice qué hay detrás.
    otra = _conexion(servidor) | {"tipo": "ollama"}
    interprete_ia.despertar_ia(otra)
    assert servidor.recibidos == []
    _responder(servidor, PLAN_G11)
    assert interpretar_con_ia(otra, "ve a G11")["accion"] == "plan"
    assert servidor.recibido[0] == "/v1/chat/completions"


def test_despertar_repite_sin_lo_que_el_modelo_rechaza_y_no_falla(
    servidor, ollama
) -> None:
    servidor.codigos = [400, 500]
    interprete_ia.despertar_ia(ollama)
    cargas = [recibido[2] for recibido in servidor.recibidos]
    assert ["think" in carga for carga in cargas] == [True, False]
    assert cargas[1]["messages"][0]["content"] == INSTRUCCIONES
    assert cargas[1]["options"]["num_predict"] == 1


def test_un_modelo_de_ollama_que_no_sabe_razonar_tambien_vale(servidor, ollama) -> None:
    servidor.codigos = [400, 200]
    servidor.cuerpo = json.dumps({"message": {"content": PLAN_G11}}).encode()
    assert interpretar_con_ia(ollama, "ve a G11")["accion"] == "plan"
    ajustes = servidor.recibido[2]
    assert "think" not in ajustes and ajustes["options"]["num_ctx"]


def test_envia_temperatura_cero_y_json_object(servidor) -> None:
    _responder(servidor, PLAN_G11)
    resultado = interpretar_con_ia(_conexion(servidor), "llévalo a la ge once")
    assert resultado == {
        "accion": "plan",
        "pasos": [{"accion": "ir", "casilla": "G11"}],
        "motivo": "",
    }
    ruta, cabeceras, cuerpo = servidor.recibido
    assert ruta == "/v1/chat/completions"
    assert cabeceras["Authorization"] == f"Bearer {CLAVE}"
    assert cuerpo["model"] == "modelo"
    assert cuerpo["temperature"] == 0
    assert cuerpo["response_format"] == {"type": "json_object"}
    assert "llévalo a la ge once" in cuerpo["messages"][1]["content"]


def test_envia_contexto_del_robot_cuando_se_proporciona(servidor) -> None:
    _responder(servidor, PLAN_G11)
    contexto = {
        "casilla": "J8",
        "rumbo": 90,
        "ultimo_plan": [{"accion": "mover", "hacia": "arriba", "cm": 20}],
    }
    resultado = interpretar_con_ia(_conexion(servidor), "un poco más", contexto)
    assert resultado["accion"] == "plan"
    _, _, cuerpo = servidor.recibido
    enviado = json.loads(cuerpo["messages"][1]["content"])
    assert enviado == {"frase": "un poco más", "contexto": contexto}


@pytest.mark.parametrize("codigo_rechazo", [400, 422])
def test_reintenta_sin_response_format_si_el_servidor_lo_rechaza(
    servidor, codigo_rechazo: int
) -> None:
    servidor.codigos = [codigo_rechazo, 200]
    _responder(servidor, PLAN_G11)
    resultado = interpretar_con_ia(_conexion(servidor), "ve a G11")
    assert resultado == {
        "accion": "plan",
        "pasos": [{"accion": "ir", "casilla": "G11"}],
        "motivo": "",
    }
    assert len(servidor.recibidos) == 2
    assert "response_format" in servidor.recibidos[0][2]
    assert "response_format" not in servidor.recibidos[1][2]


@pytest.mark.parametrize(
    ("contenido", "esperado"),
    [
        (
            '{"pasos": [{"accion": "orientar", "rumbo": 90}], "motivo": ""}',
            {
                "accion": "plan",
                "pasos": [{"accion": "orientar", "rumbo": 90}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "ir", "casilla": "h7", "sentido": "a la derecha", "giro": 90}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "ir", "casilla": "h7", "sentido": "derecha", "giro": "90°"}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "H7", "giro": -90}],
                "motivo": "",
            },
        ),
        (
            '{"accion": "ir", "casilla": "h7"}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "H7"}],
                "motivo": "",
            },
        ),
        (
            '[{"accion": "ir", "casilla": "G11"}, {"accion": "esperar", "segundos": "5"}, {"accion": "volver"}]',
            {
                "accion": "plan",
                "pasos": [
                    {"accion": "ir", "casilla": "G11"},
                    {"accion": "esperar", "segundos": 5},
                    {"accion": "volver"},
                ],
                "motivo": "",
            },
        ),
        (
            '{"accion": "deposito", "casilla": null}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "Depósito"}],
                "motivo": "",
            },
        ),
        (
            '{"accion": "girar", "sentido": "derecha", "grados": 90}',
            {
                "accion": "plan",
                "pasos": [{"accion": "girar", "grados": -90}],
                "motivo": "",
            },
        ),
        (
            '{"accion": "girar", "sentido": "izquierda", "grados": "cuarenta y cinco"}',
            {
                "accion": "plan",
                "pasos": [{"accion": "girar", "grados": 45}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "mover", "hacia": "adelante", "cm": "20"}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "mover", "hacia": "delante", "cm": 20}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "orientar", "rumbo": "ciento ochenta"}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "orientar", "rumbo": 180}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "orientar", "rumbo": 360}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "orientar", "rumbo": 0}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "orientar", "rumbo": -90}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "orientar", "rumbo": 270}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "girar", "sentido": "Izquierda", "grados": 90.0}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "girar", "grados": 90}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "ir", "casilla": "G 11"}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "G11"}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "ir", "casilla": "g-11", "giro": 0}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "G11"}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "ir", "casilla": "H7", "giro": "", "rumbo": null}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "H7"}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "ir", "casilla": "H7"}, {"accion": "parar"}]}',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "H7"}],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "girar", "sentido": "izquierda", "grados": 360}]}',
            {
                "accion": "plan",
                "pasos": [
                    {"accion": "girar", "grados": 180},
                    {"accion": "girar", "grados": 180},
                ],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "girar", "sentido": "derecha", "grados": 270}]}',
            {
                "accion": "plan",
                "pasos": [
                    {"accion": "girar", "grados": -180},
                    {"accion": "girar", "grados": -90},
                ],
                "motivo": "",
            },
        ),
        (
            '{"pasos": [{"accion": "girar", "sentido": "izquierda", "grados": 182}]}',
            {
                "accion": "plan",
                "pasos": [
                    {"accion": "girar", "grados": 177},
                    {"accion": "girar", "grados": 5},
                ],
                "motivo": "",
            },
        ),
        (
            '{"accion": "parar", "motivo": ""}',
            {"accion": "parar", "pasos": [], "motivo": ""},
        ),
        (
            '{"pasos": [{"accion": "parar"}]}',
            {"accion": "parar", "pasos": [], "motivo": ""},
        ),
        (
            f'<think>{{"accion": "parar"}}</think>```json\n{PLAN_G11}\n```',
            {
                "accion": "plan",
                "pasos": [{"accion": "ir", "casilla": "G11"}],
                "motivo": "",
            },
        ),
    ],
)
def test_normaliza_variaciones_del_modelo(
    servidor, contenido: str, esperado: dict[str, Any]
) -> None:
    _responder(servidor, contenido)
    assert interpretar_con_ia(_conexion(servidor), "frase") == esperado


def test_conserva_pregunta_o_motivo_de_la_ia_tal_cual(servidor) -> None:
    _responder(
        servidor,
        '{"pasos": [], "motivo": "¿A la derecha o a la izquierda?"}',
    )
    resultado = interpretar_con_ia(_conexion(servidor), "gira 90 grados")
    assert resultado == {
        "accion": "ninguna",
        "pasos": [],
        "motivo": "¿A la derecha o a la izquierda?",
    }


def test_plan_invalido_muestra_motivo_de_validar_plan(servidor) -> None:
    _responder(
        servidor,
        '{"pasos": [{"accion": "mover", "hacia": "delante", "cm": 300}]}',
    )
    resultado = interpretar_con_ia(_conexion(servidor), "avanza 3 metros")
    assert resultado["accion"] == "ninguna"
    assert resultado["motivo"].startswith("La IA propone algo que no se puede hacer:")
    assert "entre 5 y 100" in resultado["motivo"]


@pytest.mark.parametrize(
    "contenido",
    [
        '{"pasos": [], "motivo": "Habla en pasado."}',
        '{"accion": "ninguna", "motivo": "Es una pregunta."}',
        '{"pasos": [{"accion": "ir", "casilla": "Depósito", "giro": -90}]}',
        '{"pasos": [{"accion": "ir", "casilla": "G0"}]}',
        '{"pasos": [{"accion": "ir", "casilla": "G11 y H3"}]}',
        '{"pasos": [{"accion": "girar", "sentido": "derecha", "grados": -90}]}',
        '{"pasos": [{"accion": "girar", "grados": 90}]}',
        '{"pasos": [{"accion": "girar", "grados": -90}]}',
        '{"pasos": [{"accion": "girar", "sentido": ["derecha"], "grados": 90}]}',
        '{"pasos": [{"accion": "ir", "casilla": "H7", "giro": 90}]}',
        '{"pasos": [{"accion": "ir", "casilla": "H7", "sentido": "derecha"}]}',
        '{"pasos": [{"accion": "girar", "sentido": "derecha", "grados": true}]}',
        '{"pasos": [{"accion": "girar", "sentido": "derecha", "grados": 90.5}]}',
        '{"pasos": [{"accion": "girar", "sentido": "derecha", "grados": "90; para"}]}',
        '{"pasos": [{"accion": "girar", "sentido": "derecha", "grados": 1900}]}',
        '{"pasos": [{"accion": "mover", "hacia": "derecha", "cm": 3}]}',
        '{"pasos": [{"accion": "mover", "hacia": "derecha del robot", "cm": 30}]}',
        '{"pasos": [{"accion": "mover", "hacia": "atrás de la pantalla", "cm": 30}]}',
        '{"pasos": [{"accion": "mover", "cm": 30}]}',
        '{"pasos": [{"accion": {"mover": 30}}]}',
        '{"pasos": [{"accion": "acercarse", "lado": "izquierda", "cual": "lejana"}]}',
        '{"pasos": [{"accion": "parar"}, {"accion": "ir", "casilla": "G11"}]}',
        '{"accion": "parar", "casilla": "G11"}',
        '{"accion": "ninguna", "accion": "ir", "casilla": "G11"}',
        f'{PLAN_G11} {{"accion": "parar"}}',
        '{"pasos": [{"accion": "volar"}]}',
        "Claro, voy a G11",
        f"<think>{PLAN_G11}</think>No debo moverlo.",
        f"<think>Quizá {PLAN_G11}",
        None,
    ],
)
def test_rechaza_respuestas_invalidas_o_vacias(servidor, contenido: Any) -> None:
    _responder(servidor, contenido)
    resultado = interpretar_con_ia(_conexion(servidor), "frase")
    assert resultado["accion"] == "ninguna"
    assert resultado["pasos"] == []
    assert resultado["motivo"] != ""


@pytest.mark.parametrize(
    ("codigo", "cuerpo", "motivo"),
    [
        (401, b"", "clave"),
        (429, b"", "cuota"),
        (500, CLAVE.encode(), "500"),
        (302, b"", "302"),
        (200, b"<html>", "compatible"),
        (200, b"[]", "compatible"),
    ],
)
def test_errores_claros_y_sin_la_clave(
    servidor, codigo: int, cuerpo: bytes, motivo: str
) -> None:
    servidor.codigo, servidor.cuerpo = codigo, cuerpo
    with pytest.raises(ErrorInterprete, match=motivo) as fallo:
        interpretar_con_ia(_conexion(servidor), "frase")
    assert CLAVE not in str(fallo.value)


def test_limita_el_tamano(servidor, monkeypatch) -> None:
    _responder(servidor, PLAN_G11)
    monkeypatch.setattr(interprete_ia, "BYTES_MAXIMOS", 5)
    with pytest.raises(ErrorInterprete, match="grande"):
        interpretar_con_ia(_conexion(servidor), "frase")


def test_limita_el_tiempo_aunque_siga_enviando(servidor, monkeypatch) -> None:
    servidor.trozos, servidor.pausa = [b" " * 8192] * 8, 0.1
    monkeypatch.setattr(interprete_ia, "PLAZO_TOTAL_S", 0.3)
    inicio = time.monotonic()
    with pytest.raises(ErrorInterprete, match="tardado"):
        interpretar_con_ia(_conexion(servidor), "frase")
    assert time.monotonic() - inicio < 0.7


def test_barra_final_y_sin_clave(servidor) -> None:
    _responder(servidor, PLAN_G11)
    conexion = _conexion(servidor)
    interpretar_con_ia(
        {**conexion, "direccion": conexion["direccion"] + "/", "clave": ""}, "a"
    )
    ruta, cabeceras, _ = servidor.recibido
    assert ruta == "/v1/chat/completions"
    assert "Authorization" not in cabeceras


def test_clave_con_salto_de_linea_no_se_filtra(servidor) -> None:
    conexion = {**_conexion(servidor), "clave": CLAVE + "\n"}
    with pytest.raises(ErrorInterprete) as fallo:
        interpretar_con_ia(conexion, "frase")
    assert CLAVE not in str(fallo.value)
    assert fallo.value.__cause__ is None and fallo.value.__suppress_context__


def test_no_llama_sin_frase_util_ni_modelo(servidor) -> None:
    conexion = _conexion(servidor)
    assert interpretar_con_ia(conexion, "  ")["accion"] == "ninguna"
    larga = "a" * (interprete_ia.LONGITUD_MAXIMA_FRASE + 1)
    assert interpretar_con_ia(conexion, larga)["accion"] == "ninguna"
    with pytest.raises(ErrorInterprete, match="modelo"):
        interpretar_con_ia({**conexion, "modelo": ""}, "ve a G11")
    with pytest.raises(ErrorInterprete, match="Elige"):
        interpretar_con_ia({"modelo": "modelo"}, "ve a G11")
    assert servidor.recibido is None


def test_ia_apagada(servidor) -> None:
    conexion = {**_conexion(servidor), "direccion": "http://127.0.0.1:1/v1"}
    with pytest.raises(ErrorInterprete, match="No se ha podido"):
        interpretar_con_ia(conexion, "ve a G11")


# --- Pruebas de piezas, malla y segunda oportunidad ---

MALLA = {"primera": "A1", "ultima": "M13"}
PLAN_J15 = '{"pasos": [{"accion": "ir", "casilla": "J15"}]}'
PLAN_PIEZA = '{"pasos": [{"accion": "acercarse", "cual": "lejana", "color": "morado"}]}'


def _respuesta_bytes(contenido: str) -> bytes:
    return json.dumps({"choices": [{"message": {"content": contenido}}]}).encode()


def test_prompt_explica_piezas_y_contexto_nuevo() -> None:
    for texto in ("acercarse", "respecto", "piezas", "malla", "NUNCA una casilla"):
        assert texto in INSTRUCCIONES


@pytest.mark.parametrize(
    ("paso", "esperado"),
    [
        (
            {
                "accion": "acercarse",
                "cual": "Más lejana",
                "color": "Morada",
                "tamano": "4 x 2",
                "respecto": "robot",
            },
            {
                "accion": "acercarse",
                "cual": "lejana",
                "color": "morado",
                "tamano": "2x4",
            },
        ),
        (
            {
                "accion": "mirar",
                "cual": "",
                "color": "azules",
                "tamano": "",
                "respecto": "c 4",
            },
            {"accion": "mirar", "cual": "cercana", "color": "azul", "respecto": "C4"},
        ),
        (
            {
                "accion": "acercarse",
                "color": "blancas",
                "respecto": "",
                "tamano": "4x2",
            },
            {
                "accion": "acercarse",
                "cual": "cercana",
                "color": "blanco",
                "tamano": "2x4",
            },
        ),
    ],
)
def test_normaliza_campos_de_pieza(
    servidor, paso: dict[str, Any], esperado: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "ve a la pieza")
    assert resultado == {"accion": "plan", "pasos": [esperado], "motivo": ""}


@pytest.mark.parametrize(
    ("dicha", "esperada"),
    [
        ("derecha", "derecha"),
        ("Arriba a la derecha", "arriba derecha"),
        ("derecha-arriba", "arriba derecha"),
        ("inferior izquierda", "abajo izquierda"),
        ("hacia atrás", "atras"),
        ("Adelante", "delante"),
        ("a tu izquierda", "tu izquierda"),
        ("derecha de la pantalla", "derecha"),
    ],
)
def test_la_direccion_va_en_palabras_y_sin_signos(
    servidor, dicha: str, esperada: str
) -> None:
    paso = {"accion": "mover", "hacia": dicha, "cm": 30}
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "tres bloques")
    assert resultado["pasos"] == [{"accion": "mover", "hacia": esperada, "cm": 30}]


def test_elige_pieza_y_rumbo_por_el_lado_de_la_pantalla(servidor) -> None:
    pasos = [
        {
            "accion": "acercarse",
            "color": "morada",
            "lado": "arriba a la derecha",
            "cual": "cercana",
            "respecto": "",
        },
        {"accion": "orientar", "hacia": "Arriba", "rumbo": None},
    ]
    _responder(servidor, json.dumps({"pasos": pasos}))
    assert interpretar_con_ia(_conexion(servidor), "frase")["pasos"] == [
        {"accion": "acercarse", "lado": "arriba derecha", "color": "morado"},
        {"accion": "orientar", "hacia": "arriba"},
    ]


def test_la_ia_recibe_el_ultimo_giro_en_palabras(servidor) -> None:
    _responder(servidor, PLAN_G11)
    plan = [
        {"accion": "girar", "grados": -45},
        {"accion": "ir", "casilla": "H7", "giro": 90},
        {"accion": "volver"},
    ]
    interpretar_con_ia(_conexion(servidor), "al revés", {"ultimo_plan": plan})
    enviado = json.loads(servidor.recibido[2]["messages"][1]["content"])
    assert enviado["contexto"]["ultimo_plan"] == [
        {"accion": "girar", "grados": 45, "sentido": "derecha"},
        {"accion": "ir", "casilla": "H7", "giro": 90, "sentido": "izquierda"},
        {"accion": "volver"},
    ]
    assert plan[0] == {"accion": "girar", "grados": -45}


def test_casilla_fuera_de_malla_repregunta_y_acepta_la_correccion(servidor) -> None:
    servidor.trozos = None
    respuestas = [_respuesta_bytes(PLAN_J15), _respuesta_bytes(PLAN_PIEZA)]

    class _Varias(_Atencion):
        def do_POST(self) -> None:
            self.server.cuerpo = respuestas.pop(0)
            super().do_POST()

    servidor.RequestHandlerClass = _Varias
    contexto = {"casilla": "G4", "rumbo": 90, "malla": MALLA}
    resultado = interpretar_con_ia(
        _conexion(servidor), "ve a la morada más lejana", contexto
    )
    assert resultado["pasos"] == [
        {"accion": "acercarse", "cual": "lejana", "color": "morado"}
    ]
    mensajes = servidor.recibidos[1][2]["messages"]
    assert mensajes[2] == {"role": "assistant", "content": PLAN_J15}
    assert (
        "La casilla J15 no existe: la malla va de A1 a M13." in mensajes[3]["content"]
    )


def test_si_vuelve_a_fallar_el_motivo_es_el_error(servidor) -> None:
    _responder(servidor, PLAN_J15)
    resultado = interpretar_con_ia(_conexion(servidor), "ve a J15", {"malla": MALLA})
    assert len(servidor.recibidos) == 2
    assert resultado["accion"] == "ninguna"
    assert resultado["motivo"].endswith(
        "La casilla J15 no existe: la malla va de A1 a M13."
    )


def test_no_repregunta_si_ya_han_pasado_4_segundos(servidor, monkeypatch) -> None:
    _responder(servidor, PLAN_J15)
    original = interprete_ia._preguntar
    reloj_real = time.monotonic
    retraso = [0.0]

    def _preguntar_lento(conexion: Any, mensajes: Any, limite: float) -> bytes:
        cuerpo = original(conexion, mensajes, limite)
        retraso[0] = interprete_ia.MARGEN_PARA_REPREGUNTAR_S
        return cuerpo

    monkeypatch.setattr(interprete_ia, "_preguntar", _preguntar_lento)
    monkeypatch.setattr(
        interprete_ia.time, "monotonic", lambda: reloj_real() + retraso[0]
    )
    resultado = interpretar_con_ia(_conexion(servidor), "ve a J15", {"malla": MALLA})
    assert len(servidor.recibidos) == 1
    assert "J15" in resultado["motivo"]


def test_la_repregunta_no_pasa_de_9_segundos(servidor, monkeypatch) -> None:
    _responder(servidor, PLAN_J15)
    plazos: list[float] = []
    original = interprete_ia._preguntar

    def _registrar(conexion: Any, mensajes: Any, limite: float) -> bytes:
        plazos.append(limite - inicio)
        return original(conexion, mensajes, limite)

    monkeypatch.setattr(interprete_ia, "_preguntar", _registrar)
    inicio = time.monotonic()
    interpretar_con_ia(_conexion(servidor), "ve a J15", {"malla": MALLA})
    assert len(plazos) == 2
    plazo_segunda = plazos[1] - plazos[0] + interprete_ia.PLAZO_TOTAL_S
    assert plazo_segunda == pytest.approx(interprete_ia.PLAZO_CON_REPREGUNTA_S)


def test_prompt_explica_geometria_y_contexto_completo() -> None:
    for texto in (
        "velocidad_cm_s",
        "inicio",
        "ultimo_mensaje",
        "10 cm",
        "rumbo 0",
        "rumbo 90",
    ):
        assert texto in INSTRUCCIONES
    assert "solo si lo nombran" in INSTRUCCIONES


@pytest.mark.parametrize(
    ("paso", "esperado"),
    [
        (
            {
                "accion": "acercarse",
                "cual": None,
                "color": "morado",
                "tamano": None,
                "respecto": None,
            },
            {"accion": "acercarse", "cual": "cercana", "color": "morado"},
        ),
        (
            {"accion": "mirar", "casilla": None, "color": "azul"},
            {"accion": "mirar", "cual": "cercana", "color": "azul"},
        ),
        (
            {
                "accion": "mirar",
                "casilla": "H7",
                "cual": None,
                "color": None,
                "tamano": "",
                "respecto": " ",
            },
            {"accion": "mirar", "casilla": "H7"},
        ),
    ],
)
def test_null_o_vacio_en_pasos_de_pieza_equivale_a_ausente(
    servidor, paso: dict[str, Any], esperado: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase")
    assert resultado == {"accion": "plan", "pasos": [esperado], "motivo": ""}


# --- Pruebas de recoger y depositar ---


def test_prompt_incluye_recoger_y_depositar_y_quita_no_sabe() -> None:
    for texto in (
        '"accion":"recoger"',
        '"accion":"depositar"',
        "cuantas",
        "depositar",
        "puede_agarrar=false",
        "puede_agarrar=true",
        "mitad de la malla",
    ):
        assert texto in INSTRUCCIONES
    assert "todavía no sabe" not in INSTRUCCIONES.lower()
    assert "todavía no sé recoger" not in INSTRUCCIONES.lower()


@pytest.mark.parametrize(
    ("paso", "esperado"),
    [
        (
            {
                "accion": "recoger",
                "cuantas": "Todas",
                "depositar": "true",
                "color": "moradas",
                "tamano": None,
                "respecto": "",
            },
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "color": "morado",
            },
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "dos",
                "color": "verdes",
                "lado": "a la izquierda",
                "cual": "cercana",
            },
            {
                "accion": "recoger",
                "cuantas": 2,
                "depositar": True,
                "lado": "izquierda",
                "color": "verde",
            },
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "1",
                "depositar": "false",
                "color": "blanca",
            },
            {
                "accion": "recoger",
                "cuantas": 1,
                "depositar": False,
                "cual": "cercana",
                "color": "blanco",
            },
        ),
        (
            {"accion": "recoger", "cuantas": "", "depositar": None},
            {
                "accion": "recoger",
                "cuantas": 1,
                "depositar": True,
                "cual": "cercana",
            },
        ),
        (
            {"accion": "depositar", "casilla": None},
            {"accion": "depositar"},
        ),
    ],
)
def test_normaliza_pasos_de_recoger_y_depositar(
    servidor, paso: dict[str, Any], esperado: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "recoge las piezas")
    assert resultado == {"accion": "plan", "pasos": [esperado], "motivo": ""}


@pytest.mark.parametrize(
    "paso",
    [
        {"accion": "recoger", "cuantas": 2, "depositar": False},
        {"accion": "recoger", "cuantas": "todas", "depositar": False},
        {"accion": "recoger", "cuantas": 25},
        {"accion": "depositar", "casilla": "Depósito"},
    ],
)
def test_rechaza_recoger_y_depositar_invalidos_del_modelo(
    servidor, paso: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase")
    assert resultado["accion"] == "ninguna"
    assert resultado["pasos"] == []
    assert resultado["motivo"].startswith("La IA propone algo que no se puede hacer:")


ACERCARSE_Y_DEPOSITAR = [
    {"accion": "acercarse", "numero": 7, "color": "morado"},
    {"accion": "depositar"},
]
RECOGER_Y_DEJAR = {
    "accion": "recoger",
    "cuantas": 1,
    "depositar": True,
    "numero": 7,
    "color": "morado",
}


def test_depositar_sin_haber_cogido_se_vuelve_a_preguntar(servidor) -> None:
    planes = [ACERCARSE_Y_DEPOSITAR, [RECOGER_Y_DEJAR]]

    class _Varias(_Atencion):
        def do_POST(self) -> None:
            _responder(self.server, json.dumps({"pasos": planes.pop(0)}))
            super().do_POST()

    servidor.RequestHandlerClass = _Varias
    resultado = interpretar_con_ia(
        _conexion(servidor), "ve a por la 7 y deposítala", {"lleva_pieza": False}
    )
    assert resultado["pasos"] == [RECOGER_Y_DEJAR]
    assert "recoger" in servidor.recibidos[1][2]["messages"][3]["content"]


def test_si_el_numero_no_es_de_ese_color_se_lo_dice_a_la_ia(servidor) -> None:
    piezas = [
        {"numero": 7, "pieza": "2x4 morado", "casilla": "L12"},
        {"numero": 17, "pieza": "2x6 amarillo", "casilla": "B8"},
    ]
    planes = [
        [{"accion": "recoger", "numero": numero, "color": "amarillo"}]
        for numero in (7, 17)
    ]

    class _Varias(_Atencion):
        def do_POST(self) -> None:
            _responder(self.server, json.dumps({"pasos": planes.pop(0)}))
            super().do_POST()

    servidor.RequestHandlerClass = _Varias
    resultado = interpretar_con_ia(
        _conexion(servidor), "recoge la amarilla siete", {"piezas": piezas}
    )
    assert [paso["numero"] for paso in resultado["pasos"]] == [17]
    correccion = servidor.recibidos[1][2]["messages"][3]["content"]
    assert "La pieza 7 es 2x4 morado" in correccion


@pytest.mark.parametrize("antes", [RECOGER_Y_DEJAR, {"accion": "depositar"}])
def test_tras_dejar_una_pieza_la_pinza_va_vacia(servidor, antes) -> None:
    pasos = [antes, *ACERCARSE_Y_DEPOSITAR]
    _responder(servidor, json.dumps({"pasos": pasos}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase", {"lleva_pieza": True})
    assert resultado["accion"] == "ninguna" and "recoger" in resultado["motivo"]


@pytest.mark.parametrize("contexto", [None, {"lleva_pieza": True}])
def test_con_pieza_en_la_pinza_puede_acercarse_y_depositar(servidor, contexto) -> None:
    _responder(servidor, json.dumps({"pasos": ACERCARSE_Y_DEPOSITAR}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase", contexto)
    assert resultado["pasos"] == ACERCARSE_Y_DEPOSITAR


@pytest.mark.parametrize("depositar", [True, False])
def test_solo_sobra_depositar_si_recoger_ya_dejo_la_pieza(servidor, depositar) -> None:
    recoger = RECOGER_Y_DEJAR | {"depositar": depositar}
    pasos = [recoger, {"accion": "depositar"}]
    _responder(servidor, json.dumps({"pasos": pasos}))
    resultado = interpretar_con_ia(
        _conexion(servidor), "coge la 7 y deposítala", {"lleva_pieza": False}
    )
    assert resultado["pasos"] == ([recoger] if depositar else pasos)


# --- Pruebas de números de pieza y puntos cardinales ---


def test_prompt_incluye_numeros_cardinales_y_ve_a_coger() -> None:
    for texto in (
        "ve a por la pieza 1",
        "la naranja 1",
        "recoge la 4",
        "mira a la 3",
        "muévete dos casillas al norte",
        "gira hacia el sureste",
        "ve a la pieza que está más al este",
        "ve a por la verde 5 y después déjala en la caja",
        "lleva_pieza=true",
        "norte",
        "sureste",
        '{"accion":"recoger","cuantas":1,"depositar":false,"color":"verde","cual":"cercana"}',
        '{"accion":"acercarse","cual":"cercana","color":"blanco"}',
    ):
        assert texto in INSTRUCCIONES


@pytest.mark.parametrize(
    ("paso", "esperado"),
    [
        (
            {"accion": "acercarse", "numero": "1"},
            {"accion": "acercarse", "numero": 1},
        ),
        (
            {"accion": "acercarse", "numero": "uno", "color": "naranjas"},
            {"accion": "acercarse", "numero": 1, "color": "naranja"},
        ),
        (
            {"accion": "mirar", "numero": 3.0, "casilla": None},
            {"accion": "mirar", "numero": 3},
        ),
        (
            {"accion": "recoger", "numero": "4"},
            {"accion": "recoger", "cuantas": 1, "depositar": True, "numero": 4},
        ),
        (
            {"accion": "recoger", "numero": 23, "color": "azul", "cual": "cercana"},
            {
                "accion": "recoger",
                "cuantas": 1,
                "depositar": True,
                "numero": 23,
                "color": "azul",
            },
        ),
        (
            {"accion": "acercarse", "numero": 1, "respecto": "el robot"},
            {"accion": "acercarse", "numero": 1},
        ),
        (
            {"accion": "acercarse", "numero": 1, "cual": "cercana", "respecto": "C4"},
            {"accion": "acercarse", "numero": 1},
        ),
        (
            {"accion": "mover", "hacia": "al norte", "cm": 20},
            {"accion": "mover", "hacia": "norte", "cm": 20},
        ),
        (
            {"accion": "mover", "hacia": "hacia el Sudeste", "cm": 30},
            {"accion": "mover", "hacia": "sureste", "cm": 30},
        ),
        (
            {"accion": "mover", "hacia": "nor-oeste", "cm": 15},
            {"accion": "mover", "hacia": "noroeste", "cm": 15},
        ),
        (
            {"accion": "orientar", "hacia": "sur este"},
            {"accion": "orientar", "hacia": "sureste"},
        ),
        (
            {"accion": "orientar", "hacia": "SE"},
            {"accion": "orientar", "hacia": "sureste"},
        ),
        (
            {"accion": "acercarse", "lado": "del este", "cual": "cercana"},
            {"accion": "acercarse", "lado": "este"},
        ),
        (
            {"accion": "recoger", "lado": "Nordeste", "color": "azules"},
            {
                "accion": "recoger",
                "cuantas": 1,
                "depositar": True,
                "lado": "noreste",
                "color": "azul",
            },
        ),
    ],
)
def test_normaliza_numeros_de_pieza_y_cardinales(
    servidor, paso: dict[str, Any], esperado: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase")
    assert resultado == {"accion": "plan", "pasos": [esperado], "motivo": ""}


@pytest.mark.parametrize(
    "paso",
    [
        {"accion": "acercarse", "numero": 0},
        {"accion": "acercarse", "numero": True},
        {"accion": "acercarse", "numero": ""},
        {"accion": "acercarse", "numero": None},
        {"accion": "recoger", "numero": ""},
        {"accion": "recoger", "numero": None},
        {"accion": "acercarse", "numero": "", "cual": "cercana"},
        {"accion": "acercarse", "numero": 1, "cual": "lejana"},
        {"accion": "acercarse", "numero": 1, "cual": "lejana", "respecto": "C4"},
        {"accion": "acercarse", "numero": 1, "lado": "este"},
        {"accion": "acercarse", "numero": "-uno"},
        {"accion": "acercarse", "numero": "4°"},
        {"accion": "recoger", "numero": "4º"},
        {"accion": "recoger", "numero": 4, "cuantas": 2},
        {"accion": "mover", "hacia": "norte sur", "cm": 20},
        {"accion": "mover", "hacia": "norte de la pantalla", "cm": 20},
        {"accion": "mover", "hacia": "al norte de la pantalla", "cm": 20},
        {"accion": "orientar", "hacia": "sureste de la pantalla"},
        {"accion": "acercarse", "lado": "este de la pantalla"},
        {"accion": "mover", "hacia": "norte", "cm": "9" * 350},
        {"accion": "girar", "sentido": "derecha", "grados": "9" * 350},
    ],
)
def test_rechaza_numeros_y_cardinales_invalidos_del_modelo(
    servidor, paso: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase")
    assert resultado["accion"] == "ninguna"
    assert resultado["pasos"] == []
    assert resultado["motivo"].startswith("La IA propone algo que no se puede hacer:")


# --- Pruebas de exclusiones en recoger ---


def test_prompt_describe_excepto_y_quita_rechazo_antiguo() -> None:
    for texto in (
        "excepto",
        "Cada elemento excluye por separado",
        "todas menos la blanca",
        "limpia todo excepto la 5",
        "las moradas no, el resto sí",
        "recoge las azules menos la grande",
    ):
        assert texto in INSTRUCCIONES
    assert "Exclusiones que el esquema no expresa" not in INSTRUCCIONES
    assert "No puedo excluir un color" not in INSTRUCCIONES


@pytest.mark.parametrize(
    ("paso", "esperado"),
    [
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": ["blancas"]},
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": ["blanco"],
            },
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": "blancas"},
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": ["blanco"],
            },
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": "5"},
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": [5],
            },
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": 5},
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "excepto": [5],
            },
        ),
        (
            {
                "accion": "recoger",
                "cuantas": "todas",
                "color": "azules",
                "excepto": ["6 x 2", "cinco", "Blancas", "blanco", 5.0],
            },
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
                "color": "azul",
                "excepto": ["2x6", 5, "blanco"],
            },
        ),
        (
            {"accion": "recoger", "cuantas": "todas", "excepto": None},
            {
                "accion": "recoger",
                "cuantas": "todas",
                "depositar": True,
                "cual": "cercana",
            },
        ),
    ],
)
def test_normaliza_excepto_del_modelo(
    servidor, paso: dict[str, Any], esperado: dict[str, Any]
) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "recoge todas menos la blanca")
    assert resultado == {"accion": "plan", "pasos": [esperado], "motivo": ""}


@pytest.mark.parametrize(
    "paso",
    [
        {"accion": "recoger", "cuantas": "todas", "excepto": []},
        {"accion": "recoger", "cuantas": "todas", "excepto": ""},
        {"accion": "recoger", "cuantas": "todas", "excepto": [0]},
        {"accion": "recoger", "cuantas": "todas", "excepto": [True]},
        {"accion": "recoger", "cuantas": "todas", "excepto": ["rojo"]},
        {"accion": "recoger", "numero": 5, "excepto": ["blanco"]},
        {"accion": "acercarse", "excepto": ["blanco"]},
    ],
)
def test_rechaza_excepto_invalido_del_modelo(servidor, paso: dict[str, Any]) -> None:
    _responder(servidor, json.dumps({"pasos": [paso]}))
    resultado = interpretar_con_ia(_conexion(servidor), "frase")
    assert resultado["accion"] == "ninguna"
    assert resultado["pasos"] == []
    assert resultado["motivo"].startswith("La IA propone algo que no se puede hacer:")


def test_contradiccion_en_excepto_pasa_por_repregunta(servidor) -> None:
    contradictorio = {
        "accion": "recoger",
        "cuantas": "todas",
        "color": "blanco",
        "excepto": ["blanco"],
    }
    corregido = {
        "accion": "recoger",
        "cuantas": "todas",
        "depositar": True,
        "cual": "cercana",
        "excepto": ["blanco"],
    }
    planes = [[contradictorio], [corregido]]

    class _Varias(_Atencion):
        def do_POST(self) -> None:
            _responder(self.server, json.dumps({"pasos": planes.pop(0)}))
            super().do_POST()

    servidor.RequestHandlerClass = _Varias
    resultado = interpretar_con_ia(
        _conexion(servidor), "recoge todas menos la blanca y depositalas"
    )
    assert resultado == {"accion": "plan", "pasos": [corregido], "motivo": ""}
    correccion = servidor.recibidos[1][2]["messages"][3]["content"]
    assert "Contradicción" in correccion
    assert "blanco" in correccion
