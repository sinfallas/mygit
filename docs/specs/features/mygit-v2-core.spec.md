# Feature Spec: mygit v2 Core CLI, Multi-Remote, Mirroring & Token-Efficient AI Views

- **Spec-ID:** SPEC-MYGIT-V2-CORE
- **Status:** APPROVED
- **Origin:** FORWARD
- **Scope:** `src/mygit/`, `pyproject.toml`
- **Updated:** 2026-12-16

## 1. Requirements (EARS)

- **REQ-001** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL load provider profiles (`github`, `gitlab`, `generic-ssh`) and `[[mirrors]]` pipelines from `~/.config/mygit/config.toml` (or path from `--config` / `MYGIT_CONFIG`), supporting configurable `base_url`, `git_host`, `ssh_port`, `namespace`/`username`, and arbitrary `source -> targets` direction without hardcoding any source forge. IF the file has invalid TOML syntax, unknown provider references, or group/world permissions (`mode & 0o077 != 0`), THEN THE SYSTEM SHALL abort with exit code `2` before running any network or Git operations.
- **REQ-002** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL read API tokens exclusively from `os.environ[token_env]` and use SSH for Git transport (`clone`, `fetch`, `push`, `ls-remote`), requiring `https://` for `base_url` unless `allow_insecure_http = true` is explicitly configured, and redacting secrets from `stdout`, `stderr`, and JSON outputs. IF the required `token_env` environment variable is missing, THEN THE SYSTEM SHALL fail with exit code `4` naming only the missing variable.
- **REQ-004** `[MUST]` (`Event-driven`): WHEN running `up`, `up-all`, `sup`, `sup-all`, `refresh`, or `refresh-all`, THE SYSTEM SHALL verify the target directory is a valid Git repository and inspect `git status --porcelain` before committing, supporting `--sign`, `--tags`, `--all-remotes`, `--dry-run`, and `--quiet-ok`. IF no working-tree changes exist during `up`/`sup`, THEN THE SYSTEM SHALL skip committing without aborting the batch; `refresh`/`refresh-all` SHALL run `git fetch --all --tags --prune` followed by `git pull --rebase --autostash`.
- **REQ-005** `[MUST]` (`Event-driven`): WHEN running `unlock` or `unlock-all`, THE SYSTEM SHALL delete exclusively `*.lock` files inside `.git/` without touching working-tree lockfiles. THE SYSTEM SHALL support `wt-add`, `wt-list`, `wt-rm`, `reset-soft`, `reset-hard` (requiring confirmation or `--yes`), `config`, and `sconfig`.
- **REQ-006** `[MUST]` (`Event-driven`): WHEN running `mygit push [--all-remotes | --remotes r1,r2] [--tags] [--dry-run] [--retry-failed] [--quiet-ok]`, THE SYSTEM SHALL push to each selected remote reporting per-remote status (`ok`, `failed`, `skipped`) and duration in milliseconds. IF one or more remotes fail, THEN THE SYSTEM SHALL persist failed remote names for `--retry-failed`, continue remaining remotes, and exit with code `5`.
- **REQ-007** `[SHOULD]` (`Event-driven`): WHEN running `mygit remotes sync [--providers p1,p2] [--dry-run] [--force]`, THE SYSTEM SHALL align SSH remotes (`git@<host>:<namespace>/<repo>.git` or `ssh://git@<host>:<port>/<namespace>/<repo>.git`) with `config.toml`. IF an existing remote points to a different URL without `--force`, THEN THE SYSTEM SHALL report `conflict` and preserve the existing URL.
- **REQ-008** `[MUST]` (`Event-driven`): WHEN listing repositories from `github` (REST v3, `Link` pagination) or `gitlab` (REST v4, `X-Next-Page` pagination, cloud and self-hosted including groups/subgroups), THE SYSTEM SHALL enforce HTTP timeout (`<= 30s` default) and declarative filters (`include_private`, `include_forks`, `include_archived`, `include`, `exclude` globs). IF the API responds with `401`, `403`, `429`, or `5xx`, THEN THE SYSTEM SHALL return a sanitized error with exit code `4` without leaking auth headers.
- **REQ-009** `[MUST]` (`Event-driven`): WHEN running `mygit mirror status [pipeline] [--repo name] [--json]`, THE SYSTEM SHALL compare source catalog against each target (existence, visibility, and `refs/heads/*` + `refs/tags/*` via `git ls-remote`) without performing any local or remote writes, classifying each repository as `IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE`, or `ERROR`.
- **REQ-010** `[MUST]` (`State-driven`): WHILE a pipeline has `create_missing = true`, IF a source repository does not exist on an API-capable target (`github` or `gitlab`), THEN THE SYSTEM SHALL create it via API preserving visibility (`private`/`public`) and description before pushing; IF `--dry-run` is active, THEN THE SYSTEM SHALL skip API creation and report `WOULD_CREATE`.
- **REQ-011** `[MUST]` (`Event-driven`): WHEN running `mygit mirror sync [pipeline] [--repo name] [--dry-run] [--prune] [--workers N] [--cache-dir PATH]`, THE SYSTEM SHALL use an isolated per-run temporary bare directory by default (preventing lock contention or corruption under parallel runs) or a persistent bare cache when `--cache-dir` is explicitly provided, pushing explicit refspecs `+refs/heads/*:refs/heads/*` and `+refs/tags/*:refs/tags/*` while excluding `refs/pull/*` and `refs/merge-requests/*`. Remote deletion (`--prune`) SHALL remain disabled by default unless explicitly enabled.
- **REQ-012** `[MUST]` (`Unwanted`): IF a repository or target fails during `mirror sync` (empty repo, SSH failure, or API error), THEN THE SYSTEM SHALL isolate the failure, continue remaining repositories/targets, report summary counts (`synced`, `created`, `skipped`, `failed`), and exit with code `5` when `failed > 0`.
- **REQ-013** `[MUST]` (`Event-driven`): WHEN running `mygit init [--force]`, THE SYSTEM SHALL create an English `config.toml` template with `0600` permissions without overwriting an existing file unless `--force` is passed. WHEN running `mygit doctor`, THE SYSTEM SHALL inspect `git`, `config.toml`, SSH access per provider, and API authentication reporting `PASS`, `FAIL`, or `SKIPPED` per component.
- **REQ-014** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL be packaged as a standard pure-stdlib Python package (`pyproject.toml` with `src/mygit`, console script `mygit = "mygit.cli:main"`, `dependencies = []`), emit all CLI help/output/errors strictly in English, print help and exit `0` in `<= 2s` when invoked without arguments or with `--help`, and respect `NO_COLOR`.
- **REQ-015** `[MUST]` (`Ubiquitous`): THE SYSTEM SHALL accept `--json` on every subcommand emitting a single valid JSON object on `stdout` (`schema_version`, `command`, `ok`, `exit_code`, `data`, `errors`, `hints`) with semantic exit codes (`0` ok, `1` generic, `2` usage/config, `4` auth/network/API, `5` partial batch failure, `6` guardrail/confirmation blocked). WHEN `stdin` is not a TTY, THE SYSTEM SHALL inject `GIT_TERMINAL_PROMPT=0` and SSH `BatchMode=yes`; IF confirmation is required without `--yes`, THEN THE SYSTEM SHALL abort in `<= 1s` with exit code `6`.
- **REQ-016** `[MUST]` (`Event-driven`): WHEN running `mygit context [--recent N] [--with-diff-stat] [--json]`, THE SYSTEM SHALL return a single compact snapshot (`<= 4096 bytes` in JSON) containing branch, short `HEAD`, `dirty`/`ahead`/`behind`, `staged`/`unstaged`/`untracked` counts, remotes, worktrees, stash count, `.git/` locks, and optional recent commits / diff-stat summary. WHEN running `mygit capabilities [--json]`, THE SYSTEM SHALL return version, subcommands, flags, exit codes, and active `[safety]` policy.
- **REQ-017** `[MUST]` (`Unwanted`): IF new or modified files before `up`/`sup` match `safety.secret_path_globs`, content secret patterns, or exceed `safety.max_file_size_mb` without `--allow-risky`, THEN THE SYSTEM SHALL block execution with exit code `6` listing only paths without exposing secret values. WHILE `MYGIT_READ_ONLY=1` or `safety.read_only = true` is active, every mutating command SHALL be blocked with exit code `6`. Pruning branches in `safety.protected_branches` SHALL be blocked with exit code `6` unless `--allow-protected` is passed.
- **REQ-018** `[MUST]` (`Event-driven`): WHEN running `mygit wt create <branch> [--base <ref>] [--path <dir|auto>]`, THE SYSTEM SHALL create the branch if missing and create the worktree returning its absolute path. WHEN running `mygit wt clean [--merged] [--dry-run]`, THE SYSTEM SHALL prune orphaned or merged secondary worktrees while skipping the main worktree; IF a secondary worktree has uncommitted changes, THEN THE SYSTEM SHALL skip it reporting `DIRTY_SKIPPED`.
- **REQ-019** `[MUST]` (`Ubiquitous`): WHEN `--json` is active without `--pretty`, THE SYSTEM SHALL serialize minified JSON using `separators=(",", ":")` and omit empty `errors`/`hints` keys when empty to minimize LLM token overhead (`>= 25%` smaller than pretty-printed JSON). WHEN `--quiet-ok` is passed to mutating commands (`up`, `up-all`, `sup`, `sup-all`, `refresh`, `refresh-all`, `push`, `mirror sync`) and the operation succeeds (`exit_code == 0`), THE SYSTEM SHALL emit a minimal summary payload/line omitting verbose per-item details while preserving full diagnostics on failure.
- **REQ-020** `[MUST]` (`Event-driven`): WHEN running `mygit diff-summary [--base <ref>] [--staged] [--max-bytes 4096] [--include-lockfiles] [--json]`, THE SYSTEM SHALL return per-file insertion/deletion counts and unified hunk headers (`@@ ... @@` with function context) excluding lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `uv.lock`, `poetry.lock`, `Cargo.lock`, `go.sum`, `*.min.*`) and binary files by default, strictly enforcing serialized JSON size `<= max_bytes` (setting `truncated: true` when clipped).
- **REQ-021** `[MUST]` (`Event-driven`): WHEN running `mygit log-compact [-n 10] [--since <ref>] [--max-bytes 2048] [--json]`, THE SYSTEM SHALL return compact single-line commit entries (`sha7|YYYY-MM-DD|author|subject`) strictly bounded to `<= max_bytes` (setting `truncated: true` when clipped).

