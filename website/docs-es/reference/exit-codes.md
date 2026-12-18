# Códigos de salida semánticos

Cada subcomando de `mygit` devuelve un código de salida semántico determinista (reflejado en `exit_code` dentro de los sobres `--json`) para que scripts de shell y agentes IA puedan ramificar con seguridad sin parsear texto libre.

| Código | Significado | Acción recomendada |
| :---: | :--- | :--- |
| `0` | Éxito | Continuar al siguiente paso. |
| `1` | Error genérico o inesperado | Inspeccionar `errors[]` y reportar la causa raíz; no reintentar a ciegas. |
| `2` | Uso inválido, ruta inválida, etiqueta duplicada o permisos inseguros (distintos de `0600`) en `config.toml` / `token_file` | Corregir flags, rutas o permisos (`chmod 600`); consultar `mygit capabilities --json`. |
| `4` | Fallo de autenticación, SSH, red, timeout de Git (`git_timeout_sec`) o API de la forja | Reportar el error sanitizado y `hints[]`; verificar fuentes de tokens y SSH con `mygit doctor --json`, o aumentar `[defaults].git_timeout_sec` en [Configuración (`config.toml`)](../guides/configuration.md) si un hook `pre-push` largo superó `300s`. |
| `5` | Fallo parcial en lote, destino de espejo `DIVERGED` o marcador ausente en `agent-init --check` | Inspeccionar entradas fallidas en `data` (`results`/`entries`); en `push`, reintentar con `--retry-failed`; ante `DIVERGED`, consultar antes de usar `--force`. |
| `6` | Bloqueado por barrera de seguridad (`MYGIT_READ_ONLY=1`, archivo secreto/sobredimensionado, rama protegida o falta de `--yes`/`--no-edit` sin TTY) | **Detenerse e informar al usuario.** Nunca pasar `--allow-risky`, `--allow-protected`, `--force` ni `--yes` sin autorización explícita. |

## Comportamiento *fail-fast* sin TTY

Cuando `stdin` no está conectado a una terminal interactiva:

- `mygit` inyecta automáticamente `GIT_TERMINAL_PROMPT=0` y SSH `-o BatchMode=yes -o ConnectTimeout=15` (salvo que `GIT_SSH_COMMAND` ya incluya `BatchMode=yes`) para que Git/SSH nunca se queden colgados esperando credenciales interactivas.
- Las acciones protegidas por confirmación (`reset-hard`, `upgrade`, `release tag` interactivo sin `--no-edit`/`--notes-file`) abortan limpiamente en `<= 1s` con código de salida `6`.
- Exportar `MYGIT_READ_ONLY=1` (o configurar `[safety].read_only = true`) bloquea todo subcomando mutante con código de salida `6`.
