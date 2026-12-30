# Changelog

All notable changes to **mygit** are documented in this file (Keep a Changelog / SemVer).

## [Unreleased]

## [2.6.1] - 2026-12-30

### Security
- **Convergence Round 1 Hardening (`REQ-002`, `REQ-008`, `REQ-023`, `REQ-050`, `REQ-052`, `REQ-055`, `REQ-056`, `REQ-059`):**
  - Blocked SSRF/cloud-metadata bypasses via RFC 6052 NAT64 (`64:ff9b::/96`), RFC 2765 IPv4-translated (`::ffff:0:0:0/96`), multicast, reserved, and unspecified IPs in `http_client.py`, handled out-of-range/non-numeric URL ports fail-closed (`AuthNetworkError`), and redacted secrets BEFORE truncation slicing in `http_client.py` (`[:200]`), `tokens.py` (`[:160]`), and `upgrade.py` (`[:200]`).
  - Eliminated fail-open `bool()` API coercions (`SEC-12`) across `GitHubProvider`, `ForgejoProvider`, `BitbucketProvider`, and `GitLabProvider` via fail-closed `parse_api_bool` (defaulting missing/null `private`/`is_private` to `True`) and strict JSON object/list/name guards across all response paths; blocked symlink roots across all `LocalBareProvider` operations (`check_auth`, `list_repos`, `get_repo`, `create_repo`) and hardened all `O_NOFOLLOW` readers with `O_NONBLOCK` against FIFO hangs (`fs_safety.py`, `worktree_ops.py`, `ai_views.py`, `safety.py`, `release.py`).
  - Wired `configured_token_envs(config)` into CLI subprocess environment stripping (`scoped_extra_strip_env` in `fs_safety.py`, inherited across worker threads and hooks); enforced `0600` mode checks on `token_file` and `config.toml` BEFORE reading/decoding bytes (`O_NOFOLLOW | O_NONBLOCK`) and handled non-UTF-8 files as `ConfigError` (`exit 2`).
  - Hardened `safety_staged.py` with `--literal-pathspecs` so glob metacharacters in staged filenames cannot bypass `symlink_escape` checks, and skipped staged Git submodules (`mode 160000`) cleanly.

