"""Passive 24-hour cached PyPI update notice for interactive human TTYs only (REQ-041)."""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mygit.errors import MyGitError
from mygit.upgrade import (
    InstallInfo,
    detect_install_method,
    fetch_latest_pypi_version,
    is_newer_version,
)
from mygit.version import __version__

UPDATE_CACHE_TTL_SEC = 86400
_PASSIVE_TIMEOUT_SEC = 2
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class NoticeOptions:
    """Optional hooks for deterministic passive update notice evaluation."""

    cache_path: Path | None = None
    now: float | None = None
    fetcher: Callable[[], str] | None = None
    install_info: InstallInfo | None = None


def default_update_cache_path() -> Path:
    """Return user cache path for passive 24h PyPI version check."""
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "mygit" / "update-check.json"


def _is_env_disabled() -> bool:
    for var in ("MYGIT_NO_UPDATE_CHECK", "MYGIT_READ_ONLY", "CI"):
        val = os.environ.get(var, "").strip().lower()
        if val in _TRUTHY_ENV:
            return True
    return False


def _streams_are_tty() -> bool:
    try:
        return bool(sys.stdout.isatty() and sys.stderr.isatty())
    except ValueError:
        return False


def should_check_updates(
    *, as_json: bool, command: str, is_tty: bool | None = None
) -> bool:
    """Return True ONLY for interactive human TTY invocations without --json (REQ-041)."""
    if as_json or command == "upgrade" or _is_env_disabled():
        return False
    return is_tty if is_tty is not None else _streams_are_tty()


def _read_fresh_cache(cache_path: Path, now: float) -> str | None:
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        checked_at = float(data.get("checked_at", 0.0))
        latest = str(data.get("latest", "")).strip()
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if latest and (now - checked_at) < UPDATE_CACHE_TTL_SEC:
        return latest
    return None


def _write_cache(cache_path: Path, latest: str, now: float) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = json.dumps(
            {"checked_at": now, "latest": latest}, separators=(",", ":")
        )
        fd = os.open(str(cache_path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
    except OSError:
        return


def _resolve_latest_cached(
    cache_path: Path, now: float, fetcher: Callable[[], str]
) -> str | None:
    cached = _read_fresh_cache(cache_path, now)
    if cached is not None:
        return cached
    try:
        latest = fetcher()
    except (MyGitError, OSError, ValueError):
        return None
    _write_cache(cache_path, latest, now)
    return latest


def _default_passive_fetch() -> str:
    return fetch_latest_pypi_version(timeout_sec=_PASSIVE_TIMEOUT_SEC)


def format_update_notice(latest: str, info: InstallInfo) -> str:
    """Build a concise 1-line update notice tailored to the installation method."""
    hint = "mygit upgrade" if info.command else info.manual_hint
    return f"Update available: mygit {__version__} -> {latest} (run '{hint}')"


def _resolve_notice_inputs(
    opts: NoticeOptions,
) -> tuple[Path, float, Callable[[], str]]:
    target_cache = opts.cache_path or default_update_cache_path()
    current_time = opts.now if opts.now is not None else time.time()
    fetcher = opts.fetcher or _default_passive_fetch
    return target_cache, current_time, fetcher


def maybe_get_update_notice(options: NoticeOptions | None = None) -> str | None:
    """Return a 1-line update notice using a 24h cache, failing silently offline (REQ-041)."""
    opts = options or NoticeOptions()
    target_cache, current_time, fetcher = _resolve_notice_inputs(opts)
    latest = _resolve_latest_cached(target_cache, current_time, fetcher)
    if latest is None or not is_newer_version(__version__, latest):
        return None
    return format_update_notice(latest, opts.install_info or detect_install_method())


__all__ = [
    "UPDATE_CACHE_TTL_SEC",
    "NoticeOptions",
    "default_update_cache_path",
    "format_update_notice",
    "maybe_get_update_notice",
    "should_check_updates",
]
