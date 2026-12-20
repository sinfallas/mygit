# 🛡️ Testing Strategy & Verification Matrix (TESTING.md) — mygit (`v2.5.0`)

- **QA-11X Tier:** `standard`
- **Detected Stacks:** `python` (pure Python 3.11+ stdlib)
- **Rule Zero (Local Only):** All linters, type checks, security scanners, and test suites execute locally inside non-root ephemeral Docker containers (`sinfallas/base-python-uv:3.15`, `--rm --restart=no --network none`). No cloud CI / GitHub Actions workflows are used.

## Verification Commands
- `make qa-lint` / `run_ephemeral_qa(stage="lint")`: secret scan, `ruff check`, `ruff format --check` (`src/`, `tests/`, `scripts/verify-docs-site.py`), `mypy --strict`, Radon Grade A CC/MI, and `bandit`.
- `make qa-unit` / `run_ephemeral_qa(stage="unit")`: unit suite (`tests/unit/*.unit.py`, including trimodal fixtures in `tests/fixtures/trimodal_fixtures.py`) enforcing `>= 95%` branch coverage with literal `REQ-001`–`REQ-049` traceability (`REQ-003` retired).
- `make qa-integration` / `run_ephemeral_qa(stage="integration")`: E2E integration suite (`tests/integration/test_e2e_mirror.int.py`) using real local bare Git repositories and a local HTTP server, combined with unit coverage via `--cov-append`.
- `make qa-bats`: shell script and hook suite (`tests/bats/scripts.bats`) executed inside hardened non-root `sinfallas/base-bash-qa`.
- `make qa-mutation`: opt-in mutation testing target (`mutmut`, excluded from `qa-ci`).
- `make qa-live-smoke`: opt-in `@pytest.mark.live` smoke check (`tests/live/sandbox_github.live.py`, requires `MYGIT_LIVE_TEST=1` and optional `MYGIT_GITHUB_TOKEN`, never run offline).
- `make docs-build` / `make docs-a11y` / `make docs-check` / `make docs-serve` / `make docs-serve-es`: offline non-root Zensical bilingual documentation build (`docker-compose.docs.yml`, English at `/` and Spanish at `/es/`), deterministic EN `llms.txt`/`llms-full.txt` freshness check (`scripts/generate-llms-txt.py --check`), rendered HTML/a11y/`x-default`/CSP/headless Chromium check (`scripts/verify-docs-site.py`), `site/_headers` & spec-isolation audit, and Cloudflare Pages dry-run (`./scripts/deploy-cloudflare.sh --dry-run`).
- `./scripts/publish-pypi.sh --build-only`: offline hardened Docker build of `sdist` + `wheel` (`mygit-cli`) with clean wheel install smoke test.
- `make qa-ci`: runs `qa-lint`, `qa-unit`, `qa-integration`, and `qa-bats`.
- `make certify` / `certify_11x_gate`: pre-commit certification gate (`QA-GIT-GATE-01`).

## Quality Thresholds
- Unit & combined branch coverage: `>= 95%` (measured: `98.08%` across `176` unit tests; `98.21%` combined with `1` E2E integration test, plus `11` BATS tests; `23` files at `100%`).
- Cyclomatic complexity: `CC <= 5` (Ruff `C901` + Radon Grade A) and Maintainability Index Grade A.
- Static typing: `mypy --strict` with `0` issues across `45` source files.
- Static security: `0` `CRITICAL`/`HIGH` findings (`audit_security_stig_owasp` + `bandit` + `scripts/verificar-secretos.sh` with `0` suppressions).
- Local-only CI: GitHub Actions / cloud CI workflows and `CODEOWNERS` are intentionally `Out of Scope` (`docs/specs/features/mygit-v2-core.spec.md`).
