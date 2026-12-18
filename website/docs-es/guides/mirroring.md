# Espejado multi-forja y automatización

Los pipelines `[[mirrors]]` en `mygit` son completamente **agnósticos a la dirección**: puedes espejar desde GitLab autohospedado hacia GitHub, de GitHub a Codeberg/Forgejo, de Bitbucket a un respaldo *bare* en un NAS local, o replicar desde un origen hacia múltiples destinos en paralelo.

## Ciclo de vida seguro de espejado

1. **Audita desviaciones sin escribir nada:**

   ```bash
   mygit mirror status
   mygit mirror status selfhosted-to-github --repo mygit
   ```

   Estados reportados por destino: `IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE` o `ERROR`.

2. **Previsualiza los cambios de forma segura:**

   ```bash
   mygit mirror sync --dry-run
   ```

   Cuando `create_missing = true`, los repositorios ausentes en destino se reportan como `WOULD_CREATE` sin ejecutar escrituras en la API.

3. **Ejecuta la sincronización segura *fast-forward*:**

   ```bash
   mygit mirror sync
   mygit mirror sync selfhosted-to-github --workers 4 --quiet-ok
   ```

## Invariantes de seguridad integradas

- **Refspecs limpios (sin ruido de PR/MR):** Empuja explícitamente `refs/heads/*:refs/heads/*` y `refs/tags/*:refs/tags/*`, excluyendo referencias internas de forja como `refs/pull/*` y `refs/merge-requests/*`.
- **No forzado por defecto:** Las ramas divergentes en destino nunca se sobrescriben automáticamente; se clasifican como `DIVERGED` (código de salida `5`) para que puedas investigarlas primero.
- **Bloqueo de ramas protegidas:** Incluso cuando `--force` o `force_push = true` están activos, sobrescribir o eliminar con `--prune` ramas listadas en `[safety].protected_branches` se bloquea con código de salida `6` salvo que pases explícitamente `--allow-protected`.
- **Ejecuciones paralelas sin bloqueos:** Cada corrida usa directorios *bare* temporales aislados por defecto. Pasa `--cache-dir` (o `[defaults].cache_dir`) si deseas conservar una caché *bare* persistente.
- **Resiliencia ante fallos transitorios de API:** Reintenta automáticamente códigos HTTP `429`, `502`, `503` y `504` hasta 3 intentos con *backoff* exponencial acotado respetando `Retry-After` (`<= 10s`).
- **Renombrados explícitos y normalización de slugs:** Soporta `rename = { "Legacy.Repo" = "legacy-repo" }` y normalización determinista de slugs de GitLab.

## Respaldos fríos locales / NAS y SSH genérico

- **Respaldo *bare* local (`type = "local"`):** Inicializa repositorios *bare* faltantes `<path>/<repo>.git` cuando `create_missing = true` y espeja directamente sobre el sistema de archivos local (`0` llamadas HTTP).
- **`generic-ssh` de un solo repositorio:** Pasa `--repo <name>` al espejar desde un servidor SSH simple que no exponga catálogo REST API.

## Push multi-remoto y clonación masiva de workspaces

```bash
# Alinear remotos SSH locales con config.toml (preserva conflictos salvo --force)
mygit remotes sync --dry-run
mygit remotes sync

# Hacer push de la rama actual (-u si falta) en todos los remotos configurados
mygit push --all-remotes --quiet-ok

# Reintentar únicamente los remotos que fallaron en el push anterior
mygit push --retry-failed

# Clonar en masa repositorios faltantes desde cualquier proveedor API en paralelo
mygit workspace clone github --dir ~/src/github --workers 4 --exclude "archive-*"
```

## Espejado periódico sin demonio (`systemd --user`)

Programa ejecuciones desatendidas en Linux usando temporizadores `systemd --user` sin privilegios root (cero RAM en reposo):

```bash
# Instalar temporizador horario para todos los pipelines (o pasar --pipeline NAME)
mygit timer install --on-calendar hourly

# Comprobar estado del temporizador y del servicio
mygit timer status

# Eliminar las unidades del temporizador
mygit timer remove
```

Combínalo con `[notifications]` en [Configuración (`config.toml`)](configuration.md) (`heartbeat_url`, `failure_url`, `webhook_url`, `ntfy_url`, `on_failure_only`, `timeout_sec`, `allow_insecure_http`) para alertas acotadas tras cada sincronización (`timeout_sec = 10` por defecto).
