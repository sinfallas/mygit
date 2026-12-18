# Declarative Configuration (`config.toml`)

`mygit` works **without a configuration file** for everyday local workflows (`up`, `sup`, `push`, `refresh`, `context`, `diff-summary`, `log-compact`, `status-all`, `wt`, `release`, `upgrade`). When `~/.config/mygit/config.toml` does not exist, `mygit` uses built-in defaults in memory (such as `git_timeout_sec = 300` and `workers = 4`).

Configuration becomes required for multi-forge commands (`remotes sync`, `mirror status`, `mirror sync`, `workspace clone`) and is also the recommended way to customize timeouts, safety guardrails, worktree seeding, release defaults, and post-mirror notifications.

## File Location & Resolution Order

`mygit` locates `config.toml` in strict precedence order:

1. `--config PATH` CLI flag (supports `~` expansion)
2. `MYGIT_CONFIG` environment variable
3. `$XDG_CONFIG_HOME/mygit/config.toml` (when `XDG_CONFIG_HOME` is set)
4. `~/.config/mygit/config.toml` (default fallback)

!!! warning "Strict `0600` File Permissions Required"
    `config.toml` and any referenced `token_file` **must** have owner-only permissions (`chmod 600`; parent directory `chmod 700`). If any group or world permission bit is set (`mode & 0o077 != 0`), `mygit` aborts immediately with exit code `2` before running any Git or network operations.

## Creating `config.toml`: Minimal vs Full Template

Every section in `config.toml` (`[defaults]`, `[safety]`, `[worktree]`, `[release]`, `[notifications]`, `[providers.*]`, `[[mirrors]]`) is **optional**.

=== "Minimal config (e.g., longer `push` timeout)"

    If you only want to tune global defaults (such as increasing `git_timeout_sec` for repositories with long `pre-push` hooks) without defining forge providers or mirror pipelines, create a minimal file with strict permissions:

    ```bash
    mkdir -p -m 700 "${XDG_CONFIG_HOME:-$HOME/.config}/mygit"
    install -m 600 /dev/null "${XDG_CONFIG_HOME:-$HOME/.config}/mygit/config.toml"
    cat <<'EOF' > "${XDG_CONFIG_HOME:-$HOME/.config}/mygit/config.toml"
    [defaults]
    git_timeout_sec = 900
    EOF
    ```

    This avoids placeholder providers in `mygit doctor` while immediately applying your settings to `mygit push`, `mygit up`/`sup`, `mygit refresh`, and `mygit mirror`.

=== "Full template (`mygit init`)"

    For multi-forge mirroring and provider setup, generate the full annotated `0600` template:

    ```bash
    mygit init
    # Overwrite an existing template explicitly:
    mygit init --force
    ```

---

## Section-by-Section Reference

### `[defaults]` — Execution, Concurrency & Timeouts

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `workers` | `integer` | `4` | `>= 1` | Default concurrent worker count for `mirror sync`, `workspace clone`, `refresh-all`, and `status-all` when `--workers` is not passed on the CLI. Values `< 1` fail with exit code `2`. |
| `git_timeout_sec` | `integer` | `300` | `>= 1` (seconds) | Per-command wall-clock timeout for Git subprocesses (`push`, `up`/`up-all`, `sup`/`sup-all`, `refresh`/`refresh-all`, `mirror status`/`sync`, `workspace clone`). **Includes total Git hook runtime** (such as `pre-commit` / `pre-push` test suites, linters, or Trivy scans). Exceeding the limit aborts with exit code `4`. Values `< 1` (`0` or negative) are rejected with exit code `2`. |
| `http_timeout_sec` | `integer` | `30` | `>= 1` (seconds) | Per-request timeout for forge REST API calls (`github`, `gitlab`, `forgejo`, `bitbucket`) used by `mirror status`, `mirror sync`, `workspace clone`, and `doctor`. `mygit upgrade` caps its PyPI check at `min(http_timeout_sec, 10)`. Values `< 1` fail with exit code `2`. |
| `cache_dir` | `string` (path) | `""` (unset) | Writable directory path (supports `~`) or omit | Optional persistent bare-repository mirror cache root (`<cache_dir>/<source>/<repo>.git`). When omitted or empty, each `mirror sync` uses an isolated temporary directory deleted automatically on exit. Overridable per run with `mirror sync --cache-dir PATH`. |

