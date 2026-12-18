# Configuración declarativa (`config.toml`)

`mygit` funciona **sin archivo de configuración** para los flujos locales diarios (`up`, `sup`, `push`, `refresh`, `context`, `diff-summary`, `log-compact`, `status-all`, `wt`, `release`, `upgrade`). Cuando `~/.config/mygit/config.toml` no existe, `mygit` aplica valores por defecto en memoria (como `git_timeout_sec = 300` y `workers = 4`).

El archivo es obligatorio para comandos multi-forja (`remotes sync`, `mirror status`, `mirror sync`, `workspace clone`) y es también la forma recomendada de ajustar timeouts, barreras de seguridad, copia de archivos en worktrees, valores por defecto de releases y notificaciones post-espejado.

## Ubicación del archivo y orden de resolución

`mygit` busca `config.toml` en orden estricto de precedencia:

1. Flag de CLI `--config PATH` (admite expansión de `~`)
2. Variable de entorno `MYGIT_CONFIG`
3. `$XDG_CONFIG_HOME/mygit/config.toml` (cuando `XDG_CONFIG_HOME` está definida)
4. `~/.config/mygit/config.toml` (ruta por defecto)

!!! warning "Se requieren permisos estrictos `0600`"
    `config.toml` y cualquier `token_file` referenciado **deben** tener permisos exclusivos del propietario (`chmod 600`; directorio padre `chmod 700`). Si algún bit de grupo u otros está activo (`mode & 0o077 != 0`), `mygit` aborta de inmediato con código de salida `2` antes de ejecutar operaciones Git o de red.

## Crear `config.toml`: mínimo vs plantilla completa

Todas las secciones de `config.toml` (`[defaults]`, `[safety]`, `[worktree]`, `[release]`, `[notifications]`, `[providers.*]`, `[[mirrors]]`) son **opcionales**.

=== "Configuración mínima (p. ej., mayor timeout en `push`)"

    Si solo necesitas ajustar valores globales (como ampliar `git_timeout_sec` para repositorios con hooks `pre-push` largos) sin configurar proveedores ni espejos, crea un archivo mínimo con permisos estrictos:

    ```bash
    mkdir -p -m 700 "${XDG_CONFIG_HOME:-$HOME/.config}/mygit"
    install -m 600 /dev/null "${XDG_CONFIG_HOME:-$HOME/.config}/mygit/config.toml"
    cat <<'EOF' > "${XDG_CONFIG_HOME:-$HOME/.config}/mygit/config.toml"
    [defaults]
    git_timeout_sec = 900
    EOF
    ```

    Así evitas proveedores de ejemplo en `mygit doctor` y aplicas de inmediato tus ajustes en `mygit push`, `mygit up`/`sup`, `mygit refresh` y `mygit mirror`.

=== "Plantilla completa (`mygit init`)"

    Para configurar espejado multi-forja y proveedores, genera la plantilla completa comentada con permisos `0600`:

    ```bash
    mygit init
    # Sobrescribir explícitamente una plantilla existente:
    mygit init --force
    ```

---

## Referencia sección por sección

### `[defaults]` — Ejecución, concurrencia y timeouts

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `workers` | `integer` | `4` | `>= 1` | Número de trabajadores concurrentes por defecto para `mirror sync`, `workspace clone`, `refresh-all` y `status-all` cuando no se pasa `--workers` por CLI. Valores `< 1` fallan con código de salida `2`. |
| `git_timeout_sec` | `integer` | `300` | `>= 1` (segundos) | Timeout total de reloj por subproceso Git (`push`, `up`/`up-all`, `sup`/`sup-all`, `refresh`/`refresh-all`, `mirror status`/`sync`, `workspace clone`). **Incluye el tiempo completo de los hooks de Git** (como suites de pruebas, linters o escaneos Trivy en `pre-commit` / `pre-push`). Superar el límite aborta con código de salida `4`. Valores `< 1` (`0` o negativos) se rechazan con código de salida `2`. |
| `http_timeout_sec` | `integer` | `30` | `>= 1` (segundos) | Timeout por petición HTTP contra las APIs REST de las forjas (`github`, `gitlab`, `forgejo`, `bitbucket`) usadas por `mirror status`, `mirror sync`, `workspace clone` y `doctor`. `mygit upgrade` acota su consulta a PyPI a `min(http_timeout_sec, 10)`. Valores `< 1` fallan con código de salida `2`. |
| `cache_dir` | `string` (ruta) | `""` (sin definir) | Directorio escribible (admite `~`) u omitir | Raíz opcional para la caché *bare* persistente de `mirror sync` (`<cache_dir>/<source>/<repo>.git`). Si se omite o queda vacía, cada corrida usa un directorio temporal aislado que se elimina al finalizar. Se puede sobrescribir por ejecución con `mirror sync --cache-dir PATH`. |

