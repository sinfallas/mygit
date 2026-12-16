# Changelog

Todos los cambios notables de **mygit** se documentan en este archivo (formato Keep a Changelog / SemVer).

## [Unreleased]

### Añadido
- Reescritura completa a **mygit v2.0.0** en Python 3.11+ biblioteca estándar pura (cero dependencias externas de runtime, punto de entrada `mygit = "mygit.cli:main"` en `pyproject.toml`).
- Configuración declarativa segura `~/.config/mygit/config.toml` con validación de permisos `0600`, proveedores nombrados agnósticos (`github`, `gitlab` cloud/self-hosted con grupos y subgrupos, `generic-ssh`) y pipelines direccionales `[[mirrors]]`.
- Motor de mirroring `mygit mirror status` (auditoría de solo lectura) y `mygit mirror sync` (caché bare persistente, creación automática de repos faltantes respetando visibilidad, refspecs explícitos `refs/heads/*` y `refs/tags/*` excluyendo `refs/pull/*` y `refs/merge-requests/*`, aislamiento de fallos parciales y `--prune` opt-in).
- Empuje multi-remoto `mygit push` con persistencia de fallidos y `--retry-failed`, además de `mygit remotes sync`, `mygit init` y `mygit doctor`.
- Capacidades AI-ready: envelope `--json` universal, códigos de salida semánticos (`0`–`6`), fail-fast sin TTY (`GIT_TERMINAL_PROMPT=0` y SSH `BatchMode=yes`), `mygit context --json` (`<= 4 KB`), `mygit capabilities --json`, guardrails `[safety]` (`MYGIT_READ_ONLY`, escaneo pre-commit de secretos/archivos grandes y protección de ramas) y worktrees mejorados (`wt create`, `wt clean --merged`).
- Gobernanza QA-11X tier `standard` en Docker efímero no-root (`ruff`, `mypy --strict`, Radon Grado A, Bandit SAST y `pytest` con cobertura de ramas `>= 95%`).

### Corregido
- `unlock`/`unlock-all` ahora elimina exclusivamente archivos `*.lock` dentro de `.git/` sin afectar lockfiles legítimos del árbol de trabajo.
- `up`/`sup` y variantes `*-all` verifican repositorios Git válidos y omiten commits cuando no hay cambios pendientes en lugar de abortar el lote.

### Eliminado
- Comandos heredados de v1.4 retirados en v2.0: `change`, `change-all`, `schange`, `schange-all` e `instalar` (así como `.travis.yml`, `gpg.txt`, `TODO` y el script Bash v1.4 en la rama `v2`).

## [1.4.0] - 2025-09-03

### Añadido
- Versión final del script Bash original (`v1.4`) con soporte de `up`, `sup`, `refresh`, `unlock`, `wt-*`, `reset-soft` y `reset-hard`.
