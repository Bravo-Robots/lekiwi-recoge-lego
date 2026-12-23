from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from voz import (
    CARPETA_MODELO_DEFECTO,
    DEPOSITO_DESTINO,
    MAX_BYTES_AUDIO,
    ORIGEN_IA,
    ORIGEN_REGLAS,
    VOCABULARIO_VOSK,
    ConfiguracionVoz,
    OrdenVoz,
    ResultadoReconocimiento,
    construir_rutas_voz,
    evaluar_reconocimiento,
    interpretar,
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
) -> TestClient:
    rutas = construir_rutas_voz(
        _validador_token,
        interpretar_con_ia=interpretar_con_ia,
        configuracion=ConfiguracionVoz(
            carpeta_modelo=carpeta_modelo,
            reconocedor=reconocedor,
        ),
    )
    return TestClient(Starlette(routes=rutas))


# --- Pruebas de interpretación pura ---


@pytest.mark.parametrize(
    ("frase", "esperada"),
    [
        ("ve a G once", OrdenVoz("ir", "G11")),
        ("ir a g once", OrdenVoz("ir", "G11")),
        ("muévete a G once", OrdenVoz("ir", "G11")),
        ("G once", OrdenVoz("ir", "G11")),
        ("ge once", OrdenVoz("ir", "G11")),
        ("a cinco", OrdenVoz("ir", "A5")),
        ("ve a a doce", OrdenVoz("ir", "A12")),
        ("ve a la casilla h veintitrés", OrdenVoz("ir", "H23")),
        ("m treinta y cuatro", OrdenVoz("ir", "M34")),
        ("al depósito", OrdenVoz("ir", DEPOSITO_DESTINO)),
        ("ve al depósito", OrdenVoz("ir", DEPOSITO_DESTINO)),
        ("muévete al deposito", OrdenVoz("ir", DEPOSITO_DESTINO)),
        ("para", OrdenVoz("parar")),
        ("parar", OrdenVoz("parar")),
        ("pará", OrdenVoz("parar")),
        ("párate", OrdenVoz("parar")),
        ("detente", OrdenVoz("parar")),
        ("stop", OrdenVoz("parar")),
        ("alto", OrdenVoz("parar")),
        ("quieto", OrdenVoz("parar")),
        ("frena", OrdenVoz("parar")),
        ("G de gato once", OrdenVoz("ir", "G11")),
        ("ve a ge de gato once", OrdenVoz("ir", "G11")),
        ("gato siete", OrdenVoz("ir", "G7")),
        ("ve a gato once", OrdenVoz("ir", "G11")),
        ("B de bolsa cuatro", OrdenVoz("ir", "B4")),
        ("bolsa cuatro", OrdenVoz("ir", "B4")),
        ("C de casa dos", OrdenVoz("ir", "C2")),
        ("D de ducha siete", OrdenVoz("ir", "D7")),
        ("E de elefante nueve", OrdenVoz("ir", "E9")),
        ("P de puerta diez", OrdenVoz("ir", "P10")),
        ("T de torre tres", OrdenVoz("ir", "T3")),
        ("V de vaca ocho", OrdenVoz("ir", "V8")),
        ("lámpara doce", OrdenVoz("ir", "L12")),
        ("mesa cinco", OrdenVoz("ir", "M5")),
        ("doble uve seis", OrdenVoz("ir", "W6")),
        ("i griega uno", OrdenVoz("ir", "Y1")),
        ("Sí, ve a G11", OrdenVoz("ir", "G11")),
        ("si, ve a G11", OrdenVoz("ir", "G11")),
        ("sí ve al depósito", OrdenVoz("ir", DEPOSITO_DESTINO)),
        ("sí, gira a la derecha", OrdenVoz("girar", grados=-90)),
        ("si, gira a la derecha", OrdenVoz("girar", grados=-90)),
    ],
)
def test_interpretar_frases_validas(frase: str, esperada: OrdenVoz) -> None:
    resultado = interpretar(frase)
    assert resultado.orden == esperada
    assert resultado.motivo == ""


@pytest.mark.parametrize(
    "frase",
    [
        "",
        "   ",
        "[unk]",
        "ve a",
        "once",
        "ve a once",
        "ve a G",
        "G de gato",
        "G once y B dos",
        "G once H cinco",
        "al depósito y a G once",
        "G de bolsa once",
        "G cero",
        "G once doce",
        "hola qué tal",
        "G once patata",
        "enciende la luz",
    ],
)
def test_interpretar_frases_ambiguas_incompletas_y_absurdas(frase: str) -> None:
    resultado = interpretar(frase)
    assert resultado.orden is None
    assert resultado.motivo != ""


