from __future__ import annotations

import json
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from modo_admin import (
    ESPERA_BLOQUEO_SEGUNDOS,
    HTTP_CONFLICTO,
    HTTP_DEMASIADAS_PETICIONES,
    HTTP_PETICION_INVALIDA,
    HTTP_PROHIBIDO,
    MAX_FALLOS_SEGUIDOS,
    PERMISOS_ARCHIVO,
    PERMISOS_CARPETA,
    ErrorModoAdmin,
    ModoAdmin,
)

# --- Tipos ---


class RelojFalso:
    def __init__(self, inicio: float = 100.0) -> None:
        self.actual = inicio

    def __call__(self) -> float:
        return self.actual

    def avanzar(self, segundos: float) -> None:
        self.actual += segundos


# --- Pruebas ---


class ModoAdminTest(unittest.TestCase):
    def setUp(self) -> None:
        self.carpeta = TemporaryDirectory()
        self.addCleanup(self.carpeta.cleanup)
        self.ruta = Path(self.carpeta.name) / "lekiwi" / "admin.json"
        self.reloj = RelojFalso()

    def test_arranca_como_usuario_sin_archivo(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        self.assertFalse(admin.activo)
        self.assertFalse(admin.pin_creado)
        self.assertEqual(admin.estado(), {"activo": False, "pin_creado": False})

    def test_crear_pin_guarda_hash_permisos_y_no_en_claro(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("1234", False)
        self.assertTrue(admin.activo)
        self.assertTrue(admin.pin_creado)
        self.assertTrue(self.ruta.is_file())

        modo_carpeta = stat.S_IMODE(self.ruta.parent.stat().st_mode)
        modo_archivo = stat.S_IMODE(self.ruta.stat().st_mode)
        self.assertEqual(modo_carpeta, PERMISOS_CARPETA)
        self.assertEqual(modo_archivo, PERMISOS_ARCHIVO)

        texto = self.ruta.read_text(encoding="utf-8")
        self.assertNotIn("1234", texto)
        datos = json.loads(texto)
        self.assertIn("sal", datos)
        self.assertIn("hash", datos)
        self.assertFalse(datos["recordar"])

        reiniciado = ModoAdmin(self.ruta, reloj=self.reloj)
        self.assertFalse(reiniciado.activo)
        self.assertTrue(reiniciado.pin_creado)

    def test_pin_invalido_rechazado_sin_crear_archivo(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        for invalido in ("", "123", "123456789", "12ab", "12 34", "١٢٣٤", 1234):
            with self.subTest(invalido=invalido):
                with self.assertRaises(ErrorModoAdmin) as error:
                    admin.entrar(invalido, False)  # type: ignore[arg-type]
                self.assertEqual(error.exception.codigo_http, HTTP_PETICION_INVALIDA)
        self.assertFalse(self.ruta.exists())
        self.assertFalse(admin.pin_creado)

    def test_recordar_arranca_en_admin_y_salir_desactiva_recordar(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("567890", True)
        self.assertTrue(admin.activo)

        reiniciado = ModoAdmin(self.ruta, reloj=self.reloj)
        self.assertTrue(reiniciado.activo)
        self.assertTrue(reiniciado.pin_creado)

        reiniciado.salir()
        self.assertFalse(reiniciado.activo)
        self.assertTrue(reiniciado.pin_creado)

        tras_salir = ModoAdmin(self.ruta, reloj=self.reloj)
        self.assertFalse(tras_salir.activo)
        self.assertTrue(tras_salir.pin_creado)

        tras_salir.entrar("567890", True)
        self.assertTrue(ModoAdmin(self.ruta, reloj=self.reloj).activo)

    def test_fallar_cinco_veces_bloquea_treinta_segundos(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("2468", False)
        admin.salir()

        for intento in range(MAX_FALLOS_SEGUIDOS):
            with self.assertRaises(ErrorModoAdmin) as error:
                admin.entrar("0000", False)
            self.assertEqual(error.exception.codigo_http, HTTP_PROHIBIDO)
            if intento == MAX_FALLOS_SEGUIDOS - 1:
                self.assertIn("30 s", str(error.exception))

        with self.assertRaises(ErrorModoAdmin) as bloqueado:
            admin.entrar("2468", False)
        self.assertEqual(bloqueado.exception.codigo_http, HTTP_DEMASIADAS_PETICIONES)
        self.assertIn("30 s", str(bloqueado.exception))

        self.reloj.avanzar(ESPERA_BLOQUEO_SEGUNDOS - 1)
        with self.assertRaises(ErrorModoAdmin) as casi:
            admin.entrar("2468", False)
        self.assertEqual(casi.exception.codigo_http, HTTP_DEMASIADAS_PETICIONES)
        self.assertIn("1 s", str(casi.exception))

        self.reloj.avanzar(1)
        admin.entrar("2468", False)
        self.assertTrue(admin.activo)

    def test_acierto_reinicia_contador_de_fallos(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("1357", False)
        admin.salir()

        for _ in range(MAX_FALLOS_SEGUIDOS - 1):
            with self.assertRaises(ErrorModoAdmin):
                admin.entrar("9999", False)

        admin.entrar("1357", False)
        admin.salir()

        for _ in range(MAX_FALLOS_SEGUIDOS - 1):
            with self.assertRaises(ErrorModoAdmin) as error:
                admin.entrar("9999", False)
            self.assertEqual(error.exception.codigo_http, HTTP_PROHIBIDO)

    def test_archivo_roto_arranca_como_usuario_sin_caer(self) -> None:
        casos = (
            "{json roto",
            json.dumps([]),
            json.dumps({"version": 99, "sal": "aa" * 16, "hash": "bb" * 32}),
            json.dumps({"version": 1, "sal": "no-hex", "hash": "bb" * 32}),
            json.dumps({"version": 1, "sal": "aa" * 4, "hash": "bb" * 32}),
            json.dumps(
                {
                    "version": 1,
                    "sal": "aa" * 16,
                    "hash": "bb" * 32,
                    "recordar": "si",
                }
            ),
        )
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        for contenido in casos:
            with self.subTest(contenido=contenido):
                self.ruta.write_text(contenido, encoding="utf-8")
                admin = ModoAdmin(self.ruta, reloj=self.reloj)
                self.assertFalse(admin.activo)
                self.assertFalse(admin.pin_creado)

        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("4321", False)
        self.assertTrue(admin.activo)
        self.assertTrue(admin.pin_creado)

    def test_error_escritura_al_crear_pin_no_deja_estado_a_medias(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        with (
            patch(
                "modo_admin._escribir_archivo_atomico",
                side_effect=OSError("disco lleno"),
            ),
            self.assertRaises(ErrorModoAdmin) as error,
        ):
            admin.entrar("1234", True)
        self.assertEqual(error.exception.codigo_http, HTTP_CONFLICTO)
        self.assertIn("No se pudo guardar", str(error.exception))
        self.assertFalse(admin.pin_creado)
        self.assertFalse(admin.activo)

    def test_error_escritura_al_cambiar_recordar_no_activa_admin(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("1234", False)
        admin.salir()
        with (
            patch(
                "modo_admin._escribir_archivo_atomico",
                side_effect=OSError("sin permisos"),
            ),
            self.assertRaises(ErrorModoAdmin) as error,
        ):
            admin.entrar("1234", True)
        self.assertEqual(error.exception.codigo_http, HTTP_CONFLICTO)
        self.assertIn("No se pudo guardar", str(error.exception))
        self.assertFalse(admin.activo)
        self.assertFalse(ModoAdmin(self.ruta, reloj=self.reloj).activo)

    def test_error_escritura_al_salir_sale_igualmente_y_avisa(self) -> None:
        admin = ModoAdmin(self.ruta, reloj=self.reloj)
        admin.entrar("1234", True)
        with patch(
            "modo_admin._escribir_archivo_atomico",
            side_effect=OSError("solo lectura"),
        ):
            aviso = admin.salir()
        self.assertFalse(admin.activo)
        self.assertIsNotNone(aviso)
        self.assertIn("próximo arranque", aviso or "")
        self.assertTrue(ModoAdmin(self.ruta, reloj=self.reloj).activo)


# --- Entrada ---

if __name__ == "__main__":
    unittest.main()
