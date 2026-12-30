from __future__ import annotations

import json
import os
import queue
import stat
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import cv2
import numpy
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

import configuracion_ia
from configuracion_ia import (
    MAX_BYTES_IMAGEN_QR,
    MAX_BYTES_RESPUESTA_MODELOS,
    PERMISOS_ARCHIVO,
    PERMISOS_CARPETA,
    conexion_activa,
    construir_rutas_ia,
)

# --- Constantes ---

TOKEN_PRUEBA = "token-valido-prueba"
CABECERA_TOKEN = "x-token-sesion"
CLAVE_SECRETA = "sk-secreto-no-exponer-999"
TIMEOUT_PRUEBA_SEGUNDOS = 0.4
ESCALA_QR_PRUEBA = 6
MARGEN_QR_PRUEBA = 24
BYTES_EXTRA_SOBRE_LIMITE = 1024


# --- Internas ---


def _crear_validador_token(peticion: Request) -> JSONResponse | None:
    if peticion.headers.get(CABECERA_TOKEN) != TOKEN_PRUEBA:
        return JSONResponse({"error": "Token inválido"}, status_code=403)
    return None


def _crear_cliente(ruta_archivo: Path) -> TestClient:
    rutas = construir_rutas_ia(
        _crear_validador_token,
        ruta_archivo=ruta_archivo,
        timeout_segundos=TIMEOUT_PRUEBA_SEGUNDOS,
    )
    return TestClient(Starlette(routes=rutas))


@pytest.fixture(autouse=True)
def despertadas(monkeypatch: pytest.MonkeyPatch) -> queue.Queue[dict[str, str]]:
    cola: queue.Queue[dict[str, str]] = queue.Queue()
    monkeypatch.setattr(configuracion_ia, "despertar_ia", cola.put)
    return cola


def _cabeceras_validas() -> dict[str, str]:
    return {CABECERA_TOKEN: TOKEN_PRUEBA}


def _generar_png_qr(texto: str) -> bytes:
    codificador = cv2.QRCodeEncoder.create()
    matriz = codificador.encode(texto)
    escalada = cv2.resize(
        matriz,
        None,
        fx=ESCALA_QR_PRUEBA,
        fy=ESCALA_QR_PRUEBA,
        interpolation=cv2.INTER_NEAREST,
    )
    con_margen = cv2.copyMakeBorder(
        escalada,
        MARGEN_QR_PRUEBA,
        MARGEN_QR_PRUEBA,
        MARGEN_QR_PRUEBA,
        MARGEN_QR_PRUEBA,
        cv2.BORDER_CONSTANT,
        value=255,
    )
    exito, codificado = cv2.imencode(".png", con_margen)
    assert exito
    return codificado.tobytes()


def _generar_png_sin_qr() -> bytes:
    imagen = numpy.full((120, 120, 3), 200, dtype=numpy.uint8)
    exito, codificado = cv2.imencode(".png", imagen)
    assert exito
    return codificado.tobytes()


def _construir_servidor_falso(
    manejador_modelos: Any,
) -> tuple[ThreadingHTTPServer, str, list[dict[str, Any]]]:
    registro: list[dict[str, Any]] = []

    class ManejadorFalso(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            registro.append(
                {
                    "ruta": self.path,
                    "autorizacion": self.headers.get("Authorization"),
                }
            )
            manejador_modelos(self)

        def log_message(self, _formato: str, *_argumentos: Any) -> None:
            return

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), ManejadorFalso)
    puerto = servidor.server_address[1]
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    return servidor, f"http://127.0.0.1:{puerto}/v1", registro


def _responder_json(
    manejador: BaseHTTPRequestHandler, codigo: int, cuerpo: Any
) -> None:
    datos = json.dumps(cuerpo).encode("utf-8")
    manejador.send_response(codigo)
    manejador.send_header("Content-Type", "application/json")
    manejador.send_header("Content-Length", str(len(datos)))
    manejador.end_headers()
    manejador.wfile.write(datos)


# --- Pruebas de permisos, atomicidad y archivo corrupto ---