!!! tip "Ajustar `git_timeout_sec` para hooks `pre-push` largos"
    `mygit push` y `mygit up` ejecutan `git push` dentro de un único subproceso acotado por `git_timeout_sec` (`300` segundos por defecto). Si un repositorio ejecuta hooks `pre-push` pesados (suites completas de pruebas, análisis estático, escaneos Trivy/Docker) que superan los 5 minutos, configura `git_timeout_sec = 900` (15 min) o `1200` (20 min) en `[defaults]`.

    - **Nota de alcance actual:** `mygit release tag --push` (y los `fetch` remotos dentro de `mygit release`) utilizan actualmente el valor por defecto de `300s` del ejecutor.
    - **Handshake SSH sin TTY:** Cuando `stdin` no es una TTY, `mygit` añade `-o BatchMode=yes -o ConnectTimeout=15` a `GIT_SSH_COMMAND` (salvo que `GIT_SSH_COMMAND` ya incluya `BatchMode=yes`). Ese valor de `15s` solo limita el establecimiento inicial de la conexión SSH, no la duración del hook `pre-push` ni la transferencia de objetos.

---

### `[safety]` — Barreras pre-commit y de ejecución

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `read_only` | `boolean` | `false` | `true` \| `false` | Bloquea todos los subcomandos mutantes (`up`, `sup`, `push`, `refresh`, `unlock`, `reset-*`, `config`, `sconfig`, `init`, `remotes sync`, `wt create`/`clean`/`add`/`rm`, `mirror sync`, `workspace clone`, `timer install`/`remove`, `release start`/`tag`, `upgrade`, `agent-init --write`) con código de salida `6`. También puede forzarse por ejecución con `MYGIT_READ_ONLY=1`. |
| `protected_branches` | `list[string]` | `["main", "master", "production"]` | Lista de nombres de rama (sin `refs/heads/`; `[]` desactiva) | Ramas protegidas contra sobrescrituras destructivas (`--force` / `force_push = true`) y borrados (`--prune` / `prune = true`) durante `mirror sync`. Bloqueadas con código de salida `6` salvo que se pase explícitamente `--allow-protected`. |
| `max_file_size_mb` | `integer` | `10` | `>= 1` (MiB) | Tamaño máximo permitido por archivo durante el escaneo previo al commit en `mygit up` / `sup`. Los archivos que exceden el umbral abortan con código de salida `6` salvo `--allow-risky`. Valores `< 1` fallan con código de salida `2`. |
| `block_secret_files` | `boolean` | `true` | `true` \| `false` | Activa el escaneo pre-commit en `mygit up` / `sup` tanto por patrones de ruta (`secret_path_globs`) como por firmas de credenciales incrustadas (tokens de GitHub, PATs de GitLab, bloques de llaves privadas PEM, claves AWS en archivos de texto de hasta `1 MiB`). También bloquea archivos coincidentes al copiar archivos en `mygit wt create` salvo `--allow-risky`. |
| `secret_path_globs` | `list[string]` | `[".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519"]` | Lista de patrones `fnmatch` | Patrones de nombre evaluados contra la ruta relativa y el nombre base siempre que `block_secret_files = true`. |

