"""Shared filesystem atomicity, O_NOFOLLOW reads, worker bounds, and porcelain parsing."""

from __future__ import annotations

import fcntl
import os
import stat
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from mygit.errors import ConfigError

TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})
MAX_WORKERS = 32
_EXTRA_STRIP_LOCK = threading.Lock()
_EXTRA_STRIP_STACK: list[tuple[str, ...]] = []
_STRIP_ENV_EXACT = frozenset(
    {
        "UV_PUBLISH_TOKEN",
        "CLOUDFLARE_API_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GITLAB_TOKEN",
        "FORGEJO_TOKEN",
        "GITEA_TOKEN",
        "CODEBERG_TOKEN",
        "BITBUCKET_TOKEN",
        "BITBUCKET_APP_PASSWORD",
        "NPM_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GIT_EXTERNAL_DIFF",
    }
)


def validate_workers(workers: int, *, label: str = "workers") -> int:
    """Enforce bounded concurrency (1..MAX_WORKERS) across thread pools."""
    if isinstance(workers, bool) or workers < 1 or workers > MAX_WORKERS:
        raise ConfigError(f"{label} must be between 1 and {MAX_WORKERS}.")
    return workers


def _is_sensitive_env_key(key: str, extra_keys: frozenset[str] = frozenset()) -> bool:
    if key in _STRIP_ENV_EXACT or key in extra_keys:
        return True
    return key.startswith("MYGIT_") and key.endswith("_TOKEN")


def _blocked_env_keys(extra_keys: Sequence[str]) -> frozenset[str]:
    with _EXTRA_STRIP_LOCK:
        active = tuple(key for frame in _EXTRA_STRIP_STACK for key in frame)
    return frozenset(key for key in (*active, *extra_keys) if key)


@contextmanager
def scoped_extra_strip_env(keys: Sequence[str]) -> Iterator[None]:
    """Temporarily register configured token_env names for subprocess stripping."""
    cleaned = tuple(sorted({key for key in keys if key}))
    with _EXTRA_STRIP_LOCK:
        _EXTRA_STRIP_STACK.append(cleaned)
    try:
        yield
    finally:
        with _EXTRA_STRIP_LOCK:
            _EXTRA_STRIP_STACK.pop()


def strip_sensitive_env(
    source: Mapping[str, str] | None = None,
    *,
    extra_keys: Sequence[str] = (),
) -> dict[str, str]:
    """Copy process env excluding known ambient secret tokens and external diff hooks."""
    base = os.environ if source is None else source
    blocked = _blocked_env_keys(extra_keys)
    return {
        key: val for key, val in base.items() if not _is_sensitive_env_key(key, blocked)
    }


def ensure_private_dir(path: Path) -> None:
    """Create directory with 0700 mode without altering permissions of pre-existing dirs."""
    existed = path.exists()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not existed:
        os.chmod(path, 0o700)


def read_file_mode(path: Path, default: int = 0o644) -> int:
    """Return existing file permission bits via lstat, or default when absent."""
    try:
        return stat.S_IMODE(path.lstat().st_mode)
    except OSError:
        return default


def atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> None:
    """Atomically write UTF-8 text via temp file + fchmod + fsync + os.replace."""
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _enforce_file_mode(path: Path, mode: int, mask: int, label: str) -> None:
    if mask and (mode & mask):
        target = f"{label} {path}" if label else str(path)
        raise ConfigError(
            f"Insecure permissions on {target} ({oct(mode)}): expected 0600.",
            hint=f"Run: chmod 600 {path}",
        )


def read_regular_nofollow(
    path: Path,
    *,
    reject_mode_mask: int = 0,
    mode_label: str = "",
) -> tuple[str, int]:
    """Open regular file without following symlinks and return (content, perm_mode)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"Not a regular file: {path}")
        mode = stat.S_IMODE(info.st_mode)
        _enforce_file_mode(path, mode, reject_mode_mask, mode_label)
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            return handle.read(), mode
    finally:
        if fd >= 0:
            os.close(fd)


def extract_bracket_metric(bracket: str, prefix: str) -> int:
    """Parse integer metric like 'ahead 2' or 'behind 1' from porcelain header brackets."""
    for part in bracket.split(","):
        piece = part.strip()
        if piece.startswith(prefix):
            return int(piece.split()[1])
    return 0


def parse_ahead_behind(header: str) -> tuple[int, int]:
    """Extract (ahead, behind) counts from a git status -b header line."""
    if "[" not in header or "]" not in header:
        return 0, 0
    bracket = header.split("[", 1)[1].split("]", 1)[0]
    return (
        extract_bracket_metric(bracket, "ahead "),
        extract_bracket_metric(bracket, "behind "),
    )


def _apply_porcelain_code(counts: dict[str, int], code: str) -> None:
    if code == "??":
        counts["untracked"] += 1
        return
    counts["staged"] += int(code[0] != " ")
    counts["unstaged"] += int(code[1] != " ")


def parse_porcelain_counts(lines: list[str]) -> dict[str, int]:
    """Count staged, unstaged, and untracked entries from porcelain v1 lines."""
    counts = {"staged": 0, "unstaged": 0, "untracked": 0}
    for line in lines:
        if len(line) >= 2:
            _apply_porcelain_code(counts, line[:2])
    return counts


@contextmanager
def locked_cache_path(
    cache_parent: Path, lock_name: str, target_path: Path
) -> Iterator[Path]:
    """Ensure 0700 parent dir and acquire an exclusive non-symlink flock file."""
    ensure_private_dir(cache_parent)
    lock_path = cache_parent / f".{lock_name}.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield target_path
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


__all__ = [
    "MAX_WORKERS",
    "TRUTHY_ENV",
    "atomic_write_text",
    "ensure_private_dir",
    "extract_bracket_metric",
    "locked_cache_path",
    "parse_ahead_behind",
    "parse_porcelain_counts",
    "read_file_mode",
    "read_regular_nofollow",
    "scoped_extra_strip_env",
    "strip_sensitive_env",
    "validate_workers",
]
