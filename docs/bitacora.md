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