### Fixed
- **Read-Only Release Planning, Push Isolation, Worktrees, Mirror Audit, Packaging & Cleanup (`REQ-004`, `REQ-006`, `REQ-009`, `REQ-017`, `REQ-029`, `REQ-036`, `REQ-053`):**
  - Switched `release plan` and `--dry-run` `release start`/`tag` remote ref checks to read-only `git ls-remote --heads --tags` (`0` `.git/` writes under `MYGIT_READ_ONLY=1` or `--dry-run`).
  - Isolated per-remote push timeouts (`MyGitError`) in `remotes.py` so multi-remote pushes continue remaining remotes, persist failed remotes for `--retry-failed`, and return `ExitCode.PARTIAL_FAILURE` (`5`).
  - Fixed `up --dry-run` remote ordering to prefer `origin`, resolved relative worktree paths consistently from subdirectories (`daily.py`), pre-validated `copy_files` before creating branches/worktrees (`cli_daily_handlers.py`), checked `git status` exit codes and unborn branch names in `context.py`, and flagged private-source to public-target mismatches in `mirror status` as `ERROR` (`visibility_mismatch`).
  - Fixed Ubuntu Launchpad PPA `dh_auto_test` build dependencies (`git`, `openssl` `<!nocheck>`) and `override_dh_auto_test` (`{dir}/tests/unit`) in `debian/control` & `debian/rules`, switched `debian/preinst` to Debian-standard `${DPKG_ROOT:-}/usr/bin/mygit.sh`, fixed `scripts/limpieza.sh` container working-dir matching so sibling repositories (`mygit-lab`) are never touched, fixed `bin`/`obj` cleanup order and Alpine virtualenv pruning, and upgraded `.github/workflows/qa-11x-pr.yml` FINOS CALM referential & governance validation.
  - **Convergence Round 3 Reliability & Portability (`REQ-004`, `REQ-008`, `REQ-014`, `REQ-015`, `REQ-020`, `REQ-025`, `REQ-027`, `REQ-029`, `REQ-033`, `REQ-034`, `REQ-035`, `REQ-056`, `L14`):**
    - Forced `LC_ALL=C` and `errors="replace"` in `git_runner.py`, preserved remote paths containing spaces in `list_remotes`, handled bare worktree entries in `worktree_ops.py`, enforced `ensure_writable` in `run_up_single`, scanned `DU`/`UD` merge-conflict files in `safety.py`, and validated falsy TOML sections, URL hosts/ports, unstripped namespaces, and `[release]` identifiers fail-closed.
    - Hardened `timer.py` (`$` -> `$$`, `;` quoting, `MYGIT_CONFIG`/resolved `--config`), `agent_init.py` (`expanduser()`, non-UTF-8 `ConfigError`, dangling start-marker guard), `gitlab.py` (strict monotonic `X-Next-Page` & 404-only group fallback), `ai_views.py` (`diff.noprefix=false`, `diff.mnemonicPrefix=false`, `--no-renames`, `--` after `--base`), `status_views.py` (timeout isolation & parallel repo probing), `cli.py` (JSON wrapping of `OSError`/`ValueError` & full subcommand labels), `release.py` (safe `shlex.split`), `workspace.py` (dangling symlink rejection), and `mirror_audit.py` (generic-ssh pipeline filters).
    - Aligned `lefthook.yml` & `instalar-hooks.sh` (multi-scope comma commits, `-S warning`, `--` separator, `make qa-unit`, Docker cgroup limits), added BSD/macOS `stat -f '%Lp'` fallbacks in `scripts/publish-pypi.sh` & `scripts/limpieza.sh`, removed argv token expansion in `Makefile` `qa-live-smoke`, ignored default `sbom.cyclonedx.json*` in `.gitignore`, expanded `.agents/boundaries.json`, fixed `debian/changelog` & `TESTING.md` metadata, and added seeded L14 property-based invariant tests.
  - **Convergence Round 4 Verifier Fixes (`REQ-004`, `REQ-008`, `REQ-050`, `REQ-053`, `REQ-054`, `REQ-056`):**
    - Preserved IPv6 loopback (`::1`) and dual-stack `localhost` opt-in in `http_client.py` (`addr.is_reserved and not addr.is_loopback`) while keeping NAT64 (`64:ff9b::/96`), IPv4-translated (`::ffff:0:0:0/96`), and unspecified (`::`) unconditionally blocked.
    - Fixed pure-stdlib workflow CALM snippet dedenting in `tests/unit/test_convergence_r1.unit.py` for PyYAML-free Ubuntu Launchpad PPA builds, enforced strict ASCII monotonic `X-Next-Page` and non-bool integer namespace ID validation in `gitlab.py`, propagated `timeout_sec` and `MyGitError` isolation into `is_git_repo`, `status_views.py`, `daily_refresh.py`, `release.py`, `release_notes.py`, `context.py`, `daily.py`, `remotes.py`, and `mirror.py`, and passed `--root="${DPKG_ROOT}"` to `dpkg -S` in `debian/preinst`.
    - Upgraded Thin-Repo QA-11X governance and schemas to `v3.30.1` (`AGENTS.md`, `.agents/schemas/{convergence-state,curia-decision,curia-verdict}.v1.schema.json`).

## [2.6.0] - 2026-12-27

### Security
- **Pre-Commit, Staged Index & Symlink Hardening (`REQ-051`, `REQ-055`):**
  - Added `-uall` to `git status --porcelain=v1 -z` in `safety.py` so secrets inside nested untracked directories are always discovered.
  - Extracted `src/mygit/safety_staged.py` to scan actual Git index blobs via `git ls-files -s` + `git cat-file` under `--staged` (preventing clean working-tree copies from masking staged secrets or oversized blobs).
  - Differentiated symlink policies: `safety.py` allows safe in-repo relative symlinks (still validating secret globs and target content/size) while blocking escaping symlinks (`symlink_escape`) and sensitive targets; `worktree_ops.py` rejects ALL symlinks before `.resolve()` with `O_NOFOLLOW` reads and atomic temp-file writes.
- **Trust-Tiered Git Runner & Expanded Secret Stripping (`REQ-052`):**
  - Unconditionally inject `core.sshCommand` in both TTY and non-TTY modes; apply `core.hooksPath=/dev/null` on untrusted/read-only/mirror/clone operations while permitting local developer hooks (`allow_repo_hooks=True`) on local user mutations (`up`, `sup`, `push`, `release tag`).
  - Expanded `strip_sensitive_env()` (`FORGEJO_TOKEN`, `GITEA_TOKEN`, `CODEBERG_TOKEN`, `BITBUCKET_TOKEN`, `BITBUCKET_APP_PASSWORD`, `NPM_TOKEN`, `AWS_SECRET_ACCESS_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`) and applied it to `doctor`, `release`, `timer`, `tokens`, and `git_runner`; updated `npm_` redaction/detection to 20+ chars and added dict-key & tuple redaction in `errors.py`.
