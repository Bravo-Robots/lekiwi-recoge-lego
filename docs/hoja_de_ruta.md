# Hoja de ruta

El reto: pedirle al robot, con tus palabras, que recoja las piezas de LEGO del suelo y las deje en una caja, y que cualquiera con un LeKiwi pueda instalarlo. El detalle de cada paso está en la [bitácora](bitacora.md).

## Hecho

- ✅ **El ojo del trípode.** Una cuadrícula en centímetros sobre el suelo, que se ajusta sola si mueves el trípode, y un detector que reconoce nueve tipos de pieza.
- ✅ **Conducir solo.** Va a una casilla o a una pieza, se coloca delante y vuelve a la caja.
- ✅ **Coger las piezas.** Un modelo pi0.5 entrenado con 116 demostraciones. Si falla, lo intenta hasta tres veces y sigue con la siguiente.
- ✅ **Entender las órdenes,** escritas o habladas, con tu propia IA o con una gratuita dentro del ordenador.
- ✅ **Una app para cualquiera.** Instalación con una línea, actualización al abrir, guía de puesta en marcha e informe para pedir ayuda. Probada con el robot el 30-dic-2026, instalándola desde cero como quien acaba de comprarlo.

## Pendiente

- ⬜ **Contar aciertos.** Falta una prueba larga, pieza por pieza, para dar una cifra. La meta es dejar 8 de cada 10 en la caja en menos de 10 minutos.
- ⬜ **Las piezas blancas,** sobre todo tumbadas de lado: hacen falta más demostraciones.
- ⬜ **La microSD de un robot nuevo,** con todo ya instalado.
- ⬜ **Entrenar un modelo propio de principio a fin** siguiendo [la guía](entrenar_tu_modelo.md). Cada parte está hecha, pero nadie ha recorrido el camino entero.
- ⬜ **Cajas de otras medidas.** Ahora el programa cuenta con una de 14 × 6,5 cm.
- ⬜ **Volver a aprender el marcador del robot si se dobla mucho.** Hoy hay que aplanarlo antes.
