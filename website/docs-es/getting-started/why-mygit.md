# ¿Por qué `mygit`?

La mayoría de las herramientas del ecosistema Git resuelven solo **una** parte del flujo de trabajo: espejado entre forjas, estado multi-repositorio, aislamiento con worktrees o compresión de salida para LLMs. **`mygit`** unifica todo en **una única CLI en Python 3.11+ basada en stdlib sin dependencias externas**, con barreras de seguridad deterministas y contratos JSON estrictamente acotados en bytes.

## Comparativa frente a herramientas similares

| Capacidad | `mygit` (`mygit-cli`) | Gickup | gita / mani / myrepos | RTK (*Rust Token Killer*) | Worktrunk / Paradev |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Espejado multi-forja** (GitHub, GitLab nube/autohospedado, Forgejo/Codeberg/Gitea, Bitbucket, `generic-ssh`, respaldos `local` bare) | **Sí** (*fast-forward* seguro por defecto + `DIVERGED` + bloqueo de ramas protegidas) | Sí (orientado habitualmente a `--mirror` forzado; demonio cron) | No | No | No |
| **Operaciones en workspaces multi-repo** (`status-all`, `refresh-all`, `up-all`, `workspace clone`) | **Sí** (`--workers` en paralelo, JSON acotado en bytes) | Solo respaldo | **Sí** (enfoque visual/YAML, sin límites de bytes JSON) | No | No |
| **Vistas Git eficientes en tokens para agentes IA** (`context`, `diff-summary`, `log-compact`, `--quiet-ok`) | **Sí** (JSON minificado nativo de Git, omite lockfiles/binarios) | No | No | **Sí** (proxy genérico de shell sobre herramientas CLI) | Parcial (`wt ls --json`) |
| **Worktrees paralelos para IA** (`wt create --copy-file`, `wt list` enriquecido, `wt clean --merged`) | **Sí** (con bloqueo de *path traversal* y patrones de secretos) | No | No | No | **Sí** (automatización avanzada de IDE/hooks) |
| **Barreras pre-commit de secretos/tamaño y `MYGIT_READ_ONLY=1`** | **Sí** (integrado, código de salida `6`) | No | No | No | No |
| **Flujo de releases SemVer** (`rel plan`, `start`, `notes`, `tag [--push]`) | **Sí** (escaneo de refs sin colisiones + Conventional Commits) | No | No | No | No |
| **Cero dependencias en ejecución y automatización Linux** | **Sí** (stdlib puro, PPA Ubuntu + PyPI, temporizadores `systemd --user`) | Binario Go (demonio cron) | Python / Go / Perl | Binario Rust | Rust / Node |

## Ventajas técnicas concretas

### Espejado seguro por defecto
A diferencia de herramientas de espejado que ejecutan *force-push* incondicionalmente (`git push --mirror`), `mygit mirror sync` envía únicamente `refs/heads/*` y `refs/tags/*` limpios (excluyendo `refs/pull/*` y `refs/merge-requests/*`) mediante refspecs *fast-forward* no forzados. Los conflictos de historial se clasifican como `DIVERGED` (código de salida `5`), y las ramas en `safety.protected_branches` permanecen bloqueadas incluso con `--force` salvo que se indique explícitamente `--allow-protected`.

### Sin demonio residente
El espejado periódico utiliza temporizadores nativos de Linux `systemd --user` sin privilegios root (`mygit timer install`) combinados con webhooks y heartbeats opcionales en `[notifications]` (`healthchecks.io`, `ntfy`), consumiendo cero RAM en reposo.

### Pensado para humanos y LLMs sin proxies opacos
En lugar de interceptar comandos arbitrarios de shell o exigir un servidor MCP, `mygit` ofrece vistas limpias en terminal para humanos y sobres JSON minificados deterministas, presupuestos estrictos `--max-bytes`, fallo rápido no interactivo (`GIT_TERMINAL_PROMPT=0`, SSH `BatchMode=yes`) y modo solo lectura `MYGIT_READ_ONLY=1` listos para usar.
