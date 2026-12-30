"""Pruebas de gestión de demos con datasets LeRobot reales en carpeta temporal."""

from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from lerobot.datasets.lerobot_dataset import LeRobotDataset

import demos
import grabacion_dataset

# --- Constantes ---

FORMA_IMAGEN = (48, 64, 3)
FOTOGRAMAS_DEMO = 30
DIMENSION_ESTADO = 9
MUESTRAS_INICIALES = (
    ("2x2", "azul", "A1", 1.2),
    ("2x4", "verde", "B2", 2.5),
    ("2x6", "naranja", "C3", 3.1),
)
ESTADOS_BASE = {
    "arm_shoulder_pan.pos": float,
    "arm_shoulder_lift.pos": float,
    "arm_elbow_flex.pos": float,
    "arm_wrist_flex.pos": float,
    "arm_wrist_roll.pos": float,
    "arm_gripper.pos": float,
    "x.vel": float,
    "y.vel": float,
    "theta.vel": float,
}


# --- Tipos ---


class ClienteSimulado:
    def __init__(self) -> None:
        self.observation_features = {
            **ESTADOS_BASE,
            "front": FORMA_IMAGEN,
            "wrist": FORMA_IMAGEN,
        }
        self.action_features = dict(ESTADOS_BASE)


# --- Internas ---


def _grabar_demo(carpeta: Path, indice: int, muestra: tuple[str, str, str, float]):
    tamano, color, lugar, segundos = muestra
    ficha = {
        "indice": indice,
        "tamano": tamano,
        "color": color,
        "lugar": lugar,
        "segundos": segundos,
        "fps_real": float(grabacion_dataset.FPS),
        "fotogramas_repetidos_pct": 0.0,
    }
    escritura = grabacion_dataset.Escritura(ficha)
    observacion = {
        "observation.state": np.full(DIMENSION_ESTADO, indice + 1, dtype=np.float32),
        "front": np.full(FORMA_IMAGEN, (indice + 1) * 40, dtype=np.uint8),
        "wrist": np.full(FORMA_IMAGEN, (indice + 1) * 60, dtype=np.uint8),
    }
    accion = {"action": np.full(DIMENSION_ESTADO, indice + 1, dtype=np.float32)}
    for _ in range(FOTOGRAMAS_DEMO):
        escritura.agregar(observacion, accion)
    escritura.terminar(ficha)
    grabacion_dataset.Archivo(carpeta, ClienteSimulado()).escribir(escritura)


def _crear_dataset(carpeta: Path, muestras=MUESTRAS_INICIALES) -> Path:
    for indice, muestra in enumerate(muestras):
        _grabar_demo(carpeta, indice, muestra)
    return carpeta


def _abrir_con_app(carpeta: Path) -> list[dict]:
    archivo = grabacion_dataset.Archivo(carpeta, ClienteSimulado())
    with ExitStack() as pila:
        return archivo.iniciar(pila)


def _instantanea(carpeta: Path) -> dict[Path, bytes]:
    return {
        ruta.relative_to(carpeta): ruta.read_bytes()
        for ruta in sorted(carpeta.rglob("*"))
        if ruta.is_file()
    }


@pytest.fixture
def carpeta_dataset(tmp_path: Path) -> Path:
    return _crear_dataset(tmp_path / "agarre_lego")


# --- Pruebas ---


def test_listar_vacio_y_con_demos(tmp_path: Path):
    vacia = tmp_path / "agarre_lego"
    assert demos.listar(vacia) == []
    vacia.mkdir()
    assert demos.listar(vacia) == []

    _crear_dataset(vacia)
    assert demos.listar(vacia) == [
        {"numero": 0, "pieza": "2x2", "color": "azul", "lugar": "A1", "segundos": 1.2},
        {"numero": 1, "pieza": "2x4", "color": "verde", "lugar": "B2", "segundos": 2.5},
        {
            "numero": 2,
            "pieza": "2x6",
            "color": "naranja",
            "lugar": "C3",
            "segundos": 3.1,
        },
    ]