def test_vocabulario_vosk_incluye_unk_y_palabras_foneticas() -> None:
    from voz import PALABRAS_FONETICAS

    assert VOCABULARIO_VOSK[-1] == "[unk]"
    assert set(PALABRAS_FONETICAS.values()) == {
        chr(c) for c in range(ord("A"), ord("Z") + 1)
    }
    for palabra in PALABRAS_FONETICAS:
        assert palabra in VOCABULARIO_VOSK


def test_regla_contradiccion_con_palabra_fonetica() -> None:
    mismo_numero = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato siete", texto_libre="siete")
    )
    assert mismo_numero["orden"] == {"accion": "ir", "destino": "G7"}

    libre_parcial = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="ve a bolsa once", texto_libre="eh")
    )
    assert libre_parcial["orden"] is None
    assert libre_parcial["opciones"] == ["B11"]

    libre_vacia = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato once", texto_libre="")
    )
    assert libre_vacia["orden"] is None
    assert libre_vacia["opciones"] == ["G11"]

    frase_ajena = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato once", texto_libre="hola qué tal")
    )
    assert frase_ajena["orden"] is None
    assert frase_ajena["opciones"] == []

    otra_letra_nombre = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato once", texto_libre="dije hache once")
    )
    assert otra_letra_nombre["orden"] is None
    assert otra_letra_nombre["opciones"] == []

    otro_numero = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato siete", texto_libre="ocho")
    )
    assert otro_numero["orden"] is None
    assert otro_numero["opciones"] == []

    otra_casilla = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato siete", texto_libre="mesa siete")
    )
    assert otra_casilla["orden"] is None
    assert otra_casilla["opciones"] == []

    con_negacion = evaluar_reconocimiento(
        ResultadoReconocimiento(texto="gato siete", texto_libre="no vayas a siete")
    )
    assert con_negacion["orden"] is None
    assert con_negacion["opciones"] == []


