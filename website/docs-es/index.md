# mygit

**Una CLI en Python 3.11+ basada exclusivamente en la biblioteca estándar (sin dependencias externas)** para flujos diarios de Git, espejado multi-forja agnóstico a la dirección, worktrees paralelos, releases SemVer y automatización de agentes de programación IA con bajo consumo de tokens.

- **Cero dependencias externas en tiempo de ejecución** — funciona en cualquier entorno con Python 3.11+ y `git` (Linux, macOS, Windows).
- **Segura por defecto** — barreras pre-commit contra secretos y archivos sobredimensionados, espejado *fast-forward* sin forzar (`DIVERGED` + bloqueo de ramas protegidas), permisos `0600` obligatorios y aislamiento de solo lectura con `MYGIT_READ_ONLY=1`.
- **Diseñada tanto para humanos como para LLMs** — resúmenes concisos en terminal para humanos y sobres `--json` deterministas, minificados y acotados en bytes para agentes IA.

---

## Instala en segundos

=== "PyPI (`uv` / `pipx`)"

    ```bash
    # Instalación aislada de CLI con uv
    uv tool install mygit-cli

    # O con pipx
    pipx install mygit-cli

    # O ejecución efímera sin instalar
    uvx --from mygit-cli mygit --help
    ```

=== "Ubuntu 24.04 y 26.04 LTS (PPA)"

    ```bash
    sudo add-apt-repository ppa:sinfallas/stuff
    sudo apt update
    sudo apt install mygit
    ```

=== "Código fuente local"

    ```bash
    pip install --no-build-isolation .
    # O invocar directamente desde un checkout local
    ./mygit --help
    ```

Verifica la instalación:

```bash
mygit --version
```

---

## Guía rápida para uso diario

La mayoría de los comandos funcionan de inmediato dentro de cualquier repositorio Git con **cero configuración**:

```bash
mygit up "feat: add login"       # Escaneo de seguridad + commit + push de la rama actual
mygit refresh                    # Fetch --all --prune + pull --rebase --autostash
mygit context                    # Resumen conciso de rama, cambios pendientes y sincronización
mygit diff-summary               # Archivos modificados (+ins/-del), omitiendo lockfiles y binarios
mygit status-all                 # Inspecciona cada repositorio Git en el directorio actual
mygit rel start feat             # Inicia una rama release/vX.Y.Z libre de colisiones
mygit rel tag --push             # Crea un tag con Conventional Commits verbatim y hace push
mygit upgrade --check            # Comprueba en PyPI si existe una nueva versión
```

---

## Agentes de programación IA eficientes en tokens

Ofrece a Claude Code, Codex, Cursor, Antigravity, Gemini CLI o agentes propios contexto Git estructurado y acotado en bytes, reduciendo el uso de tokens entre un 60 % y un 96 %:

```bash
# 1. Inspeccionar capacidades (filtrar por prefijo ahorra ~77 % de tokens)
mygit capabilities --command release --json

# 2. Instantánea del repositorio en una sola llamada (<= 4 KB) reemplazando 5-6 comandos git
mygit context --recent 5 --with-diff-stat --json

# 3. Resumen de diferencias omitiendo lockfiles, snapshots y binarios (<= 4 KB)
mygit diff-summary --json

# 4. Instalar un bloque compacto de instrucciones en AGENTS.md / CLAUDE.md / .cursorrules
mygit agent-init --format agents-md --write AGENTS.md --json
```

!!! tip "Documentación legible por máquinas para herramientas IA"
    Consulta los endpoints canónicos en inglés [llms.txt](https://mygit.sinfallas.org/llms.txt) para un índice compacto (`<= 4 KB`) o [llms-full.txt](https://mygit.sinfallas.org/llms-full.txt) para el corpus completo de documentación en Markdown plano.

---

## Explora la documentación

| Sección | Qué encontrarás |
| :--- | :--- |
| [Instalación](getting-started/installation.md) | PPA de Ubuntu en Launchpad, PyPI (`uv`, `pipx`, `pip`), instalación desde fuente y `mygit upgrade`. |
| [Inicio rápido](getting-started/quick-start.md) | Comandos diarios sin configuración y puesta en marcha en 4 pasos del espejado multi-forja. |
| [¿Por qué mygit?](getting-started/why-mygit.md) | Matriz comparativa frente a Gickup, gita/mani/myrepos, RTK y Worktrunk. |
| [Configuración](guides/configuration.md) | Referencia completa de `~/.config/mygit/config.toml` para proveedores, seguridad, releases y notificaciones. |
| [Espejado multi-forja](guides/mirroring.md) | GitHub, GitLab, Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh`, respaldos locales bare y temporizadores `systemd --user`. |
| [Releases y Worktrees](guides/releases-and-worktrees.md) | Releases SemVer sin colisiones (`mygit rel`) y orquestación de worktrees paralelos (`mygit wt`). |
| [Referencia de comandos](reference/commands.md) | Catálogo completo de subcomandos y flags. |
| [Códigos de salida semánticos](reference/exit-codes.md) | Códigos deterministas (`0`, `1`, `2`, `4`, `5`, `6`) y reglas de recuperación. |
| [Guía para agentes IA](ai-agents/playbook.md) | Matriz tarea-comando, contrato de sobre JSON, `MYGIT_READ_ONLY=1` y fragmentos para prompts. |
