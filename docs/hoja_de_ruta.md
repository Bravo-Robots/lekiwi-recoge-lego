# Hoja de ruta

⬜ pendiente · 🔄 en curso · ✅ hecho

## Decisiones pendientes
- Tercera política para comparar (propuesta: X-VLA, por confirmar).
- Destino de las piezas (**decidido: caja fija en el suelo**, soltado clásico frente a la caja y posible 2º mini-dataset aparte solo si hiciera falta).
- Batería: medir duración real en uso continuo con las dos cámaras.
- Qué cables molestaban en las pruebas anteriores.

## 0 · Definir el reto ⬜
- Zona: rectángulo entre las dos mesas sobre tarima de madera clara (encuadre fijo del trípode, procesando solo la mitad inferior del plano).
- Piezas: LEGO compatibles 2×4, 2×6 y 2×2 (azul, amarillo, naranja, verde, morado y blanco). Validar agarre manual de todos los tamaños en Fase 1 antes de grabar el dataset.
- Éxito: p. ej. 8 de 10 piezas llevadas a la caja fija en menos de 10 minutos.
- **Hecho cuando:** las 4 esquinas están marcadas/medidas en el suelo.

## 1 · Revivir el LeKiwi 🔄
- ✅ Calibración nueva hecha: `lekiwi_leader` y `lekiwi_lego` (brazo + ruedas), sin tocar calibraciones de proyectos anteriores.
- ✅ Enfoque físico ajustado en las dos cámaras de a bordo (`wrist` en `/dev/video0` y `front` en `/dev/video2`, en buses USB independientes).
- Pendiente: lanzar teleoperación en vivo (`front` + `wrist` en MJPG 640×480), medir retraso wifi con vídeo activo y probar agarres manuales de las piezas sobre la tarima (comprobando si hace falta goma antideslizante en la pinza).
- **Hecho cuando:** se maneja a mano por toda la zona y coge piezas de forma fiable.

## 2 · El ojo del trípode 🔄
- Trípode fijo en su posición definitiva (1080p gran angular; recorte ROI inferior ignorando ventanas/mesas y exposición ajustada para la tarima).
- **Malla virtual en cm:** corregir distorsión de lente + homografía con 4 ArUcos en las esquinas (`ID 0–3`) y marcar obstáculos/zonas prohibidas.
- **ArUco en robot y caja:** `ID 10` (10–12 cm plano encima del LeKiwi, compensando su altura respecto al suelo) y `ID 4` en la caja fija (exterior hacia el trípode o junto a la caja).
- **Detección de piezas con YOLO:** modelo ligero en entorno separado, entrenado con ~40–60 fotos reales desde el trípode (incluidas piezas blancas sobre la tarima, con opción de clases por color).
- **Hecho cuando:** en vivo salen en la malla virtual el robot `(x, y, θ)`, la caja y cada pieza con su posición en cm.

## 3 · Ir hasta una pieza y llevarla a la caja 🔄
- ✅ Ir solo a una casilla de la malla, en recta o en L (probado con el robot).
- Pendiente de probar con el robot: clic en la casilla, orden de voz y colocarse en el depósito (encima del ArUco 4).
- Pendiente: parar frente a la pieza a la distancia de las demos y soltarla en la caja.
- Sin IA: navegar sobre la malla virtual (esquivando mesas/caja) hasta parar a ~15 cm frente a la pieza; tras el agarre, recoger el brazo en postura segura, volver hasta la caja fija y soltarla dentro.
- **Hecho cuando:** llega a 9 de cada 10 piezas puestas al azar y deposita en la caja.

## 3b · Aprender el movimiento ⬜
- Dataset de navegación: con el teclado, llevar la base desde distintas posiciones y orientaciones dentro de la malla hasta dejarla delante de una pieza, en la postura de llegada de la fase 3.
- Orden «ve a la pieza»; se compara con la navegación clásica sobre la malla en las mismas casillas.
- **Hecho cuando:** hay cifras de llegada de las dos formas.

## 4 · Aprender el agarre ⬜
- ~20–25 demostraciones por tamaño desde la postura de llegada (variando ángulos, ligeros desplazamientos y todos los colores).
- Revisar las demos antes de entrenar y descartar las malas.
- Políticas: pi0.5, VLA-JEPA (sustituye a GR00T) y quizá una tercera (ver decisiones pendientes). SmolVLA y ACT descartadas: en proyectos anteriores no distinguían colores (SmolVLA) ni aprendían con pocas demos (ACT).
- Todas con el mismo dataset, entrenadas en el GX10, y probadas igual: mismas casillas de la malla, posiciones y cuenta de aciertos con el vídeo del trípode.
- **Hecho cuando:** coge la pieza desde la postura de llegada en 8 de cada 10 intentos y la deja lista para llevar a la caja.

## 5 · Juntarlo todo ⬜
- Buscar en la malla → ir → agarrar → llevar a la caja y soltar → comprobar con el trípode que la pieza ya no está en el suelo → siguiente; parar cuando no quedan.
- Si falla un agarre, retroceder un poco y reintentar, sin tiempo fijo; tras varios intentos, pasar a otra pieza.
- **Hecho cuando:** cumple el reto de la fase 0.

## 6 · Medir y documentar ⬜
- Pruebas grabadas desde el trípode, con aciertos y tipos de fallo contados.

## Riesgos
- Retraso de la wifi durante el agarre.
- Piezas junto a las ruedas o debajo del robot, fuera de la vista de la cámara frontal.
- Cambios de luz en la detección por color.