def test_para_por_voz_no_recibe_409_mientras_ia_piensa(tmp_path: Path) -> None:
    import threading

    ia_en_curso = threading.Event()
    liberar_ia = threading.Event()
    turno = [0]

    def _reconocedor(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        turno[0] += 1
        if turno[0] == 1:
            return ResultadoReconocimiento(
                texto="", texto_libre="llévalo junto a la ventana"
            )
        return ResultadoReconocimiento(texto="para", texto_libre="para")

    def _ia_lenta(_texto: str) -> dict[str, Any]:
        ia_en_curso.set()
        liberar_ia.wait(timeout=3.0)
        return {"accion": "ir", "casilla": "G11", "motivo": ""}

    cliente = _crear_cliente(
        tmp_path, reconocedor=_reconocedor, interpretar_con_ia=_ia_lenta
    )
    resultado_primera: list[Any] = []

    def _lanzar_primera() -> None:
        resultado_primera.append(
            cliente.post(
                f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
                headers=_cabeceras_validas(),
                content=AUDIO_PCM_CORTO,
            )
        )

    hilo = threading.Thread(target=_lanzar_primera)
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
    assert segunda.json()["orden"] == {"accion": "parar", "destino": ""}
    assert resultado_primera[0].status_code == 200


@pytest.mark.parametrize(
    ("cerrado", "libre"),
    [
        ("para", "para el robot ahora mismo"),
        ("para", "para que se va a chocar"),
        ("", "ah pará por dios ya"),
        ("para", "no no para"),
        ("para", "prepara la comida para mañana"),
        ("quieto", "estate quieto"),
        ("frena", "frena ya mismo"),
        ("párate", "párate por favor"),
        ("para", "no pares"),
    ],
)
def test_cualquier_palabra_de_parada_en_cerrada_o_libre_para_siempre(
    tmp_path: Path, cerrado: str, libre: str
) -> None:
    llamadas_ia: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        llamadas_ia.append(texto)
        return {"accion": "ir", "casilla": "G11", "motivo": ""}

    def _reconocedor(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        return ResultadoReconocimiento(texto=cerrado, texto_libre=libre, confianza=0.1)

    cliente = _crear_cliente(
        tmp_path, reconocedor=_reconocedor, interpretar_con_ia=_ia_falsa
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] == {"accion": "parar", "destino": ""}
    assert respuesta.json()["origen"] == ORIGEN_REGLAS
    assert llamadas_ia == []


def test_texto_escrito_con_para_como_preposicion_para_y_explica_sin_consultar_ia(
    tmp_path: Path,
) -> None:
    llamadas_ia: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        llamadas_ia.append(texto)
        return {"accion": "ir", "casilla": "G11", "motivo": ""}

    cliente = _crear_cliente(tmp_path, interpretar_con_ia=_ia_falsa)
    for frase in ("para G11", "ve para G11", "no no para", "frena", "quieto"):
        respuesta = cliente.post(
            "/api/voz/interpretar",
            headers=_cabeceras_validas(),
            json={"texto": frase},
        )
        assert respuesta.status_code == 200
        assert respuesta.json()["orden"] == {"accion": "parar", "destino": ""}
        assert respuesta.json()["origen"] == ORIGEN_REGLAS
        if "G11" in frase:
            assert "ve a G11" in respuesta.json()["motivo"]
    assert llamadas_ia == []


def test_evaluar_reconocimiento_alternativas_letras_parecidas_y_baja_confianza() -> (
    None
):
    ambiguo = evaluar_reconocimiento(
        ResultadoReconocimiento(
            texto="ge once",
            texto_libre="ge once",
            alternativas=("ge once", "be once", "de once"),
        )
    )
    assert ambiguo["orden"] is None
    assert ambiguo["opciones"] == ["G11", "B11", "D11"]
    assert ambiguo["texto"] == "ge once"

    confianza_baja = evaluar_reconocimiento(
        ResultadoReconocimiento(
            texto="pe cinco", texto_libre="pe cinco", confianza=0.45
        )
    )
    assert confianza_baja["orden"] is None
    assert confianza_baja["opciones"] == ["P5"]


# --- Pruebas de doble transcripción, IA local y texto escrito ---


def test_para_en_cualquiera_de_las_dos_transcripciones_no_espera_ia(
    tmp_path: Path,
) -> None:
    llamadas_ia: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        llamadas_ia.append(texto)
        return {"accion": "ir", "casilla": "G11", "motivo": ""}

    def _reconocedor_libre_para(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        return ResultadoReconocimiento(texto="ge once", texto_libre="para")

    cliente = _crear_cliente(
        tmp_path, reconocedor=_reconocedor_libre_para, interpretar_con_ia=_ia_falsa
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] == {"accion": "parar", "destino": ""}
    assert respuesta.json()["origen"] == ORIGEN_REGLAS
    assert respuesta.json()["texto"] == "para"
    assert llamadas_ia == []


def test_contradiccion_entre_transcripciones_no_consulta_ia(tmp_path: Path) -> None:
    recibidos: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        recibidos.append(texto)
        return {"accion": "ir", "casilla": "G11", "motivo": ""}

    def _reconocedor(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        return ResultadoReconocimiento(
            texto="ve a b dos",
            texto_libre="lleva el robot al rincón del fondo",
        )

    cliente = _crear_cliente(
        tmp_path, reconocedor=_reconocedor, interpretar_con_ia=_ia_falsa
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["texto"] == "lleva el robot al rincón del fondo"
    assert datos["orden"] is None
    assert datos["origen"] == ORIGEN_REGLAS
    assert recibidos == []


def test_sin_ia_o_si_falla_ia_muestra_texto_y_motivo(tmp_path: Path) -> None:
    def _reconocedor(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        return ResultadoReconocimiento(
            texto="",
            texto_libre="ponlo junto a la ventana",
        )

    cliente_sin_ia = _crear_cliente(tmp_path, reconocedor=_reconocedor)
    sin_ia = cliente_sin_ia.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert sin_ia.status_code == 200
    assert sin_ia.json()["texto"] == "ponlo junto a la ventana"
    assert sin_ia.json()["orden"] is None
    assert sin_ia.json()["motivo"] != ""

    def _ia_que_falla(_texto: str) -> dict[str, Any]:
        raise RuntimeError("servidor IA caído")

    cliente_con_fallo = _crear_cliente(
        tmp_path, reconocedor=_reconocedor, interpretar_con_ia=_ia_que_falla
    )
    con_fallo = cliente_con_fallo.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert con_fallo.status_code == 200
    assert con_fallo.json()["texto"] == "ponlo junto a la ventana"
    assert con_fallo.json()["orden"] is None
    assert "ia" in con_fallo.json()["motivo"].lower()


def test_ruta_interpretar_texto_funciona_sin_vosk_y_usa_ia_para_frases_libres(
    tmp_path: Path,
) -> None:
    def _ia_falsa(texto: str) -> dict[str, Any]:
        if "caja" in texto:
            return {"accion": "deposito", "casilla": None, "motivo": ""}
        if "inmóvil" in texto:
            return {"accion": "parar", "casilla": None, "motivo": ""}
        return {"accion": "ninguna", "casilla": None, "motivo": "No es una orden"}

    cliente = _crear_cliente(tmp_path / "sin-modelo", interpretar_con_ia=_ia_falsa)

    directa = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "ve a G de gato once"},
    )
    assert directa.status_code == 200
    assert directa.json()["orden"] == {"accion": "ir", "destino": "G11"}
    assert directa.json()["origen"] == ORIGEN_REGLAS

    libre_deposito = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "vuelve a la caja"},
    )
    assert libre_deposito.status_code == 200
    assert libre_deposito.json()["orden"] == {
        "accion": "ir",
        "destino": DEPOSITO_DESTINO,
    }
    assert libre_deposito.json()["origen"] == ORIGEN_IA

    libre_parar = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "quédate inmóvil"},
    )
    assert libre_parar.status_code == 200
    assert libre_parar.json()["orden"] == {"accion": "parar", "destino": ""}
    assert libre_parar.json()["origen"] == ORIGEN_IA


