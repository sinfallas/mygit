"""Compact repository context snapshot and capability discovery for AI agents (REQ-016)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.ai_views import (
    LogCompactOptions,
    collect_diff_stat_totals,
    collect_log_compact,
)
from mygit.config import AppConfig
from mygit.errors import EXIT_CODE_DESCRIPTIONS, ConfigError
from mygit.git_runner import GitRunOptions, is_git_repo, list_remotes, run_git
from mygit.version import SCHEMA_VERSION, __version__

MAX_CONTEXT_BYTES = 4096

COMMAND_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "name": "up",
        "mutates": True,
        "flags": [
            "--sign",
            "--tags",
            "--all-remotes",
            "--all-branches",
            "--staged",
            "--dry-run",
            "--allow-risky",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "up-all",
        "mutates": True,
        "flags": [
            "--sign",
            "--tags",
            "--all-remotes",
            "--all-branches",
            "--staged",
            "--dry-run",
            "--allow-risky",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "sup",
        "mutates": True,
        "flags": [
            "--tags",
            "--all-remotes",
            "--all-branches",
            "--staged",
            "--dry-run",
            "--allow-risky",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "sup-all",
        "mutates": True,
        "flags": [
            "--tags",
            "--all-remotes",
            "--all-branches",
            "--staged",
            "--dry-run",
            "--allow-risky",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "refresh",
        "mutates": True,
        "flags": ["--dry-run", "--quiet-ok", "--json", "--pretty"],
    },
    {
        "name": "refresh-all",
        "mutates": True,
        "flags": ["--dry-run", "--quiet-ok", "--json", "--pretty"],
    },
    {"name": "unlock", "mutates": True, "flags": ["--dry-run", "--json", "--pretty"]},
    {
        "name": "unlock-all",
        "mutates": True,
        "flags": ["--dry-run", "--json", "--pretty"],
    },
    {
        "name": "push",
        "mutates": True,
        "flags": [
            "--all-remotes",
            "--remotes",
            "--all-branches",
            "--tags",
            "--dry-run",
            "--retry-failed",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "remotes sync",
        "mutates": True,
        "flags": ["--providers", "--dry-run", "--force", "--json", "--pretty"],
    },
    {
        "name": "wt create",
        "mutates": True,
        "flags": ["--base", "--path", "--json", "--pretty"],
    },
    {
        "name": "wt clean",
        "mutates": True,
        "flags": ["--merged", "--dry-run", "--json", "--pretty"],
    },
    {"name": "wt list", "mutates": False, "flags": ["--json", "--pretty"]},
    {"name": "wt rm", "mutates": True, "flags": ["--force", "--json", "--pretty"]},
    {"name": "reset-soft", "mutates": True, "flags": ["--json", "--pretty"]},
    {"name": "reset-hard", "mutates": True, "flags": ["--yes", "--json", "--pretty"]},
    {"name": "config", "mutates": True, "flags": ["--local", "--json", "--pretty"]},
    {"name": "sconfig", "mutates": True, "flags": ["--local", "--json", "--pretty"]},
    {"name": "init", "mutates": True, "flags": ["--force", "--json", "--pretty"]},
    {"name": "doctor", "mutates": False, "flags": ["--json", "--pretty"]},
    {
        "name": "mirror status",
        "mutates": False,
        "flags": ["--repo", "--json", "--pretty"],
    },
    {
        "name": "mirror sync",
        "mutates": True,
        "flags": [
            "--repo",
            "--dry-run",
            "--force",
            "--prune",
            "--allow-protected",
            "--workers",
            "--cache-dir",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "context",
        "mutates": False,
        "flags": ["--recent", "--with-diff-stat", "--json", "--pretty"],
    },
    {
        "name": "diff-summary",
        "mutates": False,
        "flags": [
            "--base",
            "--staged",
            "--max-bytes",
            "--include-lockfiles",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "log-compact",
        "mutates": False,
        "flags": ["-n", "--since", "--max-bytes", "--json", "--pretty"],
    },
    {
        "name": "status-all",
        "mutates": False,
        "flags": ["--only-dirty", "--max-bytes", "--workers", "--json", "--pretty"],
    },
    {
        "name": "agent-init",
        "mutates": True,
        "flags": ["--format", "--write", "--check", "--json", "--pretty"],
    },
    {
        "name": "workspace clone",
        "mutates": True,
        "flags": [
            "--dir",
            "--include",
            "--exclude",
            "--include-forks",
            "--include-archived",
            "--workers",
            "--dry-run",
            "--quiet-ok",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "timer install",
        "mutates": True,
        "flags": ["--on-calendar", "--pipeline", "--unit-dir", "--dry-run", "--json"],
    },
    {"name": "timer status", "mutates": False, "flags": ["--unit-dir", "--json"]},
    {"name": "timer remove", "mutates": True, "flags": ["--unit-dir", "--json"]},
    {
        "name": "release plan",
        "mutates": False,
        "flags": ["--step", "--no-fetch", "--json", "--pretty"],
    },
    {
        "name": "release start",
        "mutates": True,
        "flags": [
            "--step",
            "--worktree",
            "--no-fetch",
            "--dry-run",
            "--json",
            "--pretty",
        ],
    },
    {
        "name": "release notes",
        "mutates": False,
        "flags": ["--from", "--to", "--max-bytes", "--json", "--pretty"],
    },
    {
        "name": "release tag",
        "mutates": True,
        "flags": [
            "--no-edit",
            "--notes-file",
            "--sign",
            "--dry-run",
            "--no-fetch",
            "--max-bytes",
            "--json",
            "--pretty",
        ],
    },
    {"name": "capabilities", "mutates": False, "flags": ["--json", "--pretty"]},
)


@dataclass(frozen=True)
class ContextOptions:
    """Optional enrichments for mygit context (REQ-016)."""

    recent: int = 0
    with_diff_stat: bool = False


def _extract_bracket_metric(bracket: str, prefix: str) -> int:
    for part in bracket.split(","):
        piece = part.strip()
        if piece.startswith(prefix):
            return int(piece.split()[1])
    return 0


def _parse_ahead_behind(header: str) -> tuple[int, int]:
    if "[" not in header or "]" not in header:
        return 0, 0
    bracket = header.split("[", 1)[1].split("]", 1)[0]
    return (
        _extract_bracket_metric(bracket, "ahead "),
        _extract_bracket_metric(bracket, "behind "),
    )


def _increment_status_counts(counts: dict[str, int], code: str) -> None:
    if code == "??":
        counts["untracked"] += 1
        return
    if code[0] != " ":
        counts["staged"] += 1
    if code[1] != " ":
        counts["unstaged"] += 1


def _parse_porcelain_counts(lines: list[str]) -> dict[str, int]:
    counts = {"staged": 0, "unstaged": 0, "untracked": 0}
    for line in lines:
        if len(line) >= 2:
            _increment_status_counts(counts, line[:2])
    return counts


def _list_worktree_paths(repo: Path) -> list[str]:
    res = run_git(["worktree", "list", "--porcelain"], GitRunOptions(cwd=repo))
    if res.returncode != 0:
        return []
    return [
        line.removeprefix("worktree ").strip()
        for line in res.stdout.splitlines()
        if line.startswith("worktree ")
    ]


def _find_git_locks(repo: Path) -> list[str]:
    git_dir = repo / ".git"
    if not git_dir.is_dir():
        return []
    return sorted(
        str(p.relative_to(repo)) for p in git_dir.rglob("*.lock") if p.is_file()
    )


def _stash_count(repo: Path) -> int:
    res = run_git(["stash", "list"], GitRunOptions(cwd=repo))
    if res.returncode != 0:
        return 0
    return len([line for line in res.stdout.splitlines() if line.strip()])


def _head_info(repo: Path) -> tuple[str, str]:
    branch_res = run_git(["rev-parse", "--abbrev-ref", "HEAD"], GitRunOptions(cwd=repo))
    head_res = run_git(["rev-parse", "--short", "HEAD"], GitRunOptions(cwd=repo))
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    head = head_res.stdout.strip() if head_res.returncode == 0 else ""
    return branch, head


def _trim_to_budget(
    payload: dict[str, Any], limit: int = MAX_CONTEXT_BYTES
) -> dict[str, Any]:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(encoded) <= limit:
        return payload
    trimmed = dict(payload)
    trimmed["worktrees"] = trimmed.get("worktrees", [])[:5]
    trimmed["git_locks"] = trimmed.get("git_locks", [])[:5]
    trimmed["remotes"] = dict(list(trimmed.get("remotes", {}).items())[:5])
    if "recent" in trimmed:
        trimmed["recent"] = trimmed["recent"][:3]
    trimmed["truncated"] = True
    return trimmed


def _enrich_context(
    repo: Path, payload: dict[str, Any], opts: ContextOptions
) -> dict[str, Any]:
    if opts.recent > 0:
        log_data = collect_log_compact(
            repo, LogCompactOptions(limit=opts.recent, max_bytes=1024)
        )
        payload["recent"] = log_data["commits"]
    if opts.with_diff_stat:
        payload["diff_stat"] = collect_diff_stat_totals(repo)
    return payload


def collect_repo_context(
    repo: Path, options: ContextOptions | None = None
) -> dict[str, Any]:
    """Collect compact <= 4096 byte repository snapshot (REQ-016)."""
    if not is_git_repo(repo):
        raise ConfigError(
            f"Directory is not a valid Git repository: {repo}",
            hint="Run this command inside a Git repository.",
        )
    status_res = run_git(["status", "-b", "--porcelain=v1"], GitRunOptions(cwd=repo))
    lines = status_res.stdout.splitlines()
    header = lines[0] if lines else ""
    ahead, behind = _parse_ahead_behind(header)
    counts = _parse_porcelain_counts(lines[1:])
    branch, head = _head_info(repo)
    payload: dict[str, Any] = {
        "repo": str(repo.resolve()),
        "branch": branch,
        "head": head,
        "dirty": sum(counts.values()) > 0,
        "ahead": ahead,
        "behind": behind,
        "counts": counts,
        "remotes": list_remotes(repo),
        "worktrees": _list_worktree_paths(repo),
        "stashes": _stash_count(repo),
        "git_locks": _find_git_locks(repo),
        "truncated": False,
    }
    if options is not None:
        _enrich_context(repo, payload, options)
    return _trim_to_budget(payload)


def collect_capabilities(config: AppConfig) -> dict[str, Any]:
    """Expose version, commands, exit codes, and active safety policy (REQ-016)."""
    return {
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "commands": list(COMMAND_CATALOG),
        "exit_codes": EXIT_CODE_DESCRIPTIONS,
        "safety": {
            "read_only": config.safety.read_only,
            "protected_branches": list(config.safety.protected_branches),
            "max_file_size_mb": config.safety.max_file_size_mb,
            "block_secret_files": config.safety.block_secret_files,
        },
    }