!!! tip "Tuning `git_timeout_sec` for Long `pre-push` Hooks"
    `mygit push` and `mygit up` run `git push` inside a single subprocess bounded by `git_timeout_sec` (`300` seconds by default). If a repository runs heavy `pre-push` hooks (full test suites, static analysis, container/Trivy scans) that take more than 5 minutes, set `git_timeout_sec = 900` (15 min) or `1200` (20 min) under `[defaults]`.

    - **Current scope note:** `mygit release tag --push` (and remote fetches inside `mygit release`) currently use the runner's `300s` default.
    - **Non-TTY SSH handshake:** When `stdin` is not a TTY, `mygit` appends `-o BatchMode=yes -o ConnectTimeout=15` to `GIT_SSH_COMMAND` (unless `GIT_SSH_COMMAND` already includes `BatchMode=yes`). That `15s` value only limits the initial SSH TCP/handshake connection, not the `pre-push` hook or data transfer duration.

---

### `[safety]` — Pre-Commit & Execution Guardrails

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `read_only` | `boolean` | `false` | `true` \| `false` | Blocks every mutating subcommand (`up`, `sup`, `push`, `refresh`, `unlock`, `reset-*`, `config`, `sconfig`, `init`, `remotes sync`, `wt create`/`clean`/`add`/`rm`, `mirror sync`, `workspace clone`, `timer install`/`remove`, `release start`/`tag`, `upgrade`, `agent-init --write`) with exit code `6`. Can also be forced per invocation with `MYGIT_READ_ONLY=1`. |
| `protected_branches` | `list[string]` | `["main", "master", "production"]` | List of branch names (without `refs/heads/`; `[]` disables) | Branches locked against destructive `mirror sync` overwrites (`--force` / `force_push = true`) and deletions (`--prune` / `prune = true`). Blocked with exit code `6` unless `--allow-protected` is explicitly passed. |
| `max_file_size_mb` | `integer` | `10` | `>= 1` (MiB) | Maximum file size scanned before committing in `mygit up` / `sup`. Files exceeding this limit abort with exit code `6` unless `--allow-risky` is passed. Values `< 1` fail with exit code `2`. |
| `block_secret_files` | `boolean` | `true` | `true` \| `false` | Enables pre-commit risk scanning in `mygit up` / `sup` for both path patterns (`secret_path_globs`) and embedded credential signatures (GitHub tokens, GitLab PATs, PEM private key blocks, AWS access keys in text files up to `1 MiB`). Also blocks matching files during `mygit wt create` file seeding unless `--allow-risky` is passed. |
| `secret_path_globs` | `list[string]` | `[".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519"]` | List of `fnmatch` globs | Filename patterns matched against both relative paths and basenames whenever `block_secret_files = true`. |

---

### `[worktree]` — Parallel Worktree Seeding

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `copy_files` | `list[string]` | `[]` | Repo-relative file paths (no `..`, no absolute paths, no escaping symlinks) | Files automatically copied from the main checkout into every new worktree created by `mygit wt create` (merged with any repeatable `--copy-file PATH` CLI flags). Path traversal fails with exit code `2`; files matching `[safety].secret_path_globs` fail with exit code `6` unless `--allow-risky` is passed. |

---

### `[release]` — SemVer Release Workflow Defaults

Used by `mygit release plan|start|notes|tag` (and short alias `mygit rel`).

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `base_branches` | `list[string]` | `["main", "master", "staging"]` | Non-empty list of branch names | Allowed branches from which `release plan` and `release start` can calculate or create a release branch. Running from any other branch or detached `HEAD` fails with exit code `2`. |
| `remote` | `string` | `"origin"` | Non-empty Git remote name | Remote used to fetch refs/tags before planning/tagging (unless `--no-fetch` is set) and to push the release branch (`-u`) + tag when `--push` is passed to `release tag`. |
| `tag_prefix` | `string` | `"v"` | Non-empty string (e.g. `"v"`, `"rel-"`) | Prefix used when scanning existing SemVer tags, naming release branches (`release/<prefix>X.Y.Z`, `bugfix/<prefix>X.Y.Z`, `hotfix/<prefix>X.Y.Z`), and creating new tags. |