---

### `[worktree]` — Sembrado de archivos en worktrees paralelos

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `copy_files` | `list[string]` | `[]` | Rutas relativas al repositorio (sin `..`, sin rutas absolutas ni enlaces simbólicos que escapen del repo) | Archivos copiados automáticamente desde el checkout principal hacia cada nuevo worktree creado con `mygit wt create` (combinados con cualquier flag repetible `--copy-file PATH`). El *path traversal* falla con código `2`; los archivos que coincidan con `[safety].secret_path_globs` fallan con código `6` salvo que se pase `--allow-risky`. |

---

### `[release]` — Valores por defecto para releases SemVer

Utilizados por `mygit release plan|start|notes|tag` (y su alias corto `mygit rel`).

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `base_branches` | `list[string]` | `["main", "master", "staging"]` | Lista no vacía de nombres de rama | Ramas permitidas desde las que `release plan` y `release start` pueden calcular o crear una rama de release. Ejecutar desde otra rama o en `HEAD` separado falla con código de salida `2`. |
| `remote` | `string` | `"origin"` | Nombre no vacío de remoto Git | Remoto usado para traer referencias/etiquetas antes de planificar o etiquetar (salvo `--no-fetch`) y para empujar la rama de release (`-u`) + etiqueta cuando se pasa `--push` a `release tag`. |
| `tag_prefix` | `string` | `"v"` | Cadena no vacía (p. ej. `"v"`, `"rel-"`) | Prefijo utilizado al buscar etiquetas SemVer existentes, nombrar ramas de release (`release/<prefix>X.Y.Z`, `bugfix/<prefix>X.Y.Z`, `hotfix/<prefix>X.Y.Z`) y crear nuevas etiquetas. |

*(Los tres campos de `[release]` deben ser no vacíos; un valor vacío aborta con código de salida `2`.)*

---

### `[notifications]` — Alertas tras el espejado

Notificaciones HTTP no fatales enviadas al finalizar `mygit mirror sync` (omitidas en modo `--dry-run`). Los fallos de entrega se registran en el reporte JSON sin alterar el código de salida exitoso (`0`) del espejado.

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `heartbeat_url` | `string` (URL) | `""` (sin definir) | URL `https://` (o `http://` si `allow_insecure_http = true`) | Se consulta mediante HTTP `GET` **solo en éxito** (`exit_code == 0`), p. ej. una URL UUID de Healthchecks.io. |
| `failure_url` | `string` (URL) | `""` (sin definir) | URL `https://` (o `http://` si `allow_insecure_http = true`) | Se invoca mediante HTTP `POST` con resumen JSON (`event`, `ok`, `exit_code`, `summary`) **solo ante fallo o fallo parcial** (`exit_code != 0`). |
| `webhook_url` | `string` (URL) | `""` (sin definir) | URL `https://` (o `http://` si `allow_insecure_http = true`) | Recibe un HTTP `POST` con el resumen JSON tras `mirror sync` (filtrado según `on_failure_only`). |
| `ntfy_url` | `string` (URL) | `""` (sin definir) | URL `https://` (o `http://` si `allow_insecure_http = true`) | Envía un HTTP `POST` a un tópico de `ntfy` con `Title: mygit mirror sync` y `Priority: high` en fallo o `default` en éxito (filtrado según `on_failure_only`). |
| `on_failure_only` | `boolean` | `false` | `true` \| `false` | Cuando es `true`, solo envía notificaciones a `webhook_url` y `ntfy_url` si `exit_code != 0`. (`heartbeat_url` y `failure_url` ya distinguen éxito vs fallo.) |
| `timeout_sec` | `integer` | `10` | `>= 1` (segundos) | Timeout HTTP por destino (un único intento, sin reintentos). Valores `< 1` fallan con código de salida `2`. |
| `allow_insecure_http` | `boolean` | `false` | `true` \| `false` | Permite URLs de notificación en `http://` (útil para receptores autohospedados en LAN/local). Si es `false`, las URLs sin HTTPS fallan al cargar la configuración con código de salida `2`. |

