"""Read-only multi-repository status summary for AI agents and daily workflows (REQ-025)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.errors import ConfigError
from mygit.git_runner import GitRunOptions, is_git_repo, run_git


@dataclass(frozen=True)
class StatusAllOptions:
    """Options for multi-repository read-only status summary (REQ-025, REQ-026)."""

    only_dirty: bool = False
    max_bytes: int = 4096
    workers: int = 4


def _parse_bracket_value(header: str, prefix: str) -> int:
    if "[" not in header or "]" not in header:
        return 0
    bracket = header.split("[", 1)[1].split("]", 1)[0]
    for part in bracket.split(","):
        piece = part.strip()
        if piece.startswith(prefix):
            return int(piece.split()[1])
    return 0


def _count_porcelain(lines: list[str]) -> dict[str, int]:
    counts = {"staged": 0, "unstaged": 0, "untracked": 0}
    for line in lines:
        if len(line) < 2:
            continue
        code = line[:2]
        if code == "??":
            counts["untracked"] += 1
        else:
            counts["staged"] += int(code[0] != " ")
            counts["unstaged"] += int(code[1] != " ")
    return counts


def _summarize_single_repo_status(repo: Path) -> dict[str, Any]:
    status_res = run_git(["status", "-b", "--porcelain=v1"], GitRunOptions(cwd=repo))
    lines = status_res.stdout.splitlines()
    header = lines[0] if lines else ""
    branch_res = run_git(["rev-parse", "--abbrev-ref", "HEAD"], GitRunOptions(cwd=repo))
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    counts = _count_porcelain(lines[1:])
    return {
        "repo": repo.name,
        "branch": branch,
        "dirty": sum(counts.values()) > 0,
        "ahead": _parse_bracket_value(header, "ahead "),
        "behind": _parse_bracket_value(header, "behind "),
        "counts": counts,
    }


def _summarize_repos(git_repos: list[Path], workers: int) -> list[dict[str, Any]]:
    if workers > 1 and len(git_repos) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_summarize_single_repo_status, git_repos))
    return [_summarize_single_repo_status(child) for child in git_repos]


def _scan_subdir_repos(
    parent: Path, workers: int = 1
) -> tuple[list[dict[str, Any]], int]:
    subdirs = sorted(p for p in parent.iterdir() if p.is_dir())
    git_repos = [child for child in subdirs if is_git_repo(child)]
    skipped = len(subdirs) - len(git_repos)
    return _summarize_repos(git_repos, workers), skipped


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
    if options.max_bytes < 128 or options.workers < 1:
        raise ConfigError("max_bytes must be >= 128 and workers must be >= 1.")
    all_rows, skipped_non_git = _scan_subdir_repos(parent, workers=options.workers)
    selected, dirty_total = _filter_dirty_rows(all_rows, only_dirty=options.only_dirty)
    template: dict[str, Any] = {
        "parent": str(parent.resolve()),
        "total_repos": len(all_rows),
        "dirty_repos": dirty_total,
        "skipped_non_git": skipped_non_git,
    }
    return _fit_rows_in_budget(template, selected, options.max_bytes)
