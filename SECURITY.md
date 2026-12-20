# 🔒 Security Policy — mygit

## Supported Versions
| Version | Supported |
| :--- | :--- |
| `2.4.x` | ✅ Yes |
| `2.3.x` | ⚠️ Maintenance (upgrade to `2.4.x`) |
| `2.2.x` | ⚠️ Maintenance (upgrade to `2.4.x`) |
| `2.0.x` | ⚠️ Maintenance (upgrade to `2.4.x`) |
| `1.4.x` | ❌ Legacy archive (preserved on tag `v1.4`) |

## Active Security Controls (QA-11X / DISA STIG V6R5 / OWASP ASVS 5.0)
- **Credential Hygiene (`REQ-002`, `REQ-023`, `REQ-032`):** API tokens are resolved strictly via `token_env -> token_file (0600 enforced) -> token_cmd` (argument list, no shell, `10s` timeout), never persisted in `.git/config`, process arguments, or `stdout`/`stderr`/JSON outputs (automatic secret redaction, including Base64 Basic auth credentials).
- **Config Permissions & Transport (`REQ-001`, `REQ-002`, `REQ-030`):** `config.toml` and `token_file` require `0600` permissions; REST API and `[notifications]` webhook endpoints enforce `https://` unless `allow_insecure_http = true` is explicitly configured for local labs; Git transport uses SSH with `BatchMode=yes` in non-interactive environments.
- **Pre-Commit, Worktree, Release & Mirror Guardrails (`REQ-017`, `REQ-022`, `REQ-029`, `REQ-036`, `REQ-037`):** Scans working trees (or staged files with `--staged`) for sensitive files (`.env`, `*.pem`, `*.key`, token patterns) and oversized files before committing; worktree file seeding rejects path traversal (`..`, absolute paths, escaping symlinks) and blocks `secret_path_globs` unless `--allow-risky` is passed; `MYGIT_READ_ONLY=1` blocks all mutations (`up`, `push`, `mirror sync`, `agent-init --write`, `workspace clone`, `timer install|remove`, `release start`, `release tag`); `release tag` rejects interactive editor execution in non-TTY environments without `--no-edit` or `--notes-file` (exit code `6`) and never auto-pushes; `mirror sync` uses fast-forward safe pushes by default (reporting `DIVERGED`) and guards `safety.protected_branches` against destructive `--prune` and `--force`.
- **Safe Execution, Self-Upgrade & Read-Only Diagnostics (`REQ-035`, `REQ-038`, `REQ-041`):** Zero shell interpretation (`subprocess.Popen`/`run` argument lists via `shlex.split` for `GIT_EDITOR` and installer-detected `upgrade` commands; process-group termination on Git timeout; `protocol.ext.allow=never` and `core.fsmonitor=false`), strict TOML boolean/integer parsing, same-origin pagination checks with link-local metadata blocking (`169.254.0.0/16`, `fd00:ec2::254`) and byte/page caps, `O_NOFOLLOW` config/token reads and atomic `0600` state writes, `mygit upgrade` HTTPS enforcement with `MYGIT_READ_ONLY=1` and non-TTY confirmation (`exit 6`), systemd-escaped units (`%%`, `--` before pipeline) returning `exit 5` when `systemctl` fails, read-only `ssh-agent` inspection in `mygit doctor` (`ssh-add -l` with `5s` timeout), locked `0700` persistent cache directories for concurrent mirroring, and non-root offline ephemeral Docker QA (`Rule Zero`).

## Reporting Vulnerabilities
Please report security issues privately to the maintainer (`Jesus Palencia <sinfallas@gmail.com>`, `@sinfallas`) or via GitHub private vulnerability reporting prior to public disclosure.
