"""Reusable helpers for local Git repositories and 0600 config fixtures."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def git(cwd: Path, *args: str) -> str:
    """Run git in a temporary test repository."""
    res = subprocess.run(
        ["git", "-c", "pack.threads=1", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def init_bare_repo(path: Path) -> Path:
    """Create a local bare Git repository."""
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
    """Create a local Git working repository configured with a test identity."""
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
    """Write a config.toml file with strict 0600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)
    return path
