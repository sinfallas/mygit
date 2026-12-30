"""Worktree status enrichment and safe opt-in file seeding (REQ-029)."""

from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, GuardrailError, MyGitError
from mygit.fs_safety import parse_ahead_behind, parse_porcelain_counts
from mygit.git_runner import GitRunOptions, run_git
from mygit.safety import matches_secret_glob, scan_file_content


@dataclass(frozen=True)
class WorktreeSeedOptions:
    """Options for opt-in worktree file seeding (REQ-029)."""

    copy_files: tuple[str, ...] = ()
    allow_risky: bool = False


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


def _read_worktree_status_lines(wt_path: Path, *, timeout_sec: int = 300) -> list[str]:
    status_res = run_git(
        ["status", "-b", "--porcelain=v1"],
        GitRunOptions(cwd=wt_path, timeout_sec=timeout_sec),
    )
    if status_res.returncode != 0:
        detail = (
            status_res.stderr.strip()
            or status_res.stdout.strip()
            or "git status failed"
        )
        raise MyGitError(f"Failed to inspect worktree '{wt_path}': {detail}")
    return status_res.stdout.splitlines()


def enrich_worktree_entry(
    entry: dict[str, Any], *, timeout_sec: int = 300
) -> dict[str, Any]:
    """Enrich a parsed worktree entry with dirty/ahead/behind status (REQ-029)."""
    if entry.get("bare"):
        return {
            **entry,
            "dirty": False,
            "ahead": 0,
            "behind": 0,
            "counts": {"staged": 0, "unstaged": 0, "untracked": 0},
            "missing": False,
        }
    wt_path = _resolve_existing_dir(str(entry.get("path", "")))
    if wt_path is None:
        return {**entry, **_missing_worktree_fields()}
    lines = _read_worktree_status_lines(wt_path, timeout_sec=timeout_sec)
    header = lines[0] if lines else ""
    ahead, behind = parse_ahead_behind(header)
    counts = parse_porcelain_counts(lines[1:])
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


def _ensure_no_source_symlink_chain(
    source_repo: Path, rel_path: Path, rel: str
) -> None:
    current = source_repo
    for part in rel_path.parts:
        current = current / part
        if current.is_symlink():
            raise ConfigError(
                f"Worktree copy_files supports regular non-symlink files only: {rel}",
                hint="List individual regular files instead of directories or symlinks.",
            )


def _resolve_seed_source(source_repo: Path, rel: str) -> Path:
    rel_path = _validate_relative_path(rel)
    _ensure_no_source_symlink_chain(source_repo, rel_path, rel)
    root = source_repo.resolve()
    candidate = (source_repo / rel_path).resolve()
    if not candidate.is_relative_to(root):
        raise ConfigError(
            f"Worktree copy_files path escapes repository root: {rel}",
            hint="Ensure symlinks and paths stay inside the source repository.",
        )
    return candidate


def _enforce_seed_safety(
    rel: str,
    safety: SafetyConfig,
    *,
    allow_risky: bool,
) -> None:
    if allow_risky or not safety.block_secret_files:
        return
    if matches_secret_glob(rel, safety.secret_path_globs):
        raise GuardrailError(
            f"Worktree seeding blocked secret-matching path: {rel}",
            hint="Remove the secret path from copy_files or pass --allow-risky.",
            details={"path": rel, "reason": "secret_path_glob"},
        )


def _enforce_seed_content_safety(
    rel: str,
    src: Path,
    safety: SafetyConfig,
    *,
    allow_risky: bool,
) -> None:
    if allow_risky or not safety.block_secret_files:
        return
    finding = scan_file_content(src)
    if finding is not None:
        raise GuardrailError(
            f"Worktree seeding blocked secret content ({finding}) in: {rel}",
            hint="Remove the secret or pass --allow-risky explicitly.",
            details={"path": rel, "reason": finding},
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
    if src.is_symlink() or not src.is_file():
        raise ConfigError(
            f"Worktree copy_files supports regular non-symlink files only: {rel}",
            hint="List individual regular files instead of directories or symlinks.",
        )
    _enforce_seed_content_safety(rel, src, safety, allow_risky=options.allow_risky)
    return src


def _ensure_no_symlink_chain(root: Path, rel_path: Path) -> None:
    current = root
    for part in rel_path.parts:
        current = current / part
        if current.is_symlink():
            raise GuardrailError(
                f"Refusing to write worktree seed through symlink: {rel_path}"
            )


def _read_seed_bytes_nofollow(src: Path, rel: str) -> tuple[bytes, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(src, flags)
    except OSError as exc:
        raise ConfigError(
            f"Worktree copy_files supports regular non-symlink files only: {rel}",
            hint="List individual regular files instead of directories or symlinks.",
        ) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError(
                f"Worktree copy_files supports regular non-symlink files only: {rel}",
                hint="List individual regular files instead of directories or symlinks.",
            )
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read(), stat.S_IMODE(info.st_mode)
    finally:
        if fd >= 0:
            os.close(fd)


def _atomic_write_bytes(dst: Path, raw: bytes, mode: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=str(dst.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, dst)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _copy_seed_file(src: Path, target_wt: Path, rel: str) -> None:
    rel_path = _validate_relative_path(rel)
    _ensure_no_symlink_chain(target_wt, rel_path)
    base = target_wt.resolve()
    dst = base / rel_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.resolve().is_relative_to(base):
        raise GuardrailError(f"Worktree seed target escapes worktree: {rel}")
    raw, mode = _read_seed_bytes_nofollow(src, rel)
    _atomic_write_bytes(dst, raw, mode)


def validate_worktree_seed_plan(
    source_repo: Path,
    safety: SafetyConfig,
    options: WorktreeSeedOptions,
) -> list[tuple[str, Path | None]]:
    """Validate copy_files paths, symlinks, and secrets before mutating worktrees."""
    return [
        (rel, _resolve_plan_entry(source_repo, rel, safety, options))
        for rel in _dedupe_copy_files(options.copy_files)
    ]


def seed_worktree_files(
    source_repo: Path,
    target_wt: Path,
    safety: SafetyConfig,
    options: WorktreeSeedOptions,
) -> dict[str, list[str]]:
    """Copy opted-in repository-relative files into a worktree safely (REQ-029)."""
    planned = validate_worktree_seed_plan(source_repo, safety, options)
    copied: list[str] = []
    skipped_missing: list[str] = []
    for rel, src in planned:
        if src is None:
            skipped_missing.append(rel)
        else:
            _copy_seed_file(src, target_wt, rel)
            copied.append(rel)
    return {"copied": copied, "skipped_missing": skipped_missing}
