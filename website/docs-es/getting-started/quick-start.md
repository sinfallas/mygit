# Inicio rápido

## 1. Flujos diarios para humanos (sin configuración)

La mayoría de los comandos cotidianos funcionan al instante dentro de cualquier repositorio Git — no necesitas crear `config.toml`:

```bash
# Escanea secretos/archivos grandes, hace commit de cambios pendientes y push de la rama actual
mygit up "feat: add login"

# Hace commit solo de cambios ya en staging y firma el commit con GPG
mygit sup "fix: validate token" --staged

# Ejecuta fetch --all --tags --prune y rebase con autostash
mygit refresh

# Resumen conciso del repositorio (rama, conteos dirty, ahead/behind, worktrees, locks)
mygit context

# Lista archivos modificados (+ins/-del) omitiendo lockfiles y binarios
mygit diff-summary

# Inspecciona cada repositorio Git inmediato dentro del directorio actual
mygit status-all
```

!!! tip "Ayuda CLI fácil de explorar"
    Ejecuta `mygit <comando> --help` para ver primero las opciones humanas habituales, con `AI / Automation options` separadas limpiamente al final.

!!! note "Hooks `pre-push` largos y timeouts personalizados"
    Los comandos Git usan un timeout por defecto de `300s` (`[defaults].git_timeout_sec`). Si un repositorio ejecuta hooks `pre-push` pesados (suites de pruebas, linters, escaneos Trivy), crea un `~/.config/mygit/config.toml` mínimo con permisos `0600` configurando `git_timeout_sec = 900` — consulta [Configuración (`config.toml`)](../guides/configuration.md).

## 2. Configuración de espejado multi-forja (`config.toml`)

Para espejar repositorios entre GitHub, GitLab (nube o autohospedado), Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh` o respaldos locales *bare*:

1. **Genera una configuración declarativa con permisos `0600`** en `~/.config/mygit/config.toml`:

   ```bash
   mygit init
   ```

2. **Proporciona tokens de API mediante variables de entorno** (o `token_file` con permisos `0600` / lista de argumentos `token_cmd`; los tokens nunca se guardan en `.git/config` ni se imprimen en logs):

   ```bash
   export MYGIT_GITHUB_TOKEN="..."
   export MYGIT_GITLAB_TOKEN="..."
   ```

3. **Verifica Git, `ssh-agent`, permisos de configuración, SSH y conectividad API:**

   ```bash
   mygit doctor
   ```

4. **Audita desviaciones en solo lectura, previsualiza y sincroniza:**

   ```bash
   mygit mirror status
   mygit mirror sync --dry-run
   mygit mirror sync
   ```

## Próximos pasos

- Configura proveedores, barreras de seguridad y notificaciones en [Configuración (`config.toml`)](../guides/configuration.md).
- Aprende espejado seguro y temporizadores `systemd --user` en [Espejado multi-forja](../guides/mirroring.md).
- Configura releases SemVer y worktrees paralelos en [Releases y Worktrees](../guides/releases-and-worktrees.md).
- Integra `mygit` con agentes de programación LLM en la [Guía para agentes IA](../ai-agents/playbook.md).