def test_borrar_demo_intermedia_reabre_y_graba_con_la_app(carpeta_dataset: Path):
    demos.borrar(1, carpeta_dataset)

    listado = demos.listar(carpeta_dataset)
    assert [(item["numero"], item["pieza"], item["color"]) for item in listado] == [
        (0, "2x2", "azul"),
        (1, "2x6", "naranja"),
    ]
    assert demos.puede_deshacer(carpeta_dataset)

    fichas_abiertas = _abrir_con_app(carpeta_dataset)
    assert [ficha["color"] for ficha in fichas_abiertas] == ["azul", "naranja"]

    _grabar_demo(carpeta_dataset, 2, ("2x4", "blanco", "D4", 1.8))
    fichas_finales = _abrir_con_app(carpeta_dataset)
    assert [ficha["color"] for ficha in fichas_finales] == [
        "azul",
        "naranja",
        "blanco",
    ]

    leido = LeRobotDataset(grabacion_dataset.REPOSITORIO, root=carpeta_dataset)
    assert leido.meta.total_episodes == 3
    assert leido.meta.total_frames == FOTOGRAMAS_DEMO * 3


def test_borrar_primera_y_ultima_demo(carpeta_dataset: Path):
    demos.borrar(0, carpeta_dataset)
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == [
        "verde",
        "naranja",
    ]
    assert len(_abrir_con_app(carpeta_dataset)) == 2

    demos.borrar(1, carpeta_dataset)
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == ["verde"]
    assert len(_abrir_con_app(carpeta_dataset)) == 1


def test_borrar_unica_demo_deja_vacio_y_permite_grabar_o_deshacer(tmp_path: Path):
    carpeta = _crear_dataset(tmp_path / "agarre_lego", MUESTRAS_INICIALES[:1])

    demos.borrar(0, carpeta)
    assert demos.listar(carpeta) == []
    assert demos.puede_deshacer(carpeta)
    assert _abrir_con_app(carpeta) == []

    demos.deshacer_borrado(carpeta)
    assert [item["color"] for item in demos.listar(carpeta)] == ["azul"]
    assert not demos.puede_deshacer(carpeta)

    demos.borrar(0, carpeta)
    _grabar_demo(carpeta, 0, ("2x4", "morado", "E5", 1.5))
    assert [ficha["color"] for ficha in _abrir_con_app(carpeta)] == ["morado"]


@pytest.mark.parametrize("nuevas", [1, 2])
def test_deshacer_no_se_lleva_las_demos_grabadas_despues(
    carpeta_dataset: Path, nuevas: int
):
    demos.borrar(1, carpeta_dataset)
    for indice in range(2, 2 + nuevas):
        _grabar_demo(carpeta_dataset, indice, ("2x2", "azul", "D4", 1.0))
    antes = demos.listar(carpeta_dataset)
    assert not demos.puede_deshacer(carpeta_dataset)
    with pytest.raises(demos.ErrorDemos, match="grabado demos después"):
        demos.deshacer_borrado(carpeta_dataset)
    assert demos.listar(carpeta_dataset) == antes


def test_deshacer_borrado_y_segundo_borrado_reemplaza_respaldo(carpeta_dataset: Path):
    demos.borrar(1, carpeta_dataset)
    demos.deshacer_borrado(carpeta_dataset)
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == [
        "azul",
        "verde",
        "naranja",
    ]
    assert len(_abrir_con_app(carpeta_dataset)) == 3
    assert not demos.puede_deshacer(carpeta_dataset)

    with pytest.raises(demos.ErrorDemos):
        demos.deshacer_borrado(carpeta_dataset)

    demos.borrar(0, carpeta_dataset)
    demos.borrar(0, carpeta_dataset)
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == ["naranja"]

    demos.deshacer_borrado(carpeta_dataset)
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == [
        "verde",
        "naranja",
    ]


