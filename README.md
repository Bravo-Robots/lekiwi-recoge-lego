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
- **Comparar:** varias políticas (pi0.5, GR00T y una tercera) con los mismos datos, y la navegación aprendida frente a la clásica.

Plan completo en la [hoja de ruta](docs/hoja_de_ruta.md). Avances en la [bitácora](docs/bitacora.md).
