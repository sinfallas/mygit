# Quick Start

## 1. Daily Human Workflows (Zero Config)

Most everyday commands run out of the box inside any Git repository — no `config.toml` needed:

```bash
# Scan for secrets/oversized files, commit dirty changes, and push current branch
mygit up "feat: add login"

# Commit only already-staged changes and GPG-sign the commit
mygit sup "fix: validate token" --staged

# Fetch --all --tags --prune and rebase with autostash
mygit refresh

# Concise repository overview (branch, dirty counts, ahead/behind, worktrees, locks)
mygit context

# List touched files (+ins/-del) skipping lockfiles and binaries
mygit diff-summary

# Scan every immediate Git repository in the current workspace folder
mygit status-all
```

!!! tip "Discoverable CLI Help"
    Run `mygit <command> --help` to see everyday human options first, with `AI / Automation options` cleanly separated at the bottom.

!!! note "Long `pre-push` Hooks & Custom Timeouts"
    Git commands use a default `300s` timeout (`[defaults].git_timeout_sec`). If a repository runs heavy `pre-push` hooks (test suites, linters, Trivy scans), create a minimal `0600` `~/.config/mygit/config.toml` setting `git_timeout_sec = 900` — see [Configuration (`config.toml`)](../guides/configuration.md).

## 2. Multi-Forge Mirroring Setup (`config.toml`)

To mirror repositories across GitHub, GitLab (cloud or self-hosted), Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh`, or local bare backups:

1. **Generate a `0600` declarative config** at `~/.config/mygit/config.toml`:

   ```bash
   mygit init
   ```

2. **Supply forge API tokens via environment variables** (or `token_file` with `0600` permissions / `token_cmd` argument list — tokens are never stored in `.git/config` or printed in logs):

   ```bash
   export MYGIT_GITHUB_TOKEN="..."
   export MYGIT_GITLAB_TOKEN="..."
   ```

3. **Verify Git, `ssh-agent`, config permissions, SSH, and API connectivity:**

   ```bash
   mygit doctor
   ```

4. **Audit mirror drift read-only, preview, and sync:**

   ```bash
   mygit mirror status
   mygit mirror sync --dry-run
   mygit mirror sync
   ```

## Next Steps

- Configure providers, safety guardrails, and notifications in [Configuration (`config.toml`)](../guides/configuration.md).
- Learn safe mirroring and `systemd --user` timers in [Multi-Forge Mirroring](../guides/mirroring.md).
- Set up SemVer releases and parallel worktrees in [Releases & Worktrees](../guides/releases-and-worktrees.md).
- Integrate with LLM coding agents in the [AI Coding Agent Playbook](../ai-agents/playbook.md).
