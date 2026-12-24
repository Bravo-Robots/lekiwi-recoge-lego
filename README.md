# LeKiwi recoge LEGO

Un LeKiwi (base con ruedas + brazo SO-101) recorre el suelo y recoge las piezas de LEGO que han quedado tiradas.

## Hardware

| Pieza | Dónde va | Cómo llega al PC |
|---|---|---|
| Raspberry Pi 5 | En el LeKiwi | Wifi |
| Brazo follower y ruedas (un solo bus de motores) | USB de la Pi | Wifi, a través de la Pi |
| Cámara frontal | USB de la Pi | Wifi, a través de la Pi |
| Cámara de la muñeca | USB de la Pi | Wifi, a través de la Pi |
| Cámara del trípode (vista de toda la zona) | USB del PC | Directa |
| Brazo leader (para grabar demostraciones) | USB del PC | Directo |

Del robot no sale ningún cable: va con batería y por wifi. Lo que tiene cable se queda quieto en la mesa.

## Idea

- **Moverse:** visión clásica con la cámara del trípode (dónde está el robot y dónde están las piezas).
- **Agarrar:** un modelo aprendido por imitación con las cámaras frontal y de la muñeca, siempre desde la misma postura de llegada.
- **Comparar:** varias políticas (pi0.5, VLA-JEPA y quizá una tercera) con los mismos datos, y la navegación aprendida frente a la clásica.

Plan completo en la [hoja de ruta](docs/hoja_de_ruta.md). Avances en la [bitácora](docs/bitacora.md).

## Órdenes por voz

Hace falta en el entorno de la app:

- El paquete `vosk`: `python -m pip install vosk==0.3.45`
- El modelo `vosk-model-small-es-0.42`, de la [web de Vosk](https://alphacephei.com/vosk/models), descomprimido en `~/.local/share/lekiwi/voz/`

Sin ellos la app funciona igual y las órdenes se pueden escribir. La IA que ayuda a interpretarlas es opcional y se añade en la pestaña Configuración.
