"""Helpers reutilizables con repositorios Git locales reales y configs 0600."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def git(cwd: Path, *args: str) -> str:
    """Ejecuta git en un repositorio temporal de prueba."""
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def init_bare_repo(path: Path) -> Path:
    """Crea un repositorio Git bare local."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "--bare", "-b", "main")
    return path


def init_local_repo(
    path: Path,
    *,
    branch: str = "main",
    with_commit: bool = True,
    origin: Path | None = None,
) -> Path:
    """Crea un repositorio Git de trabajo local configurado con identidad de prueba."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", branch)
    git(path, "config", "user.name", "Tester")
    git(path, "config", "user.email", "tester@example.com")
    git(path, "config", "commit.gpgsign", "false")
    if origin is not None:
        git(path, "remote", "add", "origin", str(origin))
    if with_commit:
        (path / "README.md").write_text("# demo\n", encoding="utf-8")
        git(path, "add", "README.md")
        git(path, "commit", "-m", "initial commit")
        if origin is not None:
            git(path, "push", "-u", "origin", branch)
    return path


def write_secure_config(path: Path, content: str) -> Path:
    """Escribe un archivo config.toml con permisos estrictos 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)
    return path
