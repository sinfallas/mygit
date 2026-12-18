# 🛡️ Testing Strategy & Verification Matrix (TESTING.md) — mygit (`v2.4.0`)

- **QA-11X Tier:** `standard`
- **Detected Stacks:** `python` (pure Python 3.11+ stdlib)
- **Rule Zero (Local Only):** All linters, type checks, security scanners, and test suites execute locally inside non-root ephemeral Docker containers (`sinfallas/base-python-uv:3.15`, `--rm --restart=no --network none`). No cloud CI / GitHub Actions workflows are used.

## Verification Commands
- `make qa-lint` / `run_ephemeral_qa(stage="lint")`: secret scan, `ruff check`, `ruff format --check`, `mypy --strict`, Radon Grade A CC/MI, and `bandit`.
- `make qa-unit` / `run_ephemeral_qa(stage="unit")`: unit suite (`tests/unit/*.unit.py`) enforcing `>= 95%` branch coverage with literal `REQ-001`–`REQ-049` traceability (`REQ-003` retired).
- `make qa-integration` / `run_ephemeral_qa(stage="integration")`: E2E integration suite (`tests/integration/test_e2e_mirror.int.py`) using real local bare Git repositories and a local HTTP server.
- `make qa-live-smoke`: opt-in `@pytest.mark.live` smoke check (`tests/live/sandbox_github.live.py`, requires `MYGIT_LIVE_TEST=1` and optional `MYGIT_GITHUB_TOKEN`, never run offline).
- `make docs-build` / `make docs-check` / `make docs-serve` / `make docs-serve-es`: offline non-root Zensical bilingual documentation build (`docker-compose.docs.yml`, English at `/` and Spanish at `/es/`), deterministic EN `llms.txt`/`llms-full.txt` freshness check (`scripts/generate-llms-txt.py --check`), `site/_headers` & spec-isolation audit, and Cloudflare Pages dry-run (`./scripts/deploy-cloudflare.sh --dry-run`).
- `./scripts/publish-pypi.sh --build-only`: offline hardened Docker build of `sdist` + `wheel` (`mygit-cli`) with clean wheel install smoke test.
- `make certify` / `certify_11x_gate`: pre-commit certification gate (`QA-GIT-GATE-01`).

## Quality Thresholds
- Unit branch coverage: `>= 95%` (measured: `98.32%` across `143` unit tests).
- Cyclomatic complexity: `CC <= 5` (Ruff `C901` + Radon Grade A) and Maintainability Index Grade A.
- Static typing: `mypy --strict` with `0` issues.
- Static security: `0` `CRITICAL`/`HIGH` findings (`audit_security_stig_owasp` + `bandit`).
