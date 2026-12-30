# LeKiwi recoge LEGO

Un LeKiwi (base con ruedas y brazo SO-101) que recoge piezas de LEGO del suelo y las deja en una caja. Se le pide escribiendo o hablando: «recoge y deposita una por una las piezas moradas».

Una cámara en un trípode ve dónde están el robot y las piezas. Con eso el programa conduce la base, y un modelo entrenado por imitación (pi0.5) coge cada pieza.

![El robot va hasta la pieza verde, la coge y la deja en la caja](docs/medios/demo.webp)

**«Recoge todas las piezas y déjalas en la caja».** Arriba, una de las piezas (7 veces más rápido). En [este vídeo](docs/medios/cuatro_piezas.mp4) deja cuatro en la caja con esa única orden (8 veces más rápido): la amarilla, que ya lleva en la pinza al empezar, la naranja, la verde y la morada. Con la blanca falla y sigue con la siguiente.

## Qué necesitas

- **Un LeKiwi** con Raspberry Pi 5, brazo SO-101, cámara frontal y cámara en la muñeca.
- **Un ordenador con Ubuntu 24.04 y gráfica NVIDIA RTX** con más de 10 GB de memoria, el controlador 580 o posterior y 35 GB de disco libres (con la IA gratuita, 7 GB más de memoria y 12 de disco). Está pensado para un ASUS GX10, un ordenador pequeño con gráfica NVIDIA, y es donde lo hemos probado.
- **Una cámara USB 1080p en un trípode**, conectada a ese ordenador, que vea toda la zona.
- **Los marcadores** de [`arucos/arucos_lekiwi_A4.pdf`](arucos/arucos_lekiwi_A4.pdf), impresos al 100 % (son 4 hojas), y una caja de unos 14 cm de ancho y 6,5 de alto, del color que sea.
- **Una IA** para entender las órdenes, tuya o gratuita en local (paso 5).
- **Un micrófono,** solo si quieres dar las órdenes hablando.

## Instalación

### 1. El robot

