"""Worktree status enrichment and safe opt-in file seeding (REQ-029)."""

from __future__ import annotations

import fnmatch
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, GuardrailError
from mygit.git_runner import GitRunOptions, run_git


@dataclass(frozen=True)
class WorktreeSeedOptions:
    """Options for opt-in worktree file seeding (REQ-029)."""

    copy_files: tuple[str, ...] = ()
    allow_risky: bool = False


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


def _apply_porcelain_code(counts: dict[str, int], code: str) -> None:
    if code == "??":
        counts["untracked"] += 1
        return
    counts["staged"] += int(code[0] != " ")
    counts["unstaged"] += int(code[1] != " ")


def _count_porcelain(lines: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {"staged": 0, "unstaged": 0, "untracked": 0}
    for line in lines:
        if len(line) >= 2:
            _apply_porcelain_code(counts, line[:2])
    return counts


def _resolve_existing_dir(raw_path: str) -> Path | None:
    cleaned = raw_path.strip()
    if not cleaned:
        return None
    wt_path = Path(cleaned)
    return wt_path if wt_path.is_dir() else None


def _missing_worktree_fields() -> dict[str, Any]:
    return {
        "dirty": False,
        "ahead": 0,
        "behind": 0,
        "counts": {"staged": 0, "unstaged": 0, "untracked": 0},
        "missing": True,
    }


def enrich_worktree_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Enrich a parsed worktree entry with dirty/ahead/behind status (REQ-029)."""
    wt_path = _resolve_existing_dir(str(entry.get("path", "")))
    if wt_path is None:
        return {**entry, **_missing_worktree_fields()}
    status_res = run_git(["status", "-b", "--porcelain=v1"], GitRunOptions(cwd=wt_path))
    lines = status_res.stdout.splitlines()
    header = lines[0] if lines else ""
    ahead, behind = _parse_ahead_behind(header)
    counts = _count_porcelain(lines[1:])
    return {
        **entry,
        "dirty": sum(counts.values()) > 0,
        "ahead": ahead,
        "behind": behind,
        "counts": counts,
        "missing": False,
    }


def _dedupe_copy_files(entries: tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in entries:
        cleaned = raw.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return ordered


def _validate_relative_path(rel: str) -> Path:
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ConfigError(
            f"Worktree copy_files path must be relative without '..': {rel}",
            hint="Use repository-relative paths such as '.config/local.json'.",
        )
    return rel_path


def _resolve_seed_source(source_repo: Path, rel: str) -> Path:
    rel_path = _validate_relative_path(rel)
    root = source_repo.resolve()
    candidate = (source_repo / rel_path).resolve()
    if not candidate.is_relative_to(root):
        raise ConfigError(
            f"Worktree copy_files path escapes repository root: {rel}",
            hint="Ensure symlinks and paths stay inside the source repository.",
        )
    return candidate


def _matches_secret_glob(rel_path: str, globs: tuple[str, ...]) -> bool:
    name = Path(rel_path).name
    return any(
        fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(name, pat) for pat in globs
    )


def _enforce_seed_safety(rel: str, safety: SafetyConfig, *, allow_risky: bool) -> None:
    if allow_risky or not safety.block_secret_files:
        return
    if _matches_secret_glob(rel, safety.secret_path_globs):
        raise GuardrailError(
            f"Worktree seeding blocked secret-matching path: {rel}",
            hint="Remove the secret path from copy_files or pass --allow-risky.",
            details={"path": rel, "reason": "secret_path_glob"},
        )


def _resolve_plan_entry(
    source_repo: Path,
    rel: str,
    safety: SafetyConfig,
    options: WorktreeSeedOptions,
) -> Path | None:
    src = _resolve_seed_source(source_repo, rel)
    _enforce_seed_safety(rel, safety, allow_risky=options.allow_risky)
    if not src.exists():
        return None
    if not src.is_file():
        raise ConfigError(
            f"Worktree copy_files supports regular files only: {rel}",
            hint="List individual files instead of directories in copy_files.",
        )
    return src


def _copy_seed_file(src: Path, target_wt: Path, rel: str) -> None:
    dst = target_wt / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def seed_worktree_files(
    source_repo: Path,
    target_wt: Path,
    safety: SafetyConfig,
    options: WorktreeSeedOptions,
) -> dict[str, list[str]]:
    """Copy opted-in repository-relative files into a worktree safely (REQ-029)."""
    planned: list[tuple[str, Path | None]] = [
        (rel, _resolve_plan_entry(source_repo, rel, safety, options))
        for rel in _dedupe_copy_files(options.copy_files)
    ]
    copied: list[str] = []
    skipped_missing: list[str] = []
    for rel, src in planned:
        if src is None:
            skipped_missing.append(rel)
        else:
            _copy_seed_file(src, target_wt, rel)
            copied.append(rel)
    return {"copied": copied, "skipped_missing": skipped_missing}
