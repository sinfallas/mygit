"""Token-efficient diff-summary and log-compact views for AI agents (REQ-020, REQ-021)."""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.errors import ConfigError
from mygit.git_runner import GitRunOptions, is_git_repo, run_git
from mygit.status_views import StatusAllOptions, collect_status_all

DEFAULT_IGNORED_DIFF_GLOBS: tuple[str, ...] = (
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "go.sum",
    "composer.lock",
    "Gemfile.lock",
    "flake.lock",
    "pubspec.lock",
    "packages.lock.json",
    "coverage.xml",
    "*.snap",
    "*.min.js",
    "*.min.css",
    "*.map",
)
_BINARY_SNIFF_BYTES = 8192
_MAX_HUNK_CHARS = 80
_MAX_LOG_LINE_CHARS = 140


@dataclass(frozen=True)
class DiffSummaryOptions:
    """Options for compact diff summaries (REQ-020)."""

    base: str | None = None
    staged: bool = False
    max_bytes: int = 4096
    include_lockfiles: bool = False
    stat_only: bool = False
    max_hunks: int = 5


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
    entry: dict[str, Any] = {
        "path": rel_path,
        "ins": int(ins_raw),
        "del": int(del_raw),
    }
    return "keep", entry


def _extract_hunks_by_file(diff_output: str) -> dict[str, list[str]]:
    hunks: dict[str, list[str]] = {}
    current_path = ""
    for line in diff_output.splitlines():
        if line.startswith("+++ b/"):
            current_path = line.removeprefix("+++ b/").strip()
        elif line.startswith("@@ ") and current_path:
            hunks.setdefault(current_path, []).append(line.strip()[:_MAX_HUNK_CHARS])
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


def _fetch_hunk_map(
    repo: Path, paths: list[str], options: DiffSummaryOptions
) -> dict[str, list[str]]:
    args = _build_diff_base_args(
        ["-U0", "--no-color"], staged=options.staged, base=options.base
    )
    args.extend(["--", *paths])
    res = run_git(args, GitRunOptions(cwd=repo))
    return _extract_hunks_by_file(res.stdout) if res.returncode == 0 else {}


def _apply_file_hunks(
    entry: dict[str, Any], raw_hunks: list[str], max_hunks: int
) -> None:
    if not raw_hunks:
        return
    entry["hunks"] = raw_hunks[:max_hunks]
    omitted = len(raw_hunks) - max_hunks
    if omitted > 0:
        entry["hunks_omitted"] = omitted


def _should_fetch_hunks(
    files: list[dict[str, Any]], options: DiffSummaryOptions
) -> bool:
    return bool(files) and not options.stat_only and options.max_hunks > 0


def _attach_hunks(
    repo: Path,
    files: list[dict[str, Any]],
    options: DiffSummaryOptions,
) -> None:
    if not _should_fetch_hunks(files, options):
        return
    hunk_map = _fetch_hunk_map(repo, [str(f["path"]) for f in files], options)
    for entry in files:
        _apply_file_hunks(
            entry, hunk_map.get(str(entry["path"]), []), options.max_hunks
        )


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


_MAX_UNTRACKED_READ_BYTES = 1024 * 1024


def _inspect_untracked_file(
    repo: Path, rel_path: str, *, include_lockfiles: bool
) -> tuple[str, dict[str, Any] | None]:
    if not include_lockfiles and _is_ignored_lockfile(rel_path):
        return "lockfile", None
    full = repo / rel_path
    try:
        with full.open("rb") as handle:
            raw = handle.read(_MAX_UNTRACKED_READ_BYTES)
    except OSError:
        return "ignore", None
    if b"\x00" in raw[:_BINARY_SNIFF_BYTES]:
        return "binary", None
    return "keep", {
        "path": rel_path,
        "ins": len(raw.splitlines()),
        "del": 0,
        "untracked": True,
    }


def _list_untracked_paths(repo: Path) -> list[str]:
    res = run_git(
        ["ls-files", "--others", "--exclude-standard"], GitRunOptions(cwd=repo)
    )
    if res.returncode != 0:
        return []
    return sorted(p.strip() for p in res.stdout.splitlines() if p.strip())


def _collect_untracked_files(
    repo: Path, *, include_lockfiles: bool
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    entries: list[dict[str, Any]] = []
    skipped = {"binary": 0, "lockfile": 0}
    for rel_path in _list_untracked_paths(repo):
        kind, item = _inspect_untracked_file(
            repo, rel_path, include_lockfiles=include_lockfiles
        )
        if kind == "keep" and item is not None:
            entries.append(item)
        elif kind in skipped:
            skipped[kind] += 1
    return entries, skipped


def _append_untracked_if_needed(
    repo: Path,
    files: list[dict[str, Any]],
    skipped: dict[str, int],
    options: DiffSummaryOptions,
) -> int:
    if options.staged or options.base:
        return 0
    untracked, u_skip = _collect_untracked_files(
        repo, include_lockfiles=options.include_lockfiles
    )
    files.extend(untracked)
    skipped["binary"] += u_skip["binary"]
    skipped["lockfile"] += u_skip["lockfile"]
    return len(untracked)


def _validate_diff_options(repo: Path, options: DiffSummaryOptions) -> None:
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    if options.max_bytes < 128 or options.max_hunks < 0:
        raise ConfigError("max_bytes must be >= 128 and max_hunks must be >= 0.")


def collect_diff_summary(repo: Path, options: DiffSummaryOptions) -> dict[str, Any]:
    """Collect compact diff summary including untracked files within max_bytes (REQ-020)."""
    _validate_diff_options(repo, options)
    numstat_args = _build_diff_base_args(
        ["--numstat"], staged=options.staged, base=options.base
    )
    res = run_git(numstat_args, GitRunOptions(cwd=repo))
    files, skipped = _parse_numstat_output(
        res.stdout, include_lockfiles=options.include_lockfiles
    )
    _attach_hunks(repo, files, options)
    untracked_count = _append_untracked_if_needed(repo, files, skipped, options)
    template: dict[str, Any] = {
        "files_total": len(files),
        "untracked_total": untracked_count,
        "ins_total": sum(int(f["ins"]) for f in files),
        "del_total": sum(int(f["del"]) for f in files),
        "skipped_lockfiles": skipped["lockfile"],
        "skipped_binary": skipped["binary"],
    }
    return _fit_items_in_budget(template, "files", files, options.max_bytes)


def collect_diff_stat_totals(repo: Path) -> dict[str, int]:
    """Return compact diff totals for enriched context snapshots (REQ-016)."""
    summary = collect_diff_summary(
        repo, DiffSummaryOptions(max_bytes=2048, stat_only=True)
    )
    return {
        "files": int(summary["files_total"]),
        "ins": int(summary["ins_total"]),
        "del": int(summary["del_total"]),
    }


def _clip_line(line: str) -> str:
    if len(line) <= _MAX_LOG_LINE_CHARS:
        return line
    return line[: _MAX_LOG_LINE_CHARS - 3].rstrip() + "..."


def _non_empty_lines(stdout: str, returncode: int) -> list[str]:
    if returncode != 0:
        return []
    return [_clip_line(line.strip()) for line in stdout.splitlines() if line.strip()]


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


__all__ = [
    "DEFAULT_IGNORED_DIFF_GLOBS",
    "DiffSummaryOptions",
    "LogCompactOptions",
    "StatusAllOptions",
    "collect_diff_stat_totals",
    "collect_diff_summary",
    "collect_log_compact",
    "collect_status_all",
]