- **Self-Hosted Anti-SSRF Opt-In & Same-Origin Redirects (`REQ-050`, `REQ-060`):**
  - Added explicit `allow_private_network = false` opt-in on `[providers.*]` and `[notifications]` permitting RFC1918/CGNAT/ULA/loopback while unconditionally blocking cloud metadata endpoints (`169.254.0.0/16`, `100.100.100.200/32`, `fd00:ec2::254/128`).
  - Added bounded same-origin HTTP redirect handling (`<= 3` hops, DNS/SSRF re-validated per hop), guaranteed TCP socket closure on TLS `wrap_socket()` errors in `_PinnedHTTPSConnection.connect()`, and `text/plain` payload support in `http_client.py`.
- **Fail-Closed Config Schema (`REQ-056`):**
  - Reject unknown top-level and section keys (`validate_allowed_keys`), non-string values (`as_strict_str`), out-of-range `defaults.workers`, traversal in namespaces/`rename` targets, duplicate `mirrors.targets`, and broken `config.toml` symlinks (`exit 2`).

### Fixed
- **CLI, Diagnostics & Views (`REQ-056`, `REQ-057`, `REQ-060`):**
  - Preserved `ExitCode` (`5`) on CLI `timer install` / `timer remove`, made `timer remove` idempotent (`exit 0`, `status="absent"`) when no unit files exist, and required an absolute `ExecStart` binary path in `timer.py`.
  - Enabled `mygit doctor` and `mygit init --force` to diagnose/repair malformed or `0644` `config.toml` instead of aborting during pre-load.
  - Fixed deleted-file (`+++ /dev/null`) hunk attribution in `diff-summary` (`-c core.quotePath=false` + `O_NOFOLLOW` untracked reads) and failed closed with `ConfigError` (`exit 2`) on nonexistent `--base`/`--since`/`--from`/`--to` refs or leading `-`.
  - Resolved enclosing repositories from subdirectories on single-repo commands (`require_git_repo_root`), resolved real `--git-dir` in linked worktrees (`unlock`, `context`), and strictly bounded `context` JSON to `<= 4096 B`.
  - Propagated `defaults.git_timeout_sec` across all Git commands, checked `ensure_writable` in `mygit upgrade` before outbound PyPI requests, added 1h negative caching and `config.safety.read_only` awareness to `update_notice.py`, preserved file mode via `O_NOFOLLOW` in `agent-init --write`, respected `XDG_CACHE_HOME` and unattempted failed remotes in `remotes.py` (with `origin` preferred for `-u`), avoided `chmod 0700` on pre-existing parent directories (`ensure_private_dir`), fixed `NO_COLOR=""` handling, added Bitbucket SSH success detection in `doctor`, and surfaced errors in `status-all` and single-repo `up` human output.
- **Providers & Release Notes (`REQ-058`, `REQ-059`):**
  - Added `/orgs/{org}/repos` discovery in `GitHubProvider` and `ForgejoProvider` when `namespace` differs from authenticated login, RFC 5988 `Link` & `X-Total-Count` pagination in `ForgejoProvider`, optional `project_key` and `.strip("-.")` slug parity in `BitbucketProvider`, `--no-private` on `workspace clone`, and symlink/flag-prefix guards in `LocalBareProvider`.
  - Added `Security` (`security:`) and `Documentation` (`docs:`) sections plus `build`/`ci`/`test`/`style`/`revert` mapping in `release notes`, `O_NOFOLLOW` on `release tag --notes-file`, and human-readable `text/plain` `ntfy` payloads with optional `verify_tls` and redacted Bearer `token_env`.
  - Constructed synthetic secret test fixtures dynamically in `tests/unit/test_phase2_reliability.unit.py` and passed `--no-cov` to `make qa-integration`.

### Changed
- **Packaging, POSIX Scope & QA-11X v3.27 Enterprise (`REQ-053`, `REQ-054`):**
  - Declared official POSIX platform support (`Linux & macOS`; Windows via WSL2) in `pyproject.toml` and `README.md`, added `python3-pytest` to `debian/control`, and aligned `pyproject.toml` to `requires = ["setuptools>=68.0"]` + `license = { text = "GPL-2.0-only" }` for Ubuntu 24.04 PPA compatibility (migration plan documented in `docs/adr/0001-record-architecture-decisions.md`).
  - Upgraded QA-11X governance to `v3.27.0`, expanded blocking `mutmut` mutation testing (`MSI >= 80%`) to 9 core modules, refactored/linted/tested `mutmut_gates.py`, enforced `shellcheck -x`, `shfmt -i 2 -ci -d`, and `kcov >= 75%` in `make qa-bats`, reinforced `.github/workflows/qa-11x-pr.yml` (Trivy + CALM + deduplicated secrets), fixed `SC1007` in `./mygit`, hardened `instalar-hooks.sh` and `scripts/publish-pypi.sh`, renumbered `v252-enterprise-and-ola0-hardening.spec.md` to `REQ-050..REQ-060`, and expanded internal Python layer rules in `.agents/boundaries.json`.

