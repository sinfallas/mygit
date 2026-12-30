# 🛡️ Testing Strategy & Verification Matrix (TESTING.md) — mygit (`v2.6.0`)

- **QA-11X Tier:** `enterprise` (`QA-11X v3.27.0`)
- **Detected Stacks:** `python, bash-scripts` (pure Python 3.11+ stdlib on POSIX + POSIX/Bash tooling)
- **Rule Zero & PR CI Parity:** All linters, type checks, security scanners, mutation tests, and BATS suites execute inside non-root ephemeral Docker containers (`sinfallas/base-python-uv:3.15` and `sinfallas/base-bash-qa` strictly offline with `--rm --restart=no --network none`, plus `aquasec/trivy:0.76.2` via `./scripts/auditar-infra.sh` / `./scripts/generar-sbom-cyclonedx.sh`, serialized 1 container at a time). Pull requests execute the exact same verification gates via `.github/workflows/qa-11x-pr.yml` (with `.github/CODEOWNERS`).

## Verification Commands
- `make qa-lint` / `run_ephemeral_qa(stage="lint")`: fail-closed `./scripts/verificar-secretos.sh`, `ruff check`, `ruff format --check` (`src/`, `tests/`, `mutmut_gates.py`), `mypy --strict`, Radon Grade A CC/MI (`<= 5` / `>= 20`), and `bandit`.
- `make qa-unit` / `run_ephemeral_qa(stage="unit")`: unit suite (`tests/unit/*.unit.py`, including trimodal fixtures in `tests/fixtures/trimodal_fixtures.py`, real loopback HTTPS TLS SNI, redirect/retry HTTP, all 10 security PoCs, and `mutmut_gates.py` tests) enforcing `>= 95%` branch coverage with literal `REQ-001`–`REQ-060` traceability (`REQ-003` and standalone site `REQ-042`–`REQ-043`/`REQ-045`–`REQ-049` retired).
- `make qa-integration` / `run_ephemeral_qa(stage="integration")`: E2E integration suite (`tests/integration/test_e2e_mirror.int.py`, executed with `--no-cov` so global 95% threshold stays owned by `qa-unit`) testing real local bare Git repositories, local HTTP servers (GitLab -> GitHub and Forgejo org `Link` pagination -> Bitbucket `project_key` + `LocalBareProvider` + `ntfy` Bearer `text/plain` + persistent `--cache-dir`), and `python3 -I -S` stdlib-only isolation.
- `make qa-bats`: `shellcheck -x -S warning`, `shfmt -i 2 -ci -d` across `scripts/*.sh`, `instalar-hooks.sh`, `mygit`, and `debian/preinst`, plus functional & negative BATS tests (`tests/bats/scripts.bats`) enforcing `kcov >= 75%` line coverage inside non-root `sinfallas/base-bash-qa`.
- `make qa-mutation`: **blocking** mutation testing gate (`python3 mutmut_gates.py`, `MSI >= 80%`, `0` timeouts/segfaults/interrupts) across 9 core security & reliability modules (`safety.py`, `safety_staged.py`, `worktree_ops.py`, `http_client.py`, `git_runner.py`, `tokens.py`, `fs_safety.py`, `config_validation.py`, `errors.py`).
- `./scripts/auditar-infra.sh`: static CI/Makefile/Compose anti-loop guards (`QA-CI-ESCAPE-01`, `QA-MAKE-CURDIR-01`, `QA-DOCKER-LOOP-01`) plus ephemeral Trivy IaC & vulnerability scans (`HIGH,CRITICAL=0`).
- `make qa-live-smoke`: opt-in `@pytest.mark.live` smoke check (`tests/live/sandbox_github.live.py`, requires `MYGIT_LIVE_TEST=1`, read-only container with `--memory=512m --pids-limit=128`, never run offline).
- `./scripts/publish-pypi.sh --build-only`: offline hardened Docker build of `sdist` + `wheel` (`mygit-cli`) with isolated `python3 -S` stdlib-only wheel smoke verification.
- `make qa-ci` / `make qa-all`: `qa-ci` runs `qa-lint`, `qa-unit`, `qa-integration`, and `qa-bats`; `qa-all` adds `qa-mutation`.
- `certify_11x_gate` & `validate_calm_architecture`: pre-commit Enterprise certification (`QA-GIT-GATE-01`).
- **Documentation Portal:** Bilingual EN/ES documentation lives in `tecno-consultores/docs-11x` (`https://docs-11x.tecnoconsultores.net/mygit/`).

## Quality Thresholds
- Unit branch coverage: `>= 95%` (`COVERAGE_FILE=/tmp/.coverage`, `coverage.xml`).
- Mutation Score Indicator (blocking `qa-mutation`): `MSI >= 80%` across 9 core modules with `0` timeouts/segfaults.
- Shell script coverage (`qa-bats`): `kcov >= 75%` + `0` ShellCheck warnings + `0` `shfmt -i 2 -ci` diffs.
- Cyclomatic complexity & maintainability: `CC <= 5` (Ruff `C901` + Radon Grade A) and Maintainability Index Grade A (`>= 20`).
- Static typing: `mypy --strict` with `0` issues across `src/` and `mutmut_gates.py`.
- Static security: `0` `CRITICAL`/`HIGH` findings (`audit_security_stig_owasp`, `bandit`, Trivy IaC/FS, and `scripts/verificar-secretos.sh` reporting audited `secret-scan-ignore` counts and enforcing `0600` on local `.env*`).
