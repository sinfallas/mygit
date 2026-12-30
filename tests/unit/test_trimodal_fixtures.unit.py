"""Trimodal (Virgin/Nominal/Degraded) invariant tests for core read-only views (L13)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fixtures.trimodal_fixtures import build_trimodal_repos

from mygit.context import ContextOptions, collect_repo_context
from mygit.errors import MyGitError
from mygit.status_views import StatusAllOptions, collect_status_all


def test_l13_trimodal_status_all_and_context(tmp_path: Path) -> None:
    """L13: Virgin, Nominal, and Degraded repositories produce honest states."""
    repos = build_trimodal_repos(tmp_path)
    summary = collect_status_all(tmp_path, StatusAllOptions(workers=2, max_bytes=8192))
    by_name = {row["repo"]: row for row in summary["repos"]}

    assert by_name[repos.virgin.name]["branch"] == "main"
    assert by_name[repos.virgin.name]["dirty"] is False

    assert by_name[repos.nominal.name]["branch"] == "main"
    assert by_name[repos.nominal.name]["dirty"] is False

    assert by_name[repos.degraded.name]["dirty"] is True
    assert "error" in by_name[repos.degraded.name]

    virgin_ctx = collect_repo_context(repos.virgin, ContextOptions())
    assert virgin_ctx["branch"] == "main"
    assert virgin_ctx["head"] == ""
    assert virgin_ctx["dirty"] is False

    nom_ctx = collect_repo_context(repos.nominal, ContextOptions())
    assert nom_ctx["branch"] == "main"
    assert nom_ctx["dirty"] is False

    with pytest.raises(MyGitError):
        collect_repo_context(repos.degraded, ContextOptions())
