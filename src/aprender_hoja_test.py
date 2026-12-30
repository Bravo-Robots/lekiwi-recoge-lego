import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np

import aprender_hoja
import grabacion_motor
import hoja_robot
import malla
import malla_vista
import navegacion
import odometria
import plan_ordenes
from navegacion_test import Simulador
from odometria import Odometria
from viaje import GIRO_MAXIMO_GRADOS, GIRO_MINIMO_GRADOS, ViajeRechazado

# --- Constantes ---

RUTA_VISTAS_REALES = Path(__file__).with_name("datos_prueba") / "hoja_robot_vistas.json"
ESPERA_PRUEBA_S = 3.0
PAUSA_ESPERA_S = 0.005
INSTANTE_BASE_S = 100.0
PASO_TIEMPO_VISTA_S = 0.05
VELOCIDAD_INICIAL_CM_S = 10
PASO_IDA_PRUEBA = 2
PASO_DESHACER_PRUEBA = 5
TOTAL_VISTAS_LARGAS = 300
PREPARACION_SIMULADA_S = 1.0
ALTURAS_DOBLADA = (12.0, 11.5, 10.0, 10.5)
TOLERANCIA_ALTURA_CM = 0.5
ESPERA_VUELTA_S = 60.0


# --- Internas ---


def _cargar_vistas_reales():
    datos = json.loads(RUTA_VISTAS_REALES.read_text(encoding="utf-8"))
    malla_datos = datos["malla"]
    malla_datos["centros"] = {
        int(identificador): centro
        for identificador, centro in malla_datos["centros"].items()
    }
    malla_datos["angulos"] = {
        int(identificador): angulo
        for identificador, angulo in malla_datos["angulos"].items()
    }
    calculada = malla.Malla(**malla_datos)
    vistas = [np.asarray(vista["esquinas"], dtype=float) for vista in datos["vistas"]]
    return calculada, vistas


def _esquinas_sinteticas(calculada: malla.Malla, postura_y_alturas):
    (x, y, angulo_grados), alturas = postura_y_alturas
    estado = np.array([x, y, np.radians(angulo_grados)], dtype=float)
    puntos = hoja_robot._puntos_mundo(estado, np.asarray(alturas, dtype=float))
    return calculada.a_pixel(puntos)


def _esperar(condicion, limite=ESPERA_PRUEBA_S) -> bool:
    fin = time.monotonic() + limite
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(PAUSA_ESPERA_S)
    return bool(condicion())


