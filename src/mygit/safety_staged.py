"""Symlink and staged Git index blob inspection for pre-commit safety (REQ-017)."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mygit.config import SafetyConfig
from mygit.git_runner import GitRunOptions, run_git, run_git_bytes, run_git_checked


@dataclass(frozen=True)
class SafetyFinding:
    """Working-tree risk finding (never stores secret values)."""

    path: str
    reason: str


@dataclass(frozen=True)
class ScanHooks:
    """Pure scanning predicates injected from mygit.safety to avoid circular imports."""

    matches_glob: Callable[[str, tuple[str, ...]], bool]
    scan_file: Callable[[Path], str | None]
    scan_bytes: Callable[[bytes], str | None]


def size_finding(
    rel_path: str, size_bytes: int, safety: SafetyConfig
) -> list[SafetyFinding]:
    """Return size finding when file exceeds safety.max_file_size_mb."""
    max_bytes = safety.max_file_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        return [
            SafetyFinding(
                path=rel_path,
                reason=f"exceeds_max_file_size_mb({safety.max_file_size_mb})",
            )
        ]
    return []


def _glob_findings(
    rel_path: str, check_path: str, safety: SafetyConfig, hooks: ScanHooks
) -> list[SafetyFinding]:
    if not safety.block_secret_files:
        return []
    if hooks.matches_glob(check_path, safety.secret_path_globs):
        return [SafetyFinding(path=rel_path, reason="secret_path_glob")]
    return []


def _resolve_in_repo_symlink(
    repo: Path, rel_path: str, link_target: str
) -> Path | None:
    if Path(link_target).is_absolute():
        return None
    root = repo.resolve()
    resolved = ((repo / rel_path).parent / link_target).resolve()
    return resolved if resolved.is_relative_to(root) else None


def _inspect_regular_target(
    target: Path, rel_path: str, safety: SafetyConfig, hooks: ScanHooks
) -> list[SafetyFinding]:
    hits: list[SafetyFinding] = []
    if safety.block_secret_files:
        secret_hit = hooks.scan_file(target)
        if secret_hit:
            hits.append(
                SafetyFinding(path=rel_path, reason=f"secret_pattern:{secret_hit}")
            )
    try:
        size = target.lstat().st_size
    except OSError:
        return hits
    hits.extend(size_finding(rel_path, size, safety))
    return hits


def _inspect_resolved_symlink(
    resolved: Path, rel_path: str, safety: SafetyConfig, hooks: ScanHooks
) -> list[SafetyFinding]:
    if resolved.exists() and not resolved.is_dir():
        return _inspect_regular_target(resolved, rel_path, safety, hooks)
    return []


def inspect_symlink_target(
    repo: Path,
    rel_path: str,
    link_target: str,
    spec: tuple[SafetyConfig, ScanHooks],
) -> list[SafetyFinding]:
    """Allow safe in-repo relative symlinks while blocking escapes or secret targets."""
    safety, hooks = spec
    hits = _glob_findings(rel_path, rel_path, safety, hooks)
    resolved = _resolve_in_repo_symlink(repo, rel_path, link_target)
    if resolved is None:
        hits.append(SafetyFinding(path=rel_path, reason="symlink_escape"))
        return hits
    resolved_rel = str(resolved.relative_to(repo.resolve()))
    hits.extend(_glob_findings(rel_path, resolved_rel, safety, hooks))
    hits.extend(_inspect_resolved_symlink(resolved, rel_path, safety, hooks))
    return hits


def inspect_working_path(
    repo: Path, rel_path: str, safety: SafetyConfig, hooks: ScanHooks
) -> list[SafetyFinding]:
    """Inspect a working-tree path (symlink or regular file) for safety violations."""
    full = repo / rel_path
    if full.is_symlink():
        try:
            link_target = os.readlink(full)
        except OSError:
            return [
                SafetyFinding(path=rel_path, reason="secret_pattern:unreadable_file")
            ]
        return inspect_symlink_target(repo, rel_path, link_target, (safety, hooks))
    if not full.is_file():
        return []
    findings = _glob_findings(rel_path, rel_path, safety, hooks)
    findings.extend(_inspect_regular_target(full, rel_path, safety, hooks))
    return findings


def _staged_entry_mode(repo: Path, rel_path: str) -> str:
    res = run_git(
        ["--literal-pathspecs", "ls-files", "-s", "--", rel_path],
        GitRunOptions(cwd=repo),
    )
    parts = res.stdout.strip().split()
    return parts[0] if res.returncode == 0 and parts else ""


def _staged_blob_size(repo: Path, rel_path: str, fallback: int) -> int:
    res = run_git(["cat-file", "-s", f":{rel_path}"], GitRunOptions(cwd=repo))
    if res.returncode != 0:
        return fallback
    try:
        return int(res.stdout.strip())
    except ValueError:
        return fallback


def _scan_staged_content(
    rel_path: str, raw: bytes, safety: SafetyConfig, hooks: ScanHooks
) -> list[SafetyFinding]:
    if not safety.block_secret_files:
        return []
    secret_hit = hooks.scan_bytes(raw)
    if secret_hit:
        return [SafetyFinding(path=rel_path, reason=f"secret_pattern:{secret_hit}")]
    return []


def inspect_staged_path(
    repo: Path, rel_path: str, safety: SafetyConfig, hooks: ScanHooks
) -> list[SafetyFinding]:
    """Inspect a staged Git index blob directly via git cat-file."""
    mode = _staged_entry_mode(repo, rel_path)
    if mode == "160000":
        return []
    rc, raw, _ = run_git_bytes(
        ["cat-file", "blob", f":{rel_path}"], GitRunOptions(cwd=repo)
    )
    if rc != 0:
        return [SafetyFinding(path=rel_path, reason="secret_pattern:unreadable_file")]
    if mode == "120000":
        target = raw.decode("utf-8", errors="replace").strip()
        return inspect_symlink_target(repo, rel_path, target, (safety, hooks))
    hits = _glob_findings(rel_path, rel_path, safety, hooks)
    hits.extend(_scan_staged_content(rel_path, raw, safety, hooks))
    hits.extend(
        size_finding(rel_path, _staged_blob_size(repo, rel_path, len(raw)), safety)
    )
    return hits


def staged_paths(repo: Path) -> list[str]:
    """Return NUL-delimited staged paths eligible for commit."""
    res = run_git_checked(
        ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        GitRunOptions(cwd=repo),
    )
    return [item for item in res.stdout.split("\0") if item]