## [2.5.2] - 2026-12-22

### Security
- **Enterprise Promotion & Ola 0 Hardening (`SEG-01`, `SEG-19`, `SEG-20`, `ARQ-06`, `QA-09`, `QA-11`)**:
  - Eliminated SSRF/DNS-rebinding TOCTOU in `src/mygit/http_client.py` with pre-DNS resolution, IPv4-mapped IPv6 unwrapping (`not ip.is_global`), and IP-pinned HTTP(S) connections preserving TLS SNI.
  - Hardened `src/mygit/safety.py` and `src/mygit/worktree_ops.py` with `O_NOFOLLOW` + regular-file verification, `npm_` token detection, and full content scanning on worktree `copy_files`; neutralized malicious repo `.git/config` hooks and `core.sshCommand` via `GIT_CONFIG_*` injection in `src/mygit/git_runner.py`.
  - Promoted `.qa-11x.json` to `enterprise`, added FINOS CALM (`architecture/mygit.calm.json`), `.agents/boundaries.json`, `.github/CODEOWNERS`, `.github/workflows/qa-11x-pr.yml`, blocking `mutmut_gates.py` (`MSI >= 80%`), `kcov` on `qa-bats`, `COVERAGE_FILE=/tmp/.coverage`, `.env*` `0600` check in `scripts/verificar-secretos.sh`, removed dead web scripts (`scripts/audit-edge.sh`, `scripts/auditar-pagespeed.sh`) and duplicated `.agents/scripts/` (Thin-Repo), and added Ola 0 unit/BATS tests + EARS spec `docs/specs/features/v252-enterprise-and-ola0-hardening.spec.md`.

### Changed
- Migrated `pyproject.toml` license metadata to PEP 639 SPDX expression (`license = "GPL-2.0-only"`, `license-files = ["LICENSE", "COPYING", "AUTHORS"]`, `setuptools>=77.0`) and removed the deprecated license classifier.

## [2.5.1] - 2026-12-20

### Fixed
- Surfaced per-repository failure summaries (`<cmd>: <CODE> (ok=<n>, failed=<n>, skipped=<n>)`), collapsed redacted error lines (including nested `push_failed` remote errors), and actionable `Hint:` lines in human output for batch commands (`refresh-all`, `unlock-all`, `up-all`, `sup-all`), while keeping `--quiet-ok` compact on `OK` and preserving full details on failure and JSON v1.0 compatibility (`REQ-004`).
- Added an upstream and detached-`HEAD` pre-check in `run_refresh_single` before `git pull --rebase --autostash` so repositories without tracking abort cleanly without touching the working tree or triggering `autostash`, returning actionable hints (`git branch --set-upstream-to=...` when a remote-tracking branch exists or `origin/HEAD` guidance otherwise) and propagating `MyGitError.hint` inside batch `entries` (`REQ-004`).

### Changed
- Consolidated bilingual EN/ES web documentation into the unified `docs-11x` portal (`https://docs-11x.tecnoconsultores.net/mygit/` and `https://docs-11x.tecnoconsultores.net/es/mygit/`, with Cloudflare `301` redirects from `mygit.sinfallas.org`).
- Updated canonical documentation and `/llms.txt` links across `README.md`, `pyproject.toml`, `debian/control`, `mygit --help`, `mygit init` (`config.toml` template), and `mygit agent-init` (`REQ-044`).

### Removed
- Retired standalone Zensical/Cloudflare Pages documentation build and deployer files (`website/`, `zensical.toml`, `zensical.es.toml`, `wrangler.toml`, `docker-compose.docs.yml`, `scripts/generate-llms-txt.py`, `scripts/deploy-cloudflare.sh`, `scripts/verify-docs-site.py`, `Makefile` `docs-*` targets, and Cloudflare placeholders in `.env.example`; retired `REQ-042`, `REQ-043`, `REQ-045`–`REQ-049`).

## [2.5.0] - 2026-12-19