class _EntornoFalso:
    def __init__(self, calculada: malla.Malla, secuencia_esquinas: list):
        self.calculada = calculada
        self.secuencia = list(secuencia_esquinas)
        self.indice = 0
        self.instante = INSTANTE_BASE_S
        self.motor = {
            "fase": "listo",
            "brazo": "pausado",
            "necesita_reposo": False,
            "reconexion": {"disponible": False, "en_curso": False, "mensaje": ""},
            "espera_wifi": None,
        }
        self.navegacion = {
            "activo": False,
            "velocidad_maxima_cm_s": VELOCIDAD_INICIAL_CM_S,
            "paso": 0,
            "pasos": 0,
            "mensaje": "",
        }
        self.velocidad = {"cm_s": 0.0, "grados_s": 0}
        self.planes_ejecutados = []
        self.paradas = []
        self.velocidades_restauradas = []
        self.error_al_ejecutar = None
        self.avanzar_automatico = True
        self.mensaje_final = "Hecho."
        self.edad_vista = 0.0
        self.sin_vista = False

    def reloj(self) -> float:
        return self.instante

    def leer_vista(self) -> aprender_hoja.VistaRobot | None:
        if self.sin_vista or not self.secuencia:
            return None
        esquinas = self.secuencia[min(self.indice, len(self.secuencia) - 1)]
        vista = aprender_hoja.VistaRobot(
            instante=self.instante - self.edad_vista,
            calculada=self.calculada,
            esquinas=esquinas,
        )
        if self.navegacion["activo"] and self.avanzar_automatico:
            self._avanzar_giro()
        return vista

    def _avanzar_giro(self) -> None:
        if self.indice + 1 < len(self.secuencia):
            self.instante += PASO_TIEMPO_VISTA_S
            self.indice += 1
            mitad = len(self.secuencia) // 2
            self.navegacion["paso"] = (
                PASO_IDA_PRUEBA if self.indice < mitad else PASO_DESHACER_PRUEBA
            )
            return
        self.navegacion["activo"] = False
        self.navegacion["mensaje"] = self.mensaje_final

    def ejecutar_pasos(self, pasos: list) -> None:
        if self.error_al_ejecutar is not None:
            raise self.error_al_ejecutar
        self.planes_ejecutados.append(pasos)
        self.navegacion["activo"] = True
        self.navegacion["paso"] = PASO_IDA_PRUEBA
        self.navegacion["pasos"] = len(pasos)
        self.navegacion["mensaje"] = "Girando"

    def parar_giro(self, motivo: str) -> None:
        self.paradas.append(motivo)
        self.navegacion["activo"] = False
        self.navegacion["mensaje"] = "Viaje detenido por el operador."

    def restaurar_velocidad(self, centimetros_s: int) -> None:
        self.velocidades_restauradas.append(centimetros_s)
        self.navegacion["velocidad_maxima_cm_s"] = centimetros_s

    def construir(self) -> aprender_hoja.EntornoHoja:
        return aprender_hoja.EntornoHoja(
            estado_motor=lambda: dict(self.motor),
            estado_navegacion=lambda: dict(self.navegacion),
            ejecutar_pasos=self.ejecutar_pasos,
            parar_giro=self.parar_giro,
            leer_vista=self.leer_vista,
            velocidad_actual=lambda: (
                dict(self.velocidad) if self.velocidad is not None else None
            ),
            restaurar_velocidad=self.restaurar_velocidad,
        )


class _RobotQueGira(Simulador):
    """La navegación real, con el brazo tapando el ArUco a ratos y las ruedas contando."""

    def __init__(self):
        super().__init__()
        self.ruedas = Odometria()
        self.avanzar(PREPARACION_SIMULADA_S)

    def _captura(self, instante):
        lectura = super()._captura(instante)
        if lectura.robot is None:
            return lectura
        postura = self.robot.x, self.robot.y, self.robot.angulo
        esquinas = _esquinas_sinteticas(lectura.calculada, (postura, ALTURAS_DOBLADA))
        return replace(lectura, esquinas_robot=esquinas)

    def leer_vista(self) -> aprender_hoja.VistaRobot:
        lectura = self.lectura_navegacion()
        return aprender_hoja.VistaRobot(
            lectura.instante, lectura.calculada, lectura.esquinas_robot
        )

    def estado_navegacion(self) -> dict:
        self.avanzar(aprender_hoja.PERIODO_MUESTREO_S)
        return self.control.estado()


def _motor_real_en_reposo():
    motor = grabacion_motor.MotorGrabacion(grabacion_motor.ConfigGrabacion("127.0.0.1"))
    motor._fase = "listo"
    return motor


def _crear_aprendizaje(entorno: _EntornoFalso, ruta: Path):
    return aprender_hoja.AprendizajeHoja(
        entorno.construir(), ruta=ruta, reloj=entorno.reloj
    )


# --- Pruebas ---


