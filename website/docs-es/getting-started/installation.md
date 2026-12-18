# Instalación

## Requisitos

- `python3 >= 3.11` (no requiere paquetes externos en tiempo de ejecución)
- `git`
- `ssh` (para transporte Git sobre SSH)
- `gnupg` (opcional, para commits y etiquetas firmados con GPG mediante `sup` / `--sign`)

## Ubuntu 24.04 LTS y Ubuntu 26.04 LTS (Launchpad PPA)

Los paquetes `.deb` oficiales se publican en Launchpad en [ppa:sinfallas/stuff](https://launchpad.net/~sinfallas/+archive/ubuntu/stuff):

```bash
sudo add-apt-repository ppa:sinfallas/stuff
sudo apt update
sudo apt install mygit
```

Verifica la instalación:

```bash
mygit --version
```

## PyPI (`mygit-cli`) — Linux, macOS y Windows

Publicado en PyPI como [mygit-cli](https://pypi.org/project/mygit-cli/) (instala el comando de consola `mygit`):

=== "uv (Recomendado)"

    ```bash
    uv tool install mygit-cli
    ```

=== "pipx"

    ```bash
    pipx install mygit-cli
    ```

=== "Efímero (`uvx`)"

    ```bash
    uvx --from mygit-cli mygit --help
    ```

=== "pip"

    ```bash
    pip install --user mygit-cli
    ```

## Código fuente local o etiqueta de release

```bash
# Instalar desde un checkout local
pip install --no-build-isolation .

# Ejecutar directamente mediante el lanzador del repositorio
./mygit --help

# Ejecutar como módulo de Python
PYTHONPATH=src python3 -m mygit --help

# Instalar una etiqueta fijada de GitHub con pipx
pipx install git+https://github.com/sinfallas/mygit.git@v2.4.0
```

## Mantener `mygit` actualizado

`mygit` detecta cómo fue instalado (`uv-tool`, `pipx`, `pip`, `deb-apt` o `source`) y protege los paquetes del sistema frente a modificaciones accidentales:

```bash
# Comprobación de solo lectura contra PyPI
mygit upgrade --check

# Actualizar instalaciones gestionadas por PyPI (uv tool, pipx o pip)
mygit upgrade

# Actualización no interactiva (requiere confirmación explícita)
mygit upgrade --yes --json
```

!!! info "Paquetes Debian / Ubuntu PPA"
    Cuando `mygit` se instala mediante `.deb` / `apt`, `mygit upgrade` nunca modifica paquetes del sistema y muestra el comando exacto de actualización manual:
    ```bash
    sudo apt update && sudo apt upgrade mygit
    ```

### Aviso pasivo de actualización en terminal interactiva

Las ejecuciones humanas en TTY interactiva muestran como máximo una línea en `stderr` almacenada en caché (24 horas, `~/.cache/mygit/update-check.json`, modo `0600`) cuando existe una versión más reciente en PyPI.

Las comprobaciones se **desactivan automáticamente** (cero llamadas HTTP y cero salida adicional) siempre que se cumpla alguna de las siguientes condiciones:

- Se pasa `--json`
- `stderr` / `stdin` no es una TTY
- La variable de entorno `CI` está definida
- `MYGIT_READ_ONLY=1` está definido
- `MYGIT_NO_UPDATE_CHECK=1` está definido
