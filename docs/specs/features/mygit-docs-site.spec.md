# Feature Spec: mygit Static Documentation Site, LLM Index & Cloudflare Pages Deploy (Zensical)

- **Spec-ID:** SPEC-MYGIT-DOCS-SITE
- **Status:** APPROVED
- **Origin:** FORWARD
- **Scope:** `zensical.toml`, `website/docs/`, `website/deployer/`, `wrangler.toml`, `scripts/generate-llms-txt.py`, `scripts/deploy-cloudflare.sh`, `docker-compose.docs.yml`, `Makefile`, `README.md`, `pyproject.toml`, `debian/control`, `.env.example`
- **Updated:** 2026-12-18

## 1. Requirements (EARS)

- **REQ-042** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL configure a Zensical documentation site in `zensical.toml` with `site_url = "https://mygit.sinfallas.org/"`, `docs_dir = "website/docs"`, `site_dir = "site"`, light/dark theme toggle, instant navigation, code copy buttons, and explicit `nav` covering Home, Installation, Quick Start, Why mygit, Configuration, Mirroring, Releases & Worktrees, Command Reference, Exit Codes, Testing & Security, and AI Agent Playbook while keeping `docs/specs/` completely outside `docs_dir`. IF any page declared in `nav` is missing from `website/docs/`, THEN build validation SHALL fail with a non-zero exit code.
- **REQ-043** `[MUST]` (`Event-driven`): WHEN running `scripts/generate-llms-txt.py` (pure Python 3.11+ stdlib reading `zensical.toml` and `website/docs/`), THE SYSTEM SHALL deterministically generate `website/docs/llms.txt` (`<= 4096 bytes`, canonical `https://mygit.sinfallas.org/` URLs) and `website/docs/llms-full.txt` (concatenated public Markdown in `nav` order with zero internal `docs/specs/` content). IF `--check` is passed and either generated file is missing or differs from current Markdown sources, THEN THE SYSTEM SHALL exit with code `1` without mutating files.
- **REQ-044** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL streamline `README.md` (`<= 160` lines) into a concise repository and PyPI overview (value proposition, quick install for PPA/PyPI/source, everyday cheat sheet, minimal AI agent discovery snippet, and absolute `https://mygit.sinfallas.org/` links for full documentation and `/llms.txt`), and SHALL update `Homepage` to `https://mygit.sinfallas.org/` in `pyproject.toml` (plus `Documentation`) and `debian/control`. IF `README.md` contains broken relative links into `website/docs/`, THEN documentation tests SHALL fail.
- **REQ-045** `[MUST]` (`Event-driven`): WHEN running `make docs-build` or `make docs-serve`, THE SYSTEM SHALL execute Zensical inside a non-root ephemeral Docker container defined in `docker-compose.docs.yml` using a SHA-256 digest-pinned `zensical/zensical` image, `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true`, memory/PID limits, `network_mode: none` for `docs-build`, and loopback-only `127.0.0.1:8000:8000` binding for `docs-serve` with zero `.github/workflows/` CI files. IF the offline build produces missing `site/index.html`, `site/_headers`, `site/llms.txt`, `site/llms-full.txt`, or leaks any `docs/specs/` file into `site/`, THEN `make docs-check` SHALL exit non-zero.
- **REQ-046** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL exclude generated `site/` output from Git tracking (`.gitignore`) and Trivy scans (`.trivy.yaml`), and SHALL provide `make docs-clean` to remove `site/` cleanly without affecting source Markdown or QA reports.
- **REQ-047** `[MUST]` (`Unwanted`): IF any Markdown page under `website/docs/` contains a broken internal relative link, references internal `docs/specs/` files, or contains unredacted credential patterns, THEN static documentation unit verification SHALL fail before certification.
- **REQ-048** `[MUST]` (`Event-driven`): WHEN preparing or executing a Cloudflare Pages deployment (`wrangler.toml` with `name = "mygit"` and `pages_build_output_dir = "site"`, Cloudflare `_headers` shipped into `site/_headers` with OWASP security headers plus `text/plain; charset=utf-8` for `/llms.txt` and `/llms-full.txt`, `website/deployer/Dockerfile` pinned by `@sha256` with lockfile-frozen Wrangler install and pre-created `/app/.wrangler`, `scripts/deploy-cloudflare.sh`, `make docs-deploy`, and `.env.example` template), THE SYSTEM SHALL support `--dry-run`, `--preview`, and `--production` modes inside a non-root `read_only: true` Docker container (`cap_drop: ALL`, `no-new-privileges:true`, `tmpfs` `/tmp` and `/app/.wrangler`, `:ro` site mount, tokens passed strictly via env vars). IF the env file has group/world permissions (`mode & 0o077 != 0`) or required `site/` artifacts (`index.html`, `_headers`, `llms.txt`, `llms-full.txt`) are missing, THEN `scripts/deploy-cloudflare.sh` SHALL abort with exit code `2` before invoking Docker or contacting Cloudflare.