*(All three `[release]` fields must be non-empty; empty values abort with exit code `2`.)*

---

### `[notifications]` — Post-Mirror Alerts

Non-fatal HTTP alerts dispatched after `mygit mirror sync` completes (skipped during `--dry-run`). Notification errors are recorded in the JSON report without altering a successful mirror exit code (`0`).

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `heartbeat_url` | `string` (URL) | `""` (unset) | `https://` URL (or `http://` if `allow_insecure_http = true`) | Pinged with HTTP `GET` **only on success** (`exit_code == 0`), e.g. Healthchecks.io UUID URL. |
| `failure_url` | `string` (URL) | `""` (unset) | `https://` URL (or `http://` if `allow_insecure_http = true`) | Called with HTTP `POST` and JSON summary (`event`, `ok`, `exit_code`, `summary`) **only on failure or partial failure** (`exit_code != 0`). |
| `webhook_url` | `string` (URL) | `""` (unset) | `https://` URL (or `http://` if `allow_insecure_http = true`) | Receives HTTP `POST` with the JSON sync summary after `mirror sync` (filtered by `on_failure_only`). |
| `ntfy_url` | `string` (URL) | `""` (unset) | `https://` URL (or `http://` if `allow_insecure_http = true`) | Sends HTTP `POST` to an `ntfy` topic with `Title: mygit mirror sync` and `Priority: high` on failure or `default` on success (filtered by `on_failure_only`). |
| `on_failure_only` | `boolean` | `false` | `true` \| `false` | When `true`, sends `webhook_url` and `ntfy_url` notifications only when `exit_code != 0`. (`heartbeat_url` and `failure_url` already branch on success vs failure.) |
| `timeout_sec` | `integer` | `10` | `>= 1` (seconds) | Per-target HTTP timeout (single attempt, no retries). Values `< 1` fail with exit code `2`. |
| `allow_insecure_http` | `boolean` | `false` | `true` \| `false` | Permits plain `http://` notification URLs (useful for local/LAN self-hosted receivers). When `false`, non-HTTPS URLs fail config validation with exit code `2`. |

---

### `[providers.<name>]` — Git Forges, SSH Hosts & Local Backups

Each table under `[providers.<name>]` defines a reusable provider profile referenced by `[[mirrors]]`, `mygit remotes sync`, `mygit workspace clone`, and `mygit doctor`.

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `type` | `string` | *(required)* | `"github"`, `"gitlab"`, `"forgejo"`, `"bitbucket"`, `"generic-ssh"`, `"local"` | Selects the provider adapter and URL builder. Unknown values fail with exit code `2`. |
| `git_host` | `string` | *(required except `local`)* | Hostname (e.g. `"github.com"`, `"codeberg.org"`, `"git.internal"`) | Host used to build SSH clone/push URLs. Ignored for `type = "local"`. |
| `namespace` *(alias: `username`)* | `string` | *(required except `local`)* | User, org, GitLab group/subgroup (`"org/sub"`), or Bitbucket workspace | Account/group owner on the forge. If `namespace` is omitted, `username` is accepted as an equivalent alias. Optional for `type = "local"`. |
| `base_url` | `string` (URL) | Per-type default | `https://` URL (or `http://` with `allow_insecure_http = true`) | REST API endpoint override. Defaults when omitted: `github` -> `https://api.github.com`, `gitlab` -> `https://gitlab.com`, `forgejo` -> `https://<git_host>`, `bitbucket` -> `https://api.bitbucket.org/2.0`. Unused by `generic-ssh` and `local`. |
| `token_env` | `string` | `""` | Environment variable name (e.g. `"MYGIT_GITHUB_TOKEN"`) | **Priority 1** API token source. Reads the token from the specified environment variable. |
| `token_file` | `string` (path) | `""` (unset) | Path to a `0600` file (supports `~`) | **Priority 2** API token source (first line trimmed). Fails with exit code `2` if permissions exceed `0600`, or exit code `4` if missing. |
| `token_cmd` | `list[string]` | `[]` | Argument list (no shell, `10s` timeout) | **Priority 3** API token source, e.g. `["pass", "show", "tokens/github"]` (first stdout line trimmed). Fails with exit code `4` if executable is missing, exits non-zero, or times out. |
| `auth_username` | `string` | `""` | Account username (Bitbucket) | Used by `type = "bitbucket"`: when set, authenticates via HTTP `Basic` (`auth_username:token`, Base64 payload automatically redacted); when empty, sends `Authorization: Bearer <token>`. |
| `ssh_user` | `string` | `"git"` | Non-empty SSH login user | SSH username used in generated Git URLs (blank values fall back to `"git"`). |
| `ssh_port` | `integer` | `22` | `1..65535` | SSH port. Port `22` emits `<ssh_user>@<git_host>:<namespace>/<repo>.git`; any other port emits `ssh://<ssh_user>@<git_host>:<ssh_port>/<namespace>/<repo>.git`. Out-of-range values fail with exit code `2`. |
| `verify_tls` | `boolean` | `true` | `true` \| `false` | Verifies HTTPS TLS certificates on API requests. Set `false` only for private/self-signed certificates on trusted networks. |
| `allow_insecure_http` | `boolean` | `false` | `true` \| `false` | Allows `http://` in `base_url` (e.g., local test labs). When `false`, plain `http://` fails config validation with exit code `2`. |
| `path` | `string` (path) | *(required for `local`)* | Local or mounted directory path (supports `~`) | Root directory for `type = "local"` bare repositories (`<path>/<repo>.git`). Ignored for non-local provider types. |

