# Bitácora

## 16-dic-2026 · Arranque del proyecto
- Objetivo y hoja de ruta propuestos ([hoja de ruta](hoja_de_ruta.md)). Hay decisiones pendientes antes de la fase 0.
- La Raspberry Pi 5 del LeKiwi conectada por wifi (5 GHz) y accesible por SSH con llave desde el PC.
- Retraso de la wifi PC → Pi: 11 ms de media, 29 ms de pico, sin pérdidas (20 pings). Falta medirlo con las cámaras enviando imagen.
- Decidido: habrá también un dataset de movimiento, para comparar la navegación aprendida con la clásica. Políticas a comparar: pi0.5, GR00T y una tercera; SmolVLA y ACT fuera.
- Cámara del trípode colocada (1080p, gran angular). Confirmada superficie de trabajo: tarima de madera clara entre dos mesas, encuadre fijo. Por reflejos de ventanas y tonos cálidos de la tarima junto a piezas blancas/amarillas/naranjas, se decide usar **YOLO** con recorte ROI inferior en lugar de solo filtro de color.
- Definido el mapa de Fase 2: **malla virtual** en cm con 4 ArUcos en las esquinas del suelo (`ID 0–3`), 1 ArUco encima del LeKiwi (`ID 10`) y 1 en la caja fija (`ID 4`).
- Decidido el destino de las piezas: **caja fija en el suelo** (en lugar de cesta encima del robot).
- Calibraciones nuevas completadas: `lekiwi_leader` y `lekiwi_lego` (6 articulaciones + 3 ruedas), y enfoque físico ajustado en las dos cámaras de a bordo (`wrist` y `front`, en buses USB separados de la Pi).
- Pendiente inmediato: probar teleoperación en vivo (`front` + `wrist`) con agarres manuales de las piezas (2×6, 2×4, 2×2) sobre la tarima y medir latencia wifi con vídeo activo.

## 18-dic-2026 · App de grabación, malla del suelo y primeras 99 demos
- ArUcos del suelo (0–3) y de la caja (4) colocados y detectados con fiabilidad desde el trípode. El del robot (10) va sobre una hoja combada y se lee a ratos: la detección amplía la imagen ×2.
- Malla del suelo: `src/malla_vista.py calibrar` ajusta la cámara del trípode a los 4 ArUcos y guarda `calibracion/malla.json`. Origen en el ArUco 3, x hacia el 2, y hacia el fondo; zona de unos 130 × 130 cm.
- `src/arrancar_teleop.sh` arranca el host en la Pi con latido: si se corta la conexión, la Pi suelta los motores en unos 20 s.
- App de grabación de demos de agarre en el navegador (`src/grabacion_*.py` + `grabacion_panel.html`): brazo con el leader, base con WASD (solo fuera de grabación), etiqueta de pieza por demo y vídeo de las dos cámaras.
- Demo = brazo plegado → coger la pieza por los lados largos, tacos hacia arriba → plegado con la pieza, base quieta. 9 tipos de pieza (2x2 azul/amarillo/morado, 2x4 verde/morado/blanco, 2x6 azul/amarillo/naranja).
- 99 demos grabadas (0–98) a 30 fps. Dos auditorías independientes (números y vídeo): sin demos que descartar; se detectó un atajo (ciertos colores siempre a la izquierda) y se rompió con escenas de 3 piezas en varios órdenes. La 74 queda fuera del entrenamiento (pieza fuera de cámara al empezar).

## 21-dic-2026 · Demos con el suelo lleno y vista sin Rerun
- 20 demos más (99–118) con unas 13 piezas a la vista de la cámara frontal, porque en uso real verá muchas a la vez y las 99 primeras tenían 3 como mucho. Robot quieto y piezas recolocadas a mano entre demos. Total: 119 demos, 44 521 fotogramas.
- Las 100–105 se guardaron con la etiqueta de la demo anterior (el panel mantiene la pieza elegida); corregidas con la herramienta de etiquetas tras revisar cada una.
- La 109 y la 115 tienen la pieza boca abajo: fuera del primer entrenamiento junto a la 74 (sin borrarlas; servirán para la tanda de piezas de lado y boca abajo). La 117 y la 118 las sustituyen.
- Fuera Rerun (consumía demasiado): `src/malla_vista.py ver` sirve la malla en el navegador (MJPEG pintado con OpenCV, ~12 imágenes por segundo). Borrada la teleoperación con Rerun; el panel de grabación la sustituye. Las conexiones con el robot y el leader pasan a `src/conexion_lekiwi.py`.
- Cámara del trípode recolocada y malla recalibrada (error de ajuste 0,32 px, lados de 128 a 134 cm). La caja se localiza en la malla.
- Pendiente: que el trípode lea el ArUco 10 del robot, fotos para el detector de piezas (YOLO) y entrenar el agarre.