class PlanYSeguridadTest(unittest.TestCase):
    def test_plan_da_una_vuelta_despacio_y_la_deshace_dentro_de_limites(self):
        plan = aprender_hoja.construir_plan_vuelta(VELOCIDAD_INICIAL_CM_S)
        plan_ordenes.validar_plan(plan)
        self.assertEqual(
            plan[0],
            {"accion": "velocidad", "cm_s": aprender_hoja.VELOCIDAD_APRENDIZAJE_CM_S},
        )
        self.assertEqual(
            plan[-1], {"accion": "velocidad", "cm_s": VELOCIDAD_INICIAL_CM_S}
        )
        giros = [paso["grados"] for paso in plan if paso["accion"] == "girar"]
        for grados in giros:
            self.assertGreaterEqual(abs(grados), GIRO_MINIMO_GRADOS)
            self.assertLessEqual(abs(grados), GIRO_MAXIMO_GRADOS)
        mitad = len(giros) // 2
        self.assertEqual(sum(giros[:mitad]), 360)
        self.assertEqual(sum(giros[mitad:]), -360)
        self.assertEqual(sum(giros), 0)

    def test_solo_por_pulsacion_y_rechaza_doble_inicio(self):
        calculada, vistas = _cargar_vistas_reales()
        entorno = _EntornoFalso(calculada, vistas)
        entorno.avanzar_automatico = False
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "hoja_robot.json"
            gestor = _crear_aprendizaje(entorno, ruta)
            self.assertFalse(gestor.estado()["activo"])
            self.assertEqual(entorno.planes_ejecutados, [])
            self.assertFalse(ruta.exists())
            with mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.005):
                gestor.empezar()
                with self.assertRaisesRegex(
                    aprender_hoja.AprendizajeRechazado, "Ya se está aprendiendo"
                ):
                    gestor.empezar()
                self.assertEqual(len(entorno.planes_ejecutados), 1)
                gestor.parar()

    def test_exige_robot_quieto(self):
        calculada, vistas = _cargar_vistas_reales()
        casos = (
            ("viaje_activo", lambda e: e.navegacion.update(activo=True)),
            ("fase_grabando", lambda e: e.motor.update(fase="grabando")),
            ("reconexion", lambda e: e.motor.update(reconexion={"en_curso": True})),
            ("espera_wifi", lambda e: e.motor.update(espera_wifi=1.0)),
            ("brazo_moviendo", lambda e: e.motor.update(brazo="autonomo")),
            ("velocidad_lineal", lambda e: e.velocidad.update(cm_s=2.0)),
            ("velocidad_angular", lambda e: e.velocidad.update(grados_s=10)),
        )
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "hoja_robot.json"
            for nombre, mutar in casos:
                with self.subTest(nombre):
                    entorno = _EntornoFalso(calculada, vistas)
                    mutar(entorno)
                    gestor = _crear_aprendizaje(entorno, ruta)
                    with self.assertRaises(aprender_hoja.AprendizajeRechazado):
                        gestor.empezar()
                    self.assertEqual(entorno.planes_ejecutados, [])
                    self.assertFalse(gestor.estado()["activo"])

    def test_exige_brazo_plegado(self):
        calculada, vistas = _cargar_vistas_reales()
        entorno = _EntornoFalso(calculada, vistas)
        entorno.motor["necesita_reposo"] = True
        with tempfile.TemporaryDirectory() as carpeta:
            gestor = _crear_aprendizaje(entorno, Path(carpeta) / "hoja_robot.json")
            with self.assertRaisesRegex(
                aprender_hoja.AprendizajeRechazado, "Llevar a reposo"
            ):
                gestor.empezar()
            self.assertEqual(entorno.planes_ejecutados, [])

    def test_exige_imagen_reciente_y_aruco_visible(self):
        calculada, vistas = _cargar_vistas_reales()
        casos = (
            ("sin_vista", lambda e: setattr(e, "sin_vista", True)),
            (
                "imagen_vieja",
                lambda e: setattr(
                    e, "edad_vista", aprender_hoja.EDAD_IMAGEN_MAXIMA_S + 0.1
                ),
            ),
            ("imagen_futura", lambda e: setattr(e, "edad_vista", -0.2)),
            (
                "aruco_invalido",
                lambda e: setattr(e, "secuencia", [np.zeros((4, 2))]),
            ),
        )
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "hoja_robot.json"
            for nombre, mutar in casos:
                with self.subTest(nombre):
                    entorno = _EntornoFalso(calculada, vistas)
                    mutar(entorno)
                    gestor = _crear_aprendizaje(entorno, ruta)
                    with self.assertRaises(aprender_hoja.AprendizajeRechazado):
                        gestor.empezar()
                    self.assertEqual(entorno.planes_ejecutados, [])

    def test_propaga_rechazo_de_latido_o_limites_del_giro(self):
        calculada, vistas = _cargar_vistas_reales()
        entorno = _EntornoFalso(calculada, vistas)
        entorno.error_al_ejecutar = ViajeRechazado(
            "Falta un latido reciente del panel para ponerse en marcha."
        )
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "hoja_robot.json"
            gestor = _crear_aprendizaje(entorno, ruta)
            with self.assertRaisesRegex(aprender_hoja.AprendizajeRechazado, "latido"):
                gestor.empezar()
            self.assertFalse(gestor.estado()["activo"])
            self.assertFalse(ruta.exists())

    def test_no_manda_velocidades_directas_y_usa_navegacion_real(self):
        calculada, vistas = _cargar_vistas_reales()
        motor = mock.Mock()
        motor.estado.return_value = {
            "fase": "listo",
            "brazo": "pausado",
            "necesita_reposo": False,
            "reconexion": None,
            "espera_wifi": None,
        }
        postura = malla.Postura(60.0, 60.0, 0.0)
        lectura = mock.Mock(
            instante=INSTANTE_BASE_S,
            calculada=calculada,
            robot=postura,
            caja=None,
            caja_dudosa=False,
            caja_recordada=False,
            version_malla="v1",
            seguimiento=odometria.Seguimiento(),
        )
        tripode = mock.Mock()
        tripode.lectura_navegacion.return_value = lectura
        tripode.piezas.return_value = ()
        reloj = lambda: INSTANTE_BASE_S
        navegador = navegacion.Navegacion(motor, tripode, reloj=reloj)
        entorno = aprender_hoja.EntornoHoja(
            estado_motor=motor.estado,
            estado_navegacion=navegador.estado,
            ejecutar_pasos=navegador.ejecutar,
            parar_giro=navegador.cancelar,
            leer_vista=lambda: aprender_hoja.VistaRobot(
                INSTANTE_BASE_S, calculada, vistas[0], postura
            ),
            restaurar_velocidad=navegador.fijar_velocidad,
        )
        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(navegador, "_lanzar"),
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.005),
        ):
            gestor = aprender_hoja.AprendizajeHoja(
                entorno, ruta=Path(carpeta) / "hoja_robot.json", reloj=reloj
            )
            gestor.empezar()
            self.assertTrue(navegador.estado()["activo"])
            self.assertEqual(
                navegador.estado()["velocidad_maxima_cm_s"],
                aprender_hoja.VELOCIDAD_APRENDIZAJE_CM_S,
            )
            gestor.parar()
            self.assertFalse(navegador.estado()["activo"])
            self.assertEqual(
                navegador.estado()["velocidad_maxima_cm_s"], VELOCIDAD_INICIAL_CM_S
            )