## 2. Out of Scope (Anti-YAGNI)

- Syncing Issues, Pull Requests / Merge Requests, Wikis, binary Releases, or Git LFS objects.
- Automatic bidirectional conflict resolution between diverging sources.
- Bitbucket and Codeberg/Forgejo REST API connectors in v2.0 (available via `generic-ssh`).
- Debian `.deb` packaging (`debian/`) and Launchpad.net publishing (handled externally by the maintainer).
- GitHub Actions / cloud CI workflows (all QA runs strictly locally via ephemeral Docker).
- Embedded MCP server, resident daemon, or GUI.
- Retired v1.4 commands: `change`, `change-all`, `schange`, `schange-all`, `instalar`.
- Retired `REQ-003` CLI-level `flock` blocking parallel executions.

## 3. Contracts & Behavioral Invariants

- **Inputs / Outputs:** Stable minified JSON envelope (`schema_version: "1.0"`, `command`, `ok`, `exit_code`, `data`, optional `errors`/`hints` omitted when empty unless `--pretty` requested); semantic exit codes `0` (ok), `1` (generic), `2` (usage/config), `4` (auth/network/API), `5` (partial failure), `6` (guardrail/confirmation).
- **Security & Isolation:** Zero shell invocation (`subprocess.run` with argument lists), `https://` scheme validation, `0600` config permissions, mandatory token redaction, `.git/`-scoped lock cleanup, `MYGIT_READ_ONLY`, `[safety]` pre-commit scanning, and per-run isolated bare directories for lock-free parallel mirroring.