# --- Pruebas de rutas HTTP, límites y seguridad ---


def test_rutas_reconocer_y_estado_con_reconocedor_falso(tmp_path: Path) -> None:
    def _reconocedor_falso(_pcm: bytes, frecuencia: int) -> ResultadoReconocimiento:
        assert frecuencia == FRECUENCIA_PRUEBA
        return ResultadoReconocimiento(
            texto="ve a g de gato once",
            texto_libre="ve a g de gato once",
            confianza=0.95,
        )

    cliente = _crear_cliente(tmp_path, reconocedor=_reconocedor_falso)
    estado = cliente.post("/api/voz/estado", headers=_cabeceras_validas())
    assert estado.status_code == 200
    assert estado.json()["disponible"] is True

    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["texto"] == "ve a g de gato once"
    assert respuesta.json()["orden"] == {"accion": "ir", "destino": "G11"}
    assert respuesta.json()["origen"] == ORIGEN_REGLAS


def test_audio_excesivo_o_frecuencia_invalida_rechazado(tmp_path: Path) -> None:
    def _reconocedor(_pcm: bytes, _hz: int) -> ResultadoReconocimiento:
        return ResultadoReconocimiento(texto="para", texto_libre="para")

    cliente = _crear_cliente(tmp_path, reconocedor=_reconocedor)

    grande = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=bytes(MAX_BYTES_AUDIO + 2),
    )
    assert grande.status_code == 413

    largo_para_hz = cliente.post(
        "/api/voz/reconocer?hz=8000",
        headers=_cabeceras_validas(),
        content=bytes(8000 * 2 * 10),
    )
    assert largo_para_hz.status_code == 413

    hz_invalido = cliente.post(
        "/api/voz/reconocer?hz=1000",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert hz_invalido.status_code == 400


def test_peticiones_sin_token_rechazadas(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path)
    assert cliente.post("/api/voz/estado").status_code == 403
    assert (
        cliente.post("/api/voz/interpretar", json={"texto": "para"}).status_code == 403
    )
    assert (
        cliente.post(
            f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
            content=AUDIO_PCM_CORTO,
        ).status_code
        == 403
    )


def test_sin_vosk_o_sin_modelo_informa_y_no_rompe(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path / "no-existe")
    estado = cliente.post("/api/voz/estado", headers=_cabeceras_validas())
    assert estado.status_code == 200
    assert estado.json()["disponible"] is False
    assert estado.json()["motivo"] != ""

    reconocer = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert reconocer.status_code == 503
    assert reconocer.json()["error"] != ""


def test_modelo_real_vosk_silencio() -> None:
    if importlib.util.find_spec("vosk") is None:
        pytest.skip("vosk no está instalado en el entorno")
    if not CARPETA_MODELO_DEFECTO.is_dir():
        pytest.skip("No existe el modelo real de Vosk en el equipo")
    cliente = _crear_cliente(CARPETA_MODELO_DEFECTO)
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=bytes(FRECUENCIA_PRUEBA * 2),
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] is None


def test_vocabulario_vosk_existe_en_modelo_real() -> None:
    if importlib.util.find_spec("vosk") is None:
        pytest.skip("vosk no está instalado en el entorno")
    if not CARPETA_MODELO_DEFECTO.is_dir():
        pytest.skip("No existe el modelo real de Vosk en el equipo")
    import vosk

    from voz import _resolver_carpeta_modelo

    ruta_modelo = _resolver_carpeta_modelo(CARPETA_MODELO_DEFECTO)
    if ruta_modelo is None:
        pytest.skip("No existe el modelo real de Vosk en el equipo")
    vosk.SetLogLevel(-1)
    modelo = vosk.Model(str(ruta_modelo))
    desconocidas = [
        palabra
        for palabra in VOCABULARIO_VOSK
        if palabra != "[unk]" and modelo.vosk_model_find_word(palabra) < 0
    ]
    assert desconocidas == []


def test_error_interprete_propaga_mensaje_al_usuario(tmp_path: Path) -> None:
    class ErrorInterprete(RuntimeError):
        pass

    def _ia_con_error(_texto: str) -> dict[str, Any]:
        raise ErrorInterprete("Elige una IA y un modelo en Configuración.")

    cliente = _crear_cliente(tmp_path, interpretar_con_ia=_ia_con_error)
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "llévalo a la esquina"},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] is None
    assert respuesta.json()["motivo"] == "Elige una IA y un modelo en Configuración."