## 2. Out of Scope (Anti-YAGNI)

- GitHub Actions workflows or cloud CI/CD pipelines (all builds, QA, and Cloudflare deployments run strictly locally via ephemeral Docker).
- Automated Cloudflare DNS/TLS provisioning, custom domain binding via API, or committing real `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` values (tokens stay strictly in local `0600` `.env.cloudflare` or caller environment).
- Executing a live production Cloudflare Pages upload automatically during QA or commit (deployment only happens when the maintainer explicitly runs `make docs-deploy` / `./scripts/deploy-cloudflare.sh`).
- Multi-language documentation translations (documentation stays strictly in English matching `README.md`, `CHANGELOG.md`, and `.qa-11x.json`).
- Changes to `mygit` runtime CLI behavior, `src/mygit/` Python modules, or PyPI runtime dependencies (`dependencies = []` stays strictly zero).

## 3. Contracts & Behavioral Invariants

- **Single Source of Truth:** Detailed configuration, mirroring, release, worktree, command reference, exit codes, and AI playbook documentation lives exclusively in `website/docs/`; `llms.txt` and `llms-full.txt` are deterministically derived from `zensical.toml` + `website/docs/`; `README.md` remains a concise GitHub/PyPI landing summary with absolute `https://mygit.sinfallas.org/` links.
- **Security & Isolation (Rule Zero & Cloudflare Pages):** Offline build container (`network_mode: none`, non-root `${QA_UID}:${QA_GID}`, `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true`, SHA-256 digest pin); `docs-serve` bound strictly to `127.0.0.1:8000`; `docs/specs/` excluded by directory isolation (`docs_dir = "website/docs"`); `site/_headers` enforces OWASP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Strict-Transport-Security`, `Content-Security-Policy`) without breaking Zensical search/theme; Cloudflare deployer enforces `0600` env-file permissions, read-only container rootfs, writable `tmpfs /app/.wrangler` (`QA-DOCKER-TTY-01`), and read-only `site/` mount.
- **Packaging Parity:** `scripts/publish-pypi.sh --build-only` continues to package `README.md` cleanly with valid external documentation links on PyPI (`mygit-cli`).

## 4. Conformance Matrix

| REQ-ID | Priority | Status | Implementation | Verification Test | Notes |
| :--- | :---: | :---: | :--- | :--- | :--- |
| REQ-042 | MUST | PASS | `zensical.toml:L4` | `tests/unit/test_docs_site.unit.py:L62` | Zensical config, isolated website/docs, light/dark palette & 11 nav pages |
| REQ-043 | MUST | PASS | `scripts/generate-llms-txt.py:L175` | `tests/unit/test_docs_site.unit.py:L99` | Deterministic stdlib llms.txt (<=4096B) & llms-full.txt with --check mode |
| REQ-044 | MUST | PASS | `README.md:L1` | `tests/unit/test_docs_site.unit.py:L137` | Streamlined README (<=160L), canonical URLs & Homepage synced in pyproject.toml/debian/control |
| REQ-045 | MUST | PASS | `docker-compose.docs.yml:L5` | `tests/unit/test_docs_site.unit.py:L159` | Hardened non-root Zensical Docker build (network_mode:none), 127.0.0.1 serve & zero GH Actions |
| REQ-046 | MUST | PASS | `Makefile:L88` | `tests/unit/test_docs_site.unit.py:L186` | site/ excluded in .gitignore & .trivy.yaml with clean make docs-clean target |
| REQ-047 | MUST | PASS | `website/docs/index.md:L1` | `tests/unit/test_docs_site.unit.py:L198` | Static internal Markdown link verification, zero docs/specs or secret leaks |
| REQ-048 | MUST | PASS | `scripts/deploy-cloudflare.sh:L131` | `tests/unit/test_docs_site.unit.py:L222` | Cloudflare Pages wrangler.toml (mygit), OWASP _headers, lockfile Dockerfile & 0600 exit-2 deploy guards |
