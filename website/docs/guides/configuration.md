# Declarative Configuration (`config.toml`)

`mygit` loads its declarative configuration from `~/.config/mygit/config.toml` (overridable via `--config PATH` or `MYGIT_CONFIG`).

!!! warning "Strict `0600` File Permissions Required"
    `config.toml` and any referenced `token_file` **must** have owner-only permissions (`chmod 600`). If group or world bits are set (`mode & 0o077 != 0`), `mygit` aborts immediately with exit code `2` before running any Git or network operations.

Generate a ready-to-edit template:

```bash
mygit init
```

## Complete Example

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

## Token Resolution Precedence

For each API-enabled provider (`github`, `gitlab`, `forgejo`, `bitbucket`), `mygit` resolves tokens in strict order:

1. `token_env` — environment variable name (recommended for CI/local shells)
2. `token_file` — path to a single-token file (`0600` enforced)
3. `token_cmd` — argument list executed **without a shell** (timeout `<= 10s`), e.g. `["pass", "show", "tokens/github"]`

Resolved tokens (including Base64 Basic auth payloads for Bitbucket) are automatically redacted from `stdout`, `stderr`, and `--json` output.

## Supported Provider Types

| `type` | Forge / Target | Transport & API |
| :--- | :--- | :--- |
| `github` | GitHub / GitHub Enterprise | REST v3 (`Link` pagination) + SSH Git |
| `gitlab` | GitLab Cloud & self-hosted (including groups/subgroups) | REST v4 (`X-Next-Page`, direct namespace lookup) + SSH Git |
| `forgejo` | Forgejo, Codeberg, Gitea | REST v1 (`page`/`limit` pagination) + SSH Git |
| `bitbucket` | Bitbucket Cloud | REST 2.0 (`next` links, Bearer or Basic auth) + SSH Git |
| `generic-ssh` | Any SSH Git host (supports `--repo <name>` without API listing) | Pure SSH Git (`0` REST calls) |
| `local` | Local disk / NAS cold-backup bare directory (`path = "..."`) | Local bare Git (`0` HTTP calls) |

## Verifying Configuration

Run `mygit doctor` to check `git`, `ssh-agent` loaded key count, `config.toml` permissions, SSH connectivity, and API authentication per provider:

```bash
mygit doctor
mygit doctor --json
```
