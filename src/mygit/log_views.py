"""Compact single-line commit log view for AI agents (REQ-021)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.errors import ConfigError
from mygit.git_runner import GitRunOptions, require_git_repo_root, run_git

_MAX_LOG_LINE_CHARS = 140


@dataclass(frozen=True)
class LogCompactOptions:
    """Options for compact single-line commit logs (REQ-021)."""

    limit: int = 10
    since: str | None = None
    max_bytes: int = 2048
    timeout_sec: int = 300


def _json_byte_len(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def _fit_commits_in_budget(commits: list[str], max_bytes: int) -> dict[str, Any]:
    kept: list[str] = []
    truncated = False
    for line in commits:
        candidate = {
            "total_returned": len(kept) + 1,
            "commits": [*kept, line],
            "truncated": False,
        }
        if _json_byte_len(candidate) > max_bytes:
            truncated = True
            break
        kept.append(line)
    return {
        "total_returned": len(kept),
        "commits": kept,
        "truncated": truncated,
    }


def _clip_line(line: str) -> str:
    if len(line) <= _MAX_LOG_LINE_CHARS:
        return line
    return line[: _MAX_LOG_LINE_CHARS - 3].rstrip() + "..."


def _non_empty_lines(stdout: str, returncode: int) -> list[str]:
    if returncode != 0:
        return []
    return [_clip_line(line.strip()) for line in stdout.splitlines() if line.strip()]


def _validate_log_options(repo: Path, options: LogCompactOptions) -> Path:
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    if options.limit < 1 or options.max_bytes < 128:
        raise ConfigError("limit must be >= 1 and max_bytes must be >= 128.")
    if options.since is not None and options.since.startswith("-"):
        raise ConfigError(
            f"Invalid --since ref (cannot start with '-'): {options.since!r}"
        )
    return root


def _build_log_args(options: LogCompactOptions) -> list[str]:
    args = [
        "log",
        f"-n{options.limit}",
        "--date=short",
        "--pretty=format:%h|%ad|%an|%s",
    ]
    if options.since:
        args.extend([f"{options.since}..HEAD", "--"])
    return args


def collect_log_compact(repo: Path, options: LogCompactOptions) -> dict[str, Any]:
    """Collect single-line compact commit log bounded to max_bytes (REQ-021)."""
    root = _validate_log_options(repo, options)
    res = run_git(
        _build_log_args(options),
        GitRunOptions(cwd=root, timeout_sec=options.timeout_sec),
    )
    if res.returncode != 0 and options.since:
        detail = res.stderr.strip() or res.stdout.strip() or "invalid ref"
        raise ConfigError(f"Invalid --since ref '{options.since}': {detail}")
    lines = _non_empty_lines(res.stdout, res.returncode)
    return _fit_commits_in_budget(lines, options.max_bytes)


__all__ = ["LogCompactOptions", "collect_log_compact"]
