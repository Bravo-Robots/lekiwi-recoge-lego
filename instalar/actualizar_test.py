"""Mira si hay versión nueva con GitHub y el instalador simulados."""

import os
import subprocess
import tarfile
from pathlib import Path

import pytest

# --- Constantes ---

GUION = Path(__file__).resolve().with_name("actualizar.sh")
WGET = """#!/usr/bin/env bash
case "$*" in
  */VERSION*) [ -n "$PUBLICADA" ] && printf '%s\\n' "$PUBLICADA" ;;
  *main.tar.gz*) cp "$HOME/paquete.tgz" "${@: -1}" ;;
esac
"""
INSTALADOR = (
    'cat "$2/VERSION" >"$HOME/hecho"; echo "$1" >>"$HOME/hecho"; exit $CODIGO\n'
)


# --- Internas ---


@pytest.fixture
def probar(tmp_path):
    (tmp_path / "wget").write_text(WGET)
    (tmp_path / "wget").chmod(0o755)
    marca = tmp_path / ".instalado"
    marca.write_text("2026.12.30\n")

    def _probar(publicada, tecla="\n", empaquetada=None, codigo="0"):
        datos = tmp_path / "paquete"
        (datos / "instalar").mkdir(parents=True)
        (datos / "instalar/app.sh").write_text(INSTALADOR)
        if empaquetada != "sin":
            (datos / "VERSION").write_text(f"{empaquetada or publicada}\n")
        with tarfile.open(tmp_path / "paquete.tgz", "w:gz") as paquete:
            paquete.add(datos, arcname="lekiwi-recoge-lego-main")
        hecho = subprocess.run(  # noqa: PLW1510
            ["bash", GUION],
            env={
                "PATH": f"{tmp_path}:{os.environ['PATH']}",
                "HOME": str(tmp_path),
                "LEKIWI_MARCA": str(marca),
                "PUBLICADA": publicada,
                "CODIGO": codigo,
            },
            input=tecla,
            capture_output=True,
            text=True,
        )
        lanzado = tmp_path / "hecho"
        return hecho, lanzado.read_text().split() if lanzado.exists() else []

    return _probar


# --- Pruebas ---


@pytest.mark.parametrize("publicada", ["2026.12.30.1", "2027.1.2", "2026.12.31"])
def test_con_enter_instala_la_nueva(probar, publicada):
    hecho, lanzado = probar(publicada)
    assert hecho.returncode == 0 and lanzado == [publicada, "actualizar"]


@pytest.mark.parametrize(
    "publicada", ["", "2026.12.30", "2026.12.29", "2026.2.1", "<html>", "9; rm x"]
)
def test_sin_version_mas_nueva_ni_pregunta(probar, publicada):
    hecho, lanzado = probar(publicada)
    assert hecho.returncode != 0 and not lanzado and not hecho.stdout


@pytest.mark.parametrize("tecla", ["n\n", "No\n", ""])
def test_se_puede_decir_que_no(probar, tecla):
    hecho, lanzado = probar("2027.1.1", tecla)
    assert hecho.returncode != 0 and not lanzado


@pytest.mark.parametrize("empaquetada", ["2026.12.30", "sin"])
def test_un_paquete_que_no_es_el_anunciado_no_se_instala(probar, empaquetada):
    hecho, lanzado = probar("2027.1.1", empaquetada=empaquetada)
    assert hecho.returncode != 0 and not lanzado
    assert "No se ha podido actualizar" in hecho.stdout


def test_si_falla_lo_dice_y_deja_abrir(probar):
    hecho, _ = probar("2027.1.1", codigo="1")
    assert hecho.returncode != 0 and "No se ha podido actualizar" in hecho.stdout
