"""Read-only multi-repository status summary for AI agents and daily workflows (REQ-025)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.errors import ConfigError, MyGitError
from mygit.fs_safety import (
    parse_ahead_behind,
    parse_porcelain_counts,
    validate_workers,
)
from mygit.git_runner import GitRunOptions, is_git_repo, run_git


@dataclass(frozen=True)
class StatusAllOptions:
    """Options for multi-repository read-only status summary (REQ-025, REQ-026)."""

    only_dirty: bool = False
    max_bytes: int = 4096
    workers: int = 4
    timeout_sec: int = 300


def _branch_from_header(header: str) -> str:
    if not header.startswith("## "):
        return ""
    body = header[3:].split(" [", 1)[0].strip()
    if body.startswith("No commits yet on "):
        return body.removeprefix("No commits yet on ").strip()
    if body.startswith("HEAD "):
        return "HEAD"
    return body.split("...", 1)[0].strip()


def _error_status_row(repo: Path, detail: str) -> dict[str, Any]:
    return {
        "repo": repo.name,
        "branch": "",
        "dirty": True,
        "ahead": 0,
        "behind": 0,
        "counts": {"staged": 0, "unstaged": 0, "untracked": 0},
        "error": detail,
    }


def _summarize_single_repo_status(repo: Path, timeout_sec: int = 300) -> dict[str, Any]:
    try:
        status_res = run_git(
            ["status", "-b", "--porcelain=v1"],
            GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
        )
    except MyGitError as exc:
        return _error_status_row(repo, exc.message)
    if status_res.returncode != 0:
        detail = (
            status_res.stderr.strip()
            or status_res.stdout.strip()
            or "git status failed"
        )
        return _error_status_row(repo, detail)
    lines = status_res.stdout.splitlines()
    header = lines[0] if lines else ""
    ahead, behind = parse_ahead_behind(header)
    counts = parse_porcelain_counts(lines[1:])
    return {
        "repo": repo.name,
        "branch": _branch_from_header(header),
        "dirty": sum(counts.values()) > 0,
        "ahead": ahead,
        "behind": behind,
        "counts": counts,
    }


def _probe_subdir_status(child: Path, timeout_sec: int) -> dict[str, Any] | None:
    try:
        if not is_git_repo(child, timeout_sec=timeout_sec):
            return None
    except MyGitError as exc:
        return _error_status_row(child, exc.message)
    return _summarize_single_repo_status(child, timeout_sec)


def _scan_subdir_repos(
    parent: Path, workers: int = 1, timeout_sec: int = 300
) -> tuple[list[dict[str, Any]], int]:
    subdirs = sorted(p for p in parent.iterdir() if p.is_dir())
    if workers > 1 and len(subdirs) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            raw_rows = list(
                pool.map(lambda r: _probe_subdir_status(r, timeout_sec), subdirs)
            )
    else:
        raw_rows = [_probe_subdir_status(child, timeout_sec) for child in subdirs]
    rows = [row for row in raw_rows if row is not None]
    return rows, len(subdirs) - len(rows)


def _json_len(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def _fit_rows_in_budget(
    template: dict[str, Any], rows: list[dict[str, Any]], max_bytes: int
) -> dict[str, Any]:
    kept: list[dict[str, Any]] = []
    truncated = False
    for row in rows:
        candidate = {**template, "repos": [*kept, row], "truncated": False}
        if _json_len(candidate) > max_bytes:
            truncated = True
            break
        kept.append(row)
    return {**template, "repos": kept, "truncated": truncated}


def _filter_dirty_rows(
    rows: list[dict[str, Any]], *, only_dirty: bool
) -> tuple[list[dict[str, Any]], int]:
    dirty_rows = [row for row in rows if row["dirty"]]
    selected = dirty_rows if only_dirty else rows
    return selected, len(dirty_rows)


def collect_status_all(parent: Path, options: StatusAllOptions) -> dict[str, Any]:
    """Scan immediate subdirectories read-only into a byte-capped summary (REQ-025, REQ-026)."""
    if not parent.is_dir():
        raise ConfigError(f"Directory does not exist: {parent}")
    if options.max_bytes < 128:
        raise ConfigError("max_bytes must be >= 128 and workers must be >= 1.")
    workers = validate_workers(options.workers)
    all_rows, skipped_non_git = _scan_subdir_repos(
        parent, workers=workers, timeout_sec=options.timeout_sec
    )
    selected, dirty_total = _filter_dirty_rows(all_rows, only_dirty=options.only_dirty)
    template: dict[str, Any] = {
        "parent": str(parent.resolve()),
        "total_repos": len(all_rows),
        "dirty_repos": dirty_total,
        "skipped_non_git": skipped_non_git,
    }
    return _fit_rows_in_budget(template, selected, options.max_bytes)
