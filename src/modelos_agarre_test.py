"""Añadir, elegir y quitar modelos con Hugging Face y el servidor simulados."""

import json
import shutil
from types import SimpleNamespace

import numpy as np
import pytest
from huggingface_hub.errors import HFValidationError
from safetensors.numpy import load_file, save_file

import modelos_agarre as modelos

# --- Constantes ---

CONFIGURACION = {
    "type": "pi05",
    "chunk_size": 50,
    "input_features": {
        "observation.state": {"type": "STATE", "shape": [9]},
        "observation.images.left_wrist_0_rgb": {"shape": [3, 480, 640]},
        "observation.images.base_0_rgb": {"shape": [3, 480, 640]},
    },
}
REPOSITORIO = "alguien/mi-agarre"


# --- Internas ---


def _modelo(carpeta, valor=1.0, ancho=4, de_mas=(), **cambios):
    carpeta.mkdir(parents=True)
    (carpeta / "config.json").write_text(json.dumps({**CONFIGURACION, **cambios}))
    for nombre in modelos.ESTADISTICAS:
        claves = ("action.q01", *de_mas)
        save_file({c: np.full(9, valor) for c in claves}, carpeta / nombre)
    save_file({"capa": np.full((2, ancho), valor)}, carpeta / modelos.PESOS)
    for nombre in ("policy_preprocessor.json", "policy_postprocessor.json"):
        (carpeta / nombre).write_text(json.dumps({"de": valor}))
    (carpeta / "tokenizer").mkdir()
    (carpeta / "tokenizer/tokenizer.json").write_text(str(valor))
    return carpeta


def _contenido(carpeta):
    return {r: r.read_bytes() for r in carpeta.rglob("*") if r.is_file()}


@pytest.fixture
def casa(tmp_path, monkeypatch):
    monkeypatch.setattr(modelos, "COPIAS", tmp_path / "checkpoints")
    monkeypatch.setattr(modelos, "ELEGIDO", tmp_path / "ajustes/modelo_agarre")
    monkeypatch.setattr(modelos, "MARGEN_DISCO", 0)
    _modelo(tmp_path / "checkpoints/last/pretrained_model", valor=0.0)
    return tmp_path


@pytest.fixture
def hugging_face(casa, monkeypatch):
    origen = _modelo(casa / "remoto", valor=7.0)
    pedidos = []

    def _informacion(_api, repositorio, files_metadata):
        if "/" not in repositorio:
            raise HFValidationError
        archivos = [
            SimpleNamespace(rfilename=r.name, size=r.stat().st_size)
            for r in origen.iterdir()
            if r.is_file()
        ]
        return SimpleNamespace(sha="abc", siblings=archivos)

    def _descargar(repositorio, revision, local_dir, allow_patterns):
        pedidos.append((revision, allow_patterns))
        local_dir.mkdir(exist_ok=True)
        for nombre in allow_patterns:
            shutil.copyfile(origen / nombre, local_dir / nombre)

    monkeypatch.setattr(modelos.HfApi, "model_info", _informacion)
    monkeypatch.setattr(modelos, "snapshot_download", _descargar)
    return SimpleNamespace(origen=origen, pedidos=pedidos)


# --- Pruebas ---


def test_del_usuario_solo_entran_los_pesos_y_las_estadisticas(casa):
    fabrica = _contenido(casa / "checkpoints/last")
    suyo = _modelo(casa / "suyo/pretrained_model", valor=5.0, de_mas=("raro",))
    antes = _contenido(suyo)
    nuevo = modelos.anadir(str(casa / "suyo"))
    montado = casa / "checkpoints" / nuevo / "pretrained_model"
    assert (montado / modelos.PESOS).read_bytes() == antes[suyo / modelos.PESOS]
    assert not (montado / modelos.PESOS).samefile(suyo / modelos.PESOS)
    for nombre in modelos.ESTADISTICAS:
        guardadas = load_file(montado / nombre)
        assert list(guardadas) == ["action.q01"] and guardadas["action.q01"][0] == 5.0
    assert json.loads((montado / "policy_preprocessor.json").read_text()) == {"de": 0.0}
    assert (montado / "tokenizer/tokenizer.json").read_text() == "0.0"
    assert (
        _contenido(suyo) == antes and _contenido(casa / "checkpoints/last") == fabrica
    )


