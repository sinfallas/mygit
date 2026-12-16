# Feature Spec: mygit v2 Core CLI, Multi-Remote & Mirroring

- **Spec-ID:** SPEC-MYGIT-V2-CORE
- **Status:** APPROVED
- **Origin:** FORWARD
- **Scope:** `src/mygit/`, `pyproject.toml`
- **Updated:** 2026-12-16

## 1. Requirements (EARS)

- **REQ-001** `[MUST]` (`Ubiquitous`): EL SISTEMA DEBE cargar perfiles de proveedores (`github`, `gitlab`, `generic-ssh`) y pipelines `[[mirrors]]` desde `~/.config/mygit/config.toml` (o ruta definida en `--config` / `MYGIT_CONFIG`), permitiendo configurar `base_url`, `git_host`, `ssh_port`, `namespace`/`username` y dirección `source -> targets` sin fijar un proveedor de origen único. SI el archivo tiene sintaxis TOML inválida, referencias a proveedores inexistentes o permisos accesibles a grupo/otros (`mode & 0o077 != 0`), ENTONCES EL SISTEMA DEBE abortar con código de salida `2` antes de ejecutar operaciones de red o Git.
- **REQ-002** `[MUST]` (`Ubiquitous`): EL SISTEMA DEBE leer tokens de API exclusivamente desde `os.environ[token_env]` y utilizar SSH para transporte Git (`clone`, `fetch`, `push`, `ls-remote`), exigiendo esquema `https://` en `base_url` salvo `allow_insecure_http = true` explícito, y redactando cualquier secreto en `stdout`, `stderr` y salida JSON. SI falta la variable `token_env` requerida para una operación API, ENTONCES EL SISTEMA DEBE fallar con código `4` indicando únicamente el nombre de la variable faltante.
- **REQ-003** `[MUST]` (`Event-driven`): CUANDO se ejecute un comando mutador (`up`, `up-all`, `sup`, `sup-all`, `refresh`, `refresh-all`, `unlock`, `unlock-all`, `push`, `mirror sync`, `remotes sync`, `reset-soft`, `reset-hard`), EL SISTEMA DEBE adquirir un bloqueo no bloqueante `fcntl.flock` en `$XDG_RUNTIME_DIR/mygit` (o `~/.cache/mygit/locks` con modo `0700`). SI existe otra instancia activa sobre el mismo ámbito, ENTONCES EL SISTEMA DEBE abortar con código `3` sin modificar repositorios.
- **REQ-004** `[MUST]` (`Event-driven`): CUANDO se ejecute `up`, `up-all`, `sup`, `sup-all`, `refresh` o `refresh-all`, EL SISTEMA DEBE verificar que el directorio es un repositorio Git válido y consultar `git status --porcelain` antes de commitear, soportando `--sign`, `--tags`, `--all-remotes` y `--dry-run`. SI no hay cambios pendientes en `up`/`sup`, ENTONCES EL SISTEMA DEBE omitir el commit sin abortar el lote; en `refresh`/`refresh-all` DEBE ejecutar `git fetch --all --tags --prune` y `git pull --rebase --autostash`.
- **REQ-005** `[MUST]` (`Event-driven`): CUANDO se ejecute `unlock` o `unlock-all`, EL SISTEMA DEBE eliminar exclusivamente archivos `*.lock` dentro de `.git/` sin tocar ningún archivo del árbol de trabajo. EL SISTEMA DEBE soportar `wt-add`, `wt-list`, `wt-rm`, `reset-soft`, `reset-hard` (requiriendo confirmación o `--yes`), `config` y `sconfig`.
- **REQ-006** `[MUST]` (`Event-driven`): CUANDO se ejecute `mygit push [--all-remotes | --remotes r1,r2] [--tags] [--dry-run] [--retry-failed]`, EL SISTEMA DEBE empujar a cada remoto seleccionado reportando estado individual (`ok`, `failed`, `skipped`) y duración en ms. SI uno o más remotos fallan, ENTONCES EL SISTEMA DEBE persistir los remotos fallidos del repositorio actual para `--retry-failed`, continuar con los demás y salir con código `5`.
- **REQ-007** `[SHOULD]` (`Event-driven`): CUANDO se ejecute `mygit remotes sync [--providers p1,p2] [--dry-run] [--force]`, EL SISTEMA DEBE alinear los remotos SSH (`git@<host>:<namespace>/<repo>.git` o `ssh://git@<host>:<port>/<namespace>/<repo>.git`) según `config.toml`. SI un remoto existe con una URL distinta y no se pasó `--force`, ENTONCES EL SISTEMA DEBE reportar conflicto y conservar la URL original.
- **REQ-008** `[MUST]` (`Event-driven`): CUANDO se listen repositorios en proveedores `github` (REST v3, paginación `Link`) o `gitlab` (REST v4, paginación `X-Next-Page`, cloud y self-hosted con soporte de grupos/subgrupos), EL SISTEMA DEBE aplicar timeout HTTP (`<= 30 s` por defecto) y filtros (`include_private`, `include_forks`, `include_archived`, `include`, `exclude` glob). SI la API responde `401`, `403`, `429` o `5xx`, ENTONCES EL SISTEMA DEBE emitir error saneado con código `4` sin exponer cabeceras de autorización.
- **REQ-009** `[MUST]` (`Event-driven`): CUANDO se ejecute `mygit mirror status [pipeline] [--repo nombre] [--json]`, EL SISTEMA DEBE comparar catálogo de origen contra destinos (existencia, visibilidad y refs `refs/heads/*` + `refs/tags/*` vía `git ls-remote`) sin realizar escrituras locales ni remotas, clasificando cada repo como `IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE` o `ERROR`.
- **REQ-010** `[MUST]` (`State-driven`): MIENTRAS un pipeline tenga `create_missing = true`, SI un repositorio del origen no existe en un destino con API (`github` o `gitlab`), ENTONCES EL SISTEMA DEBE crearlo vía API preservando visibilidad (`private`/`public`) y descripción antes de sincronizar; SI `--dry-run` está activo, ENTONCES DEBE omitir la llamada de escritura y reportar `WOULD_CREATE`.
- **REQ-011** `[MUST]` (`Event-driven`): CUANDO se ejecute `mygit mirror sync [pipeline] [--repo nombre] [--dry-run] [--prune] [--workers N]`, EL SISTEMA DEBE mantener un espejo bare en `cache_dir` con `git fetch --prune` (timeout `>= 180 s` por defecto) y empujar con refspecs explícitos `+refs/heads/*:refs/heads/*` y `+refs/tags/*:refs/tags/*`, excluyendo `refs/pull/*` y `refs/merge-requests/*`. El borrado remoto (`--prune`) DEBE permanecer desactivado por defecto salvo activación explícita.
- **REQ-012** `[MUST]` (`Unwanted`): SI durante `mirror sync` falla un repositorio o destino (repo vacío, error SSH o error HTTP de API), ENTONCES EL SISTEMA DEBE aislar el fallo, continuar con los repositorios/destinos restantes, reportar el resumen (`synced`, `created`, `skipped`, `failed`) y salir con código `5` cuando `failed > 0`.
- **REQ-013** `[MUST]` (`Event-driven`): CUANDO se ejecute `mygit init [--force]`, EL SISTEMA DEBE crear una plantilla `config.toml` con permisos `0600` sin sobrescribir una existente salvo `--force`. CUANDO se ejecute `mygit doctor`, EL SISTEMA DEBE verificar `git`, `config.toml`, acceso SSH por proveedor y autenticación API reportando `PASS`, `FAIL` o `SKIPPED` por componente.
- **REQ-014** `[MUST]` (`Ubiquitous`): EL SISTEMA DEBE declararse como paquete Python estándar (`pyproject.toml` con `src/mygit`, script `mygit = "mygit.cli:main"` y `dependencies = []`), mostrar ayuda con salida `0` en `<= 2 s` al invocarse sin argumentos o con `--help`, y respetar `NO_COLOR`.
- **REQ-015** `[MUST]` (`Ubiquitous`): EL SISTEMA DEBE aceptar `--json` en todos los subcomandos devolviendo un objeto JSON único en `stdout` (`schema_version`, `command`, `ok`, `exit_code`, `data`, `errors`, `hints`) con códigos semánticos (`0..6`). CUANDO `stdin` no sea TTY, EL SISTEMA DEBE inyectar `GIT_TERMINAL_PROMPT=0` y SSH `BatchMode=yes`; SI falta `--yes` en una operación que exige confirmación, ENTONCES DEBE abortar en `<= 1 s` con código `6`.
- **REQ-016** `[MUST]` (`Event-driven`): CUANDO se ejecute `mygit context [--json]`, EL SISTEMA DEBE devolver en una sola llamada un snapshot compacto (`<= 4096 bytes` en JSON estándar) con rama actual, `HEAD` corto, estado `dirty`/`ahead`/`behind`, conteos `staged`/`unstaged`/`untracked`, remotos, worktrees, stashes y locks en `.git/`. CUANDO se ejecute `mygit capabilities [--json]`, EL SISTEMA DEBE devolver versión, subcomandos, flags, códigos de salida y política `[safety]` activa.
- **REQ-017** `[MUST]` (`Unwanted`): SI antes de `up`/`sup` se detectan archivos nuevos o modificados que coincidan con `safety.secret_path_globs`, patrones de secretos/tokens en contenido o tamaño `> safety.max_file_size_mb` sin `--allow-risky`, ENTONCES EL SISTEMA DEBE bloquear la operación con código `6` reportando solo las rutas sin exponer el contenido secreto. MIENTRAS `MYGIT_READ_ONLY=1` o `safety.read_only = true` esté activo, toda operación mutadora DEBE bloquearse con código `6`. Asimismo, `--prune` sobre ramas en `safety.protected_branches` DEBE rechazarse con código `6` salvo `--allow-protected`.
- **REQ-018** `[MUST]` (`Event-driven`): CUANDO se ejecute `mygit wt create <rama> [--base <ref>] [--path <dir|auto>]`, EL SISTEMA DEBE crear la rama si no existe y el worktree devolviendo su ruta absoluta. CUANDO se ejecute `mygit wt clean [--merged] [--dry-run]`, EL SISTEMA DEBE podar worktrees huérfanos o ya fusionados omitiendo el worktree principal; SI un worktree secundario tiene cambios sin commitear, ENTONCES DEBE omitirlo reportando `DIRTY_SKIPPED`.

