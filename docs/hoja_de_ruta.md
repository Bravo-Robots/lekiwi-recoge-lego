# Hoja de ruta

⬜ pendiente · 🔄 en curso · ✅ hecho

## Decisiones pendientes
- Tercera política para comparar (propuesta: X-VLA, por confirmar).
- Destino de las piezas: cesta encima del robot (propuesto) o caja fija.
- Batería: ¿la tiene el LeKiwi o hay que comprarla?
- Qué cables molestaban en las pruebas anteriores.

## 0 · Definir el reto ⬜
- Zona: lo que ve entero el trípode (p. ej. 2×2 m de suelo liso).
- Piezas: LEGO 2×4 de colores que contrasten con el suelo; las pequeñas, al final o fuera.
- Éxito: p. ej. 8 de 10 piezas en menos de 10 minutos.
- **Hecho cuando:** está escrito y medido en el suelo.

## 1 · Revivir el LeKiwi 🔄
- Pi, base, brazo y cámaras (frontal y muñeca) desde Ubuntu, con el leader y el teclado para la base.
- Las dos cámaras en la Pi a la vez: MJPG, 640×480, comprobar que el USB no se satura.
- Medir el retraso de la wifi y la duración de la batería.
- **Hecho cuando:** se maneja a mano por toda la zona y coge una pieza.

## 2 · El ojo del trípode ⬜
- Cámara alta en una esquina; calibrar el suelo con 4 marcas (píxel → cm).
- Marcador ArUco encima del robot: posición y orientación, corrige el desvío de las ruedas.
- Detectar piezas por color (si no basta, un detector pequeño entrenado con fotos propias).
- **Hecho cuando:** en vivo salen marcados el robot y cada pieza con su posición en el suelo.

## 3 · Ir hasta una pieza ⬜
- Sin IA: girar, avanzar y parar a ~15 cm mirándola, donde la ve la cámara frontal.
- **Hecho cuando:** llega a 9 de cada 10 piezas puestas al azar.

## 3b · Aprender el movimiento ⬜
- Dataset de navegación: con el teclado, llevar la base desde distintas posiciones y orientaciones hasta dejarla delante de una pieza, en la postura de llegada de la fase 3.
- Orden «ve a la pieza»; se compara con la navegación clásica de la fase 3 en las mismas posiciones.
- **Hecho cuando:** hay cifras de llegada de las dos formas.

## 4 · Aprender el agarre ⬜
- 50-100 demostraciones desde la postura de llegada, con piezas en distintas orientaciones y colores.
- Revisar las demos antes de entrenar y descartar las malas.
- Políticas: pi0.5, GR00T y una tercera (ver decisiones pendientes). SmolVLA y ACT descartadas: en proyectos anteriores no distinguían colores (SmolVLA) ni aprendían con pocas demos (ACT).
- Todas con el mismo dataset, entrenadas en el GX10, y probadas igual: mismas piezas, posiciones y cuenta de aciertos con el vídeo del trípode.
- **Hecho cuando:** coge y echa a la cesta 8 de cada 10 piezas desde la postura de llegada.

## 5 · Juntarlo todo ⬜
- Buscar → ir → agarrar → comprobar con el trípode que la pieza ya no está → siguiente; parar cuando no quedan.
- Si falla un agarre, retroceder un poco y reintentar, sin tiempo fijo; tras varios intentos, pasar a otra pieza.
- **Hecho cuando:** cumple el reto de la fase 0.

## 6 · Medir y documentar ⬜
- Pruebas grabadas desde el trípode, con aciertos y tipos de fallo contados.

## Riesgos
- Retraso de la wifi durante el agarre.
- Piezas junto a las ruedas o debajo del robot, fuera de la vista de la cámara frontal.
- Cambios de luz en la detección por color.
