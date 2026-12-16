"""Token-efficient diff-summary and log-compact views for AI agents (REQ-020, REQ-021)."""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.errors import ConfigError
from mygit.git_runner import GitRunOptions, is_git_repo, run_git

DEFAULT_IGNORED_DIFF_GLOBS: tuple[str, ...] = (
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "poetry.lock",
    "Cargo.lock",
    "go.sum",
    "composer.lock",
    "Gemfile.lock",
    "*.min.js",
    "*.min.css",
    "*.map",
)


@dataclass(frozen=True)
class DiffSummaryOptions:
    """Options for compact diff summaries (REQ-020)."""

    base: str | None = None
    staged: bool = False
    max_bytes: int = 4096
    include_lockfiles: bool = False


@dataclass(frozen=True)
class LogCompactOptions:
    """Options for compact single-line commit logs (REQ-021)."""

    limit: int = 10
    since: str | None = None
    max_bytes: int = 2048


def _is_ignored_lockfile(rel_path: str) -> bool:
    name = Path(rel_path).name
    return any(
        fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(name, pat)
        for pat in DEFAULT_IGNORED_DIFF_GLOBS
    )


def _build_diff_base_args(
    extra: list[str], *, staged: bool, base: str | None
) -> list[str]:
    args = ["diff", *extra]
    if staged:
        args.append("--cached")
    if base:
        args.append(base)
    return args


def _is_binary_numstat(ins_raw: str, del_raw: str) -> bool:
    return ins_raw == "-" or del_raw == "-"


def _parse_numstat_line(
    line: str, *, include_lockfiles: bool
) -> tuple[str, dict[str, Any] | None]:
    parts = line.split("\t", 2)
    if len(parts) < 3:
        return "ignore", None
    ins_raw, del_raw, rel_path = parts
    if _is_binary_numstat(ins_raw, del_raw):
        return "binary", None
    if not include_lockfiles and _is_ignored_lockfile(rel_path):
        return "lockfile", None
    entry = {
        "path": rel_path,
        "ins": int(ins_raw),
        "del": int(del_raw),
        "hunks": [],
    }
    return "keep", entry


def _extract_hunks_by_file(diff_output: str) -> dict[str, list[str]]:
    hunks: dict[str, list[str]] = {}
    current_path = ""
    for line in diff_output.splitlines():
        if line.startswith("+++ b/"):
            current_path = line.removeprefix("+++ b/").strip()
        elif line.startswith("@@ ") and current_path:
            hunks.setdefault(current_path, []).append(line.strip()[:120])
    return hunks


def _json_byte_len(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def _fit_items_in_budget(
    template: dict[str, Any], key: str, items: list[Any], max_bytes: int
) -> dict[str, Any]:
    kept: list[Any] = []
    truncated = False
    for item in items:
        candidate = {**template, key: [*kept, item], "truncated": False}
        if _json_byte_len(candidate) > max_bytes:
            truncated = True
            break
        kept.append(item)
    return {**template, key: kept, "truncated": truncated}


def _attach_hunks(
    repo: Path,
    files: list[dict[str, Any]],
    options: DiffSummaryOptions,
) -> None:
    if not files:
        return
    paths = [str(f["path"]) for f in files]
    args = _build_diff_base_args(
        ["-U0", "--no-color"], staged=options.staged, base=options.base
    )
    args.extend(["--", *paths])
    res = run_git(args, GitRunOptions(cwd=repo))
    hunk_map = _extract_hunks_by_file(res.stdout) if res.returncode == 0 else {}
    for entry in files:
        entry["hunks"] = hunk_map.get(str(entry["path"]), [])[:10]


def _parse_numstat_output(
    stdout: str, *, include_lockfiles: bool
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    files: list[dict[str, Any]] = []
    skipped = {"binary": 0, "lockfile": 0}
    for line in stdout.splitlines():
        kind, entry = _parse_numstat_line(line, include_lockfiles=include_lockfiles)
        if kind == "keep" and entry is not None:
            files.append(entry)
        elif kind in skipped:
            skipped[kind] += 1
    return files, skipped


def collect_diff_summary(repo: Path, options: DiffSummaryOptions) -> dict[str, Any]:
    """Collect compact diff summary excluding lockfiles/binaries within max_bytes (REQ-020)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    if options.max_bytes < 128:
        raise ConfigError("max_bytes must be >= 128.")
    numstat_args = _build_diff_base_args(
        ["--numstat"], staged=options.staged, base=options.base
    )
    res = run_git(numstat_args, GitRunOptions(cwd=repo))
    files, skipped = _parse_numstat_output(
        res.stdout, include_lockfiles=options.include_lockfiles
    )
    _attach_hunks(repo, files, options)
    template: dict[str, Any] = {
        "files_total": len(files),
        "ins_total": sum(int(f["ins"]) for f in files),
        "del_total": sum(int(f["del"]) for f in files),
        "skipped_lockfiles": skipped["lockfile"],
        "skipped_binary": skipped["binary"],
    }
    return _fit_items_in_budget(template, "files", files, options.max_bytes)


def collect_diff_stat_totals(repo: Path) -> dict[str, int]:
    """Return compact tracked diff totals for enriched context snapshots (REQ-016)."""
    summary = collect_diff_summary(repo, DiffSummaryOptions(max_bytes=2048))
    return {
        "files": int(summary["files_total"]),
        "ins": int(summary["ins_total"]),
        "del": int(summary["del_total"]),
    }


def _non_empty_lines(stdout: str, returncode: int) -> list[str]:
    if returncode != 0:
        return []
    return [line.strip() for line in stdout.splitlines() if line.strip()]


def collect_log_compact(repo: Path, options: LogCompactOptions) -> dict[str, Any]:
    """Collect single-line compact commit log bounded to max_bytes (REQ-021)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    if options.limit < 1 or options.max_bytes < 128:
        raise ConfigError("limit must be >= 1 and max_bytes must be >= 128.")
    args = [
        "log",
        f"-n{options.limit}",
        "--date=short",
        "--pretty=format:%h|%ad|%an|%s",
    ]
    if options.since:
        args.append(f"{options.since}..HEAD")
    res = run_git(args, GitRunOptions(cwd=repo))
    lines = _non_empty_lines(res.stdout, res.returncode)
    result = _fit_items_in_budget(
        {"total_returned": len(lines)}, "commits", lines, options.max_bytes
    )
    result["total_returned"] = len(result["commits"])
    return result