@pytest.mark.parametrize(
    "cambios",
    [
        {"type": "act"},
        {"chunk_size": 25},
        {"use_relative_actions": True},
        {"input_features": {}},
        {"input_features": None},
        {"input_features": dict(reversed(CONFIGURACION["input_features"].items()))},
        {"ancho": 5},
    ],
)
def test_rechaza_un_modelo_que_no_es_como_el_nuestro(casa, cambios):
    suyo = _modelo(casa / "suyo", **cambios)
    with pytest.raises(modelos.ErrorModelo):
        modelos.anadir(str(suyo))
    assert [m["id"] for m in modelos.listar()] == ["last"]


@pytest.mark.parametrize("nombre", modelos.DEL_USUARIO)
@pytest.mark.parametrize("recorte", [None, 20])
def test_rechaza_un_modelo_incompleto(casa, nombre, recorte):
    archivo = _modelo(casa / "suyo") / nombre
    if recorte:
        archivo.write_bytes(archivo.read_bytes()[:-recorte])
    else:
        archivo.unlink()
    with pytest.raises(modelos.ErrorModelo):
        modelos.anadir(str(casa / "suyo"))


def test_descarga_una_sola_version_y_solo_lo_necesario(casa, hugging_face):
    nuevo = modelos.anadir(REPOSITORIO)
    assert {revision for revision, _ in hugging_face.pedidos} == {"abc"}
    bajados = [nombre for _, nombres in hugging_face.pedidos for nombre in nombres]
    assert sorted(bajados) == sorted(modelos.DEL_USUARIO)
    assert modelos.listar()[1] == {"id": nuevo, "nombre": REPOSITORIO}
    assert not list((casa / "checkpoints").glob(".modelo-lekiwi-*"))


def test_no_baja_los_pesos_si_los_ajustes_no_sirven(hugging_face):
    (hugging_face.origen / "config.json").write_text("{}")
    with pytest.raises(modelos.ErrorModelo):
        modelos.anadir(REPOSITORIO)
    assert all(modelos.PESOS not in nombres for _, nombres in hugging_face.pedidos)


def test_un_corte_no_entra_en_la_lista_ni_deja_restos(casa, hugging_face, monkeypatch):
    descargar = modelos.snapshot_download

    def _cortar(*argumentos, allow_patterns, **resto):
        if modelos.PESOS in allow_patterns:
            raise ConnectionError
        descargar(*argumentos, allow_patterns=allow_patterns, **resto)

    monkeypatch.setattr(modelos, "snapshot_download", _cortar)
    with pytest.raises(modelos.ErrorModelo, match="cortado"):
        modelos.anadir(REPOSITORIO)
    assert len(modelos.listar()) == 1
    assert not list((casa / "checkpoints").glob(".modelo-lekiwi-*"))
    monkeypatch.setattr(modelos, "snapshot_download", descargar)
    modelos.anadir(REPOSITORIO)
    assert len(modelos.listar()) == 2


@pytest.mark.parametrize("origen", ["sin-barra", "/no/existe"])
def test_un_nombre_mal_escrito_se_explica(hugging_face, origen):
    with pytest.raises(modelos.ErrorModelo):
        modelos.anadir(origen)


def test_sin_sitio_no_empieza(casa, monkeypatch):
    monkeypatch.setattr(modelos, "MARGEN_DISCO", 1 << 60)
    with pytest.raises(modelos.ErrorModelo, match="GB libres"):
        modelos.anadir(str(_modelo(casa / "suyo")))


def test_limpia_lo_que_dejo_un_apagon_sin_seguir_enlaces(casa):
    ajena = _modelo(casa / "ajena")
    (casa / "checkpoints/.modelo-lekiwi-enlace").symlink_to(ajena)
    (casa / "checkpoints/.modelo-lekiwi-cortado").mkdir()
    modelos.anadir(str(ajena))
    assert (ajena / modelos.PESOS).exists()
    assert not (casa / "checkpoints/.modelo-lekiwi-cortado").exists()


def test_mientras_cambia_no_se_puede_quitar_el_anterior(casa, monkeypatch):
    primero = modelos.anadir(str(_modelo(casa / "uno")))
    (casa / "checkpoints" / primero).rename(casa / "checkpoints/1")
    modelos.elegir("1")

    def _servir():
        with pytest.raises(modelos.ErrorModelo):
            modelos.quitar("1")

    monkeypatch.setattr(modelos, "servir", _servir)
    modelos.GestorModelos()._cambiar("last")
    assert (casa / "checkpoints/1").exists()