## 4. Conformance Matrix

| REQ-ID | Priority | Status | Implementation | Verification Test | Notes |
| :--- | :---: | :---: | :--- | :--- | :--- |
| REQ-001 | MUST | PASS | `src/mygit/config.py:L287` | `tests/unit/test_core.unit.py:L104` | Agnostic TOML config & 0600 permissions |
| REQ-002 | MUST | PASS | `src/mygit/config.py:L315` | `tests/unit/test_core.unit.py:L181` | Env-var tokens, HTTPS & secret redaction |
| REQ-003 | MUST | RETIRED | `N/A` | `N/A` | Permanently retired to allow parallel execution |
| REQ-004 | MUST | PASS | `src/mygit/daily.py:L78` | `tests/unit/test_daily_remotes_doctor.unit.py:L39` | up/sup/refresh & batch *-all + --quiet-ok |
| REQ-005 | MUST | PASS | `src/mygit/daily.py:L124` | `tests/unit/test_daily_remotes_doctor.unit.py:L79` | .git-scoped unlock, reset & config/sconfig |
| REQ-006 | MUST | PASS | `src/mygit/remotes.py:L180` | `tests/unit/test_daily_remotes_doctor.unit.py:L158` | Multi-remote push with --retry-failed |
| REQ-007 | SHOULD | PASS | `src/mygit/remotes.py:L260` | `tests/unit/test_daily_remotes_doctor.unit.py:L185` | SSH remote sync with conflict safety |
| REQ-008 | MUST | PASS | `src/mygit/providers/github.py:L22` | `tests/unit/test_providers_mirror_cli.unit.py:L187` | Paginated GitHub & GitLab connectors |
| REQ-009 | MUST | PASS | `src/mygit/mirror_audit.py:L180` | `tests/unit/test_providers_mirror_cli.unit.py:L372` | Read-only mirror drift status |
| REQ-010 | MUST | PASS | `src/mygit/providers/gitlab.py:L26` | `tests/unit/test_providers_mirror_cli.unit.py:L372` | Automatic target creation & --dry-run |
| REQ-011 | MUST | PASS | `src/mygit/mirror.py:L320` | `tests/integration/test_e2e_mirror.int.py:L90` | Isolated temp bare dir, opt-in --cache-dir & clean refspecs |
| REQ-012 | MUST | PASS | `src/mygit/mirror.py:L320` | `tests/unit/test_providers_mirror_cli.unit.py:L372` | Fault isolation across batch targets (exit 5) |
| REQ-013 | MUST | PASS | `src/mygit/doctor.py:L67` | `tests/unit/test_daily_remotes_doctor.unit.py:L229` | English init (0600) & doctor diagnostics |
| REQ-014 | MUST | PASS | `src/mygit/cli.py:L660` | `tests/unit/test_providers_mirror_cli.unit.py:L465` | English CLI, pure stdlib package, help <= 2s |
| REQ-015 | MUST | PASS | `src/mygit/cli.py:L660` | `tests/unit/test_core.unit.py:L222` | Semantic exit codes (0,1,2,4,5,6) & no-TTY |
| REQ-016 | MUST | PASS | `src/mygit/context.py:L286` | `tests/unit/test_core.unit.py:L359` | Enriched compact context <= 4KB & capabilities |
| REQ-017 | MUST | PASS | `src/mygit/safety.py:L154` | `tests/unit/test_core.unit.py:L273` | Secret scan, MYGIT_READ_ONLY & protected branches |
| REQ-018 | MUST | PASS | `src/mygit/daily.py:L247` | `tests/unit/test_daily_remotes_doctor.unit.py:L123` | wt create & wt clean --merged (DIRTY_SKIPPED) |
| REQ-019 | MUST | PASS | `src/mygit/reporting.py:L99` | `tests/unit/test_core.unit.py:L315` | Minified JSON, --pretty & --quiet-ok |
| REQ-020 | MUST | PASS | `src/mygit/ai_views.py:L155` | `tests/unit/test_ai_views.unit.py:L21` | diff-summary lockfile/binary filter & max_bytes |
| REQ-021 | MUST | PASS | `src/mygit/ai_views.py:L195` | `tests/unit/test_ai_views.unit.py:L74` | log-compact pipe format & max_bytes |