# --- Pruebas de órdenes de giro ---


@pytest.mark.parametrize(
    ("frase", "grados_esperados", "destino_esperado"),
    [
        ("Gira el robot 90º a la derecha", -90, "Girar 90° a la derecha"),
        ("Gira el robot 90° a la izquierda", 90, "Girar 90° a la izquierda"),
        ("girar la base 45 grados hacia la derecha", -45, "Girar 45° a la derecha"),
        ("gírate 180 grados a la izquierda", 180, "Girar 180° a la izquierda"),
        ("rota 30° hacia la izquierda", 30, "Girar 30° a la izquierda"),
        ("gira a la izquierda 45 grados", 45, "Girar 45° a la izquierda"),
        ("gira a la derecha", -90, "Girar 90° a la derecha"),
        ("gira a la izquierda", 90, "Girar 90° a la izquierda"),
        ("gira la base hacia la derecha", -90, "Girar 90° a la derecha"),
        ("gira noventa grados a la derecha", -90, "Girar 90° a la derecha"),
        (
            "gira cuarenta y cinco grados a la izquierda",
            45,
            "Girar 45° a la izquierda",
        ),
        (
            "gira ciento ochenta grados a la derecha",
            -180,
            "Girar 180° a la derecha",
        ),
        (
            "gira ciento treinta y cinco grados a la izquierda",
            135,
            "Girar 135° a la izquierda",
        ),
        ("gira cien grados a la izquierda", 100, "Girar 100° a la izquierda"),
        ("gira veintiún grados a la derecha", -21, "Girar 21° a la derecha"),
        ("gira treinta y un grados a la izquierda", 31, "Girar 31° a la izquierda"),
        ("gira cinco grados a la derecha", -5, "Girar 5° a la derecha"),
        ("media vuelta", 180, "Girar 180° a la izquierda"),
        ("da media vuelta", 180, "Girar 180° a la izquierda"),
        ("date la vuelta", 180, "Girar 180° a la izquierda"),
        ("media vuelta a la derecha", -180, "Girar 180° a la derecha"),
    ],
)
def test_interpretar_giros_validos(
    frase: str, grados_esperados: int, destino_esperado: str
) -> None:
    resultado = interpretar(frase)
    assert resultado.orden == OrdenVoz("girar", grados=grados_esperados)
    assert resultado.orden.destino == destino_esperado
    assert resultado.motivo == ""


@pytest.mark.parametrize(
    "frase",
    [
        "gira",
        "gira el robot",
        "gira 90 grados",
        "gira 90º",
        "gira 90 grados a la izquierda y a la derecha",
        "gira izquierda derecha",
        "gira 45 y 90 grados a la derecha",
        "gira 45 90 grados a la izquierda",
        "media vuelta 90 grados",
        "gira 45.5 grados a la derecha",
        "gira 45,5 grados a la izquierda",
        "gira 45.5º a la derecha",
        "gira 45 coma 5 grados a la derecha",
        "gira 45 punto 5 grados a la izquierda",
        "gira 90 y medio grados a la derecha",
        "gira 0 grados a la derecha",
        "gira 4 grados a la izquierda",
        "gira un grado a la derecha",
        "gira 181 grados a la derecha",
        "gira 200 grados a la izquierda",
        "gira doscientos grados a la derecha",
        "gira -90 grados a la derecha",
        "gira −90 a la izquierda",
        "gira (-90) a la izquierda",
        "gira a la derecha:−90",
        "gira [−90] a la derecha",
        "gira −noventa a la izquierda",
        "gira menos 90 grados a la izquierda",
        "gira a la derecha 90/2",
        "gira a la derecha 90½",
        "gira a la derecha 40 y 40",
        "gira a la derecha A 11",
        "gira a la derecha a once",
        "gira a la derecha te once",
        "a la derecha A 11",
        "gira a la derecha o a la derecha",
        "gira un poco",
        "no gires",
        "no gires a la derecha",
        "no gires 90 grados a la izquierda",
        "nunca gires a la derecha",
        "no des media vuelta",
        "no te des la vuelta",
        "gira grados a la derecha",
        "gira º a la derecha",
        "gira a G11",
        "gira hacia G11",
        "gira a la casilla G11",
        "gira 90 metros a la derecha",
        "gira 90 grados a la derecha y ve a G11",
        "derecha",
        "a la derecha",
        "derecha 11",
        "derecha once",
        "G treinta y un",
    ],
)
def test_interpretar_giros_invalidos_y_sin_confusion(frase: str) -> None:
    resultado = interpretar(frase)
    assert resultado.orden is None
    assert resultado.motivo != ""


