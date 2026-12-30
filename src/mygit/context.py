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
from mygit.errors import EXIT_CODE_DESCRIPTIONS
from mygit.fs_safety import parse_ahead_behind as _parse_ahead_behind
from mygit.fs_safety import parse_porcelain_counts as _parse_porcelain_counts
from mygit.git_runner import (
    GitRunOptions,
    list_remotes,
    require_git_repo_root,
    resolve_git_dir,
    run_git,
    run_git_checked,
)
from mygit.version import SCHEMA_VERSION, __version__

MAX_CONTEXT_BYTES = 4096
GLOBAL_FLAGS: tuple[str, ...] = ("--json", "--pretty", "--config")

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
        ],
    },
    {"name": "refresh", "mutates": True, "flags": ["--dry-run", "--quiet-ok"]},
    {
        "name": "refresh-all",
        "mutates": True,
        "flags": ["--workers", "--dry-run", "--quiet-ok"],
    },
    {"name": "unlock", "mutates": True, "flags": ["--dry-run"]},
    {"name": "unlock-all", "mutates": True, "flags": ["--dry-run"]},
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
        ],
    },
    {
        "name": "remotes sync",
        "mutates": True,
        "flags": ["--providers", "--repo-name", "--dry-run", "--force"],
    },
    {
        "name": "wt create",
        "mutates": True,
        "flags": ["--base", "--path", "--copy-file", "--allow-risky"],
    },
    {"name": "wt clean", "mutates": True, "flags": ["--merged", "--dry-run"]},
    {"name": "wt list", "mutates": False, "flags": []},
    {"name": "wt rm", "mutates": True, "flags": ["--force"]},
    {"name": "reset-soft", "mutates": True, "flags": []},
    {"name": "reset-hard", "mutates": True, "flags": ["--yes"]},
    {"name": "config", "mutates": True, "flags": ["--local"]},
    {"name": "sconfig", "mutates": True, "flags": ["--local"]},
    {"name": "init", "mutates": True, "flags": ["--force"]},
    {"name": "doctor", "mutates": False, "flags": []},
    {"name": "mirror status", "mutates": False, "flags": ["--repo"]},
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
        ],
    },
    {"name": "context", "mutates": False, "flags": ["--recent", "--with-diff-stat"]},
    {
        "name": "diff-summary",
        "mutates": False,
        "flags": [
            "--base",
            "--staged",
            "--max-bytes",
            "--max-hunks",
            "--stat-only",
            "--include-lockfiles",
        ],
    },
    {
        "name": "log-compact",
        "mutates": False,
        "flags": ["-n", "--limit", "--since", "--max-bytes"],
    },
    {
        "name": "status-all",
        "mutates": False,
        "flags": ["--only-dirty", "--max-bytes", "--workers"],
    },
    {
        "name": "agent-init",
        "mutates": True,
        "flags": ["--format", "--write", "--check"],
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
            "--no-private",
            "--workers",
            "--dry-run",
            "--quiet-ok",
        ],
    },
    {
        "name": "timer install",
        "mutates": True,
        "flags": ["--on-calendar", "--pipeline", "--unit-dir", "--dry-run"],
    },
    {"name": "timer status", "mutates": False, "flags": ["--unit-dir"]},
    {"name": "timer remove", "mutates": True, "flags": ["--unit-dir"]},
    {"name": "release plan", "mutates": False, "flags": ["--step", "--no-fetch"]},
    {
        "name": "release start",
        "mutates": True,
        "flags": ["--step", "--worktree", "--no-fetch", "--dry-run", "--quiet-ok"],
    },
    {
        "name": "release notes",
        "mutates": False,
        "flags": ["--from", "--to", "--max-bytes", "--include-markdown"],
    },
    {
        "name": "release tag",
        "mutates": True,
        "flags": [
            "--no-edit",
            "--notes-file",
            "--sign",
            "--push",
            "--dry-run",
            "--no-fetch",
            "--max-bytes",
            "--quiet-ok",
        ],
    },
    {"name": "upgrade", "mutates": True, "flags": ["--check", "--yes"]},
    {"name": "capabilities", "mutates": False, "flags": ["--command"]},
)


@dataclass(frozen=True)
class ContextOptions:
    """Optional enrichments for mygit context (REQ-016)."""

    recent: int = 0
    with_diff_stat: bool = False
    timeout_sec: int = 300


