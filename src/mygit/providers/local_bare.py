"""Local bare Git directory backup provider (REQ-028)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from mygit.config import ProviderConfig
from mygit.errors import ConfigError
from mygit.fs_safety import ensure_private_dir
from mygit.git_runner import GitRunOptions, run_git_checked
from mygit.providers.base import ProviderClient, RepoInfo

__all__ = ["LocalBareProvider"]

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _has_traversal(clean: str) -> bool:
    return (
        ".." in clean
        or "/" in clean
        or "\\" in clean
        or clean.startswith("-")
        or bool(_CTRL_RE.search(clean))
    )


def _clean_repo_name(name: str) -> str:
    clean = name.strip().strip("/").removesuffix(".git")
    if not clean or clean == "." or _has_traversal(clean):
        raise ConfigError(f"Invalid local repository name: {name!r}")
    return clean


def _check_parent_writable(parent: Path) -> None:
    if not parent.exists():
        return
    if not parent.is_dir():
        raise ConfigError(f"Local backup parent is not a directory: {parent}")
    if not os.access(parent, os.W_OK):
        raise ConfigError(f"Local backup parent is not writable: {parent}")


def _is_bare_repo_dir(path: Path) -> bool:
    return path.is_dir() and (path / "HEAD").is_file()


def _to_repo_info(path: Path) -> RepoInfo:
    stem = path.stem
    return RepoInfo(
        name=stem,
        full_path=stem,
        ssh_url=str(path),
        private=True,
    )


class LocalBareProvider(ProviderClient):
    """Filesystem provider managing bare Git backup repositories (REQ-028)."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        super().__init__(config, timeout_sec)
        if config.local_path is None:
            raise ConfigError(
                f"Local provider '{config.name}' requires local_path to be set."
            )
        self._root = config.local_path.expanduser()

    @property
    def supports_api(self) -> bool:
        """Return True so mirror audit/sync can inspect and create local bare repos."""
        return True

    def _assert_root_not_symlink(self) -> None:
        if self._root.is_symlink():
            raise ConfigError(
                f"Refusing to access local bare mirror through symlink root: {self._root}"
            )

    def _ensure_root_valid(self) -> bool:
        self._assert_root_not_symlink()
        if self._root.is_dir():
            return True
        if self._root.exists():
            raise ConfigError(f"Local backup path is not a directory: {self._root}")
        _check_parent_writable(self._root.parent)
        return False

    def _repo_dir(self, name: str) -> Path:
        clean = _clean_repo_name(name)
        return self._root / f"{clean}.git"

    def check_auth(self) -> dict[str, Any]:
        """Verify local backup path exists or its parent directory is creatable."""
        exists = self._ensure_root_valid()
        return {
            "path": str(self._root),
            "exists": exists,
            "provider": self.config.name,
        }

    def list_repos(self) -> list[RepoInfo]:
        """List bare Git repositories under local_path sorted by name."""
        self._assert_root_not_symlink()
        if not self._root.is_dir():
            return []
        entries = sorted(self._root.glob("*.git"))
        return [
            _to_repo_info(path)
            for path in entries
            if not path.is_symlink() and _is_bare_repo_dir(path)
        ]

    def get_repo(self, name: str) -> RepoInfo | None:
        """Return bare repository descriptor if HEAD file exists, else None."""
        self._assert_root_not_symlink()
        target = self._repo_dir(name)
        if target.is_symlink() or not _is_bare_repo_dir(target):
            return None
        return _to_repo_info(target)

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Create local_path if needed and initialize a bare Git repository."""
        self._assert_root_not_symlink()
        target = self._repo_dir(name)
        if target.is_symlink():
            raise ConfigError(
                f"Refusing to initialize local bare mirror through symlink target: {target}"
            )
        ensure_private_dir(self._root)
        run_git_checked(
            ["init", "--bare", "--", str(target)],
            GitRunOptions(timeout_sec=self.timeout_sec),
        )
        clean = target.stem
        return RepoInfo(
            name=clean,
            full_path=clean,
            ssh_url=str(target),
            private=private,
            description=description,
            empty=True,
        )