## 22-dic-2026 · Malla automática y detector de piezas en directo
- La malla se recoloca sola al mover el trípode (con 3 ArUcos del suelo o más) y se recalibra sola si se mueven los ArUcos (con los 4 a la vista), con la app abierta. Cámara movida 10 px: recolocada en 0,3 s con 0,23 px de error.
- Cinco vídeos de piezas grabados desde la app, con luz encendida y apagada: cuatro para entrenar y uno, el quinto, solo para validar. Salen 32 fotogramas distintos con 502 piezas etiquetadas (374 y 128), propuestas por color y tamaño en cm, corregidas a mano y con revisión independiente.
- En la cámara las piezas amarillas se ven anaranjadas y las naranjas, rojas: el entrenamiento varía mucho el brillo y casi nada el tono.
- Detector YOLO11s con troceado tipo SAHI: teselas de 320 px con 64 de solape, ampliadas ×2 y pasadas en un solo lote. Entrenamiento y directo comparten el mismo troceado.
- Los fallos se concentraban en piezas pegadas. Se añadieron montones sintéticos (piezas reales de los vídeos de entrenamiento pegadas junto a otras). En las imágenes completas de validación pasa de 119 a 121 aciertos de 128, con 2 falsos. Diferencia pequeña: son 8 imágenes, de la misma sala y usadas también para elegir el modelo.
- Vista del trípode en directo: recuadro y cartel por pieza (tamaño, color y casilla), base y rumbo del robot (ArUco 10) y zona de depósito (ArUco 4). El modelo corre exportado a TorchScript en media precisión, sin instalar nada en el entorno del robot: 58 ms por imagen.
- La malla se lee como un tablero de ajedrez: casillas de 10 cm, letras hacia la derecha y números hacia el fondo, con A1 en el ArUco 3. Por dentro se siguen calculando centímetros.
- El detector solo trabaja con la pestaña YOLO a la vista, en un hilo aparte: el mismo proceso controla el brazo. El vídeo grabado sigue sin recuadros.
- Pendiente: probarlo con la cámara en vivo, ArUco del robot sobre una placa rígida (la hoja está curvada: parado y a la vista, 0 lecturas en 11 imágenes), medir la caja respecto a su ArUco y entrenar el agarre.