class AprendizajeYCalidadTest(unittest.TestCase):
    def test_datos_reales_producen_misma_forma_y_malla_vista_la_usa_en_vivo(self):
        calculada, vistas = _cargar_vistas_reales()
        esperada = hoja_robot.aprender([(calculada, esquinas) for esquinas in vistas])
        entorno = _EntornoFalso(calculada, vistas)
        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002),
        ):
            ruta_malla = Path(carpeta) / "malla.json"
            ruta_hoja = Path(carpeta) / "hoja_robot.json"
            malla.guardar(calculada, ruta_malla)
            with (
                mock.patch.object(malla_vista, "RUTA_MALLA", ruta_malla),
                mock.patch.object(malla_vista, "RUTA_HOJA_ROBOT", ruta_hoja),
            ):
                escena = malla_vista.preparar_escena()
                self.assertIsNone(escena.forma_robot)
                gestor = _crear_aprendizaje(entorno, ruta_hoja)
                gestor.empezar()
                self.assertTrue(_esperar(lambda: not gestor.estado()["activo"]))
                estado = gestor.estado()
                self.assertEqual(estado["fase"], "completado")
                self.assertEqual(estado["progreso"], 100)
                self.assertTrue(estado["guardada"])
                guardada = hoja_robot.cargar(ruta_hoja)
                np.testing.assert_allclose(
                    guardada.alturas, esperada.forma.alturas, atol=1e-9
                )
                suelo = {
                    identificador: calculada.a_pixel(
                        np.array(
                            [
                                [centro[0] - 5, centro[1] + 5, 0],
                                [centro[0] + 5, centro[1] + 5, 0],
                                [centro[0] + 5, centro[1] - 5, 0],
                                [centro[0] - 5, centro[1] - 5, 0],
                            ]
                        )
                    )
                    for identificador, centro in calculada.centros.items()
                }
                malla_vista._posturas(escena, {**suelo, malla.ID_ROBOT: vistas[0]})
                self.assertEqual(escena.forma_robot, guardada)

    def test_progreso_pasa_por_girando_y_deshaciendo(self):
        calculada, vistas = _cargar_vistas_reales()
        entorno = _EntornoFalso(calculada, vistas)
        entorno.avanzar_automatico = False
        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.005),
        ):
            gestor = _crear_aprendizaje(entorno, Path(carpeta) / "hoja_robot.json")
            gestor.empezar()
            self.assertEqual(gestor.estado()["fase"], "girando")
            entorno.navegacion["paso"] = PASO_DESHACER_PRUEBA
            self.assertTrue(_esperar(lambda: gestor.estado()["fase"] == "deshaciendo"))
            self.assertGreater(gestor.estado()["progreso"], 0)
            gestor.parar()

    def test_parar_y_escape_detienen_sin_guardar_nada(self):
        calculada, vistas = _cargar_vistas_reales()
        anterior = hoja_robot.FormaHoja((9.0, 9.0, 9.0, 9.0))
        casos = (
            ("boton_parar_directo", "parar"),
            ("parar_panel", "Viaje detenido por el operador."),
            ("escape_pausa", "Viaje cancelado por pausa."),
            (
                "sin_latido",
                "Viaje cancelado. La página de la app ha dejado de responder.",
            ),
        )
        for nombre, modo in casos:
            with self.subTest(nombre), tempfile.TemporaryDirectory() as carpeta:
                ruta = Path(carpeta) / "hoja_robot.json"
                hoja_robot.guardar(anterior, ruta)
                entorno = _EntornoFalso(calculada, vistas)
                entorno.avanzar_automatico = False
                with mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.005):
                    gestor = _crear_aprendizaje(entorno, ruta)
                    gestor.empezar()
                    if modo == "parar":
                        gestor.parar()
                        self.assertEqual(len(entorno.paradas), 1)
                    else:
                        entorno.navegacion["activo"] = False
                        entorno.navegacion["mensaje"] = modo
                        self.assertTrue(
                            _esperar(
                                lambda actual=gestor: not actual.estado()["activo"]
                            )
                        )
                estado = gestor.estado()
                self.assertFalse(estado["guardada"])
                self.assertIn(estado["fase"], ("detenido", "error"))
                self.assertEqual(hoja_robot.cargar(ruta), anterior)
                self.assertEqual(
                    entorno.velocidades_restauradas, [VELOCIDAD_INICIAL_CM_S]
                )

    def test_parar_durante_calculo_no_guarda_nada(self):
        calculada, vistas = _cargar_vistas_reales()
        entorno = _EntornoFalso(calculada, vistas)
        calculo_iniciado = threading.Event()
        seguir_calculo = threading.Event()
        evaluar_real = aprender_hoja.evaluar_aprendizaje

        def evaluar_lento(lecturas, forma_actual):
            calculo_iniciado.set()
            seguir_calculo.wait(ESPERA_PRUEBA_S)
            return evaluar_real(lecturas, forma_actual)

        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002),
            mock.patch.object(
                aprender_hoja, "evaluar_aprendizaje", side_effect=evaluar_lento
            ),
        ):
            ruta = Path(carpeta) / "hoja_robot.json"
            gestor = _crear_aprendizaje(entorno, ruta)
            gestor.empezar()
            self.assertTrue(calculo_iniciado.wait(ESPERA_PRUEBA_S))
            hilo_parar = threading.Thread(target=gestor.parar)
            hilo_parar.start()
            self.assertTrue(_esperar(lambda: gestor.estado()["fase"] == "detenido"))
            seguir_calculo.set()
            hilo_parar.join(timeout=ESPERA_PRUEBA_S)
            self.assertFalse(ruta.exists())
            self.assertFalse(gestor.estado()["guardada"])

    def test_no_guarda_si_no_mejora_con_claridad_lo_que_hay(self):
        calculada, vistas = _cargar_vistas_reales()
        aprendida = hoja_robot.aprender([(calculada, esquinas) for esquinas in vistas])
        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002),
        ):
            ruta = Path(carpeta) / "hoja_robot.json"
            hoja_robot.guardar(aprendida.forma, ruta)
            contenido_antes = ruta.read_text(encoding="utf-8")
            entorno = _EntornoFalso(calculada, vistas)
            with mock.patch.object(hoja_robot, "guardar") as guardar_espia:
                gestor = _crear_aprendizaje(entorno, ruta)
                gestor.empezar()
                self.assertTrue(_esperar(lambda: not gestor.estado()["activo"]))
                guardar_espia.assert_not_called()
            estado = gestor.estado()
            self.assertEqual(estado["fase"], "sin_cambios")
            self.assertFalse(estado["guardada"])
            self.assertIn("parecida", estado["aviso"])
            self.assertEqual(ruta.read_text(encoding="utf-8"), contenido_antes)

    def test_guarda_la_hoja_plana_la_primera_vez_si_ya_encaja_bien(self):
        calculada, _ = _cargar_vistas_reales()
        plana = (9.0, 9.0, 9.0, 9.0)
        vistas_planas = [
            _esquinas_sinteticas(calculada, ((60.0, 60.0, angulo), plana))
            for angulo in range(0, 360, 20)
        ]
        entorno = _EntornoFalso(calculada, vistas_planas)
        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002),
        ):
            ruta = Path(carpeta) / "hoja_robot.json"
            gestor = _crear_aprendizaje(entorno, ruta)
            gestor.empezar()
            self.assertTrue(_esperar(lambda: not gestor.estado()["activo"]))
            estado = gestor.estado()
            self.assertEqual(estado["fase"], "completado")
            self.assertTrue(estado["guardada"])
            self.assertEqual(hoja_robot.cargar(ruta), aprender_hoja.FORMA_PLANA)

    def test_vuelta_entera_con_el_motor_y_la_navegacion_de_verdad(self):
        robot = _RobotQueGira()
        entorno = aprender_hoja.EntornoHoja(
            estado_motor=_motor_real_en_reposo().estado,
            estado_navegacion=robot.estado_navegacion,
            ejecutar_pasos=robot.control.ejecutar,
            parar_giro=robot.control.cancelar,
            leer_vista=robot.leer_vista,
        )
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "hoja_robot.json"
            gestor = aprender_hoja.AprendizajeHoja(entorno, ruta, robot.reloj)
            with mock.patch.object(gestor._evento_parar, "wait"):
                gestor.empezar()
                gestor._hilo.join(timeout=ESPERA_VUELTA_S)
            estado = gestor.estado()
            self.assertEqual(estado["fase"], "completado", estado["aviso"])
            np.testing.assert_allclose(
                hoja_robot.cargar(ruta).alturas,
                ALTURAS_DOBLADA,
                atol=TOLERANCIA_ALTURA_CM,
            )

    def test_no_guarda_si_faltan_vistas_o_arco_corto_y_dice_por_que(self):
        calculada, vistas = _cargar_vistas_reales()
        pocas = vistas[:4]
        alturas = (12.0, 11.5, 10.0, 10.5)
        arco_corto = [
            _esquinas_sinteticas(calculada, ((60.0, 60.0, angulo), alturas))
            for angulo in (170.0, 175.0, 180.0, -175.0, -170.0, -165.0, -160.0)
        ]
        for nombre, secuencia, texto in (
            ("pocas_vistas", pocas, "6 lecturas"),
            ("arco_corto", arco_corto, "60"),
        ):
            with self.subTest(nombre), tempfile.TemporaryDirectory() as carpeta:
                ruta = Path(carpeta) / "hoja_robot.json"
                anterior = hoja_robot.FormaHoja((10.0, 10.0, 10.0, 10.0))
                hoja_robot.guardar(anterior, ruta)
                entorno = _EntornoFalso(calculada, secuencia)
                with mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002):
                    gestor = _crear_aprendizaje(entorno, ruta)
                    gestor.empezar()
                    self.assertTrue(
                        _esperar(lambda actual=gestor: not actual.estado()["activo"])
                    )
                estado = gestor.estado()
                self.assertEqual(estado["fase"], "error")
                self.assertFalse(estado["guardada"])
                self.assertIn(texto, estado["aviso"])
                self.assertEqual(hoja_robot.cargar(ruta), anterior)

    def test_escritura_atomica_y_respaldo_de_hoja_anterior_al_mejorar(self):
        calculada, vistas = _cargar_vistas_reales()
        anterior = hoja_robot.FormaHoja((9.0, 9.0, 9.0, 9.0))
        reemplazos = []
        reemplazar_real = os.replace

        def reemplazar_espia(origen, destino):
            reemplazos.append(Path(destino))
            reemplazar_real(origen, destino)

        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002),
        ):
            ruta = Path(carpeta) / "calibracion" / "hoja_robot.json"
            hoja_robot.guardar(anterior, ruta)
            entorno = _EntornoFalso(calculada, vistas)
            with mock.patch.object(
                hoja_robot.os, "replace", side_effect=reemplazar_espia
            ):
                gestor = _crear_aprendizaje(entorno, ruta)
                gestor.empezar()
                self.assertTrue(_esperar(lambda: not gestor.estado()["activo"]))
            self.assertTrue(gestor.estado()["guardada"])
            respaldo = ruta.with_name(hoja_robot.NOMBRE_RESPALDO)
            self.assertEqual(reemplazos, [respaldo, ruta])
            self.assertEqual(hoja_robot.cargar(respaldo), anterior)
            self.assertNotEqual(hoja_robot.cargar(ruta), anterior)

    def test_fallo_de_escritura_conserva_hoja_anterior(self):
        calculada, vistas = _cargar_vistas_reales()
        anterior = hoja_robot.FormaHoja((9.0, 9.0, 9.0, 9.0))
        with (
            tempfile.TemporaryDirectory() as carpeta,
            mock.patch.object(aprender_hoja, "PERIODO_MUESTREO_S", 0.002),
        ):
            ruta = Path(carpeta) / "hoja_robot.json"
            hoja_robot.guardar(anterior, ruta)
            entorno = _EntornoFalso(calculada, vistas)
            with mock.patch.object(
                hoja_robot.os, "replace", side_effect=OSError("sin espacio")
            ):
                gestor = _crear_aprendizaje(entorno, ruta)
                gestor.empezar()
                self.assertTrue(_esperar(lambda: not gestor.estado()["activo"]))
            estado = gestor.estado()
            self.assertEqual(estado["fase"], "error")
            self.assertFalse(estado["guardada"])
            self.assertIn("sin espacio", estado["aviso"])
            self.assertEqual(hoja_robot.cargar(ruta), anterior)

    def test_submuestrea_cuando_llegan_muchas_vistas(self):
        calculada, vistas = _cargar_vistas_reales()
        esperada = hoja_robot.aprender([(calculada, esquinas) for esquinas in vistas])
        repetidas = [
            (calculada, vistas[indice % len(vistas)])
            for indice in range(TOTAL_VISTAS_LARGAS)
        ]
        resultado, aviso = aprender_hoja.evaluar_aprendizaje(repetidas, None)
        self.assertIsNotNone(resultado)
        self.assertEqual(aviso, aprender_hoja.AVISO_COMPLETADO)
        self.assertEqual(resultado.lecturas, hoja_robot.MUESTRAS_VIDEO_MAXIMAS)
        np.testing.assert_allclose(
            resultado.forma.alturas, esperada.forma.alturas, atol=0.15
        )


# --- Entrada ---

if __name__ == "__main__":
    unittest.main()
