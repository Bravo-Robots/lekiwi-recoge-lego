"""Pruebas del script de evaluación de IA usando un servidor falso local."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from evaluar_ia import (
    RUTA_CORPUS_DEFECTO,
    cargar_corpus,
    evaluar_corpus,
    formatear_informe,
    main,
)
from interprete_ia import INSTRUCCIONES
from plan_ordenes import validar_plan

# --- Constantes ---

MIN_FRASES_CORPUS = 80
CLAVE_SECRETA = "sk-super-secreta-no-imprimir-999"


# --- Internas ---


def _crear_servidor_falso(respuestas_por_frase: dict[str, dict[str, Any]]):
    class _Manejador(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            largo = int(self.headers["Content-Length"])
            cuerpo = json.loads(self.rfile.read(largo))
            mensaje = json.loads(cuerpo["messages"][1]["content"])
            self.server.peticiones.append((cuerpo["model"], mensaje))
            frase = mensaje["frase"]
            respuesta_ia = respuestas_por_frase.get(
                frase, {"pasos": [], "motivo": "No esperada"}
            )
            carga = {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(respuesta_ia, ensure_ascii=False)
                        }
                    }
                ]
            }
            datos = json.dumps(carga, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)

        def log_message(self, *_: Any) -> None:
            pass

    servidor = HTTPServer(("127.0.0.1", 0), _Manejador)
    servidor.peticiones = []
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    return servidor, hilo


def _guardar_config_activa(ruta: Path, direccion: str, modelo: str) -> None:
    estado = {
        "version": 1,
        "activa": "local-test",
        "conexiones": [
            {
                "id": "local-test",
                "nombre": "Servidor falso",
                "tipo": "otra",
                "direccion": direccion,
                "clave": CLAVE_SECRETA,
                "modelo": modelo,
            }
        ],
    }
    ruta.write_text(json.dumps(estado), encoding="utf-8")


# --- Pruebas ---


def test_corpus_tiene_al_menos_80_frases_con_planes_validos() -> None:
    corpus = cargar_corpus(RUTA_CORPUS_DEFECTO)
    assert len(corpus) >= MIN_FRASES_CORPUS
    frases = [caso["frase"] for caso in corpus]
    assert len(set(frases)) == len(frases)
    for obligatoria in (
        "ponte a 90º",
        "gira hasta llegar a los 180º",
        "muévete a H7 mientras giras a la derecha 90º",
    ):
        assert obligatoria in frases
    for caso in corpus:
        accion = caso["accion"]
        pasos = caso["pasos"]
        assert accion in ("plan", "parar", "ninguna")
        if accion == "plan":
            assert validar_plan(pasos) == pasos
        else:
            assert pasos == []


def test_ninguna_frase_del_corpus_aparece_en_el_prompt() -> None:
    corpus = cargar_corpus(RUTA_CORPUS_DEFECTO)
    prompt_minus = INSTRUCCIONES.lower()
    repetidas = [
        caso["frase"] for caso in corpus if caso["frase"].lower() in prompt_minus
    ]
    assert repetidas == []


def test_evaluar_corpus_envia_frases_y_contexto_tal_cual() -> None:
    corpus_corto = [
        {
            "categoria": "ir",
            "frase": "ve a gato once",
            "accion": "plan",
            "pasos": [{"accion": "ir", "casilla": "G11"}],
        },
        {
            "categoria": "contexto",
            "frase": "un poco más",
            "contexto": {
                "casilla": "C4",
                "rumbo": 180,
                "ultimo_plan": [{"accion": "mover", "hacia": "delante", "cm": 20}],
            },
            "accion": "plan",
            "pasos": [{"accion": "mover", "hacia": "delante", "cm": 10}],
        },
        {
            "categoria": "orientar",
            "frase": "ponte a 90º",
            "accion": "plan",
            "pasos": [{"accion": "orientar", "rumbo": 90}],
        },
    ]
    respuestas = {
        "ve a gato once": {
            "pasos": [{"accion": "ir", "casilla": "G11"}],
            "motivo": "",
        },
        "un poco más": {
            "pasos": [{"accion": "mover", "hacia": "delante", "cm": 10}],
            "motivo": "",
        },
        "ponte a 90º": {
            "pasos": [{"accion": "girar", "grados": -90}],
            "motivo": "",
        },
    }
    servidor, hilo = _crear_servidor_falso(respuestas)
    try:
        conexion = {
            "direccion": f"http://127.0.0.1:{servidor.server_port}/v1",
            "clave": CLAVE_SECRETA,
            "modelo": "qwen2.5:7b-falso",
        }
        resultados = evaluar_corpus(conexion, corpus_corto)
        assert [item.acierto for item in resultados] == [True, True, False]
        assert servidor.peticiones[0][1] == {"frase": "ve a gato once"}
        assert servidor.peticiones[1][1] == {
            "frase": "un poco más",
            "contexto": corpus_corto[1]["contexto"],
        }
        informe = formatear_informe(conexion["modelo"], resultados)
        assert "2/3 aciertos" in informe
        assert CLAVE_SECRETA not in informe
        assert conexion["direccion"] not in informe
    finally:
        servidor.shutdown()
        servidor.server_close()
        hilo.join()


def test_main_permite_sustituir_modelo_y_no_imprime_clave_ni_direccion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus_archivo = tmp_path / "corpus.json"
    corpus_archivo.write_text(
        json.dumps(
            [
                {
                    "categoria": "orientar",
                    "frase": "ponte a 90º",
                    "accion": "plan",
                    "pasos": [{"accion": "orientar", "rumbo": 90}],
                },
                {
                    "categoria": "parar",
                    "frase": "detente",
                    "accion": "parar",
                    "pasos": [],
                },
            ]
        ),
        encoding="utf-8",
    )
    respuestas = {
        "ponte a 90º": {"pasos": [{"accion": "orientar", "rumbo": 90}], "motivo": ""},
        "detente": {"accion": "parar", "motivo": ""},
    }
    servidor, hilo = _crear_servidor_falso(respuestas)
    try:
        direccion = f"http://127.0.0.1:{servidor.server_port}/v1"
        ruta_config = tmp_path / "ia.json"
        _guardar_config_activa(ruta_config, direccion, "qwen2.5:7b")
        codigo = main(
            [
                "--corpus",
                str(corpus_archivo),
                "--config",
                str(ruta_config),
                "--modelo",
                "qwen2.5:14b",
            ]
        )
        salida = capsys.readouterr()
        assert codigo == 0
        assert "2/2 aciertos" in salida.out
        assert "qwen2.5:14b" in salida.out
        assert [modelo for modelo, _ in servidor.peticiones] == [
            "qwen2.5:14b",
            "qwen2.5:14b",
        ]
        assert CLAVE_SECRETA not in salida.out
        assert CLAVE_SECRETA not in salida.err
        assert direccion not in salida.out
        assert direccion not in salida.err
        assert f":{servidor.server_port}" not in salida.out
    finally:
        servidor.shutdown()
        servidor.server_close()
        hilo.join()


def test_main_sin_ia_activa_devuelve_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ruta_config = tmp_path / "vacia.json"
    ruta_config.write_text(
        json.dumps({"version": 1, "activa": None, "conexiones": []}),
        encoding="utf-8",
    )
    codigo = main(["--config", str(ruta_config)])
    salida = capsys.readouterr()
    assert codigo == 1
    assert "No hay ninguna IA activa" in salida.err


def test_corpus_incluye_piezas_y_preguntas() -> None:
    corpus = cargar_corpus(RUTA_CORPUS_DEFECTO)
    frases = [caso["frase"] for caso in corpus]
    assert "ve a la pieza morada mas lejana" in frases
    de_piezas = [
        caso
        for caso in corpus
        if caso.get("categoria") in ("piezas", "preguntas", "manipular")
    ]
    assert len(de_piezas) >= 25
    for caso in corpus:
        if "motivo_contiene" in caso:
            assert caso["pasos"] == []


def test_preguntas_comprueban_datos_del_motivo() -> None:
    caso = {
        "frase": "¿dónde estás?",
        "accion": "ninguna",
        "pasos": [],
        "motivo_contiene": ["G4"],
    }
    servidor, _ = _crear_servidor_falso(
        {"¿dónde estás?": {"pasos": [], "motivo": "Estoy en G4."}}
    )
    conexion = {"direccion": f"http://127.0.0.1:{servidor.server_port}", "modelo": "m"}
    try:
        acierto = evaluar_corpus(conexion, [caso])[0].acierto
        fallo = evaluar_corpus(conexion, [{**caso, "motivo_contiene": ["H9"]}])[
            0
        ].acierto
    finally:
        servidor.shutdown()
    assert acierto
    assert not fallo


def test_corpus_incluye_las_frases_que_fallaron_con_contexto_completo() -> None:
    corpus = {caso["frase"]: caso for caso in cargar_corpus(RUTA_CORPUS_DEFECTO)}
    for frase in ("ve a la pieza morada mas lejana", "ve a la pieza morada"):
        contexto = corpus[frase]["contexto"]
        for clave in ("velocidad_cm_s", "inicio", "ultimo_mensaje", "malla", "piezas"):
            assert clave in contexto
        assert corpus[frase]["pasos"][0]["accion"] == "acercarse"


def test_corpus_cubre_recoger_y_depositar_sin_rechazos_viejos() -> None:
    corpus = cargar_corpus(RUTA_CORPUS_DEFECTO)
    por_frase = {caso["frase"]: caso for caso in corpus}
    assert por_frase["recoge y deposita una por una las piezas moradas"]["pasos"] == [
        {
            "accion": "recoger",
            "cuantas": "todas",
            "depositar": True,
            "cual": "cercana",
            "color": "morado",
        }
    ]
    assert not any(caso.get("categoria") == "manipular" for caso in corpus)
    pasos_recoger = [
        paso for caso in corpus for paso in caso["pasos"] if paso["accion"] == "recoger"
    ]
    assert any(paso["cuantas"] == 1 and paso["depositar"] for paso in pasos_recoger)
    assert any(paso["cuantas"] == 1 and not paso["depositar"] for paso in pasos_recoger)
    assert any(
        isinstance(paso["cuantas"], int) and paso["cuantas"] > 1
        for paso in pasos_recoger
    )
    assert any(paso["cuantas"] == "todas" for paso in pasos_recoger)
    assert any(
        paso["accion"] == "depositar" for caso in corpus for paso in caso["pasos"]
    )
    assert any(
        len(caso["pasos"]) > 1
        and any(paso["accion"] == "recoger" for paso in caso["pasos"])
        for caso in corpus
    )
    assert por_frase["recoge todas menos las verdes"]["pasos"] == [
        {
            "accion": "recoger",
            "cuantas": "todas",
            "depositar": True,
            "cual": "cercana",
            "excepto": ["verde"],
        }
    ]
    assert any("excepto" in paso for paso in pasos_recoger)
    assert por_frase["¿sabes recoger?"]["contexto"]["puede_agarrar"] is False
    assert por_frase["¿ya sabes agarrar piezas?"]["contexto"]["puede_agarrar"] is True