### Added
- **Hardened QA & testing coverage (`tests/bats/`, `tests/fixtures/`, `scripts/verify-docs-site.py`):**
  - Added BATS shell/hook test suite (`tests/bats/scripts.bats`, `make qa-bats`), trimodal Virgin/Nominal/Degraded fixtures (`tests/fixtures/trimodal_fixtures.py`), opt-in `make qa-mutation`, and combined unit + integration branch coverage (`--cov-append`, `98.21%`).
  - Added rendered EN/ES HTML, a11y, `x-default`, CSP (`object-src 'none'`), and headless Chromium verification script (`scripts/verify-docs-site.py`, `make docs-a11y`).
- **Zensical static documentation site, LLM index & Cloudflare Pages deployer (`REQ-042`–`REQ-049`):**
  - Added `zensical.toml` (`site_url = "https://mygit.sinfallas.org/"`, `docs_dir = "website/docs"`, isolated from `docs/specs/`) with 11 English documentation pages covering Installation, Quick Start, Why `mygit`, Declarative Configuration, Multi-Forge Mirroring, SemVer Releases & Worktrees, Command Reference, Semantic Exit Codes, Testing & Security, and the AI Coding Agent Playbook.
  - Added Spanish (`/es/`) bilingual documentation (`zensical.es.toml`, 11 translated pages in `website/docs-es/`, byte-identical WCAG/zero-CLS `stylesheets/extra.css`, `[[project.extra.alternate]]` canonical URLs, per-page header language switcher in `website/overrides/partials/alternate.html`, `hreflang="x-default"` in `website/overrides/main.html`, dual sitemaps in `robots.txt`, `/es/assets/*` immutable caching in `_headers`, offline `docs-build-es` / loopback `docs-serve-es` Docker services, and automated 1:1 parity + deploy verification while keeping `llms.txt`/`llms-full.txt` strictly English at `/`).
  - Added pure-stdlib `scripts/generate-llms-txt.py` (with `--check` drift detection) generating deterministic `website/docs/llms.txt` (`<= 4096` bytes) and `website/docs/llms-full.txt` in `nav` order.
  - Added hardened non-root Docker build & loopback preview in `docker-compose.docs.yml` (digest-pinned `zensical/zensical`, `network_mode: none` offline build, `127.0.0.1:8000` preview) and `Makefile` targets (`docs-llms`, `docs-build`, `docs-serve`, `docs-check`, `docs-deploy`, `docs-clean`) with zero GitHub Actions workflows.
  - Added Cloudflare Pages artifacts (`wrangler.toml` targeting project `mygit`, OWASP security headers & UTF-8 `llms*.txt` headers in `website/docs/_headers`), lockfile-frozen non-root `website/deployer/Dockerfile`, and `scripts/deploy-cloudflare.sh` (`--dry-run`, `--preview`, `--production`, `--build-image`, `0600` `.env.cloudflare` permission enforcement).
  - Tuned Zensical docs for `100/100/100/100` PageSpeed Insights (Mobile & Desktop): disabled external webfont swaps (`font = false` + zero-CLS system font stack), added WCAG AA/AAA link contrast tokens (`website/docs/stylesheets/extra.css`), disabled empty code-line anchors (`anchor_linenums = false`), added static `website/overrides/partials/source.html` eliminating rate-limited `api.github.com` client fetches, and allowed Cloudflare Web Analytics beacon in `_headers` CSP.

### Changed
- Expanded both English (`website/docs/guides/configuration.md`) and Spanish (`website/docs-es/guides/configuration.md`) configuration documentation with complete section-by-section tables (types, defaults, validation constraints, and behavior) for `[defaults]`, `[safety]`, `[worktree]`, `[release]`, `[notifications]`, `[providers.*]`, `[[mirrors]]`, and all environment variables, including minimal `0600` setup instructions for tuning `git_timeout_sec` on repositories with long `pre-push` hooks, and aligned CLI flags and timeout guidance across Quick Start, Mirroring, Releases & Worktrees, Command Reference, Exit Codes, and AI Agent Playbook.
- Streamlined `README.md` (`<= 160` lines) with canonical bilingual `https://mygit.sinfallas.org/` (English) and `https://mygit.sinfallas.org/es/` (Spanish) documentation links for GitHub and PyPI, updated `Homepage` to `https://mygit.sinfallas.org/` in `pyproject.toml` (plus `Documentation`) and `debian/control`, and added documentation links in `mygit --help`, `mygit init` (`config.toml` template), and `mygit agent-init` (`/llms.txt`).
- Documented `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` placeholders in `.env.example`, and excluded `site/` in `.gitignore` and `.trivy.yaml`.
- Hardened infrastructure scripts (`scripts/verificar-secretos.sh`, `scripts/auditar-infra.sh`, `scripts/generar-sbom-cyclonedx.sh`, `scripts/limpieza.sh`, `scripts/deploy-cloudflare.sh`, `scripts/publish-pypi.sh`), `docker-compose.qa.yml` (`read_only: true` + `tmpfs`), `lefthook.yml`, `pyproject.toml`, and Debian packaging (`debian/clean`, `debian/rules`, `debian/preinst`, `debian/copyright`).