def test_corte_a_mitad_en_delete_episodes_no_pierde_nada(
    carpeta_dataset: Path, monkeypatch
):
    antes = _instantanea(carpeta_dataset)

    def _fallar(*_argumentos, **_claves):
        raise RuntimeError("corte simulado")

    monkeypatch.setattr(demos, "delete_episodes", _fallar)
    with pytest.raises(demos.ErrorDemos):
        demos.borrar(1, carpeta_dataset)

    assert _instantanea(carpeta_dataset) == antes
    assert not demos.puede_deshacer(carpeta_dataset)
    assert not list(carpeta_dataset.parent.glob(".agarre_lego-edicion-*"))


def test_validacion_fallida_impide_sustituir_dataset(
    carpeta_dataset: Path, monkeypatch
):
    antes = _instantanea(carpeta_dataset)
    original = demos._compactar_archivos

    def _corromper_copia(destino: Path):
        original(destino)
        primer_video = next((destino / "videos").rglob("*.mp4"))
        primer_video.unlink()

    monkeypatch.setattr(demos, "_compactar_archivos", _corromper_copia)
    with pytest.raises(demos.ErrorDemos):
        demos.borrar(1, carpeta_dataset)

    assert _instantanea(carpeta_dataset) == antes
    assert len(_abrir_con_app(carpeta_dataset)) == 3


def test_empezar_nuevo_aparta_con_fecha_y_volver_a_apartado(carpeta_dataset: Path):
    demos.borrar(2, carpeta_dataset)
    assert demos.puede_deshacer(carpeta_dataset)

    apartado = demos.empezar_nuevo(carpeta_dataset)
    assert demos.listar(carpeta_dataset) == []
    assert not demos.puede_deshacer(carpeta_dataset)
    assert demos.listar_apartados(carpeta_dataset) == [{"nombre": apartado, "demos": 2}]

    _grabar_demo(carpeta_dataset, 0, ("2x2", "amarillo", "Z1", 1.4))
    assert [ficha["color"] for ficha in _abrir_con_app(carpeta_dataset)] == ["amarillo"]

    respaldo = demos.volver_a(apartado, carpeta_dataset)
    assert respaldo is not None
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == [
        "azul",
        "verde",
    ]
    assert len(_abrir_con_app(carpeta_dataset)) == 2

    apartados = demos.listar_apartados(carpeta_dataset)
    assert apartados == [{"nombre": respaldo, "demos": 1}]
    assert demos.volver_a(respaldo, carpeta_dataset) is not None
    assert [item["color"] for item in demos.listar(carpeta_dataset)] == ["amarillo"]


def test_empezar_nuevo_en_mismo_segundo_no_sobrescribe(
    carpeta_dataset: Path, monkeypatch
):
    class FechaFija:
        @staticmethod
        def now():
            return datetime(2026, 12, 30, 12, 0, 0)

    monkeypatch.setattr(demos, "datetime", FechaFija)
    primero = demos.empezar_nuevo(carpeta_dataset)
    _grabar_demo(carpeta_dataset, 0, ("2x2", "amarillo", "A2", 1.1))
    segundo = demos.empezar_nuevo(carpeta_dataset)

    assert primero == "agarre_lego_20261230-120000"
    assert segundo == "agarre_lego_20261230-120000_2"
    nombres = {
        item["nombre"]: item["demos"]
        for item in demos.listar_apartados(carpeta_dataset)
    }
    assert nombres == {primero: 3, segundo: 1}