def _list_worktree_paths(repo: Path, timeout_sec: int = 300) -> list[str]:
    res = run_git(
        ["worktree", "list", "--porcelain"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    if res.returncode != 0:
        return []
    return [
        line.removeprefix("worktree ").strip()
        for line in res.stdout.splitlines()
        if line.startswith("worktree ")
    ]


def _format_lock_path(lock_path: Path, repo: Path, git_dir: Path) -> str:
    if lock_path.is_relative_to(repo):
        return str(lock_path.relative_to(repo))
    return str(lock_path.relative_to(git_dir))


def _find_git_locks(repo: Path, timeout_sec: int = 300) -> list[str]:
    git_dir = resolve_git_dir(repo, timeout_sec=timeout_sec)
    if git_dir is None or not git_dir.is_dir():
        return []
    return sorted(
        _format_lock_path(p, repo, git_dir)
        for p in git_dir.rglob("*.lock")
        if p.is_file()
    )


def _stash_count(repo: Path, timeout_sec: int = 300) -> int:
    res = run_git(["stash", "list"], GitRunOptions(cwd=repo, timeout_sec=timeout_sec))
    if res.returncode != 0:
        return 0
    return len([line for line in res.stdout.splitlines() if line.strip()])


def _unborn_branch_from_header(header: str) -> str:
    for marker in ("## No commits yet on ", "## Initial commit on "):
        if header.startswith(marker):
            return header.removeprefix(marker).split("...", 1)[0].strip()
    return ""


def _head_info(repo: Path, timeout_sec: int, header: str = "") -> tuple[str, str]:
    opts = GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    branch_res = run_git(["rev-parse", "--abbrev-ref", "HEAD"], opts)
    head_res = run_git(["rev-parse", "--short", "HEAD"], opts)
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    if not branch:
        branch = _unborn_branch_from_header(header)
    head = head_res.stdout.strip() if head_res.returncode == 0 else ""
    return branch, head


def _encoded_len(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def _cap_collections(payload: dict[str, Any]) -> dict[str, Any]:
    trimmed = dict(payload)
    trimmed["worktrees"] = trimmed.get("worktrees", [])[:5]
    trimmed["git_locks"] = trimmed.get("git_locks", [])[:5]
    trimmed["remotes"] = dict(list(trimmed.get("remotes", {}).items())[:5])
    if "recent" in trimmed:
        trimmed["recent"] = trimmed["recent"][:3]
    trimmed["truncated"] = True
    return trimmed


def _strip_bulky_fields(payload: dict[str, Any]) -> dict[str, Any]:
    trimmed = dict(payload)
    trimmed.pop("recent", None)
    trimmed.pop("diff_stat", None)
    trimmed["worktrees"] = []
    trimmed["git_locks"] = []
    trimmed["remotes"] = {}
    trimmed["truncated"] = True
    return trimmed


def _trim_strings_to_limit(payload: dict[str, Any], limit: int) -> dict[str, Any]:
    trimmed = dict(payload)
    for key in ("repo", "branch"):
        excess = _encoded_len(trimmed) - limit
        if excess <= 0:
            break
        val = str(trimmed.get(key, ""))
        keep = max(0, len(val) - excess - 3)
        trimmed[key] = (val[:keep] + "...") if keep > 0 else ""
    return trimmed


def _trim_to_budget(
    payload: dict[str, Any], limit: int = MAX_CONTEXT_BYTES
) -> dict[str, Any]:
    if _encoded_len(payload) <= limit:
        return payload
    trimmed = _cap_collections(payload)
    if _encoded_len(trimmed) <= limit:
        return trimmed
    trimmed = _strip_bulky_fields(trimmed)
    if _encoded_len(trimmed) <= limit:
        return trimmed
    return _trim_strings_to_limit(trimmed, limit)


def _enrich_context(
    repo: Path, payload: dict[str, Any], opts: ContextOptions
) -> dict[str, Any]:
    if opts.recent > 0:
        log_data = collect_log_compact(
            repo,
            LogCompactOptions(
                limit=opts.recent, max_bytes=1024, timeout_sec=opts.timeout_sec
            ),
        )
        payload["recent"] = log_data["commits"]
    if opts.with_diff_stat:
        payload["diff_stat"] = collect_diff_stat_totals(
            repo, timeout_sec=opts.timeout_sec
        )
    return payload


def collect_repo_context(
    repo: Path, options: ContextOptions | None = None
) -> dict[str, Any]:
    """Collect compact <= 4096 byte repository snapshot (REQ-016)."""
    timeout = options.timeout_sec if options is not None else 300
    root = require_git_repo_root(repo, timeout_sec=timeout)
    status_res = run_git_checked(
        ["status", "-b", "--porcelain=v1"],
        GitRunOptions(cwd=root, timeout_sec=timeout),
    )
    lines = status_res.stdout.splitlines()
    header = lines[0] if lines else ""
    ahead, behind = _parse_ahead_behind(header)
    counts = _parse_porcelain_counts(lines[1:])
    branch, head = _head_info(root, timeout, header)
    payload: dict[str, Any] = {
        "repo": str(root),
        "branch": branch,
        "head": head,
        "dirty": sum(counts.values()) > 0,
        "ahead": ahead,
        "behind": behind,
        "counts": counts,
        "remotes": list_remotes(root, timeout_sec=timeout),
        "worktrees": _list_worktree_paths(root, timeout),
        "stashes": _stash_count(root, timeout),
        "git_locks": _find_git_locks(root, timeout),
        "truncated": False,
    }
    if options is not None:
        _enrich_context(root, payload, options)
    return _trim_to_budget(payload)


def _filter_commands(command_filter: str | None) -> list[dict[str, Any]]:
    if not command_filter:
        return list(COMMAND_CATALOG)
    needle = command_filter.strip().lower()
    return [c for c in COMMAND_CATALOG if str(c["name"]).startswith(needle)]


def collect_capabilities(
    config: AppConfig, *, command_filter: str | None = None
) -> dict[str, Any]:
    """Expose version, commands, global flags, exit codes, and safety policy (REQ-016)."""
    return {
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "global_flags": list(GLOBAL_FLAGS),
        "commands": _filter_commands(command_filter),
        "exit_codes": EXIT_CODE_DESCRIPTIONS,
        "safety": {
            "read_only": config.safety.read_only,
            "protected_branches": list(config.safety.protected_branches),
            "max_file_size_mb": config.safety.max_file_size_mb,
            "block_secret_files": config.safety.block_secret_files,
        },
    }
