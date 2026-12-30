"""Safety guardrails for human users and AI agents (REQ-015, REQ-017)."""

from __future__ import annotations

import errno
import fnmatch
import os
import re
import stat
from pathlib import Path

from mygit.config import SafetyConfig
from mygit.errors import GuardrailError
from mygit.git_runner import GitRunOptions, is_interactive, run_git_checked
from mygit.safety_staged import (
    SafetyFinding,
    ScanHooks,
    inspect_staged_path,
    inspect_working_path,
    staged_paths,
)

_CONTENT_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}")),
    ("github_pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("gitlab_token", re.compile(r"glpat-[A-Za-z0-9_-]{16,}")),
    ("pypi_token", re.compile(r"pypi-[A-Za-z0-9_-]{16,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("openai_or_api_key", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("npm_token", re.compile(r"npm_[A-Za-z0-9_]{20,}")),
)
_MAX_TEXT_SCAN_BYTES = 10 * 1024 * 1024


def ensure_writable(safety: SafetyConfig, operation: str) -> None:
    """Block mutating operations while read_only mode is active (REQ-017)."""
    if safety.read_only:
        raise GuardrailError(
            f"Operation '{operation}' blocked: read-only mode is enabled.",
            hint="Unset MYGIT_READ_ONLY or set safety.read_only = false in config.toml.",
            details={"operation": operation, "read_only": True},
        )


def ensure_confirmed(
    prompt: str, *, yes: bool, interactive: bool | None = None
) -> None:
    """Require explicit confirmation and fail fast without a TTY (REQ-015)."""
    if yes:
        return
    tty = interactive if interactive is not None else is_interactive()
    if not tty:
        raise GuardrailError(
            f"Confirmation required in non-interactive mode: {prompt}",
            hint="Re-run with --yes to confirm explicitly.",
        )
    answer = input(f"{prompt} [y/N]: ").strip().lower()
    if answer not in {"y", "yes"}:
        raise GuardrailError("Operation cancelled by user.")


def ensure_branch_not_protected(
    branch: str, safety: SafetyConfig, *, allow_protected: bool
) -> None:
    """Prevent destructive actions on protected branches (REQ-017)."""
    clean = branch.removeprefix("refs/heads/")
    if clean in safety.protected_branches and not allow_protected:
        raise GuardrailError(
            f"Protected branch '{clean}' is blocked by [safety] policy.",
            hint="Pass --allow-protected to explicitly allow modifying this branch.",
            details={"branch": clean},
        )


def _is_rename_or_copy(status_code: str) -> bool:
    return "R" in status_code or "C" in status_code


def _non_empty_nul_entries(raw: str) -> list[str]:
    return [item for item in raw.split("\0") if item]


def _changed_paths(repo: Path) -> list[str]:
    res = run_git_checked(
        ["status", "--porcelain=v1", "-z", "-uall"], GitRunOptions(cwd=repo)
    )
    it = iter(_non_empty_nul_entries(res.stdout))
    paths: list[str] = []
    for entry in it:
        status_code, rel_path = entry[:2], entry[3:]
        if _is_rename_or_copy(status_code):
            next(it, None)
        if status_code not in {"D ", " D", "DD"} and rel_path:
            paths.append(rel_path)
    return paths


def matches_secret_glob(rel_path: str, globs: tuple[str, ...]) -> bool:
    """Return True if a relative path or its basename matches any secret glob."""
    name = Path(rel_path).name
    return any(
        fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(name, pat) for pat in globs
    )


def _decode_scannable_text(raw: bytes) -> str | None:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="ignore")
    if b"\x00" in raw:
        return None
    return raw.decode("utf-8", errors="ignore")


def _open_nofollow_fd(file_path: Path) -> tuple[int, str | None]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        return os.open(file_path, flags), None
    except OSError as exc:
        err = "symlink_forbidden" if exc.errno == errno.ELOOP else "unreadable_file"
        return -1, err


def _read_regular_nofollow_bytes(file_path: Path) -> tuple[bytes | None, str | None]:
    fd, open_err = _open_nofollow_fd(file_path)
    if open_err is not None:
        return None, open_err
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, "non_regular_file"
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read(_MAX_TEXT_SCAN_BYTES), None
    except OSError:
        return None, "unreadable_file"
    finally:
        if fd >= 0:
            os.close(fd)


def _match_content_secret(text: str) -> str | None:
    for label, pattern in _CONTENT_SECRET_PATTERNS:
        if pattern.search(text):
            return label
    return None


def _scan_bytes_secret(raw: bytes) -> str | None:
    text = _decode_scannable_text(raw[:_MAX_TEXT_SCAN_BYTES])
    return _match_content_secret(text) if text is not None else None


def scan_file_content(file_path: Path) -> str | None:
    """Open file with O_NOFOLLOW and scan bounded text for secret patterns."""
    raw, err = _read_regular_nofollow_bytes(file_path)
    if err is not None or raw is None:
        return err
    return _scan_bytes_secret(raw)


def _scan_file_content(file_path: Path) -> str | None:
    return scan_file_content(file_path)


_SCAN_HOOKS = ScanHooks(
    matches_glob=matches_secret_glob,
    scan_file=scan_file_content,
    scan_bytes=_scan_bytes_secret,
)


def scan_working_tree(
    repo: Path, safety: SafetyConfig, *, staged_only: bool = False
) -> list[SafetyFinding]:
    """Scan modified/untracked or staged index entries for risks (REQ-017)."""
    if staged_only:
        findings: list[SafetyFinding] = []
        for rel_path in staged_paths(repo):
            findings.extend(inspect_staged_path(repo, rel_path, safety, _SCAN_HOOKS))
        return findings
    findings = []
    for rel_path in _changed_paths(repo):
        findings.extend(inspect_working_path(repo, rel_path, safety, _SCAN_HOOKS))
    return findings


def enforce_pre_commit_safety(
    repo: Path,
    safety: SafetyConfig,
    *,
    allow_risky: bool,
    staged_only: bool = False,
) -> None:
    """Abort commit when risky files are detected without --allow-risky (REQ-017)."""
    if allow_risky:
        return
    findings = scan_working_tree(repo, safety, staged_only=staged_only)
    if findings:
        items = [{"path": f.path, "reason": f.reason} for f in findings]
        listed = ", ".join(f"{f.path} ({f.reason})" for f in findings)
        raise GuardrailError(
            f"Pre-commit safety guardrail blocked risky files: {listed}",
            hint="Remove or ignore these files, or re-run with --allow-risky.",
            details={"findings": items},
        )
