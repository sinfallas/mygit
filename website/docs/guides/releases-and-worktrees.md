# SemVer Releases & Parallel Worktrees

## SemVer Release Workflow (`mygit rel` / `mygit release`)

`mygit` includes a local-first SemVer release workflow that prevents version collisions across local branches, remote branches, and tags, generates Conventional Commit release notes, and tags cleanly without ever auto-pushing unless requested.

Both `mygit release` and its short alias `mygit rel` are supported.

### 1. Plan the Next Version (Read-Only)

```bash
mygit rel plan feat        # minor bump -> release/vX.Y.0
mygit rel plan fix         # patch bump -> bugfix/vX.Y.Z
mygit rel plan hotfix      # patch bump -> hotfix/vX.Y.Z
mygit rel plan major       # major bump -> release/vX.0.0
mygit rel plan patch --step 2 --json
```

`plan` checks that the working tree is clean on an allowed `[release].base_branches` branch, scans `refs/tags`, `refs/heads`, and `refs/remotes` to skip already-reserved versions (starting cleanly from `v0.0.0` if no tags exist), and warns when the latest tag is not an ancestor of `HEAD`.

### 2. Start a Release Branch (Optional Isolated Worktree)

```bash
# Create release/vX.Y.Z branch in current checkout
mygit rel start feat

# Or create it directly in an isolated sibling worktree
mygit rel start feat --worktree --quiet-ok
```

`start` persists `branch.<name>.mygit-release-base` and `branch.<name>.mygit-release-type` metadata in local Git config and respects `MYGIT_READ_ONLY=1` (exit code `6`).

### 3. Generate Conventional Commit Notes (Read-Only)

```bash
mygit rel notes
mygit rel notes --from v2.3.0 --to HEAD --max-bytes 4096 --json
```

Groups non-merge Conventional Commits into `Breaking Changes`, `Features`, `Fixes`, `Performance`, `Refactor`, and `Chores` under a strict `--max-bytes` budget. In `--json` mode, duplicate Markdown is omitted by default (pass `--include-markdown` to include it).

### 4. Cut the Release Tag (Local-First)

```bash
# Local annotated tag (never auto-pushes)
mygit rel tag --no-edit

# GPG-signed tag with explicit notes file
mygit rel tag --sign --notes-file RELEASE_NOTES.md

# Tag AND push release branch (-u) + tag in one opt-in step
mygit rel tag --no-edit --push
```

!!! warning "Non-TTY Editor Protection"
    In non-TTY / automated runs, `mygit rel tag` requires `--no-edit` or `--notes-file PATH`; otherwise it aborts immediately with exit code `6` instead of hanging on `GIT_EDITOR`. Tags are always created with `--cleanup=verbatim` and duplicate tags are rejected with exit code `2`.

Customize `base_branches`, `remote`, and `tag_prefix` under `[release]` in [Configuration (`config.toml`)](configuration.md). *(Note: `mygit rel tag --push` and release remote fetches currently use the `300s` runner default timeout.)*

---

## Parallel Worktrees (`mygit wt`)

Run multiple feature branches or AI coding subagents side-by-side in isolated sibling worktrees without stashing or switching branches in your main checkout.

```bash
# Create branch (if missing), attach worktree, and seed allowed relative config files
mygit wt create feat/auth --base main --copy-file env.example

# List all worktrees with branch, short HEAD, dirty state, ahead/behind & file counts
mygit wt list --json

# Prune orphaned or merged secondary worktrees (skips dirty worktrees safely as DIRTY_SKIPPED)
mygit wt clean --merged --dry-run
mygit wt clean --merged
```

### Worktree File-Seeding Guardrails
- Relative files configured in `[worktree].copy_files` or passed via `--copy-file` are validated against path traversal (`..`, absolute paths, escaping symlinks -> exit code `2`).
- Files matching `[safety].secret_path_globs` (such as `.env`, `*.pem`, `*.key`) are blocked with exit code `6` unless `--allow-risky` is explicitly passed.
- Legacy aliases `wt-list`, `wt-add`, and `wt-rm` remain supported for compatibility.