#### Supported Provider Types

| `type` | Forge / Target | Transport & API |
| :--- | :--- | :--- |
| `github` | GitHub / GitHub Enterprise | REST v3 (`Link` pagination) + SSH Git |
| `gitlab` | GitLab Cloud & self-hosted (including groups/subgroups) | REST v4 (`X-Next-Page`, direct namespace lookup) + SSH Git |
| `forgejo` | Forgejo, Codeberg, Gitea | REST v1 (`page`/`limit` pagination) + SSH Git |
| `bitbucket` | Bitbucket Cloud | REST 2.0 (`next` links, Bearer or Basic auth) + SSH Git |
| `generic-ssh` | Any SSH Git host (supports `--repo <name>` without API listing) | Pure SSH Git (`0` REST calls) |
| `local` | Local disk / NAS cold-backup bare directory (`path = "..."`) | Local bare Git (`0` HTTP calls) |

#### Token Resolution Precedence

For each API-enabled provider (`github`, `gitlab`, `forgejo`, `bitbucket`), `mygit` resolves tokens in strict order:

1. `token_env` — environment variable name (recommended for CI and local shells)
2. `token_file` — path to a single-token file (`0600` enforced)
3. `token_cmd` — argument list executed **without a shell** (timeout `<= 10s`), e.g. `["pass", "show", "tokens/github"]`

Resolved tokens (including Base64 Basic auth payloads for Bitbucket) are automatically redacted from `stdout`, `stderr`, and `--json` output.

---

### `[[mirrors]]` — Directional Mirror Pipelines

Define one or more `[[mirrors]]` tables for direction-agnostic mirroring (`source -> targets`).