## 23-dic-2026 · Pestaña Órdenes, voz y configuración de la IA
- ArUco 10 del robot pegado del derecho y zoom en la imagen del trípode.
- **Ir a casilla:** desde la pestaña Órdenes el robot va solo a la casilla escrita. Primero prueba en línea recta y, si no puede, en L; todo calculado con la malla, sin IA. Probado con el robot: llega a C11 a 2,6 cm del centro. «7G» vale igual que «G7».
- Se para con Parar, Escape, Espacio, las teclas de la base, al cambiar de pestaña, al cerrar la página o si se deja de ver el ArUco del robot. Un parpadeo de la lectura solo lo detiene un momento.
- **Depósito:** se coloca encima del ArUco 4 mirando a la caja, con entrada recta y despacio. La caja debe quedar a 20 cm o más del centro del ArUco. Como el ArUco cae en la raya entre L7 y M7, las dos casillas valen como depósito.
- **Clic en una casilla** de la imagen para mandar el robot. Arrastrar la imagen no lo mueve.
- **Pestaña Configuración:** conexiones con cualquier IA compatible con la API de OpenAI (local o de empresa), con selector de modelo y lectura de los datos por QR. La clave se guarda fuera del repo, con permisos solo para el usuario, y no vuelve al navegador.
- **Voz:** Vosk sin conexión pasa la orden a texto y unas reglas la interpretan; si no la entienden y hay una IA activa, se le pregunta a ella. «Para» tarda más de un segundo en actuar: para frenar rápido, Escape, Espacio o Parar.
- Problema: con voz sintética las letras sueltas («ge», «eme») casi nunca se reconocen. Ninguna orden salió con la casilla equivocada, pero acierta poco a la primera. Se pasa a decir una palabra por la letra («gato once» = G11): de 208 pruebas sintéticas, 94 directas, 69 a elegir y ninguna equivocada. Falta medirlo con una persona.
- Zoom dinámico en Órdenes: la cámara sigue al robot durante el viaje y vuelve a la vista entera al llegar o parar. Si el operador usa la rueda o arrastra, deja de seguirlo.
- El ArUco del robot dejaba de leerse cuando el brazo rozaba su margen blanco, y los viajes se paraban. Con más tamaños de ventana en el umbral pasa de 51 a 106 lecturas en 106 imágenes del mismo vídeo (+7 ms por imagen).
- El detector confundía la batería del robot con una pieza «2x6 azul»: se entrenó casi sin ver el robot. Ahora se descarta lo que cae sobre la base. En 191 imágenes desaparece la batería y se conservan todas las piezas.
- Pendiente: la pinza se confunde con una pieza naranja. No se filtra por zona, porque ocultaría la pieza que se va a agarrar: hay que reentrenar con vídeos del brazo en movimiento.
- **Girar** por texto o voz: «gira 90 a la derecha», «media vuelta», de 5 a 180 grados. El ángulo del ArUco tiembla hasta 6,8° entre imágenes y a veces salta 90° o 180°: se usa la mediana de tres lecturas y se descartan los saltos.
- **La IA interpreta las órdenes:** con la IA activa, toda frase va a ella salvo «para», que es local e inmediata. Responde con un plan de 1 a 10 pasos (ir, girar, orientarse, mirar, mover, volver, inicio, velocidad, esperar) que se ejecuta sin confirmar. Se validan los datos del plan y la navegación protege lo físico; no hay reglas sobre el texto. Sin IA solo se entienden órdenes simples.
- **Por qué:** las reglas anteriores rechazaban frases como «gira hasta llegar a los 180º» o «muévete a H7 mientras giras» antes de llegar a la IA. `src/evaluar_ia.py` mide los aciertos del modelo. Pendiente de probar con la IA real y con el robot.
- **Velocidad:** marchas de 5, 10 y 15 cm/s, que se pueden cambiar en marcha, y velocidad real medida con la cámara. Cerca de la caja nunca pasa de la normal.
- Todo menos «ir a casilla» está probado solo con el robot simulado. Pendiente: probar con el robot el clic, el depósito, la voz, el giro y la velocidad rápida, soltar la pieza en la caja, entrenar el agarre y unirlo todo en la orden «recoger».