### Security
- Extracted `src/mygit/http_client.py` enforcing same-origin pagination, response/page caps (`16 MiB` / `200` pages), and link-local metadata SSRF blocking (`169.254.0.0/16`, `fd00:ec2::254`, `metadata.google.internal`, `metadata.goog`, `instance-data`).
- Extracted `src/mygit/config_validation.py` enforcing strict TOML types (no fail-open `bool()`), slug/path/identifier validation, and `safe_repo_child_path`.
- Hardened `git_runner.py` (`validate_git_url` blocking `-`, `<helper>::`, `file://`, and control chars; `protocol.ext.allow=never`; `core.fsmonitor=false`; `--` separators) and `mirror.py` / `providers/{gitlab,forgejo}.py` to fail closed (`ExitCode.GUARDRAIL_BLOCKED = 6`) on private-to-public mirrors, missing GitLab `namespace_id`, or Forgejo org `404`.
- Hardened `fs_safety.py`, `config.py`, `tokens.py`, `worktree_ops.py`, `safety.py`, `errors.py`, and `reporting.py` with `O_NOFOLLOW`, atomic `0600` writes, `flock` cache locking, symlink-safe secret-glob checks, fail-closed `unreadable_file`, and expanded recursive secret redaction.

### Fixed
- Terminated timed-out Git subprocess groups via `Popen(..., start_new_session=True)` + `os.killpg`, stripped sensitive environment variables from subprocesses, propagated `timeout_sec`, and returned `ExitCode.PARTIAL_FAILURE = 5` from `timer_install` / `timer_remove` on `systemctl` failures (with systemd escaping and `--`).
- Extracted `src/mygit/cli_daily_handlers.py` and fixed `status_views.py` error handling, `remotes.py` / `cli.py` config loading, and `website/overrides/{main,partials/alternate}.html` (`x-default`, a11y).

## [2.4.0] - 2026-12-17

### Added
- **Human-first ergonomics with zero AI token/latency overhead (`REQ-039`, `REQ-040`):**
  - Concise human-readable output formatters for `mygit status-all`, `mygit diff-summary`, and `mygit context` when invoked without `--json` (listing dirty/scanned repositories with branch/ahead/behind badges, touched files with `+ins/-del`, and context summaries while leaving `--json` payloads unchanged).
  - Grouped `--help` output separating common human options from `AI / Automation options`.
  - Short `mygit rel` alias for `mygit release` (without duplicating entries in `capabilities`) and opt-in `mygit release tag --push` to push the release branch (`-u`) and tag in one step while keeping default `release tag` strictly local.
- **Safe PyPI update notifications & `mygit upgrade` (`REQ-041`):**
  - Added `mygit upgrade [--check] [--yes] [--json]` detecting installation method (`uv-tool`, `pipx`, `pip`, `deb-apt`, `source`), querying PyPI over HTTPS, executing argument-list upgrades only for PyPI-managed installs after confirmation (honoring `MYGIT_READ_ONLY=1` with exit `6`), and refusing to mutate `.deb`/`apt` or source checkouts while printing exact manual upgrade instructions.
  - Added a passive 24-hour cached (`~/.cache/mygit/update-check.json`, `0600`) single-line `stderr` update notice strictly for interactive human TTYs without `--json` (`0` HTTP calls and `0` extra bytes for AI agents, `--json`, `CI`, `MYGIT_READ_ONLY=1`, or `MYGIT_NO_UPDATE_CHECK=1`).

## [2.3.0] - 2026-12-17

