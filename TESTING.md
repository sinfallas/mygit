# 🛡️ Estrategia y Cuadro de Pruebas (TESTING.md) — mygit (`v2.0.0`)

- **Tier QA-11X:** `standard`
- **Stacks detectados:** `python` (Python 3.11+ biblioteca estándar pura)
- **Regla Cero:** Toda ejecución de pruebas, linters y escáneres corre en contenedores Docker efímeros sin root (`sinfallas/base-python-uv:3.15`, `--rm --restart=no --network none`).

## Comandos de Verificación
- `make qa-lint` / `run_ephemeral_qa(stage="lint")`: escaneo de secretos, `ruff check`, `ruff format --check`, `mypy --strict`, `radon cc/mi` Grado A y `bandit`.
- `make qa-unit` / `run_ephemeral_qa(stage="unit")`: pruebas unitarias aisladas (`tests/unit/*.unit.py`) con cobertura de ramas `>= 95%` y trazabilidad `REQ-001`–`REQ-018`.
- `make qa-integration` / `run_ephemeral_qa(stage="integration")`: pruebas de integración E2E (`tests/integration/test_e2e_mirror.int.py`) con repositorios bare Git reales y servidor HTTP local.
- `make certify` / `certify_11x_gate`: compuerta de certificación previa al commit local (`QA-GIT-GATE-01`).

## Umbrales Mínimos
- Cobertura unitaria (ramas): `>= 95%` (alcanzado: `97.70%`).
- Complejidad ciclomática: `CC <= 5` (Ruff `C901` y Radon Grado A) e índice de mantenibilidad Grado A.
- Tipado estático: `mypy --strict` con `0` errores.
- Seguridad estática: `0` hallazgos `CRITICAL`/`HIGH` (`audit_security_stig_owasp` + `bandit`).
