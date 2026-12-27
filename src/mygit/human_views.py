"""Concise human-readable text formatters for inspection and batch commands (REQ-004, REQ-039)."""

from __future__ import annotations

from typing import Any

from mygit.errors import ExitCode, redact_secrets

_BATCH_FAILED_STATUSES = frozenset({"failed", "push_failed"})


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
    err = str(row.get("error", "")).strip()
    if err:
        return f"  {row['repo']} [error] {redact_secrets(_one_line(err))}"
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


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _is_failed_batch_entry(entry: dict[str, Any]) -> bool:
    status = str(entry.get("status", ""))
    return status in _BATCH_FAILED_STATUSES or int(entry.get("exit_code", 0)) != 0


def _push_item_error(item: dict[str, Any]) -> str:
    remote = str(item.get("remote", "remote"))
    detail = str(item.get("error", "")) or str(item.get("status", "failed"))
    return f"{remote}: {_one_line(detail)}"


def _summarize_push_errors(push: dict[str, Any]) -> str:
    parts = [
        _push_item_error(item)
        for item in push.get("results", [])
        if isinstance(item, dict) and str(item.get("status", "")) == "failed"
    ]
    return "; ".join(parts)


def _summarize_batch_error(entry: dict[str, Any]) -> str:
    raw_error = str(entry.get("error", "")).strip()
    if raw_error:
        return _one_line(raw_error)
    push = entry.get("push")
    if isinstance(push, dict):
        push_err = _summarize_push_errors(push)
        if push_err:
            return push_err
    return _one_line(str(entry.get("status", "")) or "failed")


def _format_failed_batch_lines(entry: dict[str, Any]) -> list[str]:
    repo = str(entry.get("repo", "unknown"))
    err = redact_secrets(_summarize_batch_error(entry))
    lines = [f"  {repo}: {err}"]
    hint = _one_line(str(entry.get("hint", "")))
    if hint:
        lines.append(f"    Hint: {redact_secrets(hint)}")
    return lines


def _tally_batch_entries(
    entries: list[dict[str, Any]],
) -> tuple[int, int, int, list[dict[str, Any]]]:
    ok = 0
    skipped = 0
    failed: list[dict[str, Any]] = []
    for entry in entries:
        if _is_failed_batch_entry(entry):
            failed.append(entry)
        elif str(entry.get("status", "")).startswith("skipped"):
            skipped += 1
        else:
            ok += 1
    return ok, len(failed), skipped, failed


def _batch_exit_code_name(data: dict[str, Any], failed_count: int) -> str:
    if "exit_code" in data:
        return ExitCode(int(data["exit_code"])).name
    return (ExitCode.PARTIAL_FAILURE if failed_count else ExitCode.OK).name


def format_batch_human(cmd: str, data: dict[str, Any]) -> list[str]:
    """Render concise human summary and failure details for batch commands (REQ-004)."""
    raw_entries = data.get("entries", [])
    entries = [row for row in raw_entries if isinstance(row, dict)]
    ok, failed_count, skipped, failed_entries = _tally_batch_entries(entries)
    code_name = _batch_exit_code_name(data, failed_count)
    lines = [f"{cmd}: {code_name} (ok={ok}, failed={failed_count}, skipped={skipped})"]
    for entry in failed_entries:
        lines.extend(_format_failed_batch_lines(entry))
    return lines


def format_single_up_human(cmd: str, data: dict[str, Any], code: ExitCode) -> list[str]:
    """Render concise human summary for single-repo up/sup/refresh/unlock commands."""
    lines = [f"{cmd}: {code.name}"]
    if code != ExitCode.OK:
        detail = _summarize_batch_error(data)
        if detail and detail != str(data.get("status", "")):
            lines.append(f"  {redact_secrets(detail)}")
    return lines


__all__ = [
    "format_batch_human",
    "format_context_human",
    "format_diff_summary_human",
    "format_single_up_human",
    "format_status_all_human",
]