## 24-dic-2026 · La IA conoce las piezas
- **Fallo:** «ve a la pieza morada más lejana» mandó el robot a una casilla inexistente y «ve a la pieza morada», al depósito. La IA no recibía lo que ve el detector y solo se validaba el formato de la casilla.
- **Ahora recibe** las piezas con casilla y distancia, el tamaño de la malla, el depósito, la velocidad, la posición inicial y lo último que hizo el robot. Dice qué pieza quiere (color, tamaño, más cercana o lejana) y el código la elige con la cámara. Las casillas fuera de la malla se rechazan.
- **Paso nuevo `acercarse`:** se queda a 30 cm de la pieza, mirándola. Si de frente no cabe, va por un lado; nunca pasa por encima de ella. Simulación desde 2648 posiciones al azar: ninguna pisa la pieza ni sale de la malla, y en una avisa de que no hay sitio.
- **Parpadeo del detector:** una pieza cuenta si sale en la mitad de los resultados del último segundo y medio. La posición y el color distinguen dos piezas juntas de una vista dos veces.
- **Peticiones en forma de pregunta:** «¿puedes ir a D5?» se tomaba como pregunta y el robot no se movía. Ahora es una orden.
- **Orden de referencia del proyecto:** «recoge y deposita una por una las piezas moradas». Falta entrenar el agarre; mientras tanto, la IA debe responder que aún no sabe recoger.
- **Direcciones:** con el robot, «ve a la pieza morada arriba a la derecha» acabó abajo a la derecha y «tres bloques a la derecha» se convirtió en 30 cm hacia delante y 30 a la izquierda. La IA no sabía que la fila 1 se ve abajo y tenía que pasar palabras a números con signo. Ahora copia la palabra y el código hace la cuenta con la malla, esté donde esté el trípode. Arriba, abajo, izquierda y derecha son las de la pantalla; delante, atrás y «a tu derecha», las del robot.
- **Registro de órdenes:** lo que recibe y contesta la IA queda en `~/.local/state/lekiwi/ordenes.jsonl`, solo en el PC. Sin él no se podía saber por qué una orden había salido mal.
- **Reconectar sin cerrar la app:** si un cable suelto tira el robot o el leader, el panel dice qué revisar y ofrece un botón. Nunca reconecta solo, porque al volver los motores cogen fuerza. Después se iguala la postura del leader y se pulsa P.
- Fallos encontrados al hacerlo y corregidos: la conexión antigua entregaba al volver las órdenes que quedaron en cola; tras un corte de wifi podía haber dos programas a la vez en los motores (ahora hay un cerrojo en la Pi); una petición pendiente arrancaba el robot con la app ya cerrada.
- **Girar sin perderse:** al mirar hacia la cámara, el brazo tapa el ArUco del robot y el giro se cancelaba a medias. Ahora, mientras no se ve, la posición sale de la velocidad de las ruedas que ya manda el robot, contada desde la última imagen buena (`src/odometria.py`). Como las ruedas pueden patinar al girar, compara con la cámara cuánto gira de verdad y se corrige sola.
- **Límites sin ver el ArUco:** no entra ni sale del depósito ni se acerca a menos de 30 cm del ArUco 4 (24 si solo gira, y más cuanto más pueda fallar la cuenta) y no pasa de la velocidad normal. Se para cuando el error posible llega a 20 cm o 40°: unos 50 cm si acaba de girar sin verse, y como mucho un metro en recto o una vuelta girando. El avance de las ruedas aún no se ha comparado con el real, así que se cuenta con un 15 % de error. Al reaparecer manda la cámara, y lo avanzado sin verse no cuenta como progreso: si las ruedas patinan, el viaje se cancela. Una lectura suelta que no cuadra con las ruedas se descarta; si se repite tres veces, vale, y si está donde el robot no pudo llegar rodando (alguien lo ha movido), el viaje se cancela. Si lo levantan parado y sin verse, la cuenta no se entera: hay que girarlo hasta que se vea.
- **La pinza apunta a la pieza:** al ir hacia una pieza, el robot la lleva delante de la pinza todo el camino y el giro final apunta desde donde se ha parado de verdad. Antes el rumbo se fijaba al salir y podía quedar 6° desviado. Será lo normal en la orden «recoger», con cada pieza de la secuencia.
- Simulación con 1080 órdenes encadenadas al azar y el ArUco tapado en un sector: acaban 811 (504 sin contar las ruedas) y ninguna sale de la malla ni se acerca de más a la caja. Con lecturas malas a propósito en el borde de la zona tapada, 834 de 1080 (522 sin las ruedas). No se sabe cuánto patina el robot de verdad: el registro de órdenes guarda el error de cada tramo sin ver para ajustarlo.
- Pendiente: probar con el robot los giros con el ArUco tapado, ajustar los 30 cm, probar con él las direcciones y «Reconectar» (con un corte real) y pasar el examen (`src/evaluar_ia.py`) con la IA real.

### «Ve a por la pieza» también la mira

