"""Pruebas del informe de ayuda y de cada protección de privacidad."""

import getpass
import json
import socket
import subprocess
from pathlib import Path

import pytest

import informe

# --- Constantes ---

CONTENIDO_INSTALADOR = """
readonly PYTORCH=("torch==2.14.1" "torchvision==0.29.1")
readonly PAQUETES=("lerobot[pi,dataset]==0.7.0" "starlette==1.10.0")
"""
MEMINFO_EJEMPLO = """MemTotal:       33554432 kB
MemFree:         2097152 kB
MemAvailable:   16777216 kB
"""
OS_RELEASE_EJEMPLO = 'PRETTY_NAME="Ubuntu 24.04.1 LTS"\n'


# --- Internas ---


def _crear_entorno_prueba(tmp_path: Path) -> informe.ConfiguracionInforme:
    repo = tmp_path / "repo"
    (repo / "instalar").mkdir(parents=True)
    (repo / "calibracion").mkdir(parents=True)
    (repo / ".instalado").write_text("2026.12.30\n", encoding="utf-8")
    (repo / "instalar" / "app.sh").write_text(CONTENIDO_INSTALADOR, encoding="utf-8")
    (repo / "calibracion" / "hoja_robot.json").write_text(
        json.dumps({"alturas": [9.0, 9.1, 8.9, 9.0]}), encoding="utf-8"
    )

    ajustes = tmp_path / "ajustes"
    ajustes.mkdir()
    (ajustes / "ia.json").write_text(
        json.dumps(
            {
                "version": 1,
                "activa": "conn1",
                "conexiones": [
                    {
                        "id": "conn1",
                        "nombre": "MiServidorSecretoIA",
                        "tipo": "ollama",
                        "direccion": "https://ia-privada.ejemplo.internal:11434/v1",
                        "clave": "secreto-super-confidencial-ia",
                        "modelo": "qwen",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (ajustes / "equipo.env").write_text(
        "ROBOT_IP=192.168.77.88\n"
        "ROBOT_MAC=d8:3a:dd:44:55:66\n"
        "ROBOT_CLAVE=AAAAC3NzaC1lZDI1NTE5AAAAISecretoRobotClavePrueba\n"
        "LEKIWI_CAMARA=/dev/v4l/by-id/usb-CamaraSecreta-video-index0\n"
        "LEKIWI_ENTORNO=/home/persona_secreta/entorno/bin\n",
        encoding="utf-8",
    )
    (ajustes / "agarre.json").write_text(
        json.dumps({"direccion": "tcp/192.168.77.10:7447", "modelo": "pi05"}),
        encoding="utf-8",
    )
    (ajustes / "modelo_agarre").write_text("last\n", encoding="utf-8")

    modelos = tmp_path / "modelos"
    modelos.mkdir()
    servir = tmp_path / "servir"
    servir.mkdir()
    canal = tmp_path / "canal"
    canal.mkdir()

    return informe.ConfiguracionInforme(
        raiz_repo=repo,
        carpeta_ajustes=ajustes,
        carpeta_modelos=modelos,
        carpeta_servir=servir,
        canal=canal,
        lineas_registro=20,
    )


def _simular_equipo(monkeypatch, tmp_path: Path) -> None:
    os_release = tmp_path / "os-release"
    os_release.write_text(OS_RELEASE_EJEMPLO, encoding="utf-8")
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(MEMINFO_EJEMPLO, encoding="utf-8")
    monkeypatch.setattr(informe, "RUTA_OS_RELEASE", os_release)
    monkeypatch.setattr(informe, "RUTA_MEMINFO", meminfo)

    def _run_falso(*_argumentos, **_claves):
        return subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="NVIDIA RTX Prueba, 560.10, 24576 MiB\n",
            stderr="",
        )

    monkeypatch.setattr(informe.subprocess, "run", _run_falso)


# --- Pruebas ---


def test_informe_incluye_todos_los_campos_permitidos(tmp_path: Path, monkeypatch):
    configuracion = _crear_entorno_prueba(tmp_path)
    _simular_equipo(monkeypatch, tmp_path)
    monkeypatch.delenv("LEKIWI_CAMARA", raising=False)
    (configuracion.carpeta_servir / "servidor_pi05.log").write_text(
        "12:34:56 INFO Policy server ready\n", encoding="utf-8"
    )
    (configuracion.canal / "registro.log").write_text(
        "12:35:01 WARN Reintento de lectura\n", encoding="utf-8"
    )

    texto = informe.generar_informe(configuracion)

    assert "Versión (.instalado): 2026.12.30" in texto
    assert "Ubuntu 24.04.1 LTS" in texto
    assert "NVIDIA RTX Prueba, 560.10, 24576 MiB" in texto
    assert "32.0 GiB total, 16.0 GiB disponible" in texto
    assert "- torch:" in texto
    assert "- lerobot:" in texto
    assert "- starlette:" in texto
    assert "- IA: sí" in texto
    assert "- Cámara: sí" in texto
    assert "- Modelo elegido: fábrica (last)" in texto
    assert "- Hoja del robot: sí" in texto
    assert "--- servidor_pi05.log ---" in texto
    assert "12:34:56 INFO Policy server ready" in texto
    assert "--- registro.log ---" in texto
    assert "12:35:01 WARN Reintento de lectura" in texto

    for prohibido in (
        "192.168.77.88",
        "d8:3a:dd:44:55:66",
        "AAAAC3NzaC1lZDI1NTE5AAAAISecretoRobotClavePrueba",
        "usb-CamaraSecreta",
        "ia-privada.ejemplo.internal",
        "secreto-super-confidencial-ia",
        "MiServidorSecretoIA",
        "192.168.77.10",
    ):
        assert prohibido not in texto


def test_configuracion_ausente_y_modelo_propio_sin_filtrar_ruta(
    tmp_path: Path, monkeypatch
):
    configuracion = _crear_entorno_prueba(tmp_path)
    _simular_equipo(monkeypatch, tmp_path)
    monkeypatch.delenv("LEKIWI_CAMARA", raising=False)
    (configuracion.raiz_repo / ".instalado").unlink()
    (configuracion.raiz_repo / "calibracion" / "hoja_robot.json").unlink()
    (configuracion.carpeta_ajustes / "ia.json").unlink()
    (configuracion.carpeta_ajustes / "equipo.env").unlink()

    carpeta_propio = configuracion.carpeta_modelos / "20261230120000"
    carpeta_propio.mkdir()
    (carpeta_propio / "modelo_lekiwi.txt").write_text(
        "/home/usuario_oculto/entrenamiento/modelo_privado", encoding="utf-8"
    )
    (configuracion.carpeta_ajustes / "modelo_agarre").write_text(
        "20261230120000", encoding="utf-8"
    )

    texto = informe.generar_informe(configuracion)

    assert "Versión (.instalado): sin .instalado" in texto
    assert "- IA: no" in texto
    assert "- Cámara: no" in texto
    assert "- Modelo elegido: propio (20261230120000)" in texto
    assert "- Hoja del robot: no" in texto
    assert "usuario_oculto" not in texto
    assert "modelo_privado" not in texto
    assert "- sin registros disponibles" in texto


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("Authorization: Bearer secreto_token_123456", "secreto_token_123456"),
        ("clave sk-proj-9876543210abcdef rechazada", "sk-proj-9876543210abcdef"),
        ("token hf_AbCdEfGhIjKlMnOp invalido", "hf_AbCdEfGhIjKlMnOp"),
        ("api_key=mi_clave_privada_99", "mi_clave_privada_99"),
        ("password: 'super_password_123'", "super_password_123"),
        (
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMiClavePublicaPrueba123456 usuario@equipo",
            "AAAAC3NzaC1lZDI1NTE5AAAAIMiClavePublicaPrueba123456",
        ),
    ],
)
def test_tapa_claves(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[clave]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("Error conectando a 192.168.1.42:5555", "192.168.1.42"),
        ("Origen 10.20.30.40 sin ruta", "10.20.30.40"),
        ("Vecino fe80::1a2b:3c4d%wlan0 caido", "fe80::1a2b:3c4d"),
        ("Escuchando en [::1]:8790", "::1"),
        ("Destino 2001:0db8:85a3:0000:0000:8a2e:0370:7334", "2001:0db8"),
    ],
)
def test_tapa_ips_conservando_horas(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(f"12:34:56 {entrada}")
    assert prohibido not in resultado
    assert "[ip]" in resultado
    assert "12:34:56" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("Robot encontrado en d8:3a:dd:11:22:33", "d8:3a:dd:11:22:33"),
        ("Interfaz AA-BB-CC-DD-EE-FF reiniciada", "AA-BB-CC-DD-EE-FF"),
    ],
)
def test_tapa_mac(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[mac]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ('SSID="MiWifiDeCasa5G" señal baja', "MiWifiDeCasa5G"),
        ("ESSID:RedOficinaPrivada desconectada", "RedOficinaPrivada"),
        ("wlan0: conectado a WifiSalon", "WifiSalon"),
        ('wpa_supplicant: connected to "CasaNorte"', "CasaNorte"),
    ],
)
def test_tapa_nombres_de_red(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[red]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("ssh lekiwi@mirobot fallo", "lekiwi@mirobot"),
        ("usuario=persona_real intento acceso", "persona_real"),
        ("username: 'operador_privado'", "operador_privado"),
    ],
)
def test_tapa_nombres_de_usuario(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[usuario]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("No resuelve robot-salon.local", "robot-salon.local"),
        ("hostname=pc-despacho-norte", "pc-despacho-norte"),
        ("equipo: 'portatil-personal'", "portatil-personal"),
    ],
)
def test_tapa_nombres_de_equipo(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[equipo]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("No se puede abrir /home/ana/proyectos/secreto.json", "/home/ana"),
        ("Leyendo /Users/carlos/Desktop/notas.txt", "/Users/carlos"),
        ("Fallo en /root/.ssh/config", "/root/.ssh"),
        ("Archivo ~/documentos/privado.txt", "documentos/privado.txt"),
        (r"Ruta C:\Users\maria\datos.bin", r"C:\Users\maria"),
    ],
)
def test_tapa_rutas_personales(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[ruta]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("Petición a https://ia.empresa-privada.example/v1/chat", "empresa-privada"),
        ("Conectando http://10.0.0.9:11434/v1/models", "10.0.0.9"),
        ("Zenoh en tcp/192.168.1.50:7447 sin respuesta", "192.168.1.50"),
    ],
)
def test_tapa_direcciones_ia(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[direccion]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ('{"orden": "coge la pieza azul de la esquina"}', "pieza azul de la esquina"),
        ('{"texto": "trae el bloque verde al salon"}', "bloque verde al salon"),
        ("voz: recoge los cubos amarillos por favor", "cubos amarillos por favor"),
        ("prompt=explica mi horario personal", "horario personal"),
    ],
)
def test_tapa_ordenes_usuario(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[orden]" in resultado


@pytest.mark.parametrize(
    ("entrada", "prohibido"),
    [
        ("Guardada captura_mesa_01.jpg", "captura_mesa_01.jpg"),
        ("Imagen /tmp/vista_camara.PNG corrupta", "vista_camara.PNG"),
        (
            "Adjunto data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD fin",
            "/9j/4AAQSkZJRgABAQAAAQABAAD",
        ),
    ],
)
def test_tapa_fotos(entrada: str, prohibido: str):
    resultado = informe.tapar_texto(entrada)
    assert prohibido not in resultado
    assert "[foto]" in resultado


def test_tapa_identidad_y_secretos_locales_en_informe_completo(
    tmp_path: Path, monkeypatch
):
    configuracion = _crear_entorno_prueba(tmp_path)
    _simular_equipo(monkeypatch, tmp_path)
    usuario_actual = getpass.getuser()
    equipo_actual = socket.gethostname()
    carpeta_personal = str(Path.home())

    (configuracion.carpeta_servir / "servidor_pi05.log").write_text(
        f"Usuario {usuario_actual} en {equipo_actual} desde {carpeta_personal}/datos\n"
        "Dominio ia-privada.ejemplo.internal fallo con secreto-super-confidencial-ia\n"
        "Conectado a 192.168.77.88 (d8:3a:dd:44:55:66)\n",
        encoding="utf-8",
    )

    texto = informe.generar_informe(configuracion)

    for dato in (
        usuario_actual,
        equipo_actual,
        carpeta_personal,
        "ia-privada.ejemplo.internal",
        "secreto-super-confidencial-ia",
        "192.168.77.88",
        "d8:3a:dd:44:55:66",
    ):
        assert dato not in texto


def test_respeta_limite_de_lineas_y_fallo_de_nvidia_smi(tmp_path: Path, monkeypatch):
    configuracion = _crear_entorno_prueba(tmp_path)
    _simular_equipo(monkeypatch, tmp_path)

    def _sin_gpu(*_argumentos, **_claves):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(informe.subprocess, "run", _sin_gpu)
    (configuracion.carpeta_servir / "servidor_pi05.log").write_text(
        "".join(f"linea-{indice}\n" for indice in range(50)), encoding="utf-8"
    )

    texto = informe.generar_informe(configuracion)

    assert "- Gráfica: no disponible" in texto
    assert "linea-0\n" not in texto
    assert "linea-29\n" not in texto
    assert "linea-30\n" in texto
    assert "linea-49\n" in texto


def test_parsea_paquetes_reales_de_instalar_app_sh():
    paquetes = informe._paquetes_fijados(informe.RAIZ_REPO / informe.ARCHIVO_INSTALADOR)
    assert paquetes == [
        "torch",
        "torchvision",
        "torchcodec",
        "lerobot",
        "vosk",
        "starlette",
        "uvicorn",
        "websockets",
        "python-multipart",
    ]


def test_ia_inactiva_camara_por_entorno_y_no_lee_ordenes_ni_fotos(
    tmp_path: Path, monkeypatch
):
    configuracion = _crear_entorno_prueba(tmp_path)
    _simular_equipo(monkeypatch, tmp_path)
    (configuracion.carpeta_ajustes / "ia.json").write_text(
        json.dumps({"version": 1, "activa": None, "conexiones": []}), encoding="utf-8"
    )
    (configuracion.carpeta_ajustes / "equipo.env").unlink()
    monkeypatch.setenv("LEKIWI_CAMARA", "/dev/v4l/by-id/usb-CamaraEntorno-video-index0")
    (configuracion.carpeta_servir / "ordenes.jsonl").write_text(
        '{"orden": "esta orden jamas debe aparecer"}\n', encoding="utf-8"
    )
    (configuracion.carpeta_servir / "captura.jpg").write_bytes(b"\xff\xd8\xff\xe0foto")

    texto = informe.generar_informe(configuracion)

    assert "- IA: no" in texto
    assert "- Cámara: sí" in texto
    assert "CamaraEntorno" not in texto
    assert "esta orden jamas debe aparecer" not in texto
    assert "captura.jpg" not in texto
