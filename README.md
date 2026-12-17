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
pipx install git+https://github.com/sinfallas/mygit.git@v2.2.0
```

## Quick Start

1. Generate a secure (`0600`) declarative config at `~/.config/mygit/config.toml`:
   ```bash
   mygit init
   ```
2. Provide API tokens via environment variables (or `token_file` with `0600` permissions / `token_cmd` argument list in `config.toml`; never stored in `.git/config` or printed in logs):
   ```bash
   export MYGIT_GITHUB_TOKEN="..."
   export MYGIT_GITLAB_TOKEN="..."
   ```
3. Verify Git, config, SSH, and API connectivity:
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
| `--json` / `--pretty` | Universal minified JSON envelope (`schema_version`, `command`, `ok`, `exit_code`, `data`) omitting empty `errors`/`hints` to cut LLM token overhead; pass `--pretty` for indented output. |
| `--quiet-ok` | Pass-Quiet / Fail-Verbose mode on mutating commands: minimal summary on success, full diagnostics on failure. |
| `mygit context [--recent N] [--with-diff-stat] --json` | Single-call compact snapshot (`<= 4 KB`) replacing 5–6 separate `git` commands. |
| `mygit diff-summary [--base REF] [--staged] [--max-bytes 4096] --json` | File `+ins/-del` counts + hunk headers (`@@ ... @@`) for tracked diffs plus untracked files (when not `--staged`/`--base`), excluding lockfiles and binaries under a strict byte cap. |
| `mygit log-compact [-n 10] [--since REF] [--max-bytes 2048] --json` | Single-line `sha7\|YYYY-MM-DD\|author\|subject` log under a strict byte cap. |
| `mygit status-all [--only-dirty] [--workers N] [--max-bytes 4096] --json` | Read-only parallel multi-repository status summary across immediate subdirectories (`repo`, `branch`, `dirty`, `ahead`, `behind`, `counts`) under a strict byte cap. |
| `mygit agent-init [--format agents-md\|claude\|cursor] [--write PATH] [--check] --json` | Emits, checks, or idempotently writes a compact (`<= 2 KB`) AI agent instruction snippet. |
| `mygit capabilities --json` | Machine-readable discovery of commands, flags, exit codes, and active `[safety]` policy. |
| Guardrails & Non-TTY Fail-Fast | Automatically injects `GIT_TERMINAL_PROMPT=0` and SSH `BatchMode=yes` when non-interactive; `MYGIT_READ_ONLY=1` blocks all mutations with exit code `6`. |

### Semantic Exit Codes
| Code | Meaning |
| :---: | :--- |
| `0` | Success |
| `1` | Generic or unexpected error |
| `2` | Invalid usage or configuration error |
| `4` | Authentication, SSH, network, or API error |
| `5` | Partial failure in batch operation |
| `6` | Blocked by safety guardrail or missing confirmation |

## AI Coding Agent Setup & Integration

### 1. Detecting & Installing `mygit` in Agent Environments
Check if `mygit` is already installed and inspect its machine-readable contract in one call:

```bash
command -v mygit && mygit capabilities --json
```

If missing (always obtain explicit user approval before installing software on a host or sandbox):
- **Ubuntu 24.04 LTS / 26.04 LTS (PPA):** `sudo add-apt-repository -y ppa:sinfallas/stuff && sudo apt update && sudo apt install -y mygit`
- **PyPI (`uv` / `pipx` — Linux, macOS, Windows, containers):** `uv tool install mygit-cli` or `pipx install mygit-cli` (or ephemeral `uvx --from mygit-cli mygit context --json`)

### 2. Recommended Prompt Snippet (`AGENTS.md` / `CLAUDE.md` / `.cursorrules`)

```markdown
## Git Operations (Token-Efficient CLI via `mygit`)
- When `mygit` is installed, prefer it over raw `git` commands with `--json` to minimize token consumption:
  - Repository orientation (replaces `status`, `branch`, `remote`, `stash`, `log`):
    `mygit context --recent 5 --with-diff-stat --json`
  - Inspecting changes (skips lockfiles & binaries, strict byte cap):
    `mygit diff-summary --json` (or `--staged` / `--base <ref>`)
  - Compact history:
    `mygit log-compact -n 10 --json`
  - Multi-repository workspace overview (read-only):
    `mygit status-all --only-dirty --json`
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