def test_rechaza_operaciones_mientras_dataset_esta_abierto(carpeta_dataset: Path):
    archivo = grabacion_dataset.Archivo(carpeta_dataset, ClienteSimulado())
    with ExitStack() as pila:
        archivo.iniciar(pila)
        with pytest.raises(demos.ErrorDemos):
            demos.borrar(0, carpeta_dataset)
        with pytest.raises(demos.ErrorDemos):
            demos.empezar_nuevo(carpeta_dataset)
        with pytest.raises(demos.ErrorDemos):
            demos.deshacer_borrado(carpeta_dataset)
        with pytest.raises(demos.ErrorDemos):
            demos.volver_a("agarre_lego_20261230-120000", carpeta_dataset)


def test_protecciones_de_entrada_y_enlaces(carpeta_dataset: Path, tmp_path: Path):
    with pytest.raises(demos.ErrorDemos):
        demos.borrar(-1, carpeta_dataset)
    with pytest.raises(demos.ErrorDemos):
        demos.borrar(99, carpeta_dataset)
    with pytest.raises(demos.ErrorDemos):
        demos.borrar(True, carpeta_dataset)

    vacia = tmp_path / "vacia"
    with pytest.raises(demos.ErrorDemos):
        demos.empezar_nuevo(vacia)
    with pytest.raises(demos.ErrorDemos):
        demos.volver_a("../agarre_lego", carpeta_dataset)
    with pytest.raises(demos.ErrorDemos):
        demos.volver_a("nombre_invalido", carpeta_dataset)

    enlace = tmp_path / "enlace_dataset"
    enlace.symlink_to(carpeta_dataset)
    with pytest.raises(demos.ErrorDemos):
        demos.listar(enlace)
    with pytest.raises(demos.ErrorDemos):
        demos.borrar(0, enlace)


def test_volver_a_desde_vacio_y_rechazo_de_copias_danadas(carpeta_dataset: Path):
    apartado = demos.empezar_nuevo(carpeta_dataset)
    assert demos.volver_a(apartado, carpeta_dataset) is None
    assert len(demos.listar(carpeta_dataset)) == 3

    demos.borrar(2, carpeta_dataset)
    antes = _instantanea(carpeta_dataset)
    anterior = carpeta_dataset.parent / ".agarre_lego.anterior"
    next((anterior / "videos").rglob("*.mp4")).unlink()
    with pytest.raises(demos.ErrorDemos):
        demos.deshacer_borrado(carpeta_dataset)
    assert _instantanea(carpeta_dataset) == antes

    apartado_danado = demos.empezar_nuevo(carpeta_dataset)
    next(
        ((carpeta_dataset.parent / apartado_danado) / "videos").rglob("*.mp4")
    ).unlink()
    with pytest.raises(demos.ErrorDemos):
        demos.volver_a(apartado_danado, carpeta_dataset)
    assert demos.listar(carpeta_dataset) == []


def test_rechaza_borrar_si_fichas_estan_desalineadas(carpeta_dataset: Path):
    fichas = carpeta_dataset / grabacion_dataset.FICHAS
    primera_linea = fichas.read_text(encoding="utf-8").splitlines()[0]
    fichas.write_text(f"{primera_linea}\n", encoding="utf-8")
    antes = _instantanea(carpeta_dataset)

    with pytest.raises(demos.ErrorDemos):
        demos.borrar(0, carpeta_dataset)

    assert _instantanea(carpeta_dataset) == antes


def test_con_la_app_abierta_hay_que_soltar_las_demos(carpeta_dataset: Path):
    archivo = grabacion_dataset.Archivo(carpeta_dataset, ClienteSimulado())
    with ExitStack() as pila:
        assert len(archivo.iniciar(pila)) == len(MUESTRAS_INICIALES)
        with pytest.raises(demos.ErrorDemos, match="abierto"):
            demos.borrar(0, carpeta_dataset)
        archivo.soltar()
        demos.borrar(0, carpeta_dataset)
        assert [ficha["tamano"] for ficha in archivo.recuperar()] == ["2x4", "2x6"]
        with pytest.raises(demos.ErrorDemos, match="abierto"):
            demos.deshacer_borrado(carpeta_dataset)
