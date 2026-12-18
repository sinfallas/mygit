# AI Coding Agent Playbook

This guide is a machine-readable reference so AI coding agents (Claude Code, Codex, Cursor, Antigravity, Gemini CLI, Aider, or custom orchestrators) can discover and use `mygit` with minimal token overhead and strict safety guardrails.

!!! tip "Plain-Text LLM Endpoints"
    - Index (`<= 4 KB`): [`https://mygit.sinfallas.org/llms.txt`](https://mygit.sinfallas.org/llms.txt)
    - Complete Markdown corpus: [`https://mygit.sinfallas.org/llms-full.txt`](https://mygit.sinfallas.org/llms-full.txt)

## 1. Discovery & Automated Installation (`agent-init`)

Verify availability and inspect commands, global flags, exit codes, and active `[safety]` rules (filter with `--command <prefix>` to save ~77% tokens):

```bash
command -v mygit && mygit capabilities --json

# Inspect a single command family (~987 bytes instead of ~3.7 KB)
mygit capabilities --command release --json
```

If `mygit` is missing (always obtain explicit user approval before installing software on a host or sandbox):

- **Ubuntu 24.04 / 26.04 LTS (PPA):** `sudo add-apt-repository -y ppa:sinfallas/stuff && sudo apt update && sudo apt install -y mygit`
- **PyPI (`uv` / `pipx` — Linux, macOS, Windows, containers):** `uv tool install mygit-cli` or `pipx install mygit-cli` (or ephemeral zero-install: `uvx --from mygit-cli mygit context --json`)

Generate or idempotently install the compact instruction block into `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`:

```bash
mygit agent-init --format agents-md --write AGENTS.md --json
mygit agent-init --format claude --write CLAUDE.md --check --json
```

## 2. Task-to-Command Decision Matrix

Use these commands **with `--json`** instead of verbose raw `git` calls to cut context token usage by ~60–96%:

| Agent Goal | Recommended `mygit` Command | Benefit |
| :--- | :--- | :--- |
| Orient in a repository | `mygit context --recent 5 --with-diff-stat --json` | Replaces `status`, `branch`, `remote -v`, `worktree list`, `stash list`, `log -n 5`, and `diff --stat` in **1 call (`<= 4 KB`)**. |
| Review working-tree or PR changes | `mygit diff-summary --json` (or `--stat-only` / `--staged` / `--base main`) | Returns per-file `+ins/-del`, capped hunk headers (`--max-hunks 5`), and untracked files while skipping lockfiles, snapshots & binaries (**up to -96% vs raw `git diff`**). |
| Read recent commit history | `mygit log-compact -n 10 --json` (or `--since <ref>`) | Single-line `sha7\|YYYY-MM-DD\|author\|subject` bounded to `<= 2 KB`. |
| Survey a multi-repo directory | `mygit status-all --only-dirty --workers 4 --json` | Parallel read-only scan across immediate subdirectories bounded to `<= 4 KB`. |
| Isolate a parallel subagent task | `mygit wt create feat/<task> --base main --copy-file env.example --json` | Creates branch + sibling worktree + seeds safe config files while blocking secret globs. |
| Monitor active subagent worktrees | `mygit wt list --json` | Returns `path`, `branch`, `head`, `dirty`, `ahead`, `behind`, and `counts` in 1 call. |
| Clean up merged subagent worktrees | `mygit wt clean --merged --json` | Removes clean merged worktrees; skips dirty ones safely (`DIRTY_SKIPPED`). |
| Stage-safe commit & push | `mygit up "<msg>" --staged --quiet-ok --json` | Skips `git add -A`, scans staged files for secrets/oversized blobs, pushes `HEAD` only (`-u` if needed), and emits ~90 bytes on OK. |
| Push to multiple remotes | `mygit push --all-remotes --quiet-ok --json` | Tracks failed remotes for `--retry-failed` with compact OK output (raise `[defaults].git_timeout_sec` in [Configuration](../guides/configuration.md) for repos with long `pre-push` hooks). |
| Audit / sync forge mirrors | `mygit mirror status --json` / `mygit mirror sync --dry-run --json` | Zero-write drift check before syncing; fast-forward safe by default. |
| Plan or cut a SemVer release | `mygit release plan feat --json`, `mygit release start feat --worktree --quiet-ok --json`, `mygit release notes --json`, `mygit release tag --no-edit --quiet-ok --json` | Collision-free SemVer reservation, byte-capped Conventional Commit notes, and non-TTY-safe verbatim tagging (never auto-pushes unless `--push` is passed). |
| Check for CLI updates (read-only) | `mygit upgrade --check --json` | Detects installer (`uv-tool`, `pipx`, `pip`, `deb-apt`, `source`) and compares against PyPI without mutating anything. |
| Sandbox a read-only subagent | `MYGIT_READ_ONLY=1 mygit <cmd> --json` | Guarantees every mutating command aborts immediately with exit code `6` (and disables passive update checks). |

## 3. JSON Envelope Contract

Every subcommand emits a single valid JSON object on `stdout` when `--json` is passed (minified by default; pass `--pretty` for indented output):

```json
{"schema_version":"1.0","command":"up","ok":true,"exit_code":0,"data":{"status":"ok","failed":0}}
```

On failure (`ok: false`), `errors` and `hints` are always populated — even when `--quiet-ok` is set (**Pass-Quiet / Fail-Verbose**):

```json
{"schema_version":"1.0","command":"up","ok":false,"exit_code":6,"data":{"findings":[{"path":".env","reason":"secret_path_glob"}]},"errors":["Pre-commit safety guardrail blocked risky files: .env (secret_path_glob)"],"hints":["Remove or ignore these files, or re-run with --allow-risky."]}
```

See [Semantic Exit Codes](../reference/exit-codes.md) for the exact action table (`0`, `1`, `2`, `4`, `5`, `6`).

## 4. Recommended Prompt Snippet (`AGENTS.md` / `CLAUDE.md` / `.cursorrules`)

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
