# Releases SemVer y Worktrees paralelos

## Flujo de releases SemVer (`mygit rel` / `mygit release`)

`mygit` incluye un flujo de releases SemVer *local-first* que evita colisiones de versiones entre ramas locales, ramas remotas y etiquetas, genera notas de lanzamiento desde Conventional Commits y etiqueta limpiamente sin hacer push automático salvo que se solicite.

Tanto `mygit release` como su alias corto `mygit rel` están soportados.

### 1. Planificar la siguiente versión (solo lectura)

```bash
mygit rel plan feat        # incremento minor -> release/vX.Y.0
mygit rel plan fix         # incremento patch -> bugfix/vX.Y.Z
mygit rel plan hotfix      # incremento patch -> hotfix/vX.Y.Z
mygit rel plan major       # incremento major -> release/vX.0.0
mygit rel plan patch --step 2 --json
```

`plan` verifica que el árbol de trabajo esté limpio en una rama permitida de `[release].base_branches`, escanea `refs/tags`, `refs/heads` y `refs/remotes` para saltar versiones ya reservadas (partiendo limpiamente de `v0.0.0` si no existen etiquetas) y advierte cuando la última etiqueta no es ancestro de `HEAD`.

### 2. Iniciar una rama de release (worktree aislado opcional)

```bash
# Crear la rama release/vX.Y.Z en el checkout actual
mygit rel start feat

# O crearla directamente en un worktree hermano aislado
mygit rel start feat --worktree --quiet-ok
```

`start` guarda los metadatos `branch.<name>.mygit-release-base` y `branch.<name>.mygit-release-type` en la configuración local de Git y respeta `MYGIT_READ_ONLY=1` (código de salida `6`).

### 3. Generar notas de Conventional Commits (solo lectura)

```bash
mygit rel notes
mygit rel notes --from v2.3.0 --to HEAD --max-bytes 4096 --json
```

Agrupa los Conventional Commits (excluyendo commits de *merge*) en `Breaking Changes`, `Features`, `Fixes`, `Performance`, `Refactor` y `Chores` bajo un presupuesto estricto `--max-bytes`. En modo `--json`, el Markdown duplicado se omite por defecto (pasa `--include-markdown` para incluirlo).

### 4. Crear la etiqueta de release (*local-first*)

```bash
# Etiqueta anotada local (nunca hace push automático)
mygit rel tag --no-edit

# Etiqueta firmada con GPG usando un archivo explícito de notas
mygit rel tag --sign --notes-file RELEASE_NOTES.md

# Etiquetar Y hacer push de la rama (-u) + etiqueta en un paso explícito
mygit rel tag --no-edit --push
```

!!! warning "Protección contra bloqueos de editor sin TTY"
    En ejecuciones no interactivas / sin TTY, `mygit rel tag` exige `--no-edit` o `--notes-file PATH`; de lo contrario aborta de inmediato con código de salida `6` en lugar de colgarse en `GIT_EDITOR`. Las etiquetas siempre se crean con `--cleanup=verbatim` y las etiquetas duplicadas se rechazan con código de salida `2`.

Personaliza `base_branches`, `remote` y `tag_prefix` bajo `[release]` en [Configuración (`config.toml`)](configuration.md). *(Nota: `mygit rel tag --push` y los `fetch` remotos de release utilizan actualmente el timeout por defecto de `300s` del ejecutor.)*

---

## Worktrees paralelos (`mygit wt`)

Trabaja en múltiples ramas de funcionalidad o subagentes IA en paralelo dentro de worktrees hermanos aislados, sin usar `git stash` ni cambiar de rama en tu checkout principal.

```bash
# Crear rama (si falta), adjuntar worktree y copiar archivos relativos permitidos
mygit wt create feat/auth --base main --copy-file env.example

# Listar todos los worktrees con rama, HEAD corto, estado dirty, ahead/behind y conteos
mygit wt list --json

# Podar worktrees secundarios huérfanos o fusionados (omite los dirty como DIRTY_SKIPPED)
mygit wt clean --merged --dry-run
mygit wt clean --merged
```

### Barreras de seguridad al copiar archivos en worktrees
- Los archivos relativos configurados en `[worktree].copy_files` o pasados con `--copy-file` se validan contra *path traversal* (`..`, rutas absolutas o enlaces simbólicos que escapen del repositorio -> código de salida `2`).
- Los archivos que coincidan con `[safety].secret_path_globs` (como `.env`, `*.pem`, `*.key`) se bloquean con código de salida `6` salvo que se pase explícitamente `--allow-risky`.
- Los alias heredados `wt-list`, `wt-add` y `wt-rm` siguen soportados por compatibilidad.
