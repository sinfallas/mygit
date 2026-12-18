# Testing, Security & License

## Testing Strategy (Local Ephemeral Docker QA)

All linters, static analyzers, security checks, and test suites run locally inside non-root ephemeral offline Docker containers (`--rm --restart=no --network none --cap-drop=ALL --security-opt=no-new-privileges:true`) with zero cloud CI workflows:

- **Lint & SAST (`make qa-lint`):** secret scan, `ruff check`, `ruff format --check`, `mypy --strict`, Radon Grade A cyclomatic complexity (`CC <= 5`) and maintainability index, and `bandit`.
- **Unit Suite (`make qa-unit`):** `pytest` unit suite enforcing `>= 95%` branch coverage (`coverage.xml`).
- **Integration Suite (`make qa-integration`):** end-to-end tests using real local bare Git repositories and a local HTTP stub server.
- **Opt-In Live Smoke (`make qa-live-smoke`):** gated behind `MYGIT_LIVE_TEST=1` against disposable sandbox repositories (never run offline).
- **Packaging Parity (`./scripts/publish-pypi.sh --build-only`):** offline hardened Docker build of `sdist` + `wheel` with a clean wheel install smoke test.
- **Documentation Site (`make docs-build`, `make docs-check`, `make docs-serve`, `make docs-serve-es`):** offline non-root Zensical build (English at `/` and Spanish at `/es/`) with deterministic `llms.txt` / `llms-full.txt` freshness verification and Cloudflare Pages `_headers` validation.

## Security Policy & Controls

### Supported Versions

| Version | Status |
| :--- | :--- |
| `2.4.x` | Supported |
| `2.3.x` / `2.2.x` / `2.0.x` | Maintenance (upgrade to `2.4.x`) |
| `1.4.x` | Legacy archive (tag `v1.4`) |

### Active Security Controls

- **Credential Hygiene:** API tokens resolve via `token_env -> token_file (0600) -> token_cmd` (argument list, no shell, `10s` timeout), never stored in `.git/config` and always redacted (including Base64 Basic auth credentials) from `stdout`, `stderr`, and JSON outputs.
- **Transport & Permissions:** `config.toml` and `token_file` enforce `0600`; REST APIs, PyPI upgrade checks, and `[notifications]` require `https://` unless `allow_insecure_http = true` is explicitly configured; Git uses SSH with `BatchMode=yes` in non-interactive runs.
- **Guardrails:** Pre-commit secret and size scanning, worktree path-traversal and secret-glob blocking, `MYGIT_READ_ONLY=1` read-only enforcement, fast-forward safe mirroring (`DIVERGED` + `protected_branches`), and zero shell invocation (`subprocess.run` argument lists only).

### Reporting Vulnerabilities

Please report security issues privately to the maintainer (`@sinfallas`) prior to public disclosure. See [SECURITY.md](https://github.com/sinfallas/mygit/blob/master/SECURITY.md) and [CHANGELOG.md](https://github.com/sinfallas/mygit/blob/master/CHANGELOG.md) on GitHub.

## License

`mygit` is licensed under the **GNU General Public License v2.0 only (`GPL-2.0-only`)**. See [LICENSE](https://github.com/sinfallas/mygit/blob/master/LICENSE).
