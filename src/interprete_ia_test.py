"""Pruebas del intérprete contra un servidor falso en este equipo."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import interprete_ia
from interprete_ia import ErrorInterprete, interpretar_con_ia

# --- Constantes ---

CLAVE = "clave-de-prueba"
IR_G11 = '{"accion": "ir", "casilla": "g11", "motivo": ""}'


# --- Tipos ---


class _Atencion(BaseHTTPRequestHandler):
    def do_POST(self):
        servidor = self.server
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        servidor.recibido = self.path, dict(self.headers), json.loads(cuerpo)
        self.send_response(servidor.codigo)
        if servidor.codigo == 302:
            self.send_header("Location", "/otra")
        self.end_headers()
        for trozo in servidor.trozos or [servidor.cuerpo]:
            self.wfile.write(trozo)
            time.sleep(servidor.pausa)

    def log_message(self, *_):
        pass


# --- Internas ---


@pytest.fixture
def servidor():
    falso = HTTPServer(("127.0.0.1", 0), _Atencion)
    falso.codigo, falso.recibido = 200, None
    falso.trozos, falso.pausa = None, 0
    hilo = threading.Thread(target=falso.serve_forever, daemon=True)
    hilo.start()
    yield falso
    falso.shutdown()
    falso.server_close()
    hilo.join()


def _conexion(servidor):
    direccion = f"http://127.0.0.1:{servidor.server_port}/v1"
    return {"direccion": direccion, "clave": CLAVE, "modelo": "modelo"}


def _responder(servidor, contenido):
    respuesta = {"choices": [{"message": {"content": contenido}}]}
    servidor.cuerpo = json.dumps(respuesta).encode()


# --- Pruebas ---


def test_envia_la_frase_y_devuelve_la_casilla(servidor):
    _responder(servidor, IR_G11)
    orden = interpretar_con_ia(_conexion(servidor), "llévalo a la ge once")
    assert orden == {"accion": "ir", "casilla": "G11", "motivo": ""}
    ruta, cabeceras, cuerpo = servidor.recibido
    assert ruta == "/v1/chat/completions"
    assert cabeceras["Authorization"] == f"Bearer {CLAVE}"
    assert cuerpo["model"] == "modelo"
    assert "llévalo a la ge once" in cuerpo["messages"][1]["content"]


@pytest.mark.parametrize(
    "contenido, accion, casilla",
    [
        ('{"accion": "deposito", "casilla": null}', "deposito", None),
        (
            '{"accion": "deposito", "casilla": "", "grados": 0, "sentido": ""}',
            "deposito",
            None,
        ),
        (
            '{"accion": "deposito", "motivo": "El usuario pide ir al depósito"}',
            "deposito",
            None,
        ),
        (
            '{"accion": "parar", "casilla": "", "grados": 0, "sentido": ""}',
            "parar",
            None,
        ),
        (
            '{"accion": "ir", "casilla": "G11", "grados": 0, "sentido": "", "motivo": "Ir a G11"}',
            "ir",
            "G11",
        ),
        (f'<think>{{"accion": "parar"}}</think>```json\n{IR_G11}\n```', "ir", "G11"),
        ('{"accion": "deposito", "casilla": "L7"}', "ninguna", None),
        ('{"accion": "deposito", "casilla": "G11"}', "ninguna", None),
        ('{"accion": "parar", "casilla": "G11"}', "ninguna", None),
        ('{"accion": "ir", "casilla": null}', "ninguna", None),
        ('{"accion": "ir", "casilla": "G0"}', "ninguna", None),
        ('{"accion": "ir", "casilla": "G11 y H3"}', "ninguna", None),
        ('{"accion": "ir", "casilla": 11}', "ninguna", None),
        ('[{"accion": "ir", "casilla": "G11"}]', "ninguna", None),
        (
            '{"accion": "ninguna", "ejemplo": {"accion": "ir", "casilla": "G11"}',
            "ninguna",
            None,
        ),
        (
            '{"accion": "ninguna", "accion": "girar", "grados": 90, "sentido": "derecha"}',
            "ninguna",
            None,
        ),
        (f'{IR_G11} {{"accion": "parar"}}', "ninguna", None),
        ('{"accion": ["ir"], "casilla": "G11"}', "ninguna", None),
        ('{"accion": "volar"}', "ninguna", None),
        ("Claro, voy a G11", "ninguna", None),
        (f"<think>{IR_G11}</think>No debo moverlo.", "ninguna", None),
        (f"<think>Quizá {IR_G11}", "ninguna", None),
        (None, "ninguna", None),
    ],
)
def test_solo_acepta_ordenes_validas(servidor, contenido, accion, casilla):
    _responder(servidor, contenido)
    orden = interpretar_con_ia(_conexion(servidor), "frase")
    assert (orden["accion"], orden["casilla"]) == (accion, casilla)
    assert "grados" not in orden
    assert bool(orden["motivo"]) == (accion == "ninguna")


@pytest.mark.parametrize(
    "contenido, grados",
    [
        ('{"accion": "girar", "sentido": "derecha", "grados": 90, "motivo": ""}', -90),
        ('{"accion": "girar", "sentido": "izquierda", "grados": 45}', 45),
        ('{"accion": "girar", "sentido": "Derecha", "grados": 5}', -5),
        ('{"accion": "girar", "sentido": "Izquierda", "grados": 180}', 180),
        (
            '{"accion": "girar", "sentido": "derecha", "grados": 90, "casilla": "", "motivo": "Giro a la derecha"}',
            -90,
        ),
        (
            '{"accion": "girar", "sentido": "izquierda", "grados": 45, "casilla": 0}',
            45,
        ),
        (
            '<think>{"accion": "girar", "sentido": "izquierda", "grados": 10}</think>'
            + '{"accion": "girar", "sentido": "derecha", "grados": 90, "motivo": ""}',
            -90,
        ),
    ],
)
def test_acepta_giro_valido_y_asigna_signo(servidor, contenido, grados):
    _responder(servidor, contenido)
    orden = interpretar_con_ia(_conexion(servidor), "gira el robot")
    assert orden == {
        "accion": "girar",
        "casilla": None,
        "grados": grados,
        "motivo": "",
    }


@pytest.mark.parametrize(
    "contenido",
    [
        '{"accion": "girar", "sentido": "derecha", "grados": true}',
        '{"accion": "girar", "sentido": "izquierda", "grados": false}',
        '{"accion": "girar", "sentido": "derecha", "grados": 4}',
        '{"accion": "girar", "sentido": "derecha", "grados": 181}',
        '{"accion": "girar", "sentido": "derecha", "grados": 0}',
        '{"accion": "girar", "sentido": "derecha", "grados": -90}',
        '{"accion": "girar", "sentido": "derecha", "grados": 90.0}',
        '{"accion": "girar", "sentido": "derecha", "grados": "90"}',
        '{"accion": "girar", "sentido": "derecha", "grados": null}',
        '{"accion": "girar", "sentido": null, "grados": 90}',
        '{"accion": "girar", "sentido": "", "grados": 90}',
        '{"accion": "girar", "sentido": "arriba", "grados": 90}',
        '{"accion": "girar", "grados": -90}',
        '{"accion": "girar", "grados": 90}',
        '{"accion": "girar", "sentido": "derecha", "grados": 90, "casilla": "G11"}',
        '{"accion": "ir", "casilla": "G11", "grados": 60, "sentido": "derecha"}',
        '{"accion": "deposito", "grados": 90, "sentido": "derecha"}',
        '{"accion": "parar", "grados": 90}',
        '{"accion": "ninguna", "ejemplo": {"accion": "girar", "sentido": "derecha", "grados": 90}}',
        '{"accion": "girar", "sentido": "derecha", "grados": 90, "extra": {"a": 1}}',
        '{"accion": "girar", "sentido": "derecha y para", "grados": 90}',
        '{"accion": "girar", "sentido": "derecha", "grados": "90; para"}',
    ],
)
def test_rechaza_giros_invalidos_de_la_ia(servidor, contenido):
    _responder(servidor, contenido)
    orden = interpretar_con_ia(_conexion(servidor), "gira")
    assert orden["accion"] == "ninguna"
    assert orden["casilla"] is None
    assert "grados" not in orden
    assert orden["motivo"] != ""


@pytest.mark.parametrize(
    "codigo, cuerpo, motivo",
    [
        (401, b"", "clave"),
        (429, b"", "cuota"),
        (500, CLAVE.encode(), "500"),
        (302, b"", "302"),
        (200, b"<html>", "compatible"),
        (200, b"[]", "compatible"),
    ],
)
def test_errores_claros_y_sin_la_clave(servidor, codigo, cuerpo, motivo):
    servidor.codigo, servidor.cuerpo = codigo, cuerpo
    with pytest.raises(ErrorInterprete, match=motivo) as fallo:
        interpretar_con_ia(_conexion(servidor), "frase")
    assert CLAVE not in str(fallo.value)


def test_limita_el_tamano(servidor, monkeypatch):
    _responder(servidor, IR_G11)
    monkeypatch.setattr(interprete_ia, "BYTES_MAXIMOS", 5)
    with pytest.raises(ErrorInterprete, match="grande"):
        interpretar_con_ia(_conexion(servidor), "frase")


def test_limita_el_tiempo_aunque_siga_enviando(servidor, monkeypatch):
    servidor.trozos, servidor.pausa = [b" " * 8192] * 8, 0.1
    monkeypatch.setattr(interprete_ia, "PLAZO_TOTAL_S", 0.3)
    inicio = time.monotonic()
    with pytest.raises(ErrorInterprete, match="tardado"):
        interpretar_con_ia(_conexion(servidor), "frase")
    assert time.monotonic() - inicio < 0.7


def test_barra_final_y_sin_clave(servidor):
    _responder(servidor, IR_G11)
    conexion = _conexion(servidor)
    interpretar_con_ia(
        {**conexion, "direccion": conexion["direccion"] + "/", "clave": ""}, "a"
    )
    ruta, cabeceras, _ = servidor.recibido
    assert ruta == "/v1/chat/completions"
    assert "Authorization" not in cabeceras


def test_clave_con_salto_de_linea_no_se_filtra(servidor):
    conexion = {**_conexion(servidor), "clave": CLAVE + "\n"}
    with pytest.raises(ErrorInterprete) as fallo:
        interpretar_con_ia(conexion, "frase")
    assert CLAVE not in str(fallo.value)
    assert fallo.value.__cause__ is None and fallo.value.__suppress_context__


def test_no_llama_sin_frase_util_ni_modelo(servidor):
    conexion = _conexion(servidor)
    assert interpretar_con_ia(conexion, "  ")["accion"] == "ninguna"
    larga = "a" * (interprete_ia.LONGITUD_MAXIMA_FRASE + 1)
    assert interpretar_con_ia(conexion, larga)["accion"] == "ninguna"
    with pytest.raises(ErrorInterprete, match="modelo"):
        interpretar_con_ia({**conexion, "modelo": ""}, "ve a G11")
    with pytest.raises(ErrorInterprete, match="Elige"):
        interpretar_con_ia({"modelo": "modelo"}, "ve a G11")
    assert servidor.recibido is None


def test_ia_apagada(servidor):
    conexion = {**_conexion(servidor), "direccion": "http://127.0.0.1:1/v1"}
    with pytest.raises(ErrorInterprete, match="No se ha podido"):
        interpretar_con_ia(conexion, "ve a G11")