| Key | Type | Default | Valid Values | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `name` | `string` | *(required)* | Unique non-empty pipeline name | Identifier used in `mirror status <name>`, `mirror sync <name>`, and `timer install --pipeline <name>`. Duplicate names fail with exit code `2`. |
| `source` | `string` | *(required)* | Key from `[providers.<name>]` | Source provider to discover and fetch repositories from. |
| `targets` | `list[string]` | *(required)* | Non-empty list of `[providers.<name>]` keys (none equal to `source`) | One or more destination providers synced from `source`. |
| `include_private` | `boolean` | `true` | `true` \| `false` | Includes private repositories discovered on `source`. |
| `include_forks` | `boolean` | `false` | `true` \| `false` | Includes forked repositories discovered on `source`. |
| `include_archived` | `boolean` | `false` | `true` \| `false` | Includes archived repositories discovered on `source`. |
| `include` | `list[string]` | `[]` | List of `fnmatch` globs (e.g. `["api-*", "mygit"]`) | Allowlist filter on repository names. When non-empty, only repositories matching at least one pattern are mirrored. |
| `exclude` | `list[string]` | `[]` | List of `fnmatch` globs (e.g. `["tmp-*", "archive-*"]`) | Denylist filter applied after `include` to exclude matching repositories. |
| `create_missing` | `boolean` | `true` | `true` \| `false` | Creates missing destination repositories automatically (via forge API or `git init --bare` for `local`). When `false`, missing targets are reported as `SKIPPED` (`MISSING_IN_TARGET`). |
| `prune` | `boolean` | `false` | `true` \| `false` | Passes `--prune` on mirror pushes to delete destination refs removed from `source`. Still guarded by `[safety].protected_branches` unless `--allow-protected` is passed. Can also be enabled per run via `--prune`. |
| `force_push` | `boolean` | `false` | `true` \| `false` | Uses forced refspecs (`+refs/heads/*`, `+refs/tags/*`) instead of fast-forward safe refspecs. Still guarded by `[safety].protected_branches` unless `--allow-protected` is passed. Can also be enabled per run via `--force`. |
| `rename` | `table[string -> string]` | `{}` | `{ "SourceName" = "target-slug" }` (non-empty strings) | Explicit source-to-target repository name mapping applied before target slug normalization. |

---

## Environment Variables

`mygit` honors the following environment variables across commands:

| Variable | Accepted Values | Effect & Precedence |
| :--- | :--- | :--- |
| `MYGIT_CONFIG` | File path (supports `~`) | Overrides the default `config.toml` path (overridden by `--config PATH`). |
| `XDG_CONFIG_HOME` | Directory path | Base directory for default `$XDG_CONFIG_HOME/mygit/config.toml` and `systemd --user` timer units (`$XDG_CONFIG_HOME/systemd/user`). Defaults to `~/.config`. |
| `XDG_CACHE_HOME` | Directory path | Base directory for passive update-check cache (`$XDG_CACHE_HOME/mygit/update-check.json`). Defaults to `~/.cache`. |
| `MYGIT_READ_ONLY` | Truthy: `1`, `true`, `yes`, `on` (case-insensitive) | Forces `[safety].read_only = true` (blocks all mutating commands with exit code `6`) and disables passive update checks. |
| `MYGIT_NO_UPDATE_CHECK` | Truthy: `1`, `true`, `yes`, `on` | Disables the passive 24-hour PyPI update notice on interactive TTYs (`0` HTTP calls). |
| `CI` | Truthy: `1`, `true`, `yes`, `on` | Automatically disables passive interactive update notices in CI environments. |
| `NO_COLOR` | Any value (when present) | Disables ANSI colors in human terminal output. |
| `SSH_AUTH_SOCK` | Unix socket path | Inspected read-only by `mygit doctor` (`ssh-add -l`, `5s` timeout) and inherited by SSH transport. |
| `GIT_SSH_COMMAND` | SSH command string | Inherited by Git subprocesses. In non-TTY runs, `mygit` appends `-o BatchMode=yes -o ConnectTimeout=15` unless `BatchMode=yes` is already present. |
| `<provider.token_env>` | Forge API token | Any custom variable name declared in `[providers.<name>].token_env` (e.g. `MYGIT_GITHUB_TOKEN`). |

---

## Complete Annotated Example

```toml
[defaults]
workers = 4
git_timeout_sec = 300       # Increase (e.g. 900) for repos with long pre-push hooks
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
# Optional opt-in relative files copied into newly created worktrees
# (secret globs remain blocked unless --allow-risky is passed)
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
# timeout_sec = 10
# allow_insecure_http = false

[providers.gitlab_home]
type = "gitlab"
base_url = "https://git.example.internal"
git_host = "git.example.internal"
ssh_user = "git"
ssh_port = 22
verify_tls = true
allow_insecure_http = false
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
include = []
exclude = ["sandbox-*"]
create_missing = true
prune = false
force_push = false
# Optional explicit target repository renames (source_name = "target-slug")
# rename = { "Legacy.Repo" = "legacy-repo" }
```

## Verifying Configuration

Run `mygit doctor` to check `git`, `ssh-agent` loaded key count, `config.toml` permissions, SSH connectivity, and API authentication per provider:

```bash
mygit doctor
mygit doctor --json
```