- En la primera prueba con el robot, «ve a coger la naranja» se paraba delante mirándola y «ve a por la naranja» se ponía encima: la IA contestaba con la casilla de la pieza en vez de con «acercarse».
- Ahora, si la orden manda a una casilla donde la cámara ve una pieza, el robot se queda delante de esa pieza, mirándola. Vale también si se dice la casilla. No cambian el depósito, los clics ni las órdenes que piden llegar con un rumbo o girando.
- La IA recibe además cuál es la casilla del centro de la malla.
- Las ruedas cuentan de más al girar: la base gira de verdad unas 0,75 veces lo que dicen. En 193° sin ver el ArUco, el error fue de 10° y 4,5 cm.

### Recoger y depositar, números de pieza y puntos cardinales

- **Orden «recoger»:** la IA entiende «recoge y deposita una por una las piezas moradas», dicho como sea, y el código hace el ciclo: elegir pieza, ir, coger, llevarla a la caja, soltar, comprobar que ya no está donde estaba y pasar a la siguiente. Se rinde tras varios fallos seguidos y dice cuántas ha dejado. Hasta tener el modelo de agarre hace el recorrido sin coger.
- **Soltar sin dataset:** es un gesto fijo que se enseña una vez con el leader y se repite solo. Se enseña, se prueba y se corta desde la app.
- **Sujetar el brazo:** al parar, el brazo se queda en la última orden enviada y no en la última medida, para que no ceda ni se abra la pinza con una pieza dentro. P compara el leader con esa orden y va hacia él poco a poco. Tras reconectar no hay orden fiable: hay que esperar a que el brazo esté quieto.
- **Número propio por pieza,** visible en la vista del trípode, para pedir una en concreto. Si el número se repite o en su sitio aparece otra pieza, no la coge. Límite conocido: si alguien cambia a mano dos piezas pegadas e iguales mientras el robot las tapa, puede coger la otra.
- **Norte, sur, este y oeste** rotulados en la malla: norte es la fila 13 y este, la letra M. Sirven para moverse, girar y elegir pieza.
- **Entrenamiento del agarre** en el GX10, con las 116 demos buenas: pi0.5 y VLA-JEPA, que sustituye a GR00T. Lanzado hoy.
- Pendiente: todo lo anterior con el robot. Nada de esta sección se ha probado aún fuera de la simulación.

## 28-dic-2026 · Primer gesto de soltar y agarre con el modelo

- **Los dos modelos de agarre están entrenados:** pi0.5 (8.000 pasos) y VLA-JEPA (12.000).
- **Con el robot:** funciona P, con el brazo sujeto y sin saltos al volver al leader. El botón Depósito dejó el robot a 2,6 cm y 2° de su sitio, tras un primer intento cancelado a 28 cm por no ver su ArUco. El gesto de soltar quedó enseñado sobre la caja: 15 segundos al repetirlo.
- **Problema:** la primera enseñanza se cortó sola a mitad. Bastaba con que una imagen tardase más de 0,1 s, y la wifi tiene picos así. Ahora solo se corta si en ese hueco el leader se mueve más de 10 grados o abre la pinza, o si pasa medio segundo sin imagen.
- **Escape** solo cortaba lo que el robot hacía solo. Ahora, si no hay nada en marcha, también pausa el leader, desde cualquier pestaña y aunque se esté escribiendo.
- **Coger con el modelo:** la app manda al GX10 la postura y las dos imágenes, recibe una tanda de movimientos, ejecuta una parte y vuelve a preguntar. Va a 24 grados por segundo como mucho, con los mismos frenos que el gesto de soltar. Termina cuando el brazo se pliega, sin tiempo fijo, y mira si la pinza lleva algo. Si el modelo deja de responder, el brazo se queda donde está.
- En simulación, con los movimientos de las 119 demos, detecta el final en todas y tarda de 34 a 69 segundos por pieza con pi0.5. Pendiente: probarlo con el robot.
- **Examen sin robot de pi0.5,** servido desde el GX10, con 20 momentos de 5 demos usadas al entrenar: responde en 0,3 s y sus movimientos se quedan a 1,8 de los de la demo (quedarse quieto daría 6,2). Con las cámaras cambiadas sube a 3,2, así que el orden es el correcto.

### Primeras recogidas con el robot