### Added
- **SemVer release workflow (`REQ-036`, `REQ-037`):**
  - `mygit release plan <type> [--step N] [--no-fetch] [--json]`: read-only collision-free SemVer calculation (`major|minor|patch|feat|fix|hotfix|rls`) scanning `refs/tags`, `refs/heads`, and `refs/remotes` to skip reserved versions (starting cleanly from `v0.0.0` on repositories with zero tags) and warning when the latest tag is not an ancestor of `HEAD`.
  - `mygit release start <type> [--step N] [--worktree] [--no-fetch] [--dry-run] [--json]`: creates `release/`, `bugfix/`, or `hotfix/` SemVer branches (optionally in an isolated worktree via `--worktree`) and persists `branch.<name>.mygit-release-{base,type}` metadata while honoring `MYGIT_READ_ONLY=1`.
  - `mygit release notes [--from TAG] [--to HEAD] [--max-bytes 4096] [--json]`: read-only Conventional Commits grouping (`Breaking Changes`, `Features`, `Fixes`, `Performance`, `Refactor`, `Chores`) excluding merge commits under a strict JSON byte budget.
  - `mygit release tag [--no-edit] [--notes-file PATH] [--sign] [--dry-run] [--no-fetch] [--json]`: creates annotated (`-a`) or GPG-signed (`-s`) release tags with `--cleanup=verbatim` from the highest strictly lower SemVer tag (or repository root), blocks interactive `GIT_EDITOR` in non-TTY environments without `--no-edit`/`--notes-file` (exit code `6`, argument-list execution without shell `eval`), and never auto-pushes.
  - Configurable `[release]` section in `config.toml` (`base_branches`, `remote`, `tag_prefix`).
- **Diagnostics (`REQ-038`):**
  - Added a read-only `ssh-agent` diagnostic check (`SSH_AUTH_SOCK` + `ssh-add -l` with `5s` timeout) to `mygit doctor` reporting `PASS` with loaded key count or `SKIPPED` without modifying agent state or touching private keys.
- **Token-Efficiency Optimizations (`REQ-016`, `REQ-019`, `REQ-020`, `REQ-021`, `REQ-029`, `REQ-037`):**
  - Deduplicated redundant `data.exit_code` from minified `--json` envelopes (retained in `--pretty`).
  - Hoisted `global_flags` in `mygit capabilities --json` and added `--command <prefix>` filtering (cutting scoped discovery payloads by ~77%).
  - Added `--stat-only` and `--max-hunks N` (default `5`, 80-char header cap) to `mygit diff-summary`, expanded ignored lockfile/snapshot globs (`bun.lock`, `Pipfile.lock`, `flake.lock`, `pubspec.lock`, `packages.lock.json`, `*.snap`, `coverage.xml`), omitted empty `hunks` arrays, and capped `log-compact` lines at 140 chars.
  - Made `mygit release notes --json` omit duplicate Markdown by default (`--include-markdown` opt-in, ~40–50% smaller), omitted empty `warnings`/`skipped_reserved` lists, returned `notes_bytes` instead of echoing full changelogs on `release tag`, and added `--quiet-ok` to `release start` and `release tag`.
  - Shortened `head` commit hashes to 7 chars in `mygit wt list --json` and refreshed the `mygit agent-init` snippet.

## [2.2.0] - 2026-12-17

### Added
- **Multi-forge connectors (Milestone 2 graduated):**
  - `ForgejoProvider` (`type = "forgejo"`) covering Codeberg, Forgejo, and self-hosted Gitea REST v1 APIs with pagination, org/user repo creation, and secret redaction (`REQ-031`).
  - `BitbucketProvider` (`type = "bitbucket"`) for Bitbucket Cloud REST 2.0 supporting Bearer or Basic (`auth_username` + token) auth, `next` pagination, workspace slug normalization, and dual-secret redaction (`REQ-032`).
  - `LocalBareProvider` (`type = "local"`, `path = "..."`) for cold local/NAS bare Git mirror backups without network/API calls (`REQ-028`).
  - Single-repository `--repo <name>` mirroring on `generic-ssh` sources without requiring REST API listing (`REQ-027`).
- **Parallelism & workspace bootstrap:**
  - Concurrent `--workers N` execution for `mygit status-all` and `mygit refresh-all` preserving deterministic sorted output (`REQ-026`).
  - `mygit workspace clone <provider> [--dir PATH] [--include GLOB] [--exclude GLOB] [--workers N] [--dry-run] [--quiet-ok]` for bulk local cloning from any API provider (`REQ-034`).
- **AI agent & worktree ergonomics:**
  - Enriched `mygit wt list --json` returning `dirty`, `ahead`, `behind`, and `counts` per worktree, plus opt-in worktree file seeding via `wt create --copy-file PATH` and `[worktree] copy_files` with path-traversal and `[safety]` secret-glob protection (`REQ-029`).
  - `mygit agent-init [--format agents-md|claude|cursor] [--write PATH] [--check]` generating or idempotently updating compact AI agent instruction blocks (`REQ-033`).
- **Notifications & periodic automation (Milestone 3 graduated):**
  - `[notifications]` support (`heartbeat_url`, `failure_url`, `webhook_url`, `ntfy_url`, `on_failure_only`) dispatching non-fatal bounded HTTPS notifications after `mirror sync` (`REQ-030`).
  - `mygit timer install|status|remove` managing non-root Linux `systemd --user` timers for scheduled `mirror sync` without a resident daemon (`REQ-035`).