---

### `[providers.<name>]` — Forjas Git, servidores SSH y respaldos locales

Cada tabla bajo `[providers.<name>]` define un perfil de proveedor reutilizable desde `[[mirrors]]`, `mygit remotes sync`, `mygit workspace clone` y `mygit doctor`.

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `type` | `string` | *(obligatorio)* | `"github"`, `"gitlab"`, `"forgejo"`, `"bitbucket"`, `"generic-ssh"`, `"local"` | Selecciona el adaptador de API y el generador de URLs. Un tipo inválido falla con código de salida `2`. |
| `git_host` | `string` | *(obligatorio salvo `local`)* | Hostname (p. ej. `"github.com"`, `"codeberg.org"`, `"git.internal"`) | Servidor usado para construir las URLs SSH de clonación y push. Se ignora en `type = "local"`. |
| `namespace` *(alias: `username`)* | `string` | *(obligatorio salvo `local`)* | Usuario, organización, grupo/subgrupo de GitLab (`"org/sub"`) o workspace de Bitbucket | Propietario o espacio de nombres en la forja. Si se omite `namespace`, `username` se acepta como alias equivalente. Opcional en `type = "local"`. |
| `base_url` | `string` (URL) | Según `type` | URL `https://` (o `http://` con `allow_insecure_http = true`) | Sobrescribe el endpoint REST API. Valores por defecto al omitirse: `github` -> `https://api.github.com`, `gitlab` -> `https://gitlab.com`, `forgejo` -> `https://<git_host>`, `bitbucket` -> `https://api.bitbucket.org/2.0`. No se usa en `generic-ssh` ni en `local`. |
| `token_env` | `string` | `""` | Nombre de variable de entorno (p. ej. `"MYGIT_GITHUB_TOKEN"`) | **Prioridad 1** para resolver el token API. Lee el token desde la variable indicada. |
| `token_file` | `string` (ruta) | `""` (sin definir) | Ruta a un archivo con modo `0600` (admite `~`) | **Prioridad 2** para resolver el token API (primera línea sin espacios extremos). Falla con código `2` si tiene permisos más amplios que `0600`, o con código `4` si no existe. |
| `token_cmd` | `list[string]` | `[]` | Lista de argumentos (sin shell, timeout de `10s`) | **Prioridad 3** para resolver el token API, p. ej. `["pass", "show", "tokens/github"]` (primera línea de `stdout`). Falla con código `4` si falta el binario, devuelve error o vence el timeout. |
| `auth_username` | `string` | `""` | Usuario de cuenta (Bitbucket) | Usado por `type = "bitbucket"`: cuando se define, autentica mediante HTTP `Basic` (`auth_username:token`, redactando automáticamente el payload Base64); si queda vacío, envía `Authorization: Bearer <token>`. |
| `ssh_user` | `string` | `"git"` | Usuario SSH no vacío | Usuario SSH usado en las URLs Git generadas (si queda vacío usa `"git"`). |
| `ssh_port` | `integer` | `22` | `1..65535` | Puerto SSH. El puerto `22` genera `<ssh_user>@<git_host>:<namespace>/<repo>.git`; cualquier otro puerto genera `ssh://<ssh_user>@<git_host>:<ssh_port>/<namespace>/<repo>.git`. Valores fuera de rango fallan con código de salida `2`. |
| `verify_tls` | `boolean` | `true` | `true` \| `false` | Verifica certificados TLS HTTPS en llamadas API. Ponlo en `false` solo para certificados autofirmados en redes privadas de confianza. |
| `allow_insecure_http` | `boolean` | `false` | `true` \| `false` | Permite `http://` en `base_url` (p. ej. laboratorios locales). Si es `false`, `http://` se rechaza al validar la configuración con código de salida `2`. |
| `path` | `string` (ruta) | *(obligatorio para `local`)* | Ruta local o montada (admite `~`) | Directorio raíz para respaldos *bare* locales (`<path>/<repo>.git`) cuando `type = "local"`. Se ignora en otros tipos. |

