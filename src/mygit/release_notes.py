"""Conventional Commits release note grouping with strict byte budget (REQ-037)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.errors import ConfigError
from mygit.git_runner import GitRunOptions, require_git_repo_root, run_git
from mygit.release_semver import list_semver_tags

SECTION_ORDER: tuple[str, ...] = (
    "Breaking Changes",
    "Security",
    "Features",
    "Fixes",
    "Performance",
    "Refactor",
    "Documentation",
    "Chores",
)
_TYPE_TO_SECTION: dict[str, str] = {
    "security": "Security",
    "feat": "Features",
    "fix": "Fixes",
    "perf": "Performance",
    "refactor": "Refactor",
    "docs": "Documentation",
    "chore": "Chores",
    "build": "Chores",
    "ci": "Chores",
    "test": "Chores",
    "style": "Chores",
    "revert": "Fixes",
}
_CONVENTIONAL_RE = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]*\))?(?P<bang>!)?:\s+.+")
_MIN_NOTES_BYTES = 256
_MAX_SUBJECT_CHARS = 120


@dataclass(frozen=True)
class ReleaseNotesOptions:
    """Options for Conventional Commits release notes generation (REQ-037)."""

    from_ref: str | None = None
    to_ref: str = "HEAD"
    max_bytes: int = 4096
    tag_prefix: str = "v"
    include_markdown: bool = False
    timeout_sec: int = 300


def _json_byte_len(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def _is_breaking(match: re.Match[str] | None, body: str) -> bool:
    has_bang = bool(match and match.group("bang"))
    return has_bang or "BREAKING CHANGE:" in body or "BREAKING-CHANGE:" in body


def _classify_commit(subject: str, body: str) -> str | None:
    match = _CONVENTIONAL_RE.match(subject)
    if _is_breaking(match, body):
        return "Breaking Changes"
    return _TYPE_TO_SECTION.get(match.group("type")) if match else None


def _parse_log_records(stdout: str) -> list[tuple[str, str, str]]:
    records: list[tuple[str, str, str]] = []
    for raw in stdout.split("\x1e"):
        chunk = raw.strip("\r\n")
        if not chunk:
            continue
        parts = chunk.split("\x1f", 2)
        if len(parts) == 3:
            records.append((parts[0].strip(), parts[1].strip(), parts[2].strip()))
    return records


def _clip_subject(subject: str) -> str:
    if len(subject) <= _MAX_SUBJECT_CHARS:
        return subject
    return subject[: _MAX_SUBJECT_CHARS - 3].rstrip() + "..."


def _group_commits(records: list[tuple[str, str, str]]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {sec: [] for sec in SECTION_ORDER}
    for sha, subject, body in records:
        section = _classify_commit(subject, body)
        if section is not None:
            grouped[section].append(f"- {_clip_subject(subject)} ({sha})")
    return grouped


def render_notes_markdown(sections: dict[str, list[str]]) -> str:
    """Render grouped Conventional Commit sections into Markdown."""
    blocks: list[str] = []
    for section in SECTION_ORDER:
        entries = sections.get(section, [])
        if entries:
            blocks.append(f"#### {section}\n" + "\n".join(entries))
    return "\n\n".join(blocks)


def _flatten_grouped(grouped: dict[str, list[str]]) -> list[tuple[str, str]]:
    ordered: list[tuple[str, str]] = []
    for section in SECTION_ORDER:
        for entry in grouped[section]:
            ordered.append((section, entry))
    return ordered


def _add_entry(
    sections: dict[str, list[str]], section: str, entry: str
) -> dict[str, list[str]]:
    updated = {key: list(val) for key, val in sections.items()}
    updated.setdefault(section, []).append(entry)
    return updated


def _build_notes_payload(
    template: dict[str, Any],
    sections: dict[str, list[str]],
    *,
    include_markdown: bool,
    truncated: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {**template, "sections": sections, "truncated": truncated}
    if include_markdown:
        payload["markdown"] = render_notes_markdown(sections)
    return payload


def _fit_notes_in_budget(
    template: dict[str, Any],
    grouped: dict[str, list[str]],
    options: ReleaseNotesOptions,
) -> dict[str, Any]:
    kept: dict[str, list[str]] = {}
    truncated = False
    for section, entry in _flatten_grouped(grouped):
        next_sections = _add_entry(kept, section, entry)
        candidate = _build_notes_payload(
            template,
            next_sections,
            include_markdown=options.include_markdown,
            truncated=False,
        )
        if _json_byte_len(candidate) > options.max_bytes:
            truncated = True
            break
        kept = next_sections
    return _build_notes_payload(
        template,
        kept,
        include_markdown=options.include_markdown,
        truncated=truncated,
    )


def _resolve_from_ref(repo: Path, options: ReleaseNotesOptions) -> str | None:
    if options.from_ref is not None:
        return options.from_ref or None
    tags = list_semver_tags(repo, options.tag_prefix, timeout_sec=options.timeout_sec)
    return tags[-1][1] if tags else None


def _validate_ref_arg(ref: str | None, label: str) -> None:
    if ref and ref.startswith("-"):
        raise ConfigError(f"Invalid {label} ref (cannot start with '-'): {ref!r}")


def _repo_has_commits(repo: Path, timeout_sec: int) -> bool:
    res = run_git(
        ["rev-parse", "--verify", "--quiet", "HEAD"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    return res.returncode == 0


def _git_log_error_detail(stderr: str, stdout: str) -> str:
    return stderr.strip() or stdout.strip() or "invalid ref"


def _read_commit_records(
    repo: Path, rev_range: str, *, strict_ref: bool, timeout_sec: int = 300
) -> list[tuple[str, str, str]]:
    res = run_git(
        ["log", rev_range, "--no-merges", "--format=%h%x1f%s%x1f%b%x1e", "--"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    if res.returncode == 0:
        return _parse_log_records(res.stdout)
    if strict_ref or _repo_has_commits(repo, timeout_sec):
        detail = _git_log_error_detail(res.stderr, res.stdout)
        raise ConfigError(f"Invalid release notes git range '{rev_range}': {detail}")
    return []


def _format_rev_range(from_ref: str | None, to_ref: str) -> tuple[str, str]:
    if from_ref:
        return from_ref, f"{from_ref}..{to_ref}"
    return "", to_ref


def collect_release_notes(repo: Path, options: ReleaseNotesOptions) -> dict[str, Any]:
    """Group non-merge Conventional Commits into bounded release notes (REQ-037)."""
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    if options.max_bytes < _MIN_NOTES_BYTES:
        raise ConfigError(f"max_bytes must be >= {_MIN_NOTES_BYTES}.")
    _validate_ref_arg(options.from_ref, "--from")
    _validate_ref_arg(options.to_ref, "--to")
    from_label, rev_range = _format_rev_range(
        _resolve_from_ref(root, options), options.to_ref
    )
    strict = bool(from_label) or options.to_ref != "HEAD"
    records = _read_commit_records(
        root, rev_range, strict_ref=strict, timeout_sec=options.timeout_sec
    )
    grouped = _group_commits(records)
    template: dict[str, Any] = {
        "from_ref": from_label,
        "to_ref": options.to_ref,
        "total_commits": sum(len(items) for items in grouped.values()),
    }
    return _fit_notes_in_budget(template, grouped, options)


__all__ = [
    "SECTION_ORDER",
    "ReleaseNotesOptions",
    "collect_release_notes",
    "render_notes_markdown",
]
