# Command Reference

Run `mygit <command> --help` for full option details, or `mygit capabilities --command <prefix> --json` for machine-readable discovery. Global flags accepted across subcommands: `--config PATH`, `--json`, `--pretty` (plus root `--version`). See [Configuration (`config.toml`)](../guides/configuration.md) for all config keys, defaults, and environment variables.

## Daily Workflows & Maintenance

| Command | Description |
| :--- | :--- |
| `mygit up [msg]` / `up-all [msg]` | Runs `[safety]` checks, commits only when dirty, and pushes `HEAD` by default (`--staged`, `--sign`, `--tags`, `--all-remotes`, `--all-branches`, `--dry-run`, `--allow-risky`, `--quiet-ok`). |
| `mygit sup [msg]` / `sup-all [msg]` | GPG-signed (`-S`) alias of `up` / `up-all`. |
| `mygit refresh` / `refresh-all [--workers N]` | Runs `git fetch --all --tags --prune` and `git pull --rebase --autostash` (parallel `--workers` on `refresh-all`, `--dry-run`, `--quiet-ok`). |
| `mygit unlock` / `unlock-all [--dry-run]` | Deletes stale `*.lock` files strictly inside `.git/` (never touches working-tree lockfiles). |
| `mygit reset-soft` / `reset-hard --yes` | Resets `HEAD~1` (`reset-hard` requires confirmation or `--yes`). |
| `mygit config First Last email` | Configures Git `user.name` and `user.email` (`--local` optional). |
| `mygit sconfig <KEY_ID>` | Enables GPG commit signing (`--local` optional). |
| `mygit init [--force]` | Generates an English `~/.config/mygit/config.toml` template with `0600` permissions. |
| `mygit doctor` | Inspects `git`, `ssh-agent` loaded keys, `config.toml` permissions, SSH connectivity, and provider API auth (`PASS` / `FAIL` / `SKIPPED`). |
| `mygit upgrade [--check] [--yes]` | Checks PyPI (`mygit-cli`) over HTTPS and upgrades `uv tool` / `pipx` / `pip` installs safely; refuses to mutate `.deb`/`apt` or source checkouts and prints exact manual commands. |

## SemVer Release Workflow (`mygit release` / `mygit rel`)

| Command | Description |
| :--- | :--- |
| `mygit rel plan <type> [--step N] [--no-fetch] [--json]` | Read-only collision-free SemVer calculation (`major\|minor\|patch\|feat\|fix\|hotfix\|rls`, `step >= 1`). |
| `mygit rel start <type> [--step N] [--worktree] [--no-fetch] [--dry-run] [--quiet-ok] [--json]` | Creates `<prefix>/<tag>` (`release/`, `bugfix/`, `hotfix/`) and persists release metadata; optional isolated `--worktree`. |
| `mygit rel notes [--from TAG] [--to HEAD] [--max-bytes 4096] [--include-markdown] [--json]` | Read-only Conventional Commits grouping excluding merge commits, bounded to `<= max_bytes`. |
| `mygit rel tag [--no-edit] [--notes-file PATH] [--sign] [--push] [--dry-run] [--no-fetch] [--max-bytes 4096] [--quiet-ok] [--json]` | Creates annotated or GPG-signed (`-s`) tag with `--cleanup=verbatim`; pushes branch + tag only when `--push` is explicitly passed. |

## Parallel Worktrees

| Command | Description |
| :--- | :--- |
| `mygit wt create <branch> [--base main] [--path auto] [--copy-file PATH] [--allow-risky]` | Creates branch if missing, attaches worktree, and seeds allowed relative files while blocking traversal and secret globs. |
| `mygit wt clean [--merged] [--dry-run]` | Prunes orphaned or merged secondary worktrees while skipping dirty ones (`DIRTY_SKIPPED`). |
| `mygit wt list` / `wt-list`, `wt add` / `wt-add`, `wt rm` / `wt-rm` | Lists worktrees with `dirty`/`ahead`/`behind`/`counts` metadata (`--json`) and manages worktree paths. |

## Multi-Remote & Mirroring

| Command | Description |
| :--- | :--- |
| `mygit push [--all-remotes \| --remotes a,b] [--all-branches] [--tags] [--dry-run] [--retry-failed] [--quiet-ok]` | Pushes `HEAD` (`-u` if absent) by default unless `--all-branches` is passed; tracks failed remotes for `--retry-failed`. Timeout is controlled by `[defaults].git_timeout_sec` (default `300s`). |
| `mygit remotes sync [--providers a,b] [--repo-name NAME] [--dry-run] [--force]` | Aligns local SSH remotes with `config.toml` without overwriting conflicts unless `--force` is passed. |
| `mygit mirror status [pipeline] [--repo X]` | Read-only drift audit (`IN_SYNC`, `OUT_OF_DATE`, `MISSING_IN_TARGET`, `EMPTY_SOURCE`) honoring `rename` and slug normalization. |
| `mygit mirror sync [pipeline] [--repo X] [--dry-run] [--force] [--prune] [--allow-protected] [--workers N] [--cache-dir PATH] [--quiet-ok]` | Lock-free isolated bare sync, fast-forward safe `refs/heads/*` + `refs/tags/*`, `DIVERGED` + protected-branch guards, `429`/`5xx` retries, and `[notifications]`. |
| `mygit workspace clone <provider> [--dir PATH] [--include GLOB] [--exclude GLOB] [--include-forks] [--include-archived] [--workers N] [--dry-run] [--quiet-ok]` | Bulk-clones missing repositories concurrently from any API provider, skipping existing directories (`SKIPPED_EXISTS`). |
| `mygit timer install\|status\|remove [--on-calendar hourly] [--pipeline NAME] [--unit-dir PATH] [--dry-run]` | Manages non-root Linux `systemd --user` timers for scheduled `mirror sync`. |

## Token-Efficient AI Agent Views & Flags

| Command / Flag | Description |
| :--- | :--- |
| `--json` / `--pretty` | Universal minified JSON envelope omitting empty `errors`/`hints` and deduplicating `data.exit_code`; pass `--pretty` for indented inspection. |
| `--quiet-ok` | Pass-Quiet / Fail-Verbose output on mutating commands (`up`, `refresh`, `push`, `mirror sync`, `workspace clone`, `release start`, `release tag`). |
| `mygit context [--recent N] [--with-diff-stat] --json` | Single-call compact repository snapshot (`<= 4 KB`) replacing 5–6 separate `git` commands. |
| `mygit diff-summary [--base REF] [--staged] [--include-lockfiles] [--stat-only] [--max-hunks 5] [--max-bytes 4096] --json` | Per-file `+ins/-del` counts + capped hunk headers excluding lockfiles, snapshots, and binaries (unless `--include-lockfiles`) under a strict byte cap. |
| `mygit log-compact [-n 10] [--since REF] [--max-bytes 2048] --json` | Single-line `sha7\|YYYY-MM-DD\|author\|subject` history (lines capped at 140 chars) under a strict byte cap. |
| `mygit status-all [--only-dirty] [--workers N] [--max-bytes 4096] --json` | Parallel read-only workspace summary across immediate Git subdirectories under a strict byte cap. |
| `mygit agent-init [--format agents-md\|claude\|cursor] [--write PATH] [--check] --json` | Emits, checks, or idempotently writes a compact (`<= 2 KB`) AI instruction block. |
| `mygit capabilities [--command PREFIX] --json` | Machine-readable discovery of version, `global_flags`, commands, exit codes, and active `[safety]` policy. |
