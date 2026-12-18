# mygit

**A zero-dependency Python 3.11+ standard-library CLI** for daily Git workflows, direction-agnostic multi-forge mirroring, parallel worktrees, SemVer releases, and token-efficient AI coding agent automation.

- **Zero external runtime dependencies** — runs anywhere Python 3.11+ and `git` are installed (Linux, macOS, Windows).
- **Safe by default** — pre-commit secret/file-size guardrails, non-forced fast-forward mirroring (`DIVERGED` detection + protected-branch locks), `0600` config enforcement, and `MYGIT_READ_ONLY=1` sandboxing.
- **Built for both humans and LLMs** — concise terminal summaries for humans and deterministic minified, byte-capped `--json` envelopes for AI coding agents.

---

## Install in Seconds

=== "PyPI (`uv` / `pipx`)"

    ```bash
    # Isolated CLI install with uv
    uv tool install mygit-cli

    # Or with pipx
    pipx install mygit-cli

    # Or run ephemerally without installing
    uvx --from mygit-cli mygit --help
    ```

=== "Ubuntu 24.04 & 26.04 LTS (PPA)"

    ```bash
    sudo add-apt-repository ppa:sinfallas/stuff
    sudo apt update
    sudo apt install mygit
    ```

=== "Local Source"

    ```bash
    pip install --no-build-isolation .
    # Or invoke directly from a checkout
    ./mygit --help
    ```

Verify the installation:

```bash
mygit --version
```

---

## Everyday Human Cheat Sheet

Most commands work immediately inside any Git repository with **zero configuration**:

```bash
mygit up "feat: add login"       # Safety scan + commit + push current branch
mygit refresh                    # Fetch --all --prune + pull --rebase --autostash
mygit context                    # Concise branch, dirty counts & sync state summary
mygit diff-summary               # Touched files (+ins/-del), skipping lockfiles & binaries
mygit status-all                 # Inspect every Git repo in the current directory
mygit rel start feat             # Start collision-free release/vX.Y.Z branch
mygit rel tag --push             # Create verbatim Conventional-Commit tag & push
mygit upgrade --check            # Check PyPI for a newer release
```

---

## Token-Efficient AI Coding Agents

Give Claude Code, Codex, Cursor, Antigravity, Gemini CLI, or custom agents structured, byte-capped Git context cutting token usage by 60–96%:

```bash
# 1. Inspect capabilities (filter by prefix for ~77% fewer tokens)
mygit capabilities --command release --json

# 2. Single-call repo snapshot (<= 4 KB) replacing 5–6 raw git commands
mygit context --recent 5 --with-diff-stat --json

# 3. Diff summary excluding lockfiles, snapshots & binaries (<= 4 KB)
mygit diff-summary --json

# 4. Install a compact instruction block into AGENTS.md / CLAUDE.md / .cursorrules
mygit agent-init --format agents-md --write AGENTS.md --json
```

!!! tip "Machine-Readable Documentation for AI Tools"
    Fetch [llms.txt](https://mygit.sinfallas.org/llms.txt) for a compact documentation index (`<= 4 KB`) or [llms-full.txt](https://mygit.sinfallas.org/llms-full.txt) for the complete documentation corpus in plain Markdown.

---

## Explore the Documentation

| Section | What You Will Find |
| :--- | :--- |
| [Installation](getting-started/installation.md) | Ubuntu Launchpad PPA, PyPI (`uv`, `pipx`, `pip`), source checkouts, and `mygit upgrade`. |
| [Quick Start](getting-started/quick-start.md) | Daily zero-config commands and 4-step multi-forge mirroring setup. |
| [Why mygit?](getting-started/why-mygit.md) | Capability matrix comparing `mygit` against Gickup, gita/mani/myrepos, RTK, and Worktrunk. |
| [Configuration](guides/configuration.md) | Complete `~/.config/mygit/config.toml` reference for providers, safety, release, and notifications. |
| [Multi-Forge Mirroring](guides/mirroring.md) | GitHub, GitLab, Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh`, local bare backups, and `systemd --user` timers. |
| [Releases & Worktrees](guides/releases-and-worktrees.md) | Collision-free SemVer releases (`mygit rel`) and parallel worktree orchestration (`mygit wt`). |
| [Command Reference](reference/commands.md) | Complete catalog of subcommands and flags. |
| [Semantic Exit Codes](reference/exit-codes.md) | Deterministic exit codes (`0`, `1`, `2`, `4`, `5`, `6`) and recovery rules. |
| [AI Agent Playbook](ai-agents/playbook.md) | Task-to-command matrix, JSON envelope contract, `MYGIT_READ_ONLY=1`, and prompt snippets. |