def test_permisos_y_escritura_atomica(tmp_path: Path) -> None:
    ruta = tmp_path / "lekiwi" / "ia.json"
    cliente = _crear_cliente(ruta)
    respuesta = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Ollama local",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
            "clave": CLAVE_SECRETA,
            "modelo": "llama3.2",
        },
    )
    assert respuesta.status_code == 200
    assert stat.S_IMODE(os.stat(ruta.parent).st_mode) == PERMISOS_CARPETA
    assert stat.S_IMODE(os.stat(ruta).st_mode) == PERMISOS_ARCHIVO
    temporales = list(ruta.parent.glob("*.temporal"))
    assert temporales == []


def test_escritura_atomica_conserva_anterior_si_falla_reemplazo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ruta = tmp_path / "lekiwi" / "ia.json"
    cliente = _crear_cliente(ruta)
    cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Original",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
        },
    )
    contenido_original = ruta.read_text(encoding="utf-8")

    def _fallar_replace(_origen: Path, _destino: Path) -> None:
        raise OSError("disco lleno simulado")

    monkeypatch.setattr("configuracion_ia.os.replace", _fallar_replace)
    with pytest.raises(OSError):
        cliente.post(
            "/api/configuracion/ia/guardar",
            headers=_cabeceras_validas(),
            json={
                "nombre": "Segunda",
                "tipo": "vllm",
                "direccion": "http://127.0.0.1:8000/v1",
            },
        )
    assert ruta.read_text(encoding="utf-8") == contenido_original
    assert list(ruta.parent.glob("*.temporal")) == []


def test_archivo_corrupto_avisa_y_no_se_sobrescribe(tmp_path: Path) -> None:
    ruta = tmp_path / "lekiwi" / "ia.json"
    ruta.parent.mkdir(parents=True)
    contenido_corrupto = "{esto no es json valido"
    ruta.write_text(contenido_corrupto, encoding="utf-8")
    cliente = _crear_cliente(ruta)

    listar = cliente.post("/api/configuracion/ia/listar", headers=_cabeceras_validas())
    assert listar.status_code == 409
    assert "corrupto" in listar.json()["error"].lower()

    guardar = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Nueva",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
        },
    )
    assert guardar.status_code == 409
    assert ruta.read_text(encoding="utf-8") == contenido_corrupto


# --- Pruebas de seguridad de claves y cambio de origen ---


def test_clave_nunca_expuesta_y_se_conserva_al_editar_mismo_origen(
    tmp_path: Path,
) -> None:
    ruta = tmp_path / "ia.json"
    cliente = _crear_cliente(ruta)
    creada = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Mi IA",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
            "clave": CLAVE_SECRETA,
            "modelo": "llama3.2",
        },
    )
    assert creada.status_code == 200
    assert CLAVE_SECRETA not in creada.text
    conexion_id = creada.json()["conexion"]["id"]
    assert creada.json()["conexion"]["tiene_clave"] is True
    assert "clave" not in creada.json()["conexion"]

    editada = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "id": conexion_id,
            "nombre": "Mi IA editada",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
            "clave": "",
            "modelo": "qwen2.5",
        },
    )
    assert editada.status_code == 200
    assert CLAVE_SECRETA not in editada.text
    assert editada.json()["conexion"]["tiene_clave"] is True

    listada = cliente.post("/api/configuracion/ia/listar", headers=_cabeceras_validas())
    assert CLAVE_SECRETA not in listada.text
    assert listada.json()["conexiones"][0]["tiene_clave"] is True


