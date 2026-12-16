# Changelog

All notable changes to **mygit** are documented in this file (Keep a Changelog / SemVer).

## [Unreleased]

### Added
- Complete rewrite to **mygit v2.0.0** in pure Python 3.11+ stdlib (`dependencies = []`, standard `pyproject.toml` console entry point `mygit = "mygit.cli:main"`), with all CLI output, documentation, and governance in English.
- Declarative `~/.config/mygit/config.toml` configuration enforcing `0600` permissions, direction-agnostic provider profiles (`github`, `gitlab` cloud/self-hosted with groups and subgroups, `generic-ssh`), and `[[mirrors]]` pipelines.
- Lock-free mirroring engine (`mygit mirror status` read-only drift audit and `mygit mirror sync` with isolated per-run temporary bare directories by default, opt-in `--cache-dir`, automatic missing repository creation preserving visibility, clean `refs/heads/*` + `refs/tags/*` refspecs excluding `refs/pull/*` and `refs/merge-requests/*`, fault isolation, and opt-in `--prune`).
- Multi-remote `mygit push` with persistent failed-remote tracking and `--retry-failed`, plus `mygit remotes sync`, `mygit init`, and `mygit doctor`.
- Token-efficient AI agent capabilities: universal minified `--json` envelope (`--pretty` optional), `--quiet-ok` Pass-Quiet/Fail-Verbose mode, `mygit diff-summary` (hunk headers excluding lockfiles/binaries with strict byte cap), `mygit log-compact`, enriched `mygit context --recent --with-diff-stat` (`<= 4 KB`), `mygit capabilities`, `[safety]` pre-commit secret/oversized-file guardrails, `MYGIT_READ_ONLY=1`, protected-branch guards, non-TTY fail-fast (`GIT_TERMINAL_PROMPT=0`, SSH `BatchMode=yes`), and enhanced parallel worktrees (`wt create`, `wt clean --merged`).
- Local-only QA-11X `standard` governance running in non-root ephemeral Docker (`ruff`, `mypy --strict`, Radon Grade A, Bandit SAST, `pytest` with `>= 95%` branch coverage, and `certify_11x_gate`).

### Fixed
- `unlock`/`unlock-all` now removes `*.lock` files strictly inside `.git/` without touching working-tree lockfiles.
- `up`/`sup` and `*-all` batch commands validate Git repositories and skip clean working trees instead of aborting batches.

### Removed
- Retired CLI-level `flock` mutual exclusion (`REQ-003`) to allow unrestricted parallel execution across terminals, worktrees, and AI subagents.
- Removed legacy v1.4 commands (`change`, `change-all`, `schange`, `schange-all`, `instalar`) and obsolete files (`.travis.yml`, `TODO`, `gpg.txt`, legacy `changelog`, and v1.4 Bash script on branch `v2`).

## [1.4.0] - 2025-09-03

### Added
- Final v1.4 Bash implementation supporting `up`, `sup`, `refresh`, `unlock`, `wt-*`, `reset-soft`, and `reset-hard`.