- **pi0.5 agarra piezas con el robot real,** sin leader: varias moradas y una naranja, unos 30 segundos por intento. También hizo el recorrido completo: coger, llevar a la caja y soltar.
- **Problema: la pieza cayó fuera de la caja.** El viaje al depósito daba por buena la llegada con 3 cm y hasta 10° de error, y la pinza suelta a unos 35 cm. Ahora corrige sitio y rumbo hasta el final y exige 1 cm y 2°. En 300 viajes simulados con ruido y deriva, el desvío de la pinza baja de 1,6 a 0,3 cm de mediana y de 4,6 a 1,4 en los peores. Si las ruedas no dan para afinar más, vale la llegada de antes. Hay que volver a enseñar el gesto de soltar.
- **Problema: llegaba a la pieza sin centrarse.** De cara al trípode, el brazo tapa el ArUco del robot y el último tramo se hace contando ruedas. Ahora hay un retoque final con la cámara frontal del robot, hasta ver la pieza donde salía al empezar las demos.
- La cámara frontal encuentra la pieza por su color: en las 119 demos acierta las 101 piezas de color que salen en la imagen y no marca ninguna que no esté. Las blancas se confunden con reflejos del suelo y, con ellas, no hay retoque. Con mucha menos luz que en las demos falla bastante.
- **Problema: había que pulsar P entre órdenes** tras Escape, Parar o un corte. Ahora una orden toma el mando sola, sin leader y sin que el brazo se mueva, siempre que esté plegado. P queda solo para volver a mover el brazo con el leader.
- **Problema: un corte de wifi de algo más de medio segundo cancelaba la orden entera.** En movimiento autónomo, ahora aguanta hasta 3 segundos: la base se para, el brazo sostiene la postura y después sigue el mismo plan.
- **Dos modelos a elegir en la app,** pi0.5 y VLA-JEPA. `gx10/servir_agarre.sh` sirve los dos a la vez, cada uno en su puerto. Falta comprobar que caben juntos en el GX10.
- Pendiente: probar todo esto con el robot y volver a enseñar el gesto de soltar, porque ahora se para unos 2 cm más cerca de la caja.

## 29-dic-2026 · Caja, modo administrador e instalador

### Recoger y depositar con el robot

- **Problema: soltó la blanca fuera de la caja,** porque llegó unos 18° torcido. La hoja del marcador del robot no está plana y el rumbo fallaba según hacia dónde mirase. Ahora se aprende la altura de sus cuatro esquinas con un vídeo de una vuelta (`src/hoja_robot.py`): el encaje pasa de 3,1 a 0,5 píxeles.
- **Colocarse ante la caja** leyendo además el marcador 4 del suelo con la cámara frontal del robot. Sirve cualquier caja. Al soltar, retrocede y mira si la pieza ha caído fuera.
- **Tres intentos por pieza,** volviendo a reposo entre uno y otro y cambiando el ángulo si no lo consigue. Cada intento queda registrado con sus datos.
- **Piezas tapadas por el robot:** las recuerda y no las da por desaparecidas.
- **Problema: el motor de la pinza empujaba hacia cerrar sin hacer caso.** Había perdido la cuenta de su posición. Se arregla apagando y encendiendo los motores 10 segundos.

### Una app para cualquiera

- **Modo administrador** con PIN: quien usa el robot ve Órdenes y Configuración; el resto de opciones queda detrás del PIN.
- **Instalador en una línea** (`instalar/app.sh`): entorno, detector, modelo de agarre, voz, cámara, conexión con el robot e icono. `instalar/abrir.sh` busca el robot aunque cambie de dirección y solo lo acepta si tiene la misma clave que el día de la instalación.
- El modelo pi0.5 y el detector de piezas pasan a ser públicos, con sus licencias.
- Pendiente: probar esta versión con el robot e instalarla en un ordenador vacío, preparar la microSD de un robot nuevo, y que la propia app enseñe a calibrar la hoja del marcador.

## 30-dic-2026 · Primera instalación en otro ordenador

- **Instalado desde cero en un GX10** siguiendo la portada, sin fallos.
- **Actualización al abrir** (`instalar/actualizar.sh`): compara `VERSION` con la instalada, pregunta y cambia una carpeta por la otra en un solo paso, para que un corte no deje la app a medias. Para que llegue una versión hay que subir el número de `VERSION`.