def test_cambio_de_host_o_puerto_no_reutiliza_clave_guardada(tmp_path: Path) -> None:
    ruta = tmp_path / "ia.json"
    cliente = _crear_cliente(ruta)

    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        _responder_json(manejador, 200, {"data": [{"id": "modelo-a"}]})

    servidor, direccion_servidor, registro = _construir_servidor_falso(_manejador)
    try:
        creada = cliente.post(
            "/api/configuracion/ia/guardar",
            headers=_cabeceras_validas(),
            json={
                "nombre": "Local",
                "tipo": "otra",
                "direccion": "http://127.0.0.1:11434/v1",
                "clave": CLAVE_SECRETA,
            },
        )
        conexion_id = creada.json()["conexion"]["id"]

        prueba_otro_puerto = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"id": conexion_id, "direccion": direccion_servidor, "clave": ""},
        )
        assert prueba_otro_puerto.status_code == 200
        assert registro[-1]["autorizacion"] is None

        guardado_otro_host = cliente.post(
            "/api/configuracion/ia/guardar",
            headers=_cabeceras_validas(),
            json={
                "id": conexion_id,
                "nombre": "Local",
                "tipo": "otra",
                "direccion": "http://192.168.1.50:11434/v1",
                "clave": "",
            },
        )
        assert guardado_otro_host.status_code == 200
        assert guardado_otro_host.json()["conexion"]["tiene_clave"] is False
        assert "no se reutilizó" in guardado_otro_host.json()["aviso"].lower()
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_aviso_clave_por_http_a_equipo_remoto(tmp_path: Path) -> None:
    ruta = tmp_path / "ia.json"
    cliente = _crear_cliente(ruta)
    respuesta = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Remota",
            "tipo": "otra",
            "direccion": "http://192.168.1.25:8000/v1",
            "clave": CLAVE_SECRETA,
        },
    )
    assert respuesta.status_code == 200
    assert "http" in respuesta.json()["aviso"].lower()
    assert CLAVE_SECRETA not in respuesta.text


def test_rechaza_urls_peligrosas_o_con_credenciales(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    for direccion in (
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://usuario:secreto@127.0.0.1:11434/v1",
        "ftp://127.0.0.1:11434/v1",
    ):
        respuesta = cliente.post(
            "/api/configuracion/ia/guardar",
            headers=_cabeceras_validas(),
            json={"nombre": "Mala", "tipo": "otra", "direccion": direccion},
        )
        assert respuesta.status_code == 400


def test_activar_y_borrar_conexiones(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    primera = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Primera",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
        },
    ).json()["conexion"]["id"]
    segunda = cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Segunda",
            "tipo": "vllm",
            "direccion": "http://127.0.0.1:8000/v1",
        },
    ).json()["conexion"]["id"]

    activada = cliente.post(
        "/api/configuracion/ia/activar",
        headers=_cabeceras_validas(),
        json={"id": segunda},
    )
    assert activada.status_code == 200
    assert activada.json()["activa"] == segunda

    borrada = cliente.post(
        "/api/configuracion/ia/borrar",
        headers=_cabeceras_validas(),
        json={"id": segunda},
    )
    assert borrada.status_code == 200
    assert borrada.json()["activa"] == primera
    assert len(borrada.json()["conexiones"]) == 1


# --- Pruebas de conexión remota con servidor falso ---


def test_probar_conexion_ok_y_envia_bearer(tmp_path: Path) -> None:
    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        _responder_json(
            manejador,
            200,
            {"data": [{"id": "llama3.2"}, {"id": "qwen2.5"}]},
        )

    servidor, direccion, registro = _construir_servidor_falso(_manejador)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        respuesta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": direccion, "clave": CLAVE_SECRETA},
        )
        assert respuesta.status_code == 200
        assert respuesta.json()["modelos"] == ["llama3.2", "qwen2.5"]
        assert registro[0]["ruta"] == "/v1/models"
        assert registro[0]["autorizacion"] == f"Bearer {CLAVE_SECRETA}"
        assert CLAVE_SECRETA not in respuesta.text
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_probar_clave_rechazada(tmp_path: Path) -> None:
    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        _responder_json(manejador, 401, {"error": "invalid_api_key"})

    servidor, direccion, _ = _construir_servidor_falso(_manejador)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        respuesta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": direccion, "clave": CLAVE_SECRETA},
        )
        assert respuesta.status_code == 401
        assert "clave rechazada" in respuesta.json()["error"].lower()
        assert CLAVE_SECRETA not in respuesta.text
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_probar_rechaza_redireccion(tmp_path: Path) -> None:
    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        manejador.send_response(302)
        manejador.send_header("Location", "http://127.0.0.1:9999/otro")
        manejador.end_headers()

    servidor, direccion, _ = _construir_servidor_falso(_manejador)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        respuesta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": direccion},
        )
        assert respuesta.status_code == 502
        assert "redirección" in respuesta.json()["error"].lower()
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_probar_rechaza_respuesta_enorme(tmp_path: Path) -> None:
    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        enorme = b"a" * (MAX_BYTES_RESPUESTA_MODELOS + BYTES_EXTRA_SOBRE_LIMITE)
        manejador.send_response(200)
        manejador.send_header("Content-Type", "application/json")
        manejador.send_header("Content-Length", str(len(enorme)))
        manejador.end_headers()
        manejador.wfile.write(enorme)

    servidor, direccion, _ = _construir_servidor_falso(_manejador)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        respuesta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": direccion},
        )
        assert respuesta.status_code == 502
        assert "tamaño" in respuesta.json()["error"].lower()
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_probar_rechaza_respuesta_lenta(tmp_path: Path) -> None:
    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        time.sleep(TIMEOUT_PRUEBA_SEGUNDOS * 2.5)
        _responder_json(manejador, 200, {"data": []})

    servidor, direccion, _ = _construir_servidor_falso(_manejador)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        respuesta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": direccion},
        )
        assert respuesta.status_code == 504
        assert "tiempo" in respuesta.json()["error"].lower()
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_probar_rechaza_json_no_compatible(tmp_path: Path) -> None:
    def _manejador(manejador: BaseHTTPRequestHandler) -> None:
        _responder_json(manejador, 200, {"hola": "no-soy-openai"})

    servidor, direccion, _ = _construir_servidor_falso(_manejador)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        respuesta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": direccion},
        )
        assert respuesta.status_code == 502
        assert "compatible" in respuesta.json()["error"].lower()
    finally:
        servidor.shutdown()
        servidor.server_close()