## [2.0.1] - 2026-12-17

### Added
- Published on PyPI as [`mygit-cli`](https://pypi.org/project/mygit-cli/) (installing the `mygit` CLI with zero external runtime dependencies).
- Hardened local Docker PyPI build/publish workflow (`scripts/publish-pypi.sh` with offline wheel smoke test and `0600`-enforced `.env.publish`/`.env` token loading) and `.env.example` template.
- Updated `README.md` with Ubuntu 24.04/26.04 Launchpad PPA, PyPI (`pipx`/`uv`/`uvx`/`pip`), and AI coding agent integration instructions.

## [2.0.0] - 2026-12-17

### Added
- Complete rewrite to **mygit v2.0.0** in pure Python 3.11+ stdlib (`dependencies = []`, standard `pyproject.toml` console entry point `mygit = "mygit.cli:main"`, plus direct executable root launcher `./mygit`), with all CLI output, documentation, and governance in English.
- Declarative `~/.config/mygit/config.toml` configuration enforcing `0600` permissions, direction-agnostic provider profiles (`github`, `gitlab` cloud/self-hosted with groups and subgroups, `generic-ssh`), layered token resolution (`token_env` -> `0600` `token_file` -> no-shell `token_cmd`), and `[[mirrors]]` pipelines with optional `force_push` and `rename` maps.
- Lock-free mirroring engine (`mygit mirror status` read-only drift audit and `mygit mirror sync` with isolated per-run temporary bare directories by default, opt-in `--cache-dir`, fast-forward safe default push reporting `DIVERGED` unless `--force`/`force_push` with protected-branch guards, automatic missing repository creation preserving visibility, bounded exponential backoff on HTTP `429`/`502`/`503`/`504`, direct GitLab `/namespaces/<encoded>` lookup, deterministic GitLab target slug normalization, clean `refs/heads/*` + `refs/tags/*` refspecs excluding `refs/pull/*` and `refs/merge-requests/*`, fault isolation, and opt-in `--prune`).
- Multi-remote `mygit push` defaulting to current branch (`HEAD` with `-u` when upstream is missing, `--all-branches` opt-in) with persistent failed-remote tracking and `--retry-failed`, `up`/`sup --staged` to commit only staged changes without `git add -A`, plus `mygit remotes sync`, `mygit init`, and `mygit doctor`.
- Token-efficient AI agent capabilities: universal minified `--json` envelope (`--pretty` optional), `--quiet-ok` Pass-Quiet/Fail-Verbose mode, `mygit diff-summary` (hunk headers + untracked files excluding lockfiles/binaries with strict byte cap), `mygit log-compact`, read-only `mygit status-all [--only-dirty]`, enriched `mygit context --recent --with-diff-stat` (`<= 4 KB`), `mygit capabilities`, `[safety]` pre-commit secret/oversized-file guardrails, `MYGIT_READ_ONLY=1`, protected-branch guards, non-TTY fail-fast (`GIT_TERMINAL_PROMPT=0`, SSH `BatchMode=yes`), and enhanced parallel worktrees (`wt create`, `wt clean --merged`).
- Modernized Debian packaging (`debian/` for `debhelper-compat (= 13)`, `pybuild`, Ubuntu 24.04+, and GPL-2 license alignment).
- Local-only QA-11X `standard` governance running in non-root ephemeral Docker (`ruff`, `mypy --strict`, Radon Grade A, Bandit SAST, `pytest` with `>= 95%` branch coverage, `certify_11x_gate`, plus opt-in `make qa-live-smoke` targeting `sinfallas/mygit-sandbox`).

### Fixed
- `unlock`/`unlock-all` now removes `*.lock` files strictly inside `.git/` without touching working-tree lockfiles.
- `up`/`sup` and `*-all` batch commands validate Git repositories and skip clean working trees instead of aborting batches.

### Removed
- Retired CLI-level `flock` mutual exclusion (`REQ-003`) to allow unrestricted parallel execution across terminals, worktrees, and AI subagents.
- Removed legacy v1.4 commands (`change`, `change-all`, `schange`, `schange-all`, `instalar`) and obsolete files (`.travis.yml`, `TODO`, `gpg.txt`, legacy `changelog`, and v1.4 Bash script).

## [1.4.0] - 2025-09-03

### Added
- Final v1.4 Bash implementation supporting `up`, `sup`, `refresh`, `unlock`, `wt-*`, `reset-soft`, and `reset-hard`.