def test_regresiones_normalizacion_casillas() -> None:
    assert interpretar("G11º").orden == OrdenVoz("ir", "G11")
    assert interpretar("G11°").orden == OrdenVoz("ir", "G11")
    assert interpretar("G treinta y un").orden is None


def test_parada_tiene_prioridad_sobre_giro() -> None:
    for frase in ("para de girar", "para el giro", "frena el giro", "detente y gira"):
        resultado = interpretar(frase)
        assert resultado.orden == OrdenVoz("parar")


@pytest.mark.parametrize(
    ("reconocimiento", "esperada"),
    [
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha", "gira noventa grados a la derecha"
            ),
            {"accion": "girar", "destino": "Girar 90° a la derecha", "grados": -90},
        ),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha", "noventa grados a la derecha"
            ),
            {"accion": "girar", "destino": "Girar 90° a la derecha", "grados": -90},
        ),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha", "gira noventa grados a la izquierda"
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha",
                "gira cuarenta y cinco grados a la derecha",
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira cuarenta y cinco grados a la derecha", "a la derecha"
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha", "no gires a la derecha"
            ),
            None,
        ),
        (ResultadoReconocimiento("gira a la derecha", "hola qué tal"), None),
        (
            ResultadoReconocimiento(
                "gira a la derecha", "la botella está a la derecha"
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira once grados a la derecha", "ve a la casilla G once a la derecha"
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira once grados a la derecha", "la casilla G once está a la derecha"
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira a la derecha", "gira a la derecha 90 y 90 grados"
            ),
            None,
        ),
        (
            ResultadoReconocimiento("gira a la derecha", "90 metros a la derecha"),
            None,
        ),
        (ResultadoReconocimiento("gira a la derecha", "derecha grados"), None),
        (ResultadoReconocimiento("media vuelta", "media vuelta y ve a G11"), None),
        (ResultadoReconocimiento("media vuelta", "media vuelta y media vuelta"), None),
        (ResultadoReconocimiento("gato once", "gira once grados"), None),
        (ResultadoReconocimiento("gato once", "once grados a la derecha"), None),
        (ResultadoReconocimiento("gato once", "gira a la derecha"), None),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha",
                "gira noventa grados a la derecha",
                alternativas=(
                    "gira noventa grados a la derecha",
                    "gira noventa grados a la izquierda",
                ),
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira a la derecha", "", alternativas=("gato once",)
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira cinco grados a la derecha",
                "gira 5 a la derecha",
                alternativas=("gato cinco",),
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha",
                "gira noventa grados a la derecha",
                confianza=0.4,
            ),
            None,
        ),
        (
            ResultadoReconocimiento(
                "gira noventa grados a la derecha", "para de girar"
            ),
            {"accion": "parar", "destino": ""},
        ),
        (
            ResultadoReconocimiento("gira a la derecha", "", alternativas=("para",)),
            {"accion": "parar", "destino": ""},
        ),
        (
            ResultadoReconocimiento(
                "gira a la derecha",
                "gira a la derecha",
                alternativas=("para de girar",),
            ),
            {"accion": "parar", "destino": ""},
        ),
    ],
)
def test_evaluar_reconocimiento_giro_y_alternativas(
    reconocimiento: ResultadoReconocimiento, esperada: dict[str, Any] | None
) -> None:
    resultado = evaluar_reconocimiento(reconocimiento)
    assert resultado["orden"] == esperada
    if esperada is None:
        assert resultado["motivo"] != ""
        assert resultado["opciones"] == []


