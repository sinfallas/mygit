"""Exclusión mutua segura por ámbito mediante fcntl.flock (REQ-003)."""

from __future__ import annotations

import fcntl
import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from mygit.errors import LockError


def resolve_lock_dir(custom_dir: Path | None = None) -> Path:
    """Resuelve el directorio de bloqueos con permisos 0700 (REQ-003)."""
    if custom_dir is not None:
        base = custom_dir.expanduser()
    else:
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        if xdg_runtime and Path(xdg_runtime).is_dir():
            base = Path(xdg_runtime) / "mygit"
        else:
            base = Path.home() / ".cache" / "mygit" / "locks"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(base, 0o700)
    return base


def _lock_filename(scope: str) -> str:
    digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:16]
    return f"mygit-{digest}.lock"


@contextmanager
def acquire_lock(scope: str, lock_dir: Path | None = None) -> Iterator[Path]:
    """Adquiere un bloqueo no bloqueante flock para el ámbito indicado (REQ-003)."""
    directory = resolve_lock_dir(lock_dir)
    lock_path = directory / _lock_filename(scope)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockError(
                f"Otra instancia de mygit ya está ejecutándose sobre '{scope}'.",
                hint="Espera a que finalice la instancia activa antes de reintentar.",
            ) from exc
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        yield lock_path
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