#### Tipos de proveedor soportados

| `type` | Forja / Destino | Transporte y API |
| :--- | :--- | :--- |
| `github` | GitHub / GitHub Enterprise | REST v3 (paginación `Link`) + Git SSH |
| `gitlab` | GitLab Cloud y autohospedado (incluye grupos/subgrupos) | REST v4 (`X-Next-Page`, consulta directa de namespace) + Git SSH |
| `forgejo` | Forgejo, Codeberg, Gitea | REST v1 (paginación `page`/`limit`) + Git SSH |
| `bitbucket` | Bitbucket Cloud | REST 2.0 (enlaces `next`, autenticación Bearer o Basic) + Git SSH |
| `generic-ssh` | Cualquier servidor Git SSH (admite `--repo <name>` sin listado API) | Git SSH puro (`0` llamadas REST) |
| `local` | Directorio local / NAS de respaldo frío *bare* (`path = "..."`) | Git *bare* local (`0` llamadas HTTP) |

#### Precedencia de resolución de tokens

Para cada proveedor con API (`github`, `gitlab`, `forgejo`, `bitbucket`), `mygit` resuelve los tokens en orden estricto:

1. `token_env` — nombre de variable de entorno (recomendado para CI y shells locales)
2. `token_file` — ruta a un archivo con un único token (`0600` obligatorio)
3. `token_cmd` — lista de argumentos ejecutada **sin shell** (`timeout <= 10s`), p. ej. `["pass", "show", "tokens/github"]`

Los tokens resueltos (incluidos los payloads Base64 de autenticación Basic para Bitbucket) se redactan automáticamente de `stdout`, `stderr` y salidas `--json`.

---

### `[[mirrors]]` — Pipelines direccionales de espejado

Define una o más tablas `[[mirrors]]` para espejado agnóstico a la dirección (`source -> targets`).

| Clave | Tipo | Por defecto | Valores válidos | Comportamiento |
| :--- | :--- | :--- | :--- | :--- |
| `name` | `string` | *(obligatorio)* | Identificador único no vacío | Nombre usado en `mirror status <name>`, `mirror sync <name>` y `timer install --pipeline <name>`. Los duplicados fallan con código de salida `2`. |
| `source` | `string` | *(obligatorio)* | Clave definida en `[providers.<name>]` | Proveedor de origen desde el cual descubrir y traer repositorios. |
| `targets` | `list[string]` | *(obligatorio)* | Lista no vacía de claves `[providers.<name>]` (ninguna igual a `source`) | Uno o más proveedores de destino sincronizados desde `source`. |
| `include_private` | `boolean` | `true` | `true` \| `false` | Incluye repositorios privados descubiertos en `source`. |
| `include_forks` | `boolean` | `false` | `true` \| `false` | Incluye forks descubiertos en `source`. |
| `include_archived` | `boolean` | `false` | `true` \| `false` | Incluye repositorios archivados descubiertos en `source`. |
| `include` | `list[string]` | `[]` | Lista de patrones `fnmatch` (p. ej. `["api-*", "mygit"]`) | Lista blanca sobre nombres de repositorio. Si no está vacía, solo se espejan repositorios que coincidan con al menos un patrón. |
| `exclude` | `list[string]` | `[]` | Lista de patrones `fnmatch` (p. ej. `["tmp-*", "archive-*"]`) | Lista negra aplicada después de `include` para excluir repositorios coincidentes. |
| `create_missing` | `boolean` | `true` | `true` \| `false` | Crea automáticamente repositorios faltantes en destino (vía API de la forja o `git init --bare` en `local`). Si es `false`, los destinos ausentes se reportan como `SKIPPED` (`MISSING_IN_TARGET`). |
| `prune` | `boolean` | `false` | `true` \| `false` | Pasa `--prune` en los pushes de espejado para eliminar en destino las referencias borradas en `source`. Sigue protegido por `[safety].protected_branches` salvo `--allow-protected`. También activable por ejecución con `--prune`. |
| `force_push` | `boolean` | `false` | `true` \| `false` | Usa refspecs forzados (`+refs/heads/*`, `+refs/tags/*`) en lugar de *fast-forward* seguro. Sigue protegido por `[safety].protected_branches` salvo `--allow-protected`. También activable por ejecución con `--force`. |
| `rename` | `table[string -> string]` | `{}` | `{ "SourceName" = "target-slug" }` (cadenas no vacías) | Mapeo explícito origen -> destino aplicado antes de la normalización de slugs del proveedor. |

