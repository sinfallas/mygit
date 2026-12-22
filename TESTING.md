# 🛡️ Testing Strategy & Verification Matrix (TESTING.md) — mygit (`v2.5.2`)

- **QA-11X Tier:** `enterprise`
- **Detected Stacks:** `python` (pure Python 3.11+ stdlib)
- **Rule Zero (Local Only):** All linters, type checks, security scanners, and test suites execute locally inside non-root ephemeral Docker containers (`sinfallas/base-python-uv:3.15`, `--rm --restart=no --network none`). No cloud CI / GitHub Actions workflows are used.

## Verification Commands
- `make qa-lint` / `run_ephemeral_qa(stage="lint")`: secret scan, `ruff check`, `ruff format --check` (`src/`, `tests/`), `mypy --strict`, Radon Grade A CC/MI, and `bandit`.
- `make qa-unit` / `run_ephemeral_qa(stage="unit")`: unit suite (`tests/unit/*.unit.py`, including trimodal fixtures in `tests/fixtures/trimodal_fixtures.py`) enforcing `>= 95%` branch coverage with literal `REQ-001`–`REQ-049` traceability (`REQ-003` and standalone site `REQ-042`–`REQ-043`/`REQ-045`–`REQ-049` retired after consolidation into `docs-11x`).
- `make qa-integration` / `run_ephemeral_qa(stage="integration")`: E2E integration suite (`tests/integration/test_e2e_mirror.int.py`) using real local bare Git repositories and a local HTTP server, combined with unit coverage via `--cov-append`.
- `make qa-bats`: shell script and hook suite (`tests/bats/scripts.bats`) executed inside hardened non-root `sinfallas/base-bash-qa`.
- `make qa-mutation`: opt-in mutation testing target (`mutmut`, excluded from `qa-ci`).
- `make qa-live-smoke`: opt-in `@pytest.mark.live` smoke check (`tests/live/sandbox_github.live.py`, requires `MYGIT_LIVE_TEST=1` and optional `MYGIT_GITHUB_TOKEN`, never run offline).
- `./scripts/publish-pypi.sh --build-only`: offline hardened Docker build of `sdist` + `wheel` (`mygit-cli`) with clean wheel install smoke test.
- `make qa-ci`: runs `qa-lint`, `qa-unit`, `qa-integration`, and `qa-bats`.
- `make certify` / `certify_11x_gate`: pre-commit certification gate (`QA-GIT-GATE-01`).
- **Documentation Portal:** Bilingual EN/ES documentation is consolidated and verified in `tecno-consultores/docs-11x` (`https://docs-11x.tecnoconsultores.net/mygit/`).

## Quality Thresholds
- Unit & combined branch coverage: `>= 95%` (`coverage.xml`, `--cov-append`).
- Cyclomatic complexity: `CC <= 5` (Ruff `C901` + Radon Grade A) and Maintainability Index Grade A.
- Static typing: `mypy --strict` with `0` issues across all source files.
- Static security: `0` `CRITICAL`/`HIGH` findings (`audit_security_stig_owasp` + `bandit` + `scripts/verificar-secretos.sh` with `0` suppressions).
- Local-only CI: GitHub Actions / cloud CI workflows and `CODEOWNERS` are intentionally `Out of Scope` (`docs/specs/features/mygit-v2-core.spec.md`).
