# Why `mygit`?

Most tools in the Git ecosystem solve only **one** slice of the workflow — forge mirroring, multi-repo status, worktree isolation, or LLM output compression. **`mygit`** unifies all of them in a **single zero-dependency Python 3.11+ stdlib CLI** with deterministic safety guardrails and strict byte-capped JSON contracts.

## Comparison Against Similar Tools

| Capability | `mygit` (`mygit-cli`) | Gickup | gita / mani / myrepos | RTK (*Rust Token Killer*) | Worktrunk / Paradev |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Multi-forge mirroring** (GitHub, GitLab cloud/self-hosted, Forgejo/Codeberg/Gitea, Bitbucket, `generic-ssh`, `local` bare backups) | **Yes** (fast-forward safe default + `DIVERGED` + protected-branch guard) | Yes (typically `--mirror` force-oriented; daemon cron) | No | No | No |
| **Multi-repo workspace ops** (`status-all`, `refresh-all`, `up-all`, `workspace clone`) | **Yes** (parallel `--workers`, byte-capped JSON) | Backup-only | **Yes** (visual/YAML focus, no JSON byte caps) | No | No |
| **Token-efficient AI agent Git views** (`context`, `diff-summary`, `log-compact`, `--quiet-ok`) | **Yes** (Git-native structured minified JSON, skips lockfiles/binaries) | No | No | **Yes** (generic shell proxy across CLI tools) | Partial (`wt ls --json`) |
| **Parallel AI worktrees** (`wt create --copy-file`, enriched `wt list`, `wt clean --merged`) | **Yes** (with path-traversal & secret-glob blocking) | No | No | No | **Yes** (advanced IDE/hook automation) |
| **Pre-commit secret/size guardrails & `MYGIT_READ_ONLY=1`** | **Yes** (built-in, exit code `6`) | No | No | No | No |
| **SemVer release workflow** (`rel plan`, `start`, `notes`, `tag [--push]`) | **Yes** (collision-free ref scan + Conventional Commits) | No | No | No | No |
| **Zero runtime dependencies & Linux automation** | **Yes** (pure stdlib, Ubuntu PPA + PyPI, `systemd --user` timers) | Go binary (cron daemon) | Python / Go / Perl | Rust binary | Rust / Node |

## Key Concrete Advantages

### Safe Mirroring by Default
Unlike mirror tools that unconditionally force-push (`git push --mirror`), `mygit mirror sync` pushes clean `refs/heads/*` and `refs/tags/*` (excluding `refs/pull/*` and `refs/merge-requests/*`) using non-forced fast-forward refspecs. History conflicts are classified as `DIVERGED` (exit code `5`), and `safety.protected_branches` stay locked even when `--force` is passed unless `--allow-protected` is explicitly supplied.

### Zero Resident Daemon
Periodic mirroring uses native non-root Linux `systemd --user` timers (`mygit timer install`) paired with optional `[notifications]` webhooks and heartbeats (`healthchecks.io`, `ntfy`), consuming zero idle RAM.

### Built for Humans and LLMs Without Proxy Magic
Instead of intercepting arbitrary shell commands or requiring an MCP server, `mygit` gives humans clean terminal views and gives AI agents deterministic minified JSON envelopes, strict `--max-bytes` budgets, non-TTY fail-fast (`GIT_TERMINAL_PROMPT=0`, SSH `BatchMode=yes`), and `MYGIT_READ_ONLY=1` sandboxing out of the box.