## 2. Out of Scope (Anti-YAGNI)

- Sincronización de Issues, Pull Requests / Merge Requests, Wikis, Releases/assets binarios ni Git LFS.
- Fusión automática bidireccional entre fuentes divergentes.
- Conectores API de Bitbucket y Codeberg/Forgejo en v2.0 (disponibles como `generic-ssh`).
- Empaquetado `.deb` (`debian/`) y publicación en Launchpad.net (gestionados externamente por el usuario).
- Servidor MCP embebido, `SKILL.md` específico de agente, demonio residente o interfaz gráfica.
- Comandos heredados de v1.4 retirados: `change`, `change-all`, `schange`, `schange-all`, `instalar`.

## 3. Contracts & Behavioral Invariants

- **Inputs / Outputs:** JSON envelope estable (`schema_version: "1.0"`, `command`, `ok`, `exit_code`, `data`, `errors`, `hints`); códigos semánticos `0` (ok), `1` (genérico), `2` (uso/config), `3` (lock), `4` (auth/red/API), `5` (parcial), `6` (guardrail/confirmación).
- **Security & Isolation:** Cero `shell=True`, validación de esquema `https://` y permisos `0600`, redacción obligatoria de tokens en errores/logs, borrado de locks restringido a `.git/`, `MYGIT_READ_ONLY` y escaneo pre-commit `[safety]`.