# --- Pruebas de lectura de QR ---


def test_qr_json_valido_devuelve_campos_sin_guardar(tmp_path: Path) -> None:
    ruta = tmp_path / "ia.json"
    cliente = _crear_cliente(ruta)
    carga = json.dumps(
        {
            "nombre": "Ollama taller",
            "url": "http://127.0.0.1:11434/v1",
            "clave": "clave-qr",
            "modelo": "qwen2.5:7b",
        }
    )
    imagen = _generar_png_qr(carga)
    respuesta = cliente.post(
        "/api/configuracion/ia/qr",
        headers=_cabeceras_validas(),
        files={"imagen": ("qr.png", imagen, "image/png")},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["campos"] == {
        "nombre": "Ollama taller",
        "direccion": "http://127.0.0.1:11434/v1",
        "clave": "clave-qr",
        "modelo": "qwen2.5:7b",
    }
    assert not ruta.exists()


def test_qr_solo_url_valida(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    imagen = _generar_png_qr("http://127.0.0.1:1234/v1")
    respuesta = cliente.post(
        "/api/configuracion/ia/qr",
        headers=_cabeceras_validas(),
        files={"imagen": ("qr.png", imagen, "image/png")},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["campos"]["direccion"] == "http://127.0.0.1:1234/v1"


def test_qr_invalido_y_url_peligrosa_rechazados(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    casos = (
        _generar_png_sin_qr(),
        _generar_png_qr("javascript:alert(1)"),
        _generar_png_qr("file:///etc/passwd"),
        _generar_png_qr("http://usuario:clave@127.0.0.1:11434/v1"),
        _generar_png_qr(
            json.dumps({"url": "http://127.0.0.1:11434/v1", "extra": "prohibido"})
        ),
    )
    for imagen in casos:
        respuesta = cliente.post(
            "/api/configuracion/ia/qr",
            headers=_cabeceras_validas(),
            files={"imagen": ("qr.png", imagen, "image/png")},
        )
        assert respuesta.status_code == 400


def test_qr_rechaza_imagen_mayor_de_5mb_y_bomba_de_pixeles(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    demasiado_grande = b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_BYTES_IMAGEN_QR
    respuesta_peso = cliente.post(
        "/api/configuracion/ia/qr",
        headers=_cabeceras_validas(),
        files={"imagen": ("grande.png", demasiado_grande, "image/png")},
    )
    assert respuesta_peso.status_code == 413

    cabecera_bomba = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I4sII", 13, b"IHDR", 20_000, 20_000)
        + b"\x00" * 16
    )
    respuesta_pixeles = cliente.post(
        "/api/configuracion/ia/qr",
        headers=_cabeceras_validas(),
        files={"imagen": ("bomba.png", cabecera_bomba, "image/png")},
    )
    assert respuesta_pixeles.status_code == 413


# --- Pruebas de validación de token en todas las rutas ---


def test_peticiones_sin_token_rechazadas(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    rutas_json = (
        "/api/configuracion/ia/listar",
        "/api/configuracion/ia/guardar",
        "/api/configuracion/ia/activar",
        "/api/configuracion/ia/borrar",
        "/api/configuracion/ia/probar",
    )
    for ruta in rutas_json:
        respuesta = cliente.post(ruta, json={})
        assert respuesta.status_code == 403

    respuesta_qr = cliente.post(
        "/api/configuracion/ia/qr",
        files={"imagen": ("qr.png", _generar_png_sin_qr(), "image/png")},
    )
    assert respuesta_qr.status_code == 403


def test_guardar_y_activar_preparan_la_ia_elegida(tmp_path: Path, despertadas) -> None:
    cliente = _crear_cliente(tmp_path / "ia.json")
    for modelo in ("primero", "segundo"):
        datos = {"nombre": modelo, "direccion": "http://127.0.0.1:9/v1"}
        respuesta = cliente.post(
            "/api/configuracion/ia/guardar",
            headers=_cabeceras_validas(),
            json=datos | {"modelo": modelo},
        )
        # La segunda se guarda sin activarse: la que se prepara sigue siendo la activa.
        assert despertadas.get(timeout=5)["modelo"] == "primero"
    segunda = respuesta.json()["conexion"]["id"]
    cliente.post(
        "/api/configuracion/ia/activar",
        headers=_cabeceras_validas(),
        json={"id": segunda},
    )
    assert despertadas.get(timeout=5)["modelo"] == "segundo"


def test_conexion_activa_devuelve_datos_internos_o_none(tmp_path: Path) -> None:
    ruta = tmp_path / "ia.json"
    assert conexion_activa(ruta) is None
    cliente = _crear_cliente(ruta)
    cliente.post(
        "/api/configuracion/ia/guardar",
        headers=_cabeceras_validas(),
        json={
            "nombre": "Ollama",
            "tipo": "ollama",
            "direccion": "http://127.0.0.1:11434/v1",
            "clave": CLAVE_SECRETA,
            "modelo": "qwen2.5",
        },
    )
    assert conexion_activa(ruta) == {
        "direccion": "http://127.0.0.1:11434/v1",
        "clave": CLAVE_SECRETA,
        "modelo": "qwen2.5",
    }


def _construir_servidor_completo(
    manejador_get: Any,
    manejador_post: Any = None,
) -> tuple[ThreadingHTTPServer, str, list[dict[str, Any]]]:
    registro: list[dict[str, Any]] = []

    class ManejadorCompleto(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            registro.append(
                {
                    "metodo": "GET",
                    "ruta": self.path,
                    "autorizacion": self.headers.get("Authorization"),
                }
            )
            manejador_get(self)

        def do_POST(self) -> None:
            longitud = int(self.headers.get("Content-Length", "0"))
            if longitud:
                self.rfile.read(longitud)
            registro.append(
                {
                    "metodo": "POST",
                    "ruta": self.path,
                    "autorizacion": self.headers.get("Authorization"),
                }
            )
            if manejador_post is not None:
                manejador_post(self)
            else:
                _responder_json(self, 404, {"error": "no encontrado"})

        def log_message(self, _formato: str, *_argumentos: Any) -> None:
            return

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), ManejadorCompleto)
    puerto = servidor.server_address[1]
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return servidor, f"http://127.0.0.1:{puerto}", registro


def _responder_html(manejador: BaseHTTPRequestHandler, codigo: int) -> None:
    datos = b"<!doctype html><html><body>Open WebUI</body></html>"
    manejador.send_response(codigo)
    manejador.send_header("Content-Type", "text/html; charset=utf-8")
    manejador.send_header("Content-Length", str(len(datos)))
    manejador.end_headers()
    manejador.wfile.write(datos)


def test_autodeteccion_ignora_html_y_el_interprete_usa_ruta_encontrada(
    tmp_path: Path,
) -> None:
    from interprete_ia import interpretar_con_ia

    def _get(manejador: BaseHTTPRequestHandler) -> None:
        if manejador.path == "/v1/models":
            _responder_html(manejador, 200)
        elif manejador.path == "/api/models":
            _responder_json(manejador, 404, {"detail": "Not Found"})
        elif manejador.path == "/api/v1/models":
            _responder_json(manejador, 200, {"data": [{"id": "modelo-web"}]})
        else:
            _responder_html(manejador, 200)

    def _post(manejador: BaseHTTPRequestHandler) -> None:
        _responder_json(
            manejador,
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"accion": "ir", "casilla": "G11", "motivo": ""}'
                        }
                    }
                ]
            },
        )

    servidor, raiz, registro = _construir_servidor_completo(_get, _post)
    try:
        ruta = tmp_path / "ia.json"
        cliente = _crear_cliente(ruta)
        prueba = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": f"{raiz}/", "clave": CLAVE_SECRETA},
        )
        assert prueba.status_code == 200
        assert prueba.json()["direccion"] == f"{raiz}/api/v1"
        assert prueba.json()["modelos"] == ["modelo-web"]
        assert [item["ruta"] for item in registro] == [
            "/v1/models",
            "/api/models",
            "/api/v1/models",
        ]

        guardado = cliente.post(
            "/api/configuracion/ia/guardar",
            headers=_cabeceras_validas(),
            json={
                "nombre": "Open WebUI",
                "tipo": "otra",
                "direccion": prueba.json()["direccion"],
                "clave": CLAVE_SECRETA,
                "modelo": "modelo-web",
            },
        )
        assert guardado.status_code == 200
        activa = conexion_activa(ruta)
        assert activa is not None
        orden = interpretar_con_ia(activa, "ve a G once", None)
        assert orden["pasos"] == [{"accion": "ir", "casilla": "G11"}]
        assert registro[-1]["metodo"] == "POST"
        assert registro[-1]["ruta"] == "/api/v1/chat/completions"
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_autodeteccion_para_en_401_json_sin_enviar_clave_a_mas_rutas(
    tmp_path: Path,
) -> None:
    def _get(manejador: BaseHTTPRequestHandler) -> None:
        if manejador.path == "/v1/models":
            _responder_html(manejador, 200)
        elif manejador.path == "/api/models":
            _responder_json(manejador, 401, {"error": "unauthorized"})
        else:
            _responder_json(manejador, 200, {"data": [{"id": "nunca"}]})

    servidor, raiz, registro = _construir_servidor_completo(_get)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        prueba = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": raiz, "clave": CLAVE_SECRETA},
        )
        assert prueba.status_code == 401
        assert "/api" in prueba.json()["error"]
        assert CLAVE_SECRETA not in prueba.text
        assert [item["ruta"] for item in registro] == ["/v1/models", "/api/models"]
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_autodeteccion_llega_hasta_la_raiz_y_respeta_ruta_explicita(
    tmp_path: Path,
) -> None:
    def _get(manejador: BaseHTTPRequestHandler) -> None:
        if manejador.path in ("/models", "/custom/models"):
            _responder_json(manejador, 200, {"data": [{"id": "modelo-raiz"}]})
        else:
            _responder_html(manejador, 200)

    servidor, raiz, registro = _construir_servidor_completo(_get)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        desde_raiz = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": f"{raiz}/"},
        )
        assert desde_raiz.status_code == 200
        assert desde_raiz.json()["direccion"] == raiz
        assert [item["ruta"] for item in registro] == [
            "/v1/models",
            "/api/models",
            "/api/v1/models",
            "/models",
        ]

        registro.clear()
        con_ruta = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": f"{raiz}/custom"},
        )
        assert con_ruta.status_code == 200
        assert con_ruta.json()["direccion"] == f"{raiz}/custom"
        assert [item["ruta"] for item in registro] == ["/custom/models"]
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_autodeteccion_respeta_plazo_total_entre_intentos(tmp_path: Path) -> None:
    def _get(manejador: BaseHTTPRequestHandler) -> None:
        time.sleep(TIMEOUT_PRUEBA_SEGUNDOS * 1.2)
        _responder_html(manejador, 200)

    servidor, raiz, _registro = _construir_servidor_completo(_get)
    try:
        cliente = _crear_cliente(tmp_path / "ia.json")
        prueba = cliente.post(
            "/api/configuracion/ia/probar",
            headers=_cabeceras_validas(),
            json={"direccion": raiz},
        )
        assert prueba.status_code == 504
        assert "tiempo" in prueba.json()["error"].lower()
    finally:
        servidor.shutdown()
        servidor.server_close()
