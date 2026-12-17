"""Concise human-readable text formatters for inspection commands (REQ-039)."""

from __future__ import annotations

from typing import Any


def _format_counts_badge(counts: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, symbol in (("staged", "+"), ("unstaged", "~"), ("untracked", "?")):
        val = int(counts.get(key, 0))
        if val > 0:
            parts.append(f"{symbol}{val}")
    return " ".join(parts) if parts else "dirty"


def _format_sync_badge(ahead: int, behind: int) -> str:
    parts: list[str] = []
    if ahead > 0:
        parts.append(f"ahead {ahead}")
    if behind > 0:
        parts.append(f"behind {behind}")
    return f" ({', '.join(parts)})" if parts else ""


def format_context_human(data: dict[str, Any]) -> list[str]:
    """Render compact multi-line human summary for `mygit context` (REQ-039)."""
    state = _format_counts_badge(data["counts"]) if data["dirty"] else "clean"
    sync = _format_sync_badge(int(data["ahead"]), int(data["behind"]))
    lines = [f"{data['branch']}@{data['head']} [{state}]{sync}"]
    meta = f"remotes={len(data['remotes'])} worktrees={len(data['worktrees'])} stashes={data['stashes']}"
    lines.append(meta)
    diff_stat = data.get("diff_stat")
    if isinstance(diff_stat, dict):
        lines.append(
            f"diff: {diff_stat['files']} file(s) +{diff_stat['ins']}/-{diff_stat['del']}"
        )
    recent = data.get("recent", [])
    if recent:
        lines.append("recent:")
        lines.extend(f"  {item}" for item in recent)
    return lines


def _format_diff_file_line(entry: dict[str, Any]) -> str:
    tag = " (untracked)" if entry.get("untracked") else ""
    return f"  +{entry['ins']}/-{entry['del']}  {entry['path']}{tag}"


def format_diff_summary_human(data: dict[str, Any]) -> list[str]:
    """Render concise human file list for `mygit diff-summary` (REQ-039)."""
    header = f"files={data['files_total']} +{data['ins_total']}/-{data['del_total']}"
    if data.get("truncated"):
        header += " [truncated]"
    lines = [header]
    lines.extend(_format_diff_file_line(item) for item in data.get("files", []))
    return lines


def _format_status_repo_line(row: dict[str, Any]) -> str:
    state = _format_counts_badge(row["counts"]) if row["dirty"] else "clean"
    sync = _format_sync_badge(int(row["ahead"]), int(row["behind"]))
    return f"  {row['repo']} [{row['branch']}] {state}{sync}"


def format_status_all_human(data: dict[str, Any]) -> list[str]:
    """Render concise human workspace summary for `mygit status-all` (REQ-039)."""
    header = f"repos={data['total_repos']} dirty={data['dirty_repos']}"
    if data.get("truncated"):
        header += " [truncated]"
    lines = [header]
    lines.extend(_format_status_repo_line(row) for row in data.get("repos", []))
    return lines


__all__ = [
    "format_context_human",
    "format_diff_summary_human",
    "format_status_all_human",
]
