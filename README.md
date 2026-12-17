# mygit v2

A zero-dependency **Python 3.11+ stdlib** CLI for daily Git workflows, multi-remote pushes, direction-agnostic multi-forge mirroring (GitHub, GitLab, Forgejo/Codeberg/Gitea, Bitbucket Cloud, generic SSH, and local bare backups), parallel workspaces, and token-efficient AI coding agent automation.

## Requirements
- `python3 >= 3.11`
- `git`
- `ssh` (for Git transport) and `gnupg` (optional, for GPG-signed commits via `sup`/`--sign`)

## Installation

### Ubuntu 24.04 LTS & Ubuntu 26.04 LTS (Launchpad PPA)

Official `.deb` packages are published on Launchpad at [ppa:sinfallas/stuff](https://launchpad.net/~sinfallas/+archive/ubuntu/stuff):

```bash
sudo add-apt-repository ppa:sinfallas/stuff
sudo apt update
sudo apt install mygit
```

Verify the installation:

```bash
mygit --version
```

### From PyPI (`mygit-cli`) — Linux, macOS & Windows

Published on PyPI at [mygit-cli](https://pypi.org/project/mygit-cli/) (requires Python 3.11+, zero external runtime dependencies; installs the `mygit` command):

```bash
# Recommended isolated CLI install via pipx:
pipx install mygit-cli

# Or via uv:
uv tool install mygit-cli

# Or run ephemerally without installing:
uvx --from mygit-cli mygit --help

# Or via pip:
pip install --user mygit-cli
```

### From a Local Source Checkout

```bash
pip install --no-build-isolation .
# Or execute directly via the root launcher:
./mygit --help
# Or invoke as a Python module:
PYTHONPATH=src python3 -m mygit --help
# Or install directly from a GitHub release tag:
pipx install git+https://github.com/sinfallas/mygit.git@v2.4.0
```

### Keeping `mygit` Up to Date

- **PyPI (`uv tool`, `pipx`, or `pip`):** Run `mygit upgrade` (or `mygit upgrade --check` for read-only status). Interactive human terminals also show a quiet cached 24h update notice on `stderr` when a newer PyPI version is available (disable with `MYGIT_NO_UPDATE_CHECK=1`; always disabled automatically in `--json`, non-TTY, `CI`, and `MYGIT_READ_ONLY=1` runs).
- **Ubuntu PPA (`.deb`):** Run `sudo apt update && sudo apt upgrade mygit` (`mygit upgrade` detects `.deb` installs and never mutates system packages).

## Quick Start

### Everyday Human Cheat Sheet (Zero Config Needed)

Most daily commands work immediately inside any Git repository without creating a `config.toml`:

```bash
mygit up "feat: add login"       # Safety scan + commit + push current branch
mygit refresh                    # Fetch --all --prune + pull --rebase --autostash
mygit context                    # Concise human summary of branch, dirty counts & sync state
mygit diff-summary               # List touched files (+ins/-del), skipping lockfiles/binaries
mygit status-all                 # Inspect every Git repo in the current folder
mygit rel start feat             # Start collision-free release/vX.Y.Z branch
mygit rel tag --push             # Create verbatim Conventional-Commit tag & push branch + tag
mygit upgrade --check            # Check PyPI for a newer release
```

> Run `mygit <command> --help` to see everyday options first, with `AI / Automation options` grouped cleanly at the bottom.

### Multi-Forge Mirroring Setup (`config.toml`)

1. Generate a secure (`0600`) declarative config at `~/.config/mygit/config.toml`:
   ```bash
   mygit init
   ```
2. Provide API tokens via environment variables (or `token_file` with `0600` permissions / `token_cmd` argument list in `config.toml`; never stored in `.git/config` or printed in logs):
   ```bash
   export MYGIT_GITHUB_TOKEN="..."
   export MYGIT_GITLAB_TOKEN="..."
   ```
3. Verify Git, `ssh-agent`, config, SSH, and API connectivity:
   ```bash
   mygit doctor
   ```
4. Audit mirror drift without writing anything, preview, and sync:
   ```bash
   mygit mirror status
   mygit mirror sync --dry-run
   mygit mirror sync
   ```

## Declarative Configuration (`~/.config/mygit/config.toml`)

`[[mirrors]]` pipelines are **direction-agnostic**: mirror between GitHub, GitLab (cloud or self-hosted), Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh` (with `--repo <name>`), or local cold-backup bare directories (`type = "local"`).

```toml
[defaults]
workers = 4
git_timeout_sec = 300
http_timeout_sec = 30
# Optional persistent bare cache (omit for isolated temp directories per run)
# cache_dir = "~/.cache/mygit/mirrors"

[safety]
read_only = false
protected_branches = ["main", "master", "production"]
max_file_size_mb = 10
block_secret_files = true
secret_path_globs = [".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519"]

[worktree]
# Optional opt-in relative files copied into newly created worktrees (secret globs blocked unless --allow-risky)
# copy_files = ["env.example"]

[release]
# Optional SemVer release workflow defaults (used by mygit release plan|start|notes|tag)
# base_branches = ["main", "master", "staging"]
# remote = "origin"
# tag_prefix = "v"

[notifications]
# Optional bounded post-mirror notifications (HTTPS required unless allow_insecure_http = true)
# heartbeat_url = "https://hc-ping.com/your-uuid"
# failure_url = "https://hc-ping.com/your-uuid/fail"
# webhook_url = "https://hooks.example.org/mygit"
# ntfy_url = "https://ntfy.sh/mygit-sync"
# on_failure_only = false

[providers.gitlab_home]
type = "gitlab"
base_url = "https://git.example.internal"
git_host = "git.example.internal"
ssh_port = 22
namespace = "sinfallas"
token_env = "MYGIT_GITLAB_HOME_TOKEN"

[providers.github]
type = "github"
base_url = "https://api.github.com"
git_host = "github.com"
username = "sinfallas"
token_env = "MYGIT_GITHUB_TOKEN"
# Optional fallbacks (precedence: token_env -> token_file -> token_cmd)
# token_file = "~/.config/mygit/github.token"  # must be chmod 0600
# token_cmd = ["pass", "show", "tokens/github"]

# Additional provider types: forgejo (Codeberg/Gitea), bitbucket, generic-ssh, local
# [providers.codeberg]
# type = "forgejo"
# git_host = "codeberg.org"
# namespace = "sinfallas"
# token_env = "MYGIT_CODEBERG_TOKEN"
#
# [providers.bitbucket]
# type = "bitbucket"
# git_host = "bitbucket.org"
# namespace = "my-workspace"
# auth_username = "sinfallas"  # omit to use Bearer token
# token_env = "MYGIT_BITBUCKET_TOKEN"
#
# [providers.nas_backup]
# type = "local"
# path = "/mnt/backups/git-mirrors"

[[mirrors]]
name = "selfhosted-to-github"
source = "gitlab_home"
targets = ["github"]
include_private = true
include_forks = false
include_archived = false
create_missing = true
prune = false
force_push = false
# Optional explicit target repository renames (source_name = "target-slug")
# rename = { "Legacy.Repo" = "legacy-repo" }
```

## Command Reference

### Daily Workflows & Maintenance
| Command | Description |
| :--- | :--- |
| `mygit up [msg]` / `up-all [msg]` | Runs `[safety]` checks, commits only when dirty, and pushes `HEAD` by default (`--staged`, `--sign`, `--tags`, `--all-remotes`, `--all-branches`, `--dry-run`, `--allow-risky`, `--quiet-ok`). |
| `mygit sup [msg]` / `sup-all [msg]` | GPG-signed (`-S`) alias of `up` / `up-all`. |
| `mygit refresh` / `refresh-all [--workers N]` | Runs `git fetch --all --tags --prune` and `git pull --rebase --autostash` (parallel `--workers` on `refresh-all`, `--dry-run`, `--quiet-ok`). |
| `mygit unlock` / `unlock-all` | Deletes stale `*.lock` files strictly inside `.git/` (never touches working-tree lockfiles). |
| `mygit reset-soft` / `reset-hard --yes` | Resets `HEAD~1` (`reset-hard` requires confirmation or `--yes`). |
| `mygit config First Last email` | Configures Git `user.name` and `user.email` (`--local` optional). |
| `mygit sconfig <KEY_ID>` | Enables GPG commit signing (`--local` optional). |
| `mygit upgrade [--check] [--yes]` | Checks PyPI (`mygit-cli`) over HTTPS and safely upgrades `uv tool` / `pipx` / `pip` installs (never mutates `.deb`/`apt` or source checkouts; returns exact manual instructions instead). Interactive human TTYs also receive a passive 24h cached update notice on `stderr` (disabled with `MYGIT_NO_UPDATE_CHECK=1`, `CI=1`, `MYGIT_READ_ONLY=1`, or `--json`). |

### SemVer Release Workflow (`mygit release` / short alias `mygit rel`)
| Command | Description |
| :--- | :--- |
| `mygit rel plan <type> [--step N] [--no-fetch] [--json]` | Read-only collision-free SemVer calculation (`major\|minor\|patch\|feat\|fix\|hotfix\|rls`, `step >= 1`). Verifies a clean repo on `[release].base_branches`, skips versions already reserved across local/remote release branches and tags (starting from `v0.0.0` if no tags exist), and warns when the latest tag is not an ancestor of `HEAD`. |
| `mygit rel start <type> [--step N] [--worktree] [--no-fetch] [--dry-run] [--quiet-ok] [--json]` | Creates `<prefix>/<tag>` (`release/`, `bugfix/`, or `hotfix/`, optionally in an isolated worktree via `--worktree`) and persists `branch.<name>.mygit-release-{base,type}` metadata. Blocked under `MYGIT_READ_ONLY=1` (`exit 6`). |
| `mygit rel notes [--from TAG] [--to HEAD] [--max-bytes 4096] [--include-markdown] [--json]` | Read-only Conventional Commits grouping (`Breaking Changes`, `Features`, `Fixes`, `Performance`, `Refactor`, `Chores`) excluding merge commits, strictly bounded to `<= max_bytes` (omits duplicate Markdown in JSON by default unless `--include-markdown` is passed). |
| `mygit rel tag [--no-edit] [--notes-file PATH] [--sign] [--push] [--dry-run] [--no-fetch] [--quiet-ok] [--json]` | On a clean `<prefix>/vX.Y.Z` branch, computes the highest tag strictly lower than the target version as base (or repository root when none exist), rejects duplicate tags (`exit 2`), guards non-TTY execution without `--no-edit`/`--notes-file` (`exit 6`, never uses shell evaluation), creates an annotated or GPG-signed (`-s`) tag with `--cleanup=verbatim`, and pushes branch + tag only when `--push` is explicitly passed. |

### Parallel Worktrees
| Command | Description |
| :--- | :--- |
| `mygit wt create <branch> [--base main] [--path auto] [--copy-file PATH] [--allow-risky]` | Creates branch if missing, attaches a worktree, and optionally copies allowed relative files (`[worktree] copy_files` or `--copy-file`, blocking secret globs unless `--allow-risky`). |
| `mygit wt clean [--merged] [--dry-run]` | Prunes orphaned/merged secondary worktrees while skipping dirty ones (`DIRTY_SKIPPED`). |
| `mygit wt list` / `wt-list`, `wt add` / `wt-add`, `wt rm` / `wt-rm` | Lists worktrees with enriched `dirty`/`ahead`/`behind`/`counts` metadata (`--json`), and adds/removes worktrees (v1.4-compatible aliases). |

### Multi-Remote & Mirroring
| Command | Description |
| :--- | :--- |
| `mygit push [--all-remotes \| --remotes a,b] [--all-branches] [--tags] [--retry-failed] [--quiet-ok]` | Pushes the current branch (`HEAD`, setting upstream with `-u` if absent) by default unless `--all-branches` is passed, persisting failed remotes for selective retries. |
| `mygit remotes sync [--providers a,b] [--dry-run] [--force]` | Aligns local SSH remotes with `config.toml` without overwriting conflicts unless `--force` is passed. |
| `mygit mirror status [pipeline] [--repo X]` | Read-only drift audit (`IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE`) honoring `rename` and GitLab slug normalization. |
| `mygit mirror sync [pipeline] [--repo X] [--dry-run] [--force] [--prune] [--cache-dir PATH] [--quiet-ok]` | Uses isolated per-run bare directories by default (safe for parallel runs), pushes fast-forward safe `refs/heads/*` + `refs/tags/*` (reporting `DIVERGED` unless `--force` / `force_push = true` with protected-branch guards), supports `generic-ssh --repo X` and `type = "local"` cold backups, retries transient HTTP `429`/`5xx`, creates missing targets preserving visibility, and dispatches optional `[notifications]`. |
| `mygit workspace clone <provider> [--dir PATH] [--include GLOB] [--exclude GLOB] [--workers N] [--dry-run] [--quiet-ok]` | Bulk-clones missing repositories from any API provider in parallel, skipping existing folders (`SKIPPED_EXISTS`). |
| `mygit timer install\|status\|remove [--on-calendar hourly] [--pipeline NAME]` | Manages non-root Linux `systemd --user` timers for scheduled `mirror sync` without a resident daemon. |

### Token-Efficient AI Agent Features
| Command / Flag | Description |
| :--- | :--- |
| `--json` / `--pretty` | Universal minified JSON envelope (`schema_version`, `command`, `ok`, `exit_code`, `data`) omitting empty `errors`/`hints` and deduplicating `data.exit_code` to cut LLM token overhead; pass `--pretty` for indented output. |
| `--quiet-ok` | Pass-Quiet / Fail-Verbose mode on mutating commands (`up`, `refresh`, `push`, `mirror sync`, `workspace clone`, `release start`, `release tag`): minimal summary on success, full diagnostics on failure. |
| `mygit context [--recent N] [--with-diff-stat] --json` | Single-call compact snapshot (`<= 4 KB`) replacing 5–6 separate `git` commands. |
| `mygit diff-summary [--base REF] [--staged] [--stat-only] [--max-hunks 5] [--max-bytes 4096] --json` | File `+ins/-del` counts + capped hunk headers (`@@ ... @@`, or omit hunks entirely with `--stat-only`) for tracked diffs plus untracked files, excluding lockfiles (`package-lock.json`, `bun.lock`, `uv.lock`, `Cargo.lock`, `*.snap`, `coverage.xml`) and binaries under a strict byte cap. |
| `mygit log-compact [-n 10] [--since REF] [--max-bytes 2048] --json` | Single-line `sha7\|YYYY-MM-DD\|author\|subject` log (lines capped at 140 chars) under a strict byte cap. |
| `mygit status-all [--only-dirty] [--workers N] [--max-bytes 4096] --json` | Read-only parallel multi-repository status summary across immediate subdirectories (`repo`, `branch`, `dirty`, `ahead`, `behind`, `counts`) under a strict byte cap. |
| `mygit agent-init [--format agents-md\|claude\|cursor] [--write PATH] [--check] --json` | Emits, checks, or idempotently writes a compact (`<= 2 KB`) AI agent instruction snippet. |
| `mygit capabilities [--command PREFIX] --json` | Machine-readable discovery of version, `global_flags`, commands (filterable by prefix with `--command`), exit codes, and active `[safety]` policy. |
| Guardrails & Non-TTY Fail-Fast | Automatically injects `GIT_TERMINAL_PROMPT=0` and SSH `BatchMode=yes` when non-interactive; `MYGIT_READ_ONLY=1` blocks all mutations with exit code `6`. |

### Semantic Exit Codes
| Code | Meaning | Recommended Agent Action |
| :---: | :--- | :--- |
| `0` | Success | Proceed to next step. |
| `1` | Generic or unexpected error | Inspect `errors[]` and surface root cause; do not blindly retry. |
| `2` | Invalid usage, bad path, or insecure `0600` config/token permissions | Fix command flags or config permissions (`chmod 600`); check `mygit capabilities --json`. |
| `4` | Authentication, SSH, network, or forge API failure | Report sanitized error and `hints[]`; verify token source or SSH connectivity (`mygit doctor --json`). |
| `5` | Partial batch failure or `DIVERGED` mirror target | Inspect failing entries in `data` (`results`/`entries`); for `push`, retry with `--retry-failed`; for `DIVERGED`, ask user before `--force`. |
| `6` | Blocked by safety guardrail (`MYGIT_READ_ONLY`, secret/oversized file, protected branch, or missing `--yes`) | **Stop and report to the user.** Never pass `--allow-risky`, `--allow-protected`, `--force`, or `--yes` without explicit user authorization. |

## Why `mygit`? Comparison Against Similar Tools

Most tools in the Git ecosystem solve only **one** slice of the workflow (either forge mirroring, local multi-repo status, worktree isolation, or LLM output compression). **`mygit`** unifies all three workflows in a **single zero-dependency Python 3.11+ stdlib CLI** with strict safety guardrails and byte-capped JSON contracts:

| Capability | `mygit` (`mygit-cli`) | Gickup | gita / mani / myrepos | RTK (*Rust Token Killer*) | Worktrunk / Paradev |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Multi-forge mirroring** (GitHub, GitLab cloud/self-hosted, Forgejo/Codeberg/Gitea, Bitbucket, `generic-ssh`, `local` bare backups) | **Yes** (fast-forward safe default + `DIVERGED` + protected-branch guard) | Yes (typically `--mirror` force-oriented; daemon cron) | No | No | No |
| **Multi-repo workspace ops** (`status-all`, `refresh-all`, `up-all`, `workspace clone`) | **Yes** (parallel `--workers`, byte-capped JSON) | Backup-only | **Yes** (visual/YAML focus, no JSON byte caps) | No | No |
| **Token-efficient AI agent Git views** (`context`, `diff-summary`, `log-compact`, `--quiet-ok`) | **Yes** (Git-native structured minified JSON, skips lockfiles/binaries) | No | No | **Yes** (generic shell proxy across all CLI tools) | Partial (`wt ls --json`) |
| **Parallel AI worktrees** (`wt create --copy-file`, enriched `wt list`, `wt clean --merged`) | **Yes** (with path-traversal & secret-glob blocking) | No | No | No | **Yes** (advanced IDE/hook automation) |
| **Pre-commit secret/size guardrails & `MYGIT_READ_ONLY=1`** | **Yes** (built-in, exit code `6`) | No | No | No | No |
| **Zero runtime dependencies & Linux automation** | **Yes** (pure stdlib, Ubuntu PPA + PyPI, `systemd --user` timers) | Go binary (cron daemon) | Python / Go / Perl | Rust binary | Rust / Node |

### Key Concrete Advantages
- **Safe Mirroring by Default:** Unlike mirror tools that unconditionally force-push (`git push --mirror`), `mygit mirror sync` pushes clean `refs/heads/*` + `refs/tags/*` (excluding `refs/pull/*` and `refs/merge-requests/*`) using non-forced fast-forward refspecs, classifying conflicts as `DIVERGED` and guarding `safety.protected_branches` even when `--force` is used.
- **No Resident Daemon Required:** Periodic sync uses native non-root Linux `systemd --user` timers (`mygit timer install`) plus optional `[notifications]` webhooks/heartbeats (`healthchecks.io`, `ntfy`), consuming zero idle RAM.
- **Built for Both Humans and LLMs Without Proxy Magic:** Rather than intercepting arbitrary shell commands or requiring an MCP server, `mygit` gives agents deterministic minified JSON envelopes, strict `--max-bytes` budgets, non-TTY fail-fast (`GIT_TERMINAL_PROMPT=0`, SSH `BatchMode=yes`), and `MYGIT_READ_ONLY=1` sandboxing out of the box.

## AI Coding Agent Playbook (Machine-Readable Reference)

This section is written so an AI coding agent (Claude Code, Codex, Cursor, Antigravity, Gemini CLI, Aider, or custom orchestrators) can read this `README.md` and immediately know **when and how** to invoke `mygit`.

### 1. Discovery & Automated Installation (`agent-init`)
Verify availability and inspect commands, global flags, exit codes, and active `[safety]` rules (filter with `--command <prefix>` to save ~77% tokens):

```bash
command -v mygit && mygit capabilities --json
# Or inspect only one command family (~987 bytes instead of ~3.7 KB):
mygit capabilities --command release --json
```

If missing (always obtain explicit user approval before installing software on a host or sandbox):
- **Ubuntu 24.04 LTS / 26.04 LTS (PPA):** `sudo add-apt-repository -y ppa:sinfallas/stuff && sudo apt update && sudo apt install -y mygit`
- **PyPI (`uv` / `pipx` — Linux, macOS, Windows, containers):** `uv tool install mygit-cli` or `pipx install mygit-cli` (or zero-install ephemeral run: `uvx --from mygit-cli mygit context --json`)

Generate or idempotently install the compact agent instruction block into `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`:

```bash
mygit agent-init --format agents-md --write AGENTS.md --json
mygit agent-init --format claude --write CLAUDE.md --check --json
```

### 2. Task-to-Command Decision Matrix for AI Agents
Use these commands **with `--json`** instead of verbose raw `git` calls to cut context token usage by ~60–85%:

| Agent Goal | Recommended `mygit` Command | Replaces / Benefit |
| :--- | :--- | :--- |
| Orient in a repository | `mygit context --recent 5 --with-diff-stat --json` | Replaces `git status`, `branch`, `remote -v`, `worktree list`, `stash list`, `log -n 5`, and `diff --stat` in **1 call (`<= 4 KB`)**. |
| Review working-tree or PR changes | `mygit diff-summary --json` (or `--stat-only` / `--staged` / `--base main`) | Returns per-file `+ins/-del`, capped hunk headers (`--max-hunks 5`), and untracked files while skipping lockfiles, snapshots & binaries under `--max-bytes` (**up to -96% vs raw `git diff`**). |
| Read recent commit history | `mygit log-compact -n 10 --json` (or `--since <ref>`) | Single-line `sha7\|YYYY-MM-DD\|author\|subject` bounded to `<= 2 KB`. |
| Survey a multi-repo directory | `mygit status-all --only-dirty --workers 4 --json` | Parallel read-only scan across dozens/hundreds of repos bounded to `<= 4 KB`. |
| Isolate a parallel subagent task | `mygit wt create feat/<task> --base main --copy-file env.example --json` | Creates branch + sibling worktree + seeds safe config files while blocking secret globs. |
| Monitor active subagent worktrees | `mygit wt list --json` | Returns `path`, `branch`, `head`, `dirty`, `ahead`, `behind`, and `counts` for every worktree in 1 call. |
| Clean up merged subagent worktrees | `mygit wt clean --merged --json` | Removes clean merged worktrees; skips dirty ones safely (`DIRTY_SKIPPED`). |
| Stage-safe commit & push | `mygit up "<msg>" --staged --quiet-ok --json` | Skips `git add -A`, scans staged files for secrets/oversized blobs, pushes `HEAD` only (`-u` if needed), and returns a ~90-byte summary on OK. |
| Push to multiple remotes | `mygit push --all-remotes --quiet-ok --json` | Tracks failed remotes for `--retry-failed` and emits compact output on success. |
| Audit / sync forge mirrors | `mygit mirror status --json` / `mygit mirror sync --dry-run --json` | Zero-write drift check before syncing; fast-forward safe by default. |
| Plan or cut a SemVer release | `mygit release plan feat --json`, `mygit release start feat --worktree --quiet-ok --json`, `mygit release notes --json`, `mygit release tag --no-edit --quiet-ok --json` | Collision-free SemVer reservation across local/remote refs, compact byte-capped Conventional Commit notes (no duplicate Markdown), and non-TTY-safe verbatim tagging (never auto-pushes unless `--push` is passed). |
| Check for CLI updates (read-only) | `mygit upgrade --check --json` | Detects installer (`uv-tool`, `pipx`, `pip`, `deb-apt`, `source`) and reports current vs latest PyPI version without mutating anything. |
| Sandbox a read-only subagent | `MYGIT_READ_ONLY=1 mygit <cmd> --json` | Guarantees any mutating command aborts immediately with exit code `6` (and disables passive update checks). |

### 3. JSON Envelope Contract
Every subcommand emits a single valid JSON object on `stdout` when `--json` is passed (minified by default; add `--pretty` for human inspection):

```json
{"schema_version":"1.0","command":"up","ok":true,"exit_code":0,"data":{"status":"ok","failed":0}}
```

On failure (`ok: false`), `errors` and `hints` are always populated (even when `--quiet-ok` is set — **Pass-Quiet / Fail-Verbose**):

```json
{"schema_version":"1.0","command":"up","ok":false,"exit_code":6,"data":{"findings":[{"path":".env","reason":"secret_path_glob"}]},"errors":["Pre-commit safety guardrail blocked risky files: .env (secret_path_glob)"],"hints":["Remove or ignore these files, or re-run with --allow-risky."]}
```

### 4. Recommended Prompt Snippet (`AGENTS.md` / `CLAUDE.md` / `.cursorrules`)

```markdown
## Git Operations (Token-Efficient CLI via `mygit`)
- When `mygit` is installed, prefer it over raw `git` commands with `--json` to minimize token consumption:
  - Repository orientation (replaces `status`, `branch`, `remote`, `stash`, `log`):
    `mygit context --recent 5 --with-diff-stat --json`
  - Inspecting changes (skips lockfiles, snapshots & binaries, strict byte cap):
    `mygit diff-summary --json` (or `--stat-only` / `--staged` / `--base <ref>`)
  - Compact history:
    `mygit log-compact -n 10 --json`
  - Multi-repository workspace overview (read-only):
    `mygit status-all --only-dirty --workers 4 --json`
  - Parallel worktree orchestration:
    `mygit wt create <branch> --base main --json`, `mygit wt list --json`, `mygit wt clean --merged --json`
  - SemVer release workflow (local-first, never auto-pushes):
    `mygit release plan feat --json`, `mygit release notes --json`, `mygit release tag --no-edit --quiet-ok --json`
  - Committing & pushing (Pass-Quiet / Fail-Verbose):
    `mygit up "<msg>" --staged --quiet-ok --json` or `mygit push --quiet-ok --json`
- For read-only research or review subagents, export `MYGIT_READ_ONLY=1` so any mutating command fails fast with exit code `6`.
- Never bypass safety guardrails (`--allow-risky`, `--allow-protected`, `--yes`, `--force`) without explicit user approval.
```

## Testing, Security & License

- **Testing Strategy:** see [TESTING.md](TESTING.md) (offline ephemeral Docker QA + opt-in `make qa-live-smoke`).
- **Security Policy:** see [SECURITY.md](SECURITY.md).
- **Release History:** see [CHANGELOG.md](CHANGELOG.md).
- **License:** GNU General Public License v2.0 only (`GPL-2.0-only`) — see [LICENSE](LICENSE).
