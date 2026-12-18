# Guía para agentes de programación IA

Esta guía es una referencia orientada a agentes de programación IA (Claude Code, Codex, Cursor, Antigravity, Gemini CLI, Aider u orquestadores propios) para descubrir y usar `mygit` con un sobrecosto mínimo de tokens y barreras estrictas de seguridad.

!!! tip "Endpoints en texto plano para LLMs (canónicos en inglés)"
    - Índice (`<= 4 KB`): [`https://mygit.sinfallas.org/llms.txt`](https://mygit.sinfallas.org/llms.txt)
    - Corpus completo en Markdown: [`https://mygit.sinfallas.org/llms-full.txt`](https://mygit.sinfallas.org/llms-full.txt)

## 1. Descubrimiento e instalación automatizada (`agent-init`)

Verifica disponibilidad e inspecciona comandos, flags globales, códigos de salida y reglas `[safety]` activas (filtra con `--command <prefijo>` para ahorrar ~77 % de tokens):

```bash
command -v mygit && mygit capabilities --json

# Inspeccionar una sola familia de comandos (~987 bytes en lugar de ~3.7 KB)
mygit capabilities --command release --json
```

Si `mygit` no está instalado (obtén siempre aprobación explícita del usuario antes de instalar software en un host o sandbox):

- **Ubuntu 24.04 / 26.04 LTS (PPA):** `sudo add-apt-repository -y ppa:sinfallas/stuff && sudo apt update && sudo apt install -y mygit`
- **PyPI (`uv` / `pipx` — Linux, macOS, Windows, contenedores):** `uv tool install mygit-cli` o `pipx install mygit-cli` (o ejecución efímera sin instalación: `uvx --from mygit-cli mygit context --json`)

Genera o instala de forma idempotente el bloque compacto de instrucciones en `AGENTS.md`, `CLAUDE.md` o `.cursorrules`:

```bash
mygit agent-init --format agents-md --write AGENTS.md --json
mygit agent-init --format claude --write CLAUDE.md --check --json
```

## 2. Matriz de decisión tarea → comando

Usa estos comandos **con `--json`** en lugar de llamadas `git` verbosas para reducir el consumo de tokens de contexto entre ~60 % y 96 %:

| Objetivo del agente | Comando `mygit` recomendado | Beneficio |
| :--- | :--- | :--- |
| Orientarse en un repositorio | `mygit context --recent 5 --with-diff-stat --json` | Sustituye `status`, `branch`, `remote -v`, `worktree list`, `stash list`, `log -n 5` y `diff --stat` en **1 llamada (`<= 4 KB`)**. |
| Revisar cambios del árbol o PR | `mygit diff-summary --json` (o `--stat-only` / `--staged` / `--base main`) | Devuelve `+ins/-del` por archivo, cabeceras de *hunks* acotadas (`--max-hunks 5`) y archivos sin seguimiento omitiendo lockfiles, snapshots y binarios (**hasta -96 % frente a `git diff` crudo**). |
| Leer historial reciente | `mygit log-compact -n 10 --json` (o `--since <ref>`) | Formato de una línea `sha7\|YYYY-MM-DD\|author\|subject` acotado a `<= 2 KB`. |
| Inspeccionar workspace multi-repo | `mygit status-all --only-dirty --workers 4 --json` | Escaneo paralelo de solo lectura sobre subdirectorios inmediatos acotado a `<= 4 KB`. |
| Aislar la tarea de un subagente | `mygit wt create feat/<task> --base main --copy-file env.example --json` | Crea rama + worktree hermano y copia archivos seguros bloqueando patrones de secretos. |
| Supervisar worktrees activos | `mygit wt list --json` | Devuelve `path`, `branch`, `head`, `dirty`, `ahead`, `behind` y `counts` en 1 llamada. |
| Limpiar worktrees fusionados | `mygit wt clean --merged --json` | Elimina worktrees fusionados limpios; omite con seguridad los que tienen cambios (`DIRTY_SKIPPED`). |
| Commit seguro en staging y push | `mygit up "<msg>" --staged --quiet-ok --json` | Omite `git add -A`, escanea archivos en staging contra secretos/blobs grandes, empuja solo `HEAD` (`-u` si hace falta) y emite ~90 bytes en éxito. |
| Push a múltiples remotos | `mygit push --all-remotes --quiet-ok --json` | Registra remotos fallidos para `--retry-failed` con salida compacta en éxito (aumenta `[defaults].git_timeout_sec` en [Configuración](../guides/configuration.md) para repos con hooks `pre-push` largos). |
| Auditar / sincronizar espejos | `mygit mirror status --json` / `mygit mirror sync --dry-run --json` | Verificación de deriva sin escrituras antes de sincronizar; *fast-forward* seguro por defecto. |
| Planificar o cortar release SemVer | `mygit release plan feat --json`, `mygit release start feat --worktree --quiet-ok --json`, `mygit release notes --json`, `mygit release tag --no-edit --quiet-ok --json` | Reserva SemVer sin colisiones, notas Conventional Commits acotadas en bytes y etiquetado verbatim seguro sin TTY (nunca hace push sin `--push`). |
| Comprobar actualizaciones (solo lectura) | `mygit upgrade --check --json` | Detecta el instalador (`uv-tool`, `pipx`, `pip`, `deb-apt`, `source`) y compara con PyPI sin mutar nada. |
| Aislar un subagente de solo lectura | `MYGIT_READ_ONLY=1 mygit <cmd> --json` | Garantiza que todo comando mutante aborte inmediatamente con código de salida `6` (y desactiva avisos pasivos de actualización). |

## 3. Contrato del sobre JSON

Todo subcomando emite un único objeto JSON válido por `stdout` cuando se pasa `--json` (minificado por defecto; usa `--pretty` para salida indentada):

```json
{"schema_version":"1.0","command":"up","ok":true,"exit_code":0,"data":{"status":"ok","failed":0}}
```

En caso de error (`ok: false`), `errors` y `hints` siempre se incluyen — incluso cuando se usa `--quiet-ok` (**Pass-Quiet / Fail-Verbose**):

```json
{"schema_version":"1.0","command":"up","ok":false,"exit_code":6,"data":{"findings":[{"path":".env","reason":"secret_path_glob"}]},"errors":["Pre-commit safety guardrail blocked risky files: .env (secret_path_glob)"],"hints":["Remove or ignore these files, or re-run with --allow-risky."]}
```

Consulta [Códigos de salida semánticos](../reference/exit-codes.md) para la tabla exacta de acciones (`0`, `1`, `2`, `4`, `5`, `6`).

## 4. Fragmento recomendado para prompts (`AGENTS.md` / `CLAUDE.md` / `.cursorrules`)

```markdown
## Git Operations (Token-Efficient CLI via `mygit`)
- When `mygit` is installed, prefer it over raw `git` commands with `--json` to minimize token consumption:
  - Repository orientation (replaces `status`, `branch`, `remote`, `stash`, `log`):
    `mygit context --recent 5 --with-diff-stat --json`
  - Inspecting changes (skips lockfiles, snapshots & binaries, strict byte cap):
    `mygit diff-summary --json` (or `--stat-only` / `--staged` / `--base <ref>`)
  - Compact history:
    `mygit log-compact -n 10 --json`
  - Multi-repository workspace overview (read-only):
    `mygit status-all --only-dirty --workers 4 --json`
  - Parallel worktree orchestration:
    `mygit wt create <branch> --base main --json`, `mygit wt list --json`, `mygit wt clean --merged --json`
  - SemVer release workflow (local-first, never auto-pushes):
    `mygit release plan feat --json`, `mygit release notes --json`, `mygit release tag --no-edit --quiet-ok --json`
  - Committing & pushing (Pass-Quiet / Fail-Verbose):
    `mygit up "<msg>" --staged --quiet-ok --json` or `mygit push --quiet-ok --json`
- For read-only research or review subagents, export `MYGIT_READ_ONLY=1` so any mutating command fails fast with exit code `6`.
- Never bypass safety guardrails (`--allow-risky`, `--allow-protected`, `--yes`, `--force`) without explicit user approval.
```