@pytest.mark.parametrize(
    "reconocimiento",
    [
        ResultadoReconocimiento("gira a la derecha", "gira a la izquierda"),
        ResultadoReconocimiento("ve a g once", "gira a la izquierda"),
        ResultadoReconocimiento(
            "gira a la izquierda", "gira a la izquierda", confianza=0.4
        ),
        ResultadoReconocimiento("no gires a la izquierda", "no gires a la izquierda"),
        ResultadoReconocimiento("gira 300 a la izquierda", "gira 300 a la izquierda"),
        ResultadoReconocimiento(
            "gira a la derecha y a la izquierda", "gira a la derecha y a la izquierda"
        ),
        ResultadoReconocimiento("gira 90°", "gira 90°"),
        ResultadoReconocimiento("no vayas a G11", "no vayas a G11"),
        ResultadoReconocimiento("no te muevas más", "no te muevas más"),
        ResultadoReconocimiento("no hace falta que gires", "no hace falta que gires"),
        ResultadoReconocimiento(
            "si ves una pieza ve a G11", "si ves una pieza ve a G11"
        ),
        ResultadoReconocimiento("luego irás a G11", "luego irás a G11"),
        ResultadoReconocimiento("ayer fuiste a G11", "ayer fuiste a G11"),
        ResultadoReconocimiento("¿vas a ir a G11?", "¿vas a ir a G11?"),
        ResultadoReconocimiento("300 grados a la derecha", "300 grados a la derecha"),
        ResultadoReconocimiento("izquierda y derecha", "izquierda y derecha"),
        ResultadoReconocimiento("a la derecha A 11", "a la derecha A 11"),
        ResultadoReconocimiento("gira a la derecha:−90", "gira a la derecha:−90"),
        ResultadoReconocimiento(
            "gira −noventa a la izquierda", "gira −noventa a la izquierda"
        ),
        ResultadoReconocimiento("gira un poco", "gira un poco"),
        ResultadoReconocimiento(
            "gira a la derecha",
            "gira a la derecha",
            alternativas=("no gires a la derecha",),
        ),
        ResultadoReconocimiento(
            "gira a la derecha", "", alternativas=("gira 300 a la derecha",)
        ),
        ResultadoReconocimiento("gato once", "ayer fuiste a G11"),
        ResultadoReconocimiento("gato once", "luego irás a G11"),
        ResultadoReconocimiento(
            "ruido", "gira a la derecha", alternativas=("gato once",)
        ),
        ResultadoReconocimiento("ruido", "G11", alternativas=("gira a la izquierda",)),
    ],
)
def test_rechazos_seguridad_no_consultan_ia(
    tmp_path: Path, reconocimiento: ResultadoReconocimiento
) -> None:
    llamadas_ia: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        llamadas_ia.append(texto)
        return {"accion": "girar", "casilla": None, "grados": 90, "motivo": ""}

    cliente = _crear_cliente(
        tmp_path,
        reconocedor=lambda _pcm, _hz: reconocimiento,
        interpretar_con_ia=_ia_falsa,
    )
    respuesta = cliente.post(
        f"/api/voz/reconocer?hz={FRECUENCIA_PRUEBA}",
        headers=_cabeceras_validas(),
        content=AUDIO_PCM_CORTO,
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["orden"] is None
    assert respuesta.json()["origen"] == ORIGEN_REGLAS
    assert llamadas_ia == []


@pytest.mark.parametrize(
    ("frase", "respuesta_ia", "orden_esperada"),
    [
        (
            "quiero que el robot vaya a la columna G, fila once",
            {"accion": "ir", "casilla": "G11", "motivo": ""},
            {"accion": "ir", "destino": "G11"},
        ),
        (
            "acércate a donde está la ge once, por favor",
            {"accion": "ir", "casilla": "G11", "motivo": ""},
            {"accion": "ir", "destino": "G11"},
        ),
        (
            "lleva esto a la caja por favor",
            {"accion": "deposito", "casilla": None, "motivo": ""},
            {"accion": "ir", "destino": DEPOSITO_DESTINO},
        ),
        (
            "orienta el robot cuarenta y cinco grados hacia la derecha",
            {"accion": "girar", "casilla": None, "grados": -45, "motivo": ""},
            {"accion": "girar", "destino": "Girar 45° a la derecha", "grados": -45},
        ),
        (
            "orienta el robot hacia la derecha por favor",
            {"accion": "girar", "casilla": None, "grados": -90, "motivo": ""},
            {"accion": "girar", "destino": "Girar 90° a la derecha", "grados": -90},
        ),
    ],
)
def test_frase_libre_respaldada_si_consulta_ia(
    tmp_path: Path,
    frase: str,
    respuesta_ia: dict[str, Any],
    orden_esperada: dict[str, Any],
) -> None:
    recibidos: list[str] = []

    def _ia_falsa(texto: str) -> dict[str, Any]:
        recibidos.append(texto)
        return respuesta_ia

    cliente = _crear_cliente(tmp_path, interpretar_con_ia=_ia_falsa)
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": frase},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["origen"] == ORIGEN_IA
    assert respuesta.json()["orden"] == orden_esperada
    assert recibidos == [frase]


@pytest.mark.parametrize(
    ("frase", "respuesta_ia"),
    [
        ("enciende la luz", {"accion": "ir", "casilla": "G11", "motivo": ""}),
        ("enciende la luz", {"accion": "deposito", "casilla": None, "motivo": ""}),
        (
            "enciende la luz",
            {"accion": "girar", "casilla": None, "grados": -90, "motivo": ""},
        ),
        (
            "llévalo a la esquina G11 o H3",
            {"accion": "ir", "casilla": "G11", "motivo": ""},
        ),
        (
            "orienta la base hacia la derecha 45 grados",
            {"accion": "girar", "casilla": None, "grados": 45, "motivo": ""},
        ),
    ],
)
def test_ia_no_respaldada_por_texto_rechazada(
    tmp_path: Path, frase: str, respuesta_ia: dict[str, Any]
) -> None:
    cliente = _crear_cliente(tmp_path, interpretar_con_ia=lambda _texto: respuesta_ia)
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": frase},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["origen"] == ORIGEN_IA
    assert respuesta.json()["orden"] is None
    assert respuesta.json()["motivo"].startswith("La IA propuso ")
    assert "pero no lo has dicho" in respuesta.json()["motivo"]


@pytest.mark.parametrize(
    ("respuesta_ia", "orden_esperada"),
    [
        ({"accion": "girar", "casilla": None, "grados": True, "motivo": ""}, None),
        ({"accion": "girar", "casilla": None, "grados": -181, "motivo": ""}, None),
        ({"accion": "girar", "casilla": None, "grados": 90.0, "motivo": ""}, None),
        ({"accion": "girar", "casilla": "G11", "grados": -90, "motivo": ""}, None),
        ({"accion": "ir", "casilla": "G11", "grados": -90, "motivo": ""}, None),
    ],
)
def test_validacion_ia_giro_en_voz(
    tmp_path: Path,
    respuesta_ia: dict[str, Any],
    orden_esperada: dict[str, Any] | None,
) -> None:
    cliente = _crear_cliente(tmp_path, interpretar_con_ia=lambda _texto: respuesta_ia)
    respuesta = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "orienta la base hacia la derecha"},
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["origen"] == ORIGEN_IA
    assert respuesta.json()["orden"] == orden_esperada


