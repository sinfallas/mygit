# mygit v2

[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/sinfallas/mygit)
[![GitHub license](https://sinfallas.files.wordpress.com/2016/02/gpl.png)](https://github.com/sinfallas/mygit/blob/master/LICENSE)

Herramienta CLI escrita en **Python 3.11+ biblioteca estándar pura** (cero dependencias externas de runtime) para automatizar el flujo diario de Git, empujar a múltiples remotos, sincronizar espejos entre instancias de GitHub y GitLab (cloud o self-hosted) y operar de forma segura con humanos o agentes de IA.

## Requisitos
- `python3 >= 3.11`
- `git`
- `ssh` (para transporte Git) y `gnupg` (opcional, para commits firmados con `sup`/`--sign`)

## Instalación local

```bash
pip install --no-build-isolation .
# o ejecución directa desde el repositorio:
PYTHONPATH=src python3 -m mygit --help
```

## Inicio rápido

1. Genera la configuración declarativa segura (`0600`) en `~/.config/mygit/config.toml`:
   ```bash
   mygit init
   ```
2. Exporta tus tokens de API (nunca se guardan en `.git/config` ni en texto plano en el repo):
   ```bash
   export MYGIT_GITHUB_TOKEN="..."
   export MYGIT_GITLAB_TOKEN="..."
   ```
3. Verifica entorno, SSH y APIs:
   ```bash
   mygit doctor
   ```
4. Audita el desfase de tus espejos sin modificar nada y sincroniza:
   ```bash
   mygit mirror status
   mygit mirror sync --dry-run
   mygit mirror sync
   ```

## Configuración declarativa (`~/.config/mygit/config.toml`)

Los pipelines `[[mirrors]]` son **agnósticos de dirección**: puedes espejar `github -> gitlab`, `gitlab self-hosted -> gitlab.com + github`, o cualquier combinación definida en `[providers.<nombre>]`.

```toml
[defaults]
cache_dir = "~/.cache/mygit/mirrors"
workers = 4
git_timeout_sec = 300
http_timeout_sec = 30

[safety]
read_only = false
protected_branches = ["main", "master", "production"]
max_file_size_mb = 10
block_secret_files = true
secret_path_globs = [".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519"]

[providers.gitlab_home]
type = "gitlab"
base_url = "https://git.midominio.com"
git_host = "git.midominio.com"
ssh_port = 22
namespace = "sinfallas"
token_env = "MYGIT_GITLAB_HOME_TOKEN"

[providers.github]
type = "github"
base_url = "https://api.github.com"
git_host = "github.com"
username = "sinfallas"
token_env = "MYGIT_GITHUB_TOKEN"

[[mirrors]]
name = "selfhosted-a-github"
source = "gitlab_home"
targets = ["github"]
include_private = true
include_forks = false
include_archived = false
create_missing = true
prune = false
```

## Comandos principales

### Flujo diario y mantenimiento
| Comando | Descripción |
| :--- | :--- |
| `mygit up [msj]` / `up-all [msj]` | Valida cambios y guardrails `[safety]`, commitea y empuja (`--sign`, `--tags`, `--all-remotes`, `--dry-run`, `--allow-risky`). |
| `mygit sup [msj]` / `sup-all [msj]` | Alias firmado con GPG (`-S`) de `up` / `up-all`. |
| `mygit refresh` / `refresh-all` | Ejecuta `git fetch --all --tags --prune` y `git pull --rebase --autostash`. |
| `mygit unlock` / `unlock-all` | Elimina exclusivamente archivos `*.lock` dentro de `.git/` sin tocar lockfiles del proyecto. |
| `mygit reset-soft` / `reset-hard --yes` | Retrocede `HEAD~1` (en `hard` exige confirmación o `--yes`). |
| `mygit config Nombre Apellido correo` | Configura identidad Git (`--local` opcional). |
| `mygit sconfig <KEY_ID>` | Activa firma GPG (`--local` opcional). |

### Worktrees (entornos paralelos)
| Comando | Descripción |
| :--- | :--- |
| `mygit wt create <rama> [--base main] [--path auto]` | Crea rama si falta y añade worktree devolviendo su ruta absoluta. |
| `mygit wt clean [--merged] [--dry-run]` | Poda worktrees huérfanos o fusionados omitiendo los que tengan cambios (`DIRTY_SKIPPED`). |
| `mygit wt list` / `wt-list`, `wt add` / `wt-add`, `wt rm` / `wt-rm` | Listado, creación y borrado de worktrees (compatibles con v1.4). |

### Multi-remoto y mirroring
| Comando | Descripción |
| :--- | :--- |
| `mygit push [--all-remotes \| --remotes a,b] [--tags] [--retry-failed]` | Empuja a múltiples remotos reportando estado/duración y permitiendo reintentar solo los fallidos. |
| `mygit remotes sync [--providers a,b] [--dry-run] [--force]` | Alinea remotos SSH del repositorio actual con `config.toml`. |
| `mygit mirror status [pipeline] [--repo X]` | Auditoría de solo lectura (`IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE`). |
| `mygit mirror sync [pipeline] [--repo X] [--dry-run] [--prune]` | Crea repos faltantes en destino y sincroniza `refs/heads/*` + `refs/tags/*` excluyendo `refs/pull/*` y `refs/merge-requests/*`. |

### Capacidades para agentes de IA y automatización
- **`--json` universal:** Todos los subcomandos devuelven un envelope estable (`schema_version`, `command`, `ok`, `exit_code`, `data`, `errors`, `hints`).
- **Códigos de salida semánticos:** `0` éxito, `1` error genérico, `2` uso/configuración, `3` bloqueo `flock`, `4` auth/SSH/API, `5` fallo parcial, `6` bloqueado por guardrail/confirmación.
- **No-TTY fail-fast:** Sin terminal interactiva inyecta `GIT_TERMINAL_PROMPT=0` y SSH `BatchMode=yes`, abortando con código `6` si falta `--yes`.
- **`mygit context --json`:** Snapshot compacto (`<= 4 KB`) con rama, `HEAD`, estado `dirty`/`ahead`/`behind`, remotos, worktrees, stashes y locks en `.git/`.
- **`mygit capabilities --json`:** Autodescubrimiento de comandos, flags, códigos de salida y política `[safety]`.
- **Modo solo lectura:** `MYGIT_READ_ONLY=1` o `safety.read_only = true` bloquea toda operación mutadora con código `6`.