¿Acabas de comprarlo? Móntalo primero con la [guía oficial de LeKiwi](https://huggingface.co/docs/lerobot/lekiwi). Para esta app tiene que tener:

- Raspberry Pi OS de 64 bits, el usuario `lekiwi` y SSH activado, en la misma red que el ordenador.
- LeRobot 0.7.0 en el entorno `lerobot` de Miniforge: `conda create -n lerobot python=3.12`, `conda activate lerobot` y `pip install "lerobot[feetech]==0.7.0" pyzmq`
- El brazo y las ruedas calibrados con el nombre `lekiwi_lego`. En la Raspberry: `lerobot-calibrate --robot.type=lekiwi --robot.id=lekiwi_lego --robot.cameras={}`
- Las dos cámaras enchufadas a la Raspberry. Al instalar te pregunta cuál es cuál; si después las cambias de USB, repite la línea de instalar.

El programa que prepara la microSD de un robot nuevo está en pruebas y aún no está aquí.

### 2. El suelo

Mide los cuadrados negros ya impresos: 9 cm los del suelo y 11 el del robot. Si no miden eso, la impresora ha cambiado el tamaño y el robot calculará mal las distancias. Al recortarlos, deja el borde blanco y el texto de debajo, que dice hacia dónde va cada uno.

- Marcadores **0, 1, 2 y 3** en las esquinas de un cuadrado de unos 123 cm de lado, medido de centro a centro. El 0 y el 1 al fondo; el 2 y el 3 del lado del trípode; los cuatro con el texto hacia el trípode.
- Marcador **4** en el suelo, también con el texto hacia el trípode. **La caja va a su derecha,** centrada con él y con el borde a unos 23 cm del centro del marcador. El robot se pone encima del 4 y suelta siempre en ese sitio.
- Marcador **10** encima del robot, lo más plano posible y con el texto hacia atrás: el borde de arriba de la hoja mira al frente del robot.

| El suelo | El marcador 10 |
|---|---|
| ![Suelo visto desde el trípode: marcadores 0 y 1 al fondo, 3 y 2 delante, y la caja a la derecha del 4](docs/medios/suelo.jpg) | ![Robot con el marcador 10 detrás del brazo](docs/medios/robot.jpg) |

### 3. El ordenador

Entra con tu usuario en la pantalla del ordenador, no por SSH. Si Ubuntu está recién instalado, pega esto antes:

```bash
sudo apt install tmux python3-venv zstd
```

Conecta la cámara del trípode, enciende el robot, abre una terminal y pega:

```bash
wget -nv -O- https://raw.githubusercontent.com/FateEnjoyer/lekiwi-recoge-lego/main/instalar/app.sh | bash
```

El instalador no pide permisos de administrador. Si hay varias cámaras o varias Raspberry en la red, pregunta cuál es la tuya. Pide la contraseña del robot una sola vez. Después descarga lo demás solo, incluido el modelo de agarre (9,4 GB).

Si algo se corta, pega la misma línea: sigue por donde iba.

### 4. Abrir la app

Busca **LeKiwi** en tus aplicaciones. Deja espacio libre alrededor del robot y sigue lo que dice la terminal.

**Escape para el robot** en cualquier momento. Para cerrar, pulsa Ctrl+C en la terminal y sigue lo que dice; cerrar solo el navegador no basta. Sujeta el brazo, porque se queda sin fuerza.

Si hay una versión nueva, te lo pregunta al abrir: ENTER y se actualiza sola. Conserva tu IA, tu calibración y tus demostraciones.

### 5. La IA

Es la que entiende tus órdenes. **Sin ella, el robot no recoge piezas:** solo va a una casilla o al depósito, gira y para.

- **Si no tienes ninguna,** al terminar la instalación pulsa ENTER cuando te ofrezca una gratuita. También puedes ponerla después: clic derecho en el icono de LeKiwi, **Poner una IA gratuita**. Son 8,4 GB, no necesita cuenta ni clave y funciona dentro de tu ordenador.
- **Si ya tienes una,** añádela en la pestaña **Configuración**: nombre, dirección, clave y modelo. Vale cualquiera compatible con la API de OpenAI. Pulsa **Probar** y después **Guardar**.

La gratuita es [Ollama](https://ollama.com) con el modelo `qwen3.5:9b`. Ocupa unos 7 GB de la memoria de la gráfica, además de los del agarre. En nuestro examen de 235 órdenes entendió 188 tal como se esperaba, en un segundo cada una. Su fallo más típico es acercarse a la pieza sin cogerla: repítelo con otras palabras.

### 6. La primera vez: los tres ✓

En **Órdenes**, el recuadro **Puesta en marcha** enseña tres marcas. Con ✓ en las tres, el recuadro desaparece y el robot está listo.

| Marca | Cómo se consigue |
|---|---|
| **Los cuatro marcadores del suelo a la vista** | Sale sola cuando la cámara del trípode ve el 0, el 1, el 2 y el 3. Si dice «Se ven 3 de 4», destapa el que falte o mueve el trípode. |
| **Una IA puesta** | Con el paso 5. |
| **Marcador del robot aprendido** | Con el botón **Aprender**, como se explica aquí debajo. Solo hay que hacerlo una vez. Si más adelante la app avisa de que «El ArUco del robot se ha movido», vuelve a aparecer **Aprender**. |

Para que la cámara aprenda cómo es el marcador 10 de tu robot:

1. Quita las piezas del suelo, deja un metro libre alrededor y aparta los cables que le puedan estorbar.
2. Si aparece el botón **Llevar a reposo**, púlsalo: con el brazo sin plegar, el robot no se mueve.
3. Escribe «Ve a G7», que es el centro del suelo, y espera a que se quede quieto. Si no llega, ponlo tú en el centro.
4. Pulsa **Aprender**. El robot da una vuelta despacio y la deshace. Si era la última marca que faltaba, el recuadro desaparece.

**Escape** lo para sin guardar nada. Si algo falla, el motivo aparece debajo del botón: corrígelo y vuelve a pulsar **Aprender**.

## Órdenes

En la pestaña **Órdenes**, por texto o por voz y con tus palabras:

- «Recoge todas las piezas y déjalas en la caja»
- «Coge la 7» (cada pieza lleva su número en pantalla)
- «Ve a G11», «gira 90 grados a la derecha», «vuelve al inicio»
- «Para»

Se ejecutan sin pedir confirmación.

| Lo que ves en la app | El agarre (3 veces más rápido) |
|---|---|
| ![La app señala en directo el robot, cada pieza y el depósito sobre una cuadrícula](docs/medios/app.webp) | ![El brazo baja, coge una pieza azul y la levanta](docs/medios/agarre.webp) |

## Límites

- El modelo solo se ha entrenado con un robot, un suelo y nueve tipos de pieza: 2x2 azul, amarilla y morada; 2x4 verde, morada y blanca; 2x6 azul, amarilla y naranja. En otro LeKiwi puede agarrar peor.
- Las piezas blancas son las que más se le resisten.

## Modo administrador

En **Configuración** se activa con un PIN que eliges la primera vez. Saca las opciones de desarrollo: grabar demostraciones y vídeos, enseñar el gesto de soltar y cambiar de modelo.

¿Tus piezas o tu suelo son distintos? [Entrena tu propio agarre](docs/entrenar_tu_modelo.md) y añádelo a la app.

## Pedir ayuda

En **Configuración**, pulsa **Preparar informe**, míralo, pulsa **Copiar** y pégalo en una [incidencia](https://github.com/FateEnjoyer/lekiwi-recoge-lego/issues/new). El informe tapa claves, direcciones y nombres, pero las incidencias son públicas: léelo antes.

## Calibrar el leader, olvidar el PIN o desinstalar

El leader es un segundo brazo que mueves con la mano. Solo hace falta para grabar demostraciones.

Pulsa con el botón derecho en el icono de **LeKiwi**. Al desinstalar te enseña lo que va a borrar antes de hacerlo, y tus demostraciones se quedan.

## Más

- [Hoja de ruta](docs/hoja_de_ruta.md) y [bitácora](docs/bitacora.md)
- [Modelo de agarre](https://huggingface.co/Panchesco4/lekiwi-agarre-pi05) y [demostraciones](https://huggingface.co/datasets/Panchesco4/lekiwi-agarre-lego)

## Licencias

- **Código:** puedes instalarlo y usarlo para probarlo. Para cualquier otro uso, pregunta antes.
- **Detector de piezas** (`datos/piezas.torchscript`): entrenado con YOLO11 de Ultralytics, [AGPL-3.0](https://ultralytics.com/license).
- **Modelo de agarre:** derivado de PaliGemma, con las [condiciones de Gemma](https://gemma.ai/resources/terms).