def test_giro_cerrada_con_unk_exige_confirmacion_libre() -> None:
    from voz import _extraer_resultado_vosk

    incompleto = _extraer_resultado_vosk(
        {"alternatives": [{"text": "gira [unk] a la derecha"}]}, ""
    )
    assert evaluar_reconocimiento(incompleto)["orden"] is None

    confirmado = _extraer_resultado_vosk(
        {"alternatives": [{"text": "gira [unk] a la derecha"}]}, "gira a la derecha"
    )
    assert evaluar_reconocimiento(confirmado)["orden"] == {
        "accion": "girar",
        "destino": "Girar 90° a la derecha",
        "grados": -90,
    }

    parcial = _extraer_resultado_vosk(
        {"alternatives": [{"text": "gira [unk] a la derecha"}]}, "a la derecha"
    )
    assert evaluar_reconocimiento(parcial)["orden"] is None


def test_afirmacion_si_en_vosk_y_condicional_bloqueada() -> None:
    con_si_libre = evaluar_reconocimiento(
        ResultadoReconocimiento("gira a la derecha", "sí gira a la derecha")
    )
    assert con_si_libre["orden"] == {
        "accion": "girar",
        "destino": "Girar 90° a la derecha",
        "grados": -90,
    }
    casilla_con_si = evaluar_reconocimiento(
        ResultadoReconocimiento("gato once", "sí gato once")
    )
    assert casilla_con_si["orden"] == {"accion": "ir", "destino": "G11"}
    condicional = evaluar_reconocimiento(
        ResultadoReconocimiento("gato once", "si ves una pieza ve a G11")
    )
    assert condicional["orden"] is None


def test_motivos_claros_y_sin_letras_confundibles() -> None:
    import voz

    assert not hasattr(voz, "LETRAS_CONFUNDIBLES")
    negacion = interpretar("no quiero que vayas a G11")
    assert negacion.orden is None
    assert "negación" in negacion.motivo.lower()
    impreciso = interpretar("gira un poco")
    assert impreciso.orden is None
    assert "grados" in impreciso.motivo.lower()


def test_json_giro_e_ir_sin_grados(tmp_path: Path) -> None:
    cliente = _crear_cliente(tmp_path)
    giro = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "Gira el robot 90º a la derecha"},
    )
    assert giro.json()["orden"] == {
        "accion": "girar",
        "destino": "Girar 90° a la derecha",
        "grados": -90,
    }
    casilla = cliente.post(
        "/api/voz/interpretar",
        headers=_cabeceras_validas(),
        json={"texto": "ve a D11"},
    )
    assert casilla.json()["orden"] == {"accion": "ir", "destino": "D11"}
    assert "grados" not in casilla.json()["orden"]


def test_vocabulario_vosk_incluye_palabras_de_giro() -> None:
    for palabra in (
        "gira",
        "girar",
        "rota",
        "rotar",
        "robot",
        "base",
        "grado",
        "grados",
        "derecha",
        "izquierda",
        "media",
        "vuelta",
        "date",
        "cien",
        "ciento",
    ):
        assert palabra in VOCABULARIO_VOSK
