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
