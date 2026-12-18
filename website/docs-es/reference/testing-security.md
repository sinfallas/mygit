# Pruebas, seguridad y licencia

## Estrategia de pruebas (QA local en Docker efímero)

Todos los linters, analizadores estáticos, controles de seguridad y suites de pruebas se ejecutan localmente dentro de contenedores Docker efímeros sin root y sin red (`--rm --restart=no --network none --cap-drop=ALL --security-opt=no-new-privileges:true`), con cero workflows de CI en la nube:

- **Lint y SAST (`make qa-lint`):** escaneo de secretos, `ruff check`, `ruff format --check`, `mypy --strict`, complejidad ciclomática Radon Grado A (`CC <= 5`) e índice de mantenibilidad, y `bandit`.
- **Suite unitaria (`make qa-unit`):** pruebas unitarias con `pytest` exigiendo `>= 95 %` de cobertura de ramas (`coverage.xml`).
- **Suite de integración (`make qa-integration`):** pruebas extremo a extremo usando repositorios Git *bare* locales reales y un servidor HTTP stub local.
- **Humo en vivo opcional (`make qa-live-smoke`):** protegido tras `MYGIT_LIVE_TEST=1` contra repositorios sandbox desechables (nunca se ejecuta offline).
- **Paridad de empaquetado (`./scripts/publish-pypi.sh --build-only`):** compilación offline endurecida en Docker de `sdist` + `wheel` con prueba de instalación limpia del wheel.
- **Sitio de documentación (`make docs-build`, `make docs-check`, `make docs-serve`, `make docs-serve-es`):** compilación offline sin root con Zensical (inglés en `/` y español en `/es/`), verificación determinista de `llms.txt` / `llms-full.txt` y validación de `_headers` para Cloudflare Pages.

## Política y controles de seguridad

### Versiones soportadas

| Versión | Estado |
| :--- | :--- |
| `2.4.x` | Soportada |
| `2.3.x` / `2.2.x` / `2.0.x` | Mantenimiento (actualizar a `2.4.x`) |
| `1.4.x` | Archivo legado (etiqueta `v1.4`) |

### Controles activos de seguridad

- **Higiene de credenciales:** los tokens API se resuelven por orden `token_env -> token_file (0600) -> token_cmd` (lista de argumentos, sin shell, timeout de `10s`), nunca se almacenan en `.git/config` y siempre se redactan (incluidas credenciales Basic en Base64) de `stdout`, `stderr` y salidas JSON.
- **Transporte y permisos:** `config.toml` y `token_file` exigen `0600`; las APIs REST, las comprobaciones de actualización en PyPI y `[notifications]` requieren `https://` salvo que se configure explícitamente `allow_insecure_http = true`; Git emplea SSH con `BatchMode=yes` en ejecuciones no interactivas.
- **Barreras de seguridad:** escaneo pre-commit de secretos y tamaño de archivos, bloqueo de *path traversal* y patrones de secretos en worktrees, modo de solo lectura `MYGIT_READ_ONLY=1`, espejado *fast-forward* seguro (`DIVERGED` + `protected_branches`) y cero invocaciones de shell (solo listas de argumentos con `subprocess.run`).

### Reporte de vulnerabilidades

Por favor, reporta cualquier incidencia de seguridad en privado al mantenedor (`@sinfallas`) antes de su divulgación pública. Consulta [SECURITY.md](https://github.com/sinfallas/mygit/blob/master/SECURITY.md) y [CHANGELOG.md](https://github.com/sinfallas/mygit/blob/master/CHANGELOG.md) en GitHub.

## Licencia

`mygit` se distribuye bajo la licencia **GNU General Public License v2.0 only (`GPL-2.0-only`)**. Consulta [LICENSE](https://github.com/sinfallas/mygit/blob/master/LICENSE).
