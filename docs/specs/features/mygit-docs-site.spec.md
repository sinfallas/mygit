# Feature Spec: mygit Canonical Documentation Consolidation (`docs-11x`)

- **Spec-ID:** SPEC-MYGIT-DOCS-SITE
- **Status:** APPROVED
- **Origin:** FORWARD
- **Scope:** `README.md`, `pyproject.toml`, `debian/control`, `src/mygit/cli_parser.py`, `src/mygit/doctor.py`, `src/mygit/agent_init.py`, `Makefile`, `TESTING.md`, `.env.example`, `.gitignore`, `tests/unit/test_docs_site.unit.py`, `tests/bats/scripts.bats`
- **Updated:** 2026-12-27

## 1. Requirements (EARS)

- **REQ-044** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL streamline `README.md` (`<= 160` lines) into a concise repository and PyPI overview linking to the canonical unified `docs-11x` portal (`https://docs-11x.tecnoconsultores.net/mygit/` EN, `https://docs-11x.tecnoconsultores.net/es/mygit/` ES, `https://docs-11x.tecnoconsultores.net/llms.txt`, `https://docs-11x.tecnoconsultores.net/llms-full.txt`), SHALL set `Homepage` and `Documentation` to `https://docs-11x.tecnoconsultores.net/mygit/` in `pyproject.toml` and `debian/control`, and SHALL emit `docs-11x` canonical URLs in `mygit --help`, `mygit init`, and `mygit agent-init`. IF `README.md` or CLI templates contain deprecated `mygit.sinfallas.org` links, broken relative links into `website/` or `docs/`, or leftover standalone Zensical/Cloudflare Pages artifacts (`website/`, `zensical*.toml`, `wrangler.toml`, `docker-compose.docs.yml`, `scripts/deploy-cloudflare.sh`, `scripts/generate-llms-txt.py`, `scripts/verify-docs-site.py`), THEN static unit verification SHALL fail.

### Retired Standalone Site Requirements (`REQ-042`, `REQ-043`, `REQ-045`–`REQ-049`)

- Retired standalone Zensical build, `llms.txt` generator, and Cloudflare Pages deployer inside `sinfallas/mygit` after consolidating all 11 EN + 11 ES pages into `tecno-consultores/docs-11x` (`https://docs-11x.tecnoconsultores.net/mygit/`) with permanent Cloudflare `301` redirects from `mygit.sinfallas.org`.

## 2. Out of Scope (Anti-YAGNI)

- Duplicating Zensical site configuration, Cloudflare Pages deployment scripts, or Markdown docs copies inside `sinfallas/mygit`.
- Cloud Pages deployment workflows inside `sinfallas/mygit` (documentation hosting and deployment live in `tecno-consultores/docs-11x`).
- External runtime dependencies (`dependencies = []` remains pure Python 3.11+ stdlib).

## 3. Conformance Matrix

| REQ-ID | Priority | Status | Implementation | Verification Test | Notes |
| :--- | :---: | :---: | :--- | :--- | :--- |
| REQ-042 | MUST | RETIRED | `N/A` | `N/A` | Standalone Zensical config retired; consolidated into `tecno-consultores/docs-11x` |
| REQ-043 | MUST | RETIRED | `N/A` | `N/A` | Standalone `llms.txt` generator retired; consolidated into `docs-11x` |
| REQ-044 | MUST | PASS | `README.md:L5` | `tests/unit/test_docs_site.unit.py:L29` | Canonical `docs-11x.tecnoconsultores.net/mygit/` URLs across README, packaging & CLI + standalone site retired |
| REQ-045 | MUST | RETIRED | `N/A` | `N/A` | Standalone `docker-compose.docs.yml` retired; consolidated into `docs-11x` |
| REQ-046 | MUST | RETIRED | `N/A` | `N/A` | Local `site/` build output retired with standalone docs site |
| REQ-047 | MUST | RETIRED | `N/A` | `N/A` | Markdown link/spec checks now enforced in `docs-11x` |
| REQ-048 | MUST | RETIRED | `N/A` | `N/A` | Standalone `mygit` Cloudflare Pages deployer retired (`mygit.sinfallas.org` redirects 301) |
| REQ-049 | MUST | RETIRED | `N/A` | `N/A` | Bilingual EN/ES site parity now enforced in `docs-11x` |
