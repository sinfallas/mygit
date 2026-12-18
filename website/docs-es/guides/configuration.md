# Configuración declarativa (`config.toml`)

`mygit` carga su configuración declarativa desde `~/.config/mygit/config.toml` (se puede sobrescribir mediante `--config PATH` o `MYGIT_CONFIG`).

!!! warning "Se requieren permisos estrictos `0600`"
    `config.toml` y cualquier `token_file` referenciado **deben** tener permisos exclusivos del propietario (`chmod 600`). Si algún bit de grupo u otros está activo (`mode & 0o077 != 0`), `mygit` aborta de inmediato con código de salida `2` antes de ejecutar operaciones Git o de red.

Genera una plantilla lista para editar:

```bash
mygit init
```

## Ejemplo completo

```toml
[defaults]
workers = 4
git_timeout_sec = 300
http_timeout_sec = 30
# Caché bare persistente opcional (omitir para directorios temporales aislados por ejecución)
# cache_dir = "~/.cache/mygit/mirrors"

[safety]
read_only = false
protected_branches = ["main", "master", "production"]
max_file_size_mb = 10
block_secret_files = true
secret_path_globs = [".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519"]

[worktree]
# Archivos relativos opcionales copiados al crear nuevos worktrees
# (los patrones de secretos siguen bloqueados salvo que se pase --allow-risky)
# copy_files = ["env.example"]

[release]
# Valores por defecto opcionales para el flujo de releases SemVer (mygit release plan|start|notes|tag)
# base_branches = ["main", "master", "staging"]
# remote = "origin"
# tag_prefix = "v"

[notifications]
# Notificaciones acotadas opcionales tras mirror sync (HTTPS obligatorio salvo allow_insecure_http = true)
# heartbeat_url = "https://hc-ping.com/your-uuid"
# failure_url = "https://hc-ping.com/your-uuid/fail"
# webhook_url = "https://hooks.example.org/mygit"
# ntfy_url = "https://ntfy.sh/mygit-sync"
# on_failure_only = false

[providers.gitlab_home]
type = "gitlab"
base_url = "https://git.example.internal"
git_host = "git.example.internal"
ssh_port = 22
namespace = "sinfallas"
token_env = "MYGIT_GITLAB_HOME_TOKEN"

[providers.github]
type = "github"
base_url = "https://api.github.com"
git_host = "github.com"
username = "sinfallas"
token_env = "MYGIT_GITHUB_TOKEN"
# Alternativas opcionales (precedencia: token_env -> token_file -> token_cmd)
# token_file = "~/.config/mygit/github.token"  # debe tener chmod 0600
# token_cmd = ["pass", "show", "tokens/github"]

# Tipos de proveedor adicionales: forgejo (Codeberg/Gitea), bitbucket, generic-ssh, local
# [providers.codeberg]
# type = "forgejo"
# git_host = "codeberg.org"
# namespace = "sinfallas"
# token_env = "MYGIT_CODEBERG_TOKEN"
#
# [providers.bitbucket]
# type = "bitbucket"
# git_host = "bitbucket.org"
# namespace = "my-workspace"
# auth_username = "sinfallas"  # omitir para usar token Bearer
# token_env = "MYGIT_BITBUCKET_TOKEN"
#
# [providers.nas_backup]
# type = "local"
# path = "/mnt/backups/git-mirrors"

[[mirrors]]
name = "selfhosted-to-github"
source = "gitlab_home"
targets = ["github"]
include_private = true
include_forks = false
include_archived = false
create_missing = true
prune = false
force_push = false
# Renombrados explícitos opcionales en destino (source_name = "target-slug")
# rename = { "Legacy.Repo" = "legacy-repo" }
```

## Precedencia de resolución de tokens

Para cada proveedor con API (`github`, `gitlab`, `forgejo`, `bitbucket`), `mygit` resuelve los tokens en orden estricto:

1. `token_env` — nombre de variable de entorno (recomendado para CI y shells locales)
2. `token_file` — ruta a un archivo con un único token (`0600` obligatorio)
3. `token_cmd` — lista de argumentos ejecutada **sin shell** (`timeout <= 10s`), p. ej. `["pass", "show", "tokens/github"]`

Los tokens resueltos (incluidos los payloads Base64 de autenticación Basic para Bitbucket) se redactan automáticamente de `stdout`, `stderr` y salidas `--json`.

## Tipos de proveedor soportados

| `type` | Forja / Destino | Transporte y API |
| :--- | :--- | :--- |
| `github` | GitHub / GitHub Enterprise | REST v3 (paginación `Link`) + Git SSH |
| `gitlab` | GitLab Cloud y autohospedado (incluye grupos/subgrupos) | REST v4 (`X-Next-Page`, consulta directa de namespace) + Git SSH |
| `forgejo` | Forgejo, Codeberg, Gitea | REST v1 (paginación `page`/`limit`) + Git SSH |
| `bitbucket` | Bitbucket Cloud | REST 2.0 (enlaces `next`, autenticación Bearer o Basic) + Git SSH |
| `generic-ssh` | Cualquier servidor Git SSH (admite `--repo <name>` sin listado API) | Git SSH puro (`0` llamadas REST) |
| `local` | Directorio local / NAS de respaldo frío *bare* (`path = "..."`) | Git *bare* local (`0` llamadas HTTP) |

## Verificar la configuración

Ejecuta `mygit doctor` para comprobar `git`, el número de llaves cargadas en `ssh-agent`, los permisos de `config.toml`, la conectividad SSH y la autenticación API de cada proveedor:

```bash
mygit doctor
mygit doctor --json
```
