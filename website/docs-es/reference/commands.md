# Referencia de comandos

Ejecuta `mygit <comando> --help` para consultar todas las opciones, o `mygit capabilities --command <prefijo> --json` para descubrimiento legible por máquinas. Flags globales aceptados en los subcomandos: `--config PATH`, `--json`, `--pretty` (además de `--version` en raíz). Consulta [Configuración (`config.toml`)](../guides/configuration.md) para ver todas las claves, valores por defecto y variables de entorno.

## Flujos diarios y mantenimiento

| Comando | Descripción |
| :--- | :--- |
| `mygit up [msg]` / `up-all [msg]` | Ejecuta controles `[safety]`, hace commit solo si hay cambios pendientes y empuja `HEAD` por defecto (`--staged`, `--sign`, `--tags`, `--all-remotes`, `--all-branches`, `--dry-run`, `--allow-risky`, `--quiet-ok`). |
| `mygit sup [msg]` / `sup-all [msg]` | Alias de `up` / `up-all` con firma GPG (`-S`). |
| `mygit refresh` / `refresh-all [--workers N]` | Ejecuta `git fetch --all --tags --prune` y `git pull --rebase --autostash` (`--workers` en paralelo en `refresh-all`, `--dry-run`, `--quiet-ok`). |
| `mygit unlock` / `unlock-all [--dry-run]` | Elimina archivos `*.lock` obsoletos estrictamente dentro de `.git/` (nunca toca lockfiles del árbol de trabajo). |
| `mygit reset-soft` / `reset-hard --yes` | Restablece `HEAD~1` (`reset-hard` exige confirmación o `--yes`). |
| `mygit config Nombre Apellido email` | Configura `user.name` y `user.email` en Git (`--local` opcional). |
| `mygit sconfig <KEY_ID>` | Activa la firma de commits con GPG (`--local` opcional). |
| `mygit init [--force]` | Genera una plantilla `~/.config/mygit/config.toml` en inglés con permisos `0600`. |
| `mygit doctor` | Inspecciona `git`, llaves cargadas en `ssh-agent`, permisos de `config.toml`, conectividad SSH y autenticación API por proveedor (`PASS` / `FAIL` / `SKIPPED`). |
| `mygit upgrade [--check] [--yes]` | Consulta PyPI (`mygit-cli`) por HTTPS y actualiza instalaciones `uv tool` / `pipx` / `pip` de forma segura; rehúsa modificar instalaciones `.deb`/`apt` o desde código fuente e imprime el comando manual exacto. |

## Flujo de releases SemVer (`mygit release` / `mygit rel`)

| Comando | Descripción |
| :--- | :--- |
| `mygit rel plan <type> [--step N] [--no-fetch] [--json]` | Cálculo SemVer en solo lectura libre de colisiones (`major\|minor\|patch\|feat\|fix\|hotfix\|rls`, `step >= 1`). |
| `mygit rel start <type> [--step N] [--worktree] [--no-fetch] [--dry-run] [--quiet-ok] [--json]` | Crea `<prefijo>/<tag>` (`release/`, `bugfix/`, `hotfix/`) y persiste metadatos de release; `--worktree` aislado opcional. |
| `mygit rel notes [--from TAG] [--to HEAD] [--max-bytes 4096] [--include-markdown] [--json]` | Agrupación de Conventional Commits en solo lectura excluyendo commits de *merge*, acotada a `<= max_bytes`. |
| `mygit rel tag [--no-edit] [--notes-file PATH] [--sign] [--push] [--dry-run] [--no-fetch] [--max-bytes 4096] [--quiet-ok] [--json]` | Crea una etiqueta anotada o firmada con GPG (`-s`) con `--cleanup=verbatim`; hace push de rama + etiqueta solo cuando se pasa explícitamente `--push`. |

## Worktrees paralelos

| Comando | Descripción |
| :--- | :--- |
| `mygit wt create <branch> [--base main] [--path auto] [--copy-file PATH] [--allow-risky]` | Crea la rama si falta, adjunta el worktree y copia archivos relativos permitidos bloqueando *path traversal* y patrones de secretos. |
| `mygit wt clean [--merged] [--dry-run]` | Poda worktrees secundarios huérfanos o fusionados omitiendo los que tienen cambios pendientes (`DIRTY_SKIPPED`). |
| `mygit wt list` / `wt-list`, `wt add` / `wt-add`, `wt rm` / `wt-rm` | Lista worktrees con metadatos `dirty`/`ahead`/`behind`/`counts` (`--json`) y gestiona rutas de worktree. |