---

## Variables de entorno

`mygit` respeta las siguientes variables de entorno en sus comandos:

| Variable | Valores aceptados | Efecto y precedencia |
| :--- | :--- | :--- |
| `MYGIT_CONFIG` | Ruta de archivo (admite `~`) | Sobrescribe la ruta por defecto de `config.toml` (prevalece `--config PATH`). |
| `XDG_CONFIG_HOME` | Ruta de directorio | Directorio base para `$XDG_CONFIG_HOME/mygit/config.toml` y unidades `systemd --user` (`$XDG_CONFIG_HOME/systemd/user`). Por defecto `~/.config`. |
| `XDG_CACHE_HOME` | Ruta de directorio | Directorio base para la caché del aviso pasivo de actualización (`$XDG_CACHE_HOME/mygit/update-check.json`). Por defecto `~/.cache`. |
| `MYGIT_READ_ONLY` | Verdaderos: `1`, `true`, `yes`, `on` (sin distinción de mayúsculas) | Fuerza `[safety].read_only = true` (bloquea todo comando mutante con código de salida `6`) y desactiva avisos pasivos de actualización. |
| `MYGIT_NO_UPDATE_CHECK` | Verdaderos: `1`, `true`, `yes`, `on` | Desactiva el aviso pasivo de actualización de PyPI cada 24 horas en TTY interactivas (`0` llamadas HTTP). |
| `CI` | Verdaderos: `1`, `true`, `yes`, `on` | Desactiva automáticamente los avisos pasivos de actualización en entornos CI. |
| `NO_COLOR` | Cualquier valor (si está presente) | Desactiva códigos ANSI de color en la salida humana de terminal. |
| `SSH_AUTH_SOCK` | Ruta de socket Unix | Inspeccionada en solo lectura por `mygit doctor` (`ssh-add -l`, timeout de `5s`) y heredada por el transporte SSH. |
| `GIT_SSH_COMMAND` | Cadena de comando SSH | Heredada por los subprocesos Git. Sin TTY, `mygit` añade `-o BatchMode=yes -o ConnectTimeout=15` salvo que `BatchMode=yes` ya esté presente. |
| `<provider.token_env>` | Token API de la forja | Cualquier variable declarada en `[providers.<name>].token_env` (p. ej. `MYGIT_GITHUB_TOKEN`). |

---

## Ejemplo completo comentado

```toml
[defaults]
workers = 4
git_timeout_sec = 300       # Sube este valor (p. ej. 900) en repos con hooks pre-push largos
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
# timeout_sec = 10
# allow_insecure_http = false

[providers.gitlab_home]
type = "gitlab"
base_url = "https://git.example.internal"
git_host = "git.example.internal"
ssh_user = "git"
ssh_port = 22
verify_tls = true
allow_insecure_http = false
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
include = []
exclude = ["sandbox-*"]
create_missing = true
prune = false
force_push = false
# Renombrados explícitos opcionales en destino (source_name = "target-slug")
# rename = { "Legacy.Repo" = "legacy-repo" }
```

## Verificar la configuración

Ejecuta `mygit doctor` para comprobar `git`, el número de llaves cargadas en `ssh-agent`, los permisos de `config.toml`, la conectividad SSH y la autenticación API de cada proveedor:

```bash
mygit doctor
mygit doctor --json
```