def test_si_el_anterior_no_se_cierra_no_arranca_otro_encima(monkeypatch):
    lanzados = []
    monkeypatch.setattr(modelos, "ESPERA_CIERRE_S", 0)
    monkeypatch.setattr(modelos, "_escuchando", lambda: False)
    monkeypatch.setattr(
        modelos.subprocess,
        "run",
        lambda orden, **_: lanzados.append(orden[0]) or SimpleNamespace(returncode=0),
    )
    with pytest.raises(modelos.ErrorModelo, match="no se cierra"):
        modelos.servir()
    assert "bash" not in lanzados


def test_sin_hilos_no_se_queda_ocupado(monkeypatch):
    def _sin_hilos(*_, **__):
        raise RuntimeError

    monkeypatch.setattr(modelos.threading, "Thread", _sin_hilos)
    gestor = modelos.GestorModelos()
    gestor.anadir("alguien/algo")
    assert not gestor.ocupado() and gestor._aviso


def test_dos_a_la_vez_no(casa):
    suyo = _modelo(casa / "suyo")
    with modelos._en_exclusiva(), pytest.raises(modelos.ErrorModelo):
        modelos.anadir(str(suyo))


def test_quitar_solo_borra_lo_que_anadio_la_app(casa):
    suyo = _modelo(casa / "suyo")
    antes = _contenido(suyo)
    nuevo = modelos.anadir(str(suyo))
    entrenamiento = _modelo(casa / "checkpoints/002000/pretrained_model")
    for ajeno in ("last", "002000", "../suyo", "", "."):
        with pytest.raises(modelos.ErrorModelo):
            modelos.quitar(ajeno)
    modelos.elegir(nuevo)
    with pytest.raises(modelos.ErrorModelo, match="en uso"):
        modelos.quitar(nuevo)
    modelos.elegir("last")
    modelos.quitar(nuevo)
    assert _contenido(suyo) == antes and entrenamiento.exists()
    assert [m["id"] for m in modelos.listar()] == ["last"]


@pytest.mark.parametrize("escrito", ["", "../x", "20260101000000", "\0"])
def test_un_ajuste_roto_vuelve_al_nuestro(casa, escrito):
    modelos.elegir("last")
    modelos.ELEGIDO.write_text(escrito)
    assert modelos.elegido() == "last"


@pytest.mark.parametrize("arranca", [True, False])
def test_si_el_suyo_no_arranca_sigue_el_de_antes(casa, monkeypatch, arranca):
    nuevo = modelos.anadir(str(_modelo(casa / "suyo")))
    servidos = []

    def _servir():
        servidos.append(modelos.elegido())
        if servidos[-1] == nuevo and not arranca:
            raise modelos.ErrorModelo("No ha arrancado.")

    monkeypatch.setattr(modelos, "servir", _servir)
    gestor = modelos.GestorModelos()
    gestor._trabajar(lambda: gestor._cambiar(nuevo))
    assert servidos == ([nuevo] if arranca else [nuevo, "last"])
    assert modelos.elegido() == (nuevo if arranca else "last")
    assert gestor.estado()["aviso"] and not gestor.ocupado()


def test_si_tampoco_vuelve_el_de_antes_se_dice(casa, monkeypatch):
    nuevo = modelos.anadir(str(_modelo(casa / "suyo")))

    def _servir():
        raise OSError

    monkeypatch.setattr(modelos, "servir", _servir)
    gestor = modelos.GestorModelos()
    gestor._trabajar(lambda: gestor._cambiar(nuevo))
    assert "se ha quedado parado" in gestor.estado()["aviso"]
    assert modelos.elegido() == "last" and not gestor.ocupado()


def test_valida_lo_que_publica_y_no_solo_lo_que_leyo(casa, monkeypatch):
    suyo = _modelo(casa / "suyo")
    validar = modelos._validar_pesos

    def _cambia_mientras_se_copia(carpeta):
        validar(carpeta)
        save_file({"action.q01": np.zeros(12)}, suyo / modelos.ESTADISTICAS[0])

    monkeypatch.setattr(modelos, "_validar_pesos", _cambia_mientras_se_copia)
    with pytest.raises(modelos.ErrorModelo):
        modelos.anadir(str(suyo))
    assert [m["id"] for m in modelos.listar()] == ["last"]