## Multi-remoto y espejado

| Comando | Descripción |
| :--- | :--- |
| `mygit push [--all-remotes \| --remotes a,b] [--all-branches] [--tags] [--dry-run] [--retry-failed] [--quiet-ok]` | Empuja `HEAD` (`-u` si falta) por defecto salvo que se pase `--all-branches`; registra remotos fallidos para `--retry-failed`. El timeout se controla mediante `[defaults].git_timeout_sec` (`300s` por defecto). |
| `mygit remotes sync [--providers a,b] [--repo-name NAME] [--dry-run] [--force]` | Alinea los remotos SSH locales con `config.toml` sin sobrescribir conflictos salvo que se pase `--force`. |
| `mygit mirror status [pipeline] [--repo X]` | Auditoría de deriva en solo lectura (`IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE`) respetando `rename` y normalización de slugs. |
| `mygit mirror sync [pipeline] [--repo X] [--dry-run] [--force] [--prune] [--allow-protected] [--workers N] [--cache-dir PATH] [--quiet-ok]` | Sincronización *bare* aislada sin bloqueos, *fast-forward* seguro sobre `refs/heads/*` + `refs/tags/*`, guardas `DIVERGED` y ramas protegidas, reintentos `429`/`5xx` y `[notifications]`. |
| `mygit workspace clone <provider> [--dir PATH] [--include GLOB] [--exclude GLOB] [--include-forks] [--include-archived] [--workers N] [--dry-run] [--quiet-ok]` | Clona masivamente en paralelo repositorios faltantes desde cualquier proveedor API, omitiendo directorios existentes (`SKIPPED_EXISTS`). |
| `mygit timer install\|status\|remove [--on-calendar hourly] [--pipeline NAME] [--unit-dir PATH] [--dry-run]` | Gestiona temporizadores Linux `systemd --user` sin privilegios root para programar `mirror sync`. |

## Vistas y flags eficientes en tokens para agentes IA

| Comando / Flag | Descripción |
| :--- | :--- |
| `--json` / `--pretty` | Sobre JSON minificado universal que omite `errors`/`hints` vacíos y deduplica `data.exit_code`; pasa `--pretty` para salida indentada. |
| `--quiet-ok` | Salida *Pass-Quiet / Fail-Verbose* en comandos mutantes (`up`, `refresh`, `push`, `mirror sync`, `workspace clone`, `release start`, `release tag`). |
| `mygit context [--recent N] [--with-diff-stat] --json` | Instantánea compacta del repositorio en una sola llamada (`<= 4 KB`) que sustituye 5–6 comandos `git`. |
| `mygit diff-summary [--base REF] [--staged] [--include-lockfiles] [--stat-only] [--max-hunks 5] [--max-bytes 4096] --json` | Conteos `+ins/-del` por archivo y cabeceras de *hunks* acotadas, omitiendo lockfiles, snapshots y binarios (salvo `--include-lockfiles`) bajo límite estricto de bytes. |
| `mygit log-compact [-n 10] [--since REF] [--max-bytes 2048] --json` | Historial en una línea `sha7\|YYYY-MM-DD\|author\|subject` (líneas limitadas a 140 caracteres) bajo presupuesto estricto de bytes. |
| `mygit status-all [--only-dirty] [--workers N] [--max-bytes 4096] --json` | Resumen paralelo de solo lectura de los subdirectorios Git inmediatos del workspace bajo límite estricto de bytes. |
| `mygit agent-init [--format agents-md\|claude\|cursor] [--write PATH] [--check] --json` | Emite, verifica o escribe idempotentemente un bloque compacto (`<= 2 KB`) de instrucciones para IA. |
| `mygit capabilities [--command PREFIX] --json` | Descubrimiento legible por máquinas de versión, `global_flags`, comandos, códigos de salida y política `[safety]` activa. |