## 4. Conformance Matrix

| REQ-ID | Priority | Status | Implementation | Verification Test | Notes |
| :--- | :---: | :---: | :--- | :--- | :--- |
| REQ-001 | MUST | PASS | `src/mygit/config.py:L285` | `tests/unit/test_core.unit.py:L100` | Config TOML agnóstica y permisos 0600 |
| REQ-002 | MUST | PASS | `src/mygit/config.py:L313` | `tests/unit/test_core.unit.py:L176` | Tokens vía env var, HTTPS y redacción |
| REQ-003 | MUST | PASS | `src/mygit/locking.py:L36` | `tests/unit/test_core.unit.py:L217` | Bloqueo exclusivo fcntl.flock (exit 3) |
| REQ-004 | MUST | PASS | `src/mygit/daily.py:L78` | `tests/unit/test_daily_remotes_doctor.unit.py:L39` | up/sup/refresh y variantes *-all |
| REQ-005 | MUST | PASS | `src/mygit/daily.py:L124` | `tests/unit/test_daily_remotes_doctor.unit.py:L81` | unlock solo .git/*.lock, reset y config |
| REQ-006 | MUST | PASS | `src/mygit/remotes.py:L180` | `tests/unit/test_daily_remotes_doctor.unit.py:L166` | Push multi-remoto con --retry-failed |
| REQ-007 | SHOULD | PASS | `src/mygit/remotes.py:L262` | `tests/unit/test_daily_remotes_doctor.unit.py:L196` | Alineación de remotos SSH y conflictos |
| REQ-008 | MUST | PASS | `src/mygit/providers/github.py:L22` | `tests/unit/test_providers_mirror_cli.unit.py:L187` | Conectores GitHub/GitLab paginados |
| REQ-009 | MUST | PASS | `src/mygit/mirror_audit.py:L180` | `tests/unit/test_providers_mirror_cli.unit.py:L378` | Auditoría de desfase de solo lectura |
| REQ-010 | MUST | PASS | `src/mygit/providers/gitlab.py:L26` | `tests/unit/test_providers_mirror_cli.unit.py:L378` | Creación automática y --dry-run |
| REQ-011 | MUST | PASS | `src/mygit/mirror.py:L316` | `tests/unit/test_providers_mirror_cli.unit.py:L378` | Caché bare y refspecs limpios (sin PRs) |
| REQ-012 | MUST | PASS | `src/mygit/mirror.py:L316` | `tests/unit/test_providers_mirror_cli.unit.py:L378` | Aislamiento de fallos parciales (exit 5) |
| REQ-013 | MUST | PASS | `src/mygit/doctor.py:L66` | `tests/unit/test_daily_remotes_doctor.unit.py:L240` | init (0600) y doctor PASS/FAIL/SKIPPED |
| REQ-014 | MUST | PASS | `src/mygit/cli.py:L553` | `tests/unit/test_providers_mirror_cli.unit.py:L485` | Paquete Python stdlib, ayuda <= 2s, NO_COLOR |
| REQ-015 | MUST | PASS | `src/mygit/cli.py:L553` | `tests/unit/test_core.unit.py:L237` | Envelope --json universal, exit 0..6, no-TTY |
| REQ-016 | MUST | PASS | `src/mygit/context.py:L185` | `tests/unit/test_core.unit.py:L367` | Snapshot context <= 4KB y capabilities |
| REQ-017 | MUST | PASS | `src/mygit/safety.py:L157` | `tests/unit/test_core.unit.py:L288` | Guardrails secretos, read-only y ramas protegidas |
| REQ-018 | MUST | PASS | `src/mygit/daily.py:L247` | `tests/unit/test_daily_remotes_doctor.unit.py:L127` | wt create y wt clean --merged (DIRTY_SKIPPED) |
