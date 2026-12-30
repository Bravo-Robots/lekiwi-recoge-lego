# Entrena tu propio agarre

Si tus piezas, tu suelo o tu robot son distintos, el agarre mejora con demostraciones tuyas. Grabas en la app, entrenas donde quieras y añades el resultado a la app.

**Hace falta** un brazo leader SO-101 para grabar, una cuenta gratuita de [Hugging Face](https://huggingface.co) y una gráfica con unos 48 GB para entrenar. Un GX10 sirve. El nuestro tardó allí unas 45 horas.

Cada parte está probada, pero todavía no hemos hecho el camino entero con un modelo nuevo. Si algo falla, [cuéntanoslo](https://github.com/FateEnjoyer/lekiwi-recoge-lego/issues/new).

Solo se pueden grabar los tamaños y colores que salen en la app: son los que reconoce el detector de piezas.

## 1. Graba

1. Conecta el brazo leader al ordenador. La primera vez, botón derecho en el icono de **LeKiwi** y **Calibrar el brazo leader**.
2. Abre LeKiwi, entra en **Modo administrador** (pestaña Configuración) y ve a **Agarre**.
3. Deja la base quieta y pon el leader en la misma postura que el brazo del robot. Pulsa **P** para que te siga.
4. **Antes de cada toma, marca en Pieza actual el tamaño y el color** de la que vas a coger. Si no, se guarda con la última que marcaste y el modelo aprende mal.
5. **Espacio** empieza la toma y **Espacio** la termina; **Enter** la guarda. Empieza con el brazo plegado, coge la pieza y acaba plegado con ella en la pinza.
6. Graba cada pieza en varios sitios y posturas, y borra las tomas malas. Nuestro modelo se entrenó con 116.

## 2. Sube tus demostraciones

Crea en Hugging Face una clave con permiso de escritura (*Settings → Access Tokens*) y entra con ella:

```bash
~/lerobot-agarre-pi05/bin/hf auth login
```

Cambia `TU_USUARIO` y pega. Se suben **en privado**: en los vídeos se ve tu casa o tu taller.

```bash
~/lerobot-agarre-pi05/bin/python -c 'import sys; from pathlib import Path; from lerobot.datasets import LeRobotDataset; LeRobotDataset(sys.argv[1], root=Path.home()/"lekiwi-datasets/agarre_lego").push_to_hub(private=True)' TU_USUARIO/mis-demos
```

## 3. Entrena

En el mismo ordenador, con **LeKiwi cerrado**, instala lo que falta:

```bash
~/lerobot-agarre-pi05/bin/pip install "lerobot[training]==0.7.0"
```

En otro ordenador: `pip install "lerobot[pi,training]==0.7.0"`, entra también con `hf auth login` y quita `~/lerobot-agarre-pi05/bin/` de la orden siguiente.

Cambia `TU_USUARIO` en los dos sitios y pega:

```bash
~/lerobot-agarre-pi05/bin/lerobot-train \
  --policy.path=Panchesco4/lekiwi-agarre-pi05 \
  --policy.repo_id=TU_USUARIO/mi-agarre --policy.push_to_hub=true --policy.private=true \
  --dataset.repo_id=TU_USUARIO/mis-demos \
  --rename_map='{"observation.images.front": "observation.images.base_0_rgb", "observation.images.wrist": "observation.images.left_wrist_0_rgb"}' \
  --batch_size=32 --steps=8000 --save_freq=2000 --env_eval_freq=0 \
  --output_dir="$HOME/mi-agarre"
```

- **Parte de nuestro modelo y no cambies `rename_map`**: la app rechaza los que no encajan con el robot.
- 8000 pasos son los que usamos nosotros. Cada 2000 guarda una copia que ya puedes probar.
- Si no cabe en la gráfica, baja `--batch_size`. Antes de repetir la orden, cambia también el nombre de `--output_dir`: no escribe en una carpeta que ya existe.
- Si se corta, sigue por la última copia:

```bash
~/lerobot-agarre-pi05/bin/lerobot-train --resume=true --config_path="$HOME/mi-agarre/checkpoints/last/pretrained_model/train_config.json"
```

Al terminar, lo sube solo a `TU_USUARIO/mi-agarre`.

## 4. Añádelo a la app

En **Agarre → Modelo de agarre**, elige **+ Añadir modelo…** y escribe `TU_USUARIO/mi-agarre`, o la carpeta de una copia, como `~/mi-agarre/checkpoints/002000`. Después elígelo en la lista: tarda unos minutos en cargar.

Pruébalo con la mano cerca de **Escape**. Para volver al nuestro, elige **pi0.5 (el nuestro)**.
