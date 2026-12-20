"""Trimodal ground-truth repository fixtures: Virgin, Nominal, and Degraded (L13)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from helpers import git, init_local_repo


@dataclass(frozen=True)
class TrimodalRepos:
    """Container holding Virgin, Nominal, and Degraded Git repositories."""

    virgin: Path
    nominal: Path
    degraded: Path


def build_trimodal_repos(tmp_path: Path) -> TrimodalRepos:
    """Create Virgin (empty unborn HEAD), Nominal (clean commit), and Degraded (dirty/corrupt index)."""
    virgin = tmp_path / "01-virgin"
    virgin.mkdir()
    git(virgin, "init", "-b", "main")

    nominal = init_local_repo(tmp_path / "02-nominal")

    degraded = init_local_repo(tmp_path / "03-degraded")
    (degraded / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    (degraded / ".git" / "index").write_bytes(b"corrupt-index-bytes")
    return TrimodalRepos(virgin=virgin, nominal=nominal, degraded=degraded)