### Lo que le faltaba a quien lo compra

- **Sin brazo leader:** quien usa el robot ya no necesita tenerlo enchufado. Si el brazo se queda a medias, hay un botón «Llevar a reposo», y la base no se mueve con el brazo desplegado.
- **Problema: una recogida normal podía cancelarse con la pieza ya cogida,** porque al plegarse el brazo queda hasta 4° lejos de su orden y se le exigían 5°. Para salir se siguen pidiendo 5°; una vez en marcha, 9°. Lo encontró la revisión, no las pruebas.
- **Tu propio modelo de agarre:** se añade desde Hugging Face o desde una carpeta, se elige en una lista y siempre se puede volver al nuestro. De un modelo ajeno solo entran los pesos y las estadísticas; la configuración es la de fábrica, porque la de otro podría ejecutar código. La guía está en [entrenar_tu_modelo.md](entrenar_tu_modelo.md).
- **Demos guardadas:** verlas, borrar una, deshacerlo, empezar de cero y volver a las de antes. Con las 119 demos, borrar una tarda unos 7 segundos y al deshacer quedan idénticas.
- **Puesta en marcha:** la app dice qué falta para empezar y aprende sola la forma del marcador del robot dando una vuelta despacio.
- **Una IA gratuita en el mismo ordenador,** con Ollama. Examen de 235 frases, sin robot, en una gráfica de 8 GB: qwen3.5 de 9b acierta 188 y el de 4b, 171. Alrededor de un segundo por orden.
- **Problema: Ollama corta de fábrica en 4.096 fichas** y solo nuestras instrucciones ocupan 5.700. La app usa ahora su API propia para pedirle 8.192 y que no razone. Además la prepara al abrirse, porque la primera orden tardaba más de un minuto y se cancelaba a los 20 segundos.
- **La instalación ofrece poner esa IA:** se pulsa ENTER y queda lista, sin contraseña de administrador ni cuenta. Se enciende al abrir LeKiwi y se apaga al cerrarlo. Si ya hay un Ollama en marcha, usa ese.
- **Informe para pedir ayuda,** que se ve entero antes de copiarlo y tapa claves, direcciones y nombres.
- **Desde el icono, con el botón derecho:** calibrar el leader, olvidar el PIN y desinstalar. Desinstalar no borra demos ni entrenamientos.

### La prueba final, como quien acaba de comprarlo

- **Recorrido completo con el robot:** instalar siguiendo la portada, poner la IA gratuita, conseguir los tres ✓ y pedirle que recoja y deposite. Funciona.
- **Problema: «Aprender» no arrancaba nunca.** Decía que había una reconexión en curso. El programa leía como un sí un dato que el motor manda siempre, y las pruebas no lo vieron porque usaban un dato inventado. Ahora hay una prueba de la vuelta entera con el estado real del motor.
- **Problema: el ✓ del marcador no habría salido con una hoja bien pegada,** porque al no haber nada que corregir no se guardaba nada. Ahora se guarda igual.
- **Problema: una rueda no contestó al encender** y la app se cerró con un texto que no se entendía. Ahora dice qué motor falla y qué cable mirar, y con ENTER lo reintenta sin cerrarse.
- Pendiente: entrenar un modelo propio de principio a fin.

### El último repaso, pensando en otro robot

- **Problema: deshacer un borrado podía llevarse demos nuevas.** «Deshacer último borrado» vuelve al dataset de antes, así que quitaba también lo grabado después. Ahora solo se ofrece si no hay nada nuevo.
- **Problema: las cámaras del robot solo valían en los mismos USB que el nuestro.** Cambiadas de sitio entre ellas, el robot arrancaba y fallaba al coger sin decir por qué. Al instalar, la app pide desenchufar la de la muñeca un momento y así sabe cuál es cada una.
- **Avisos del instalador:** dice qué falta y la orden exacta para ponerlo, comprueba el controlador de la gráfica antes de descargar nada y sabe qué hacer si el robot tiene una microSD nueva.
- Pendiente: probar con el robot el reconocimiento de las cámaras; hasta ahora, solo con pruebas simuladas.
