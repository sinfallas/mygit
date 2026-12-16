"""Opt-in live smoke tests against disposable sandbox repo sinfallas/mygit-sandbox.

Run manually with:
    MYGIT_LIVE_TEST=1 MYGIT_GITHUB_TOKEN=... make qa-live-smoke
Never runs in offline Docker QA (qa-unit / qa-integration).
"""

from __future__ import annotations

import os

import pytest

from mygit.config import ProviderConfig
from mygit.git_runner import ls_remote_refs
from mygit.providers.github import GitHubProvider

SANDBOX_OWNER = os.environ.get("MYGIT_SANDBOX_OWNER", "sinfallas")
SANDBOX_REPO = os.environ.get("MYGIT_SANDBOX_REPO", "mygit-sandbox")


@pytest.mark.live
def test_live_github_sandbox_readonly_smoke() -> None:
    """Verify real GitHub REST API + SSH/ls-remote against sinfallas/mygit-sandbox."""
    assert os.environ.get("MYGIT_LIVE_TEST") == "1", (
        "Set MYGIT_LIVE_TEST=1 and MYGIT_GITHUB_TOKEN to run live sandbox smoke tests."
    )
    cfg = ProviderConfig(
        name="github-sandbox",
        provider_type="github",
        base_url="https://api.github.com",
        git_host="github.com",
        namespace=SANDBOX_OWNER,
        token_env="MYGIT_GITHUB_TOKEN",
    )
    client = GitHubProvider(cfg, timeout_sec=20)
    auth = client.check_auth()
    assert auth["login"]

    repo = client.get_repo(SANDBOX_REPO)
    assert repo is not None
    assert repo.name == SANDBOX_REPO

    refs = ls_remote_refs(repo.ssh_url, timeout_sec=30)
    assert any(ref.startswith("refs/heads/") for ref in refs)
