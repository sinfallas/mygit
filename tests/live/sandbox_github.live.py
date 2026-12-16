"""Opt-in live smoke tests against disposable sandbox repo sinfallas/mygit-sandbox.

Run manually with:
    MYGIT_LIVE_TEST=1 make qa-live-smoke
Optional authenticated GitHub API check:
    MYGIT_LIVE_TEST=1 MYGIT_GITHUB_TOKEN=... make qa-live-smoke
Never runs in offline Docker QA (qa-unit / qa-integration).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from helpers import git, init_bare_repo, write_secure_config

from mygit.config import ProviderConfig, load_config
from mygit.errors import ExitCode
from mygit.git_runner import ls_remote_refs
from mygit.mirror import MirrorSyncOptions, mirror_sync
from mygit.providers import GenericSSHProvider, GitHubProvider, RepoInfo
from mygit.providers.base import HttpRequestSpec, ensure_http_ok, http_json_request

SANDBOX_OWNER = os.environ.get("MYGIT_SANDBOX_OWNER", "sinfallas")
SANDBOX_REPO = os.environ.get("MYGIT_SANDBOX_REPO", "mygit-sandbox")


class _LiveMirrorStub(GenericSSHProvider):
    def __init__(self, cfg: ProviderConfig, repos: dict[str, RepoInfo]) -> None:
        super().__init__(cfg)
        self._repos = repos

    @property
    def supports_api(self) -> bool:
        return True

    def list_repos(self) -> list[RepoInfo]:
        return list(self._repos.values())

    def get_repo(self, name: str) -> RepoInfo | None:
        return self._repos.get(name)


def _verify_github_api_metadata() -> str:
    if os.environ.get("MYGIT_GITHUB_TOKEN"):
        cfg = ProviderConfig(
            name="github-sandbox",
            provider_type="github",
            base_url="https://api.github.com",
            git_host="github.com",
            namespace=SANDBOX_OWNER,
            token_env="MYGIT_GITHUB_TOKEN",
        )
        client = GitHubProvider(cfg, timeout_sec=20)
        assert client.check_auth()["login"]
        repo = client.get_repo(SANDBOX_REPO)
        assert repo is not None
        assert repo.name == SANDBOX_REPO
        return f"https://github.com/{SANDBOX_OWNER}/{SANDBOX_REPO}.git"

    resp = http_json_request(
        HttpRequestSpec(
            method="GET",
            url=f"https://api.github.com/repos/{SANDBOX_OWNER}/{SANDBOX_REPO}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "mygit/2"},
            timeout_sec=20,
        )
    )
    payload = ensure_http_ok(resp, provider_name="github-sandbox")
    assert payload["full_name"] == f"{SANDBOX_OWNER}/{SANDBOX_REPO}"
    return str(payload["clone_url"])


@pytest.mark.live
def test_live_github_sandbox_readonly_and_mirror_smoke(tmp_path: Path) -> None:
    """Verify real GitHub REST API, ls-remote, and mirror_sync against sinfallas/mygit-sandbox."""
    assert os.environ.get("MYGIT_LIVE_TEST") == "1", (
        "Set MYGIT_LIVE_TEST=1 to run live sandbox smoke tests."
    )
    clone_url = _verify_github_api_metadata()
    live_refs = ls_remote_refs(clone_url, timeout_sec=30)
    assert "refs/heads/main" in live_refs
    live_main_sha = live_refs["refs/heads/main"]

    target_bare = init_bare_repo(tmp_path / "sandbox-mirror.git")
    cfg_file = write_secure_config(
        tmp_path / "live.toml",
        """
[defaults]
workers = 1

[providers.gh]
type = "github"
git_host = "github.com"
namespace = "sinfallas"

[providers.local_mirror]
type = "gitlab"
git_host = "local.mirror"
namespace = "sinfallas"

[[mirrors]]
name = "live-sandbox"
source = "gh"
targets = ["local_mirror"]
create_missing = false
""",
    )
    cfg = load_config(cfg_file)
    src_map = {
        SANDBOX_REPO: RepoInfo(
            SANDBOX_REPO, f"{SANDBOX_OWNER}/{SANDBOX_REPO}", clone_url, False
        )
    }
    dst_map = {
        SANDBOX_REPO: RepoInfo(
            SANDBOX_REPO, f"sinfallas/{SANDBOX_REPO}", str(target_bare), False
        )
    }

    def _factory(prov: ProviderConfig, _t: int) -> Any:
        return _LiveMirrorStub(prov, src_map if prov.name == "gh" else dst_map)

    # 1. Real isolated bare clone from live GitHub -> local bare mirror target
    first = mirror_sync(cfg, MirrorSyncOptions(), client_factory=_factory)
    assert first["exit_code"] == int(ExitCode.OK)
    assert git(target_bare, "rev-parse", "refs/heads/main") == live_main_sha

    # 2. Idempotent re-sync succeeds cleanly
    second = mirror_sync(cfg, MirrorSyncOptions(), client_factory=_factory)
    assert second["exit_code"] == int(ExitCode.OK)

    # 3. Diverged target is detected safely without overwriting history
    work = tmp_path / "diverged-work"
    git(tmp_path, "clone", str(target_bare), str(work))
    git(work, "config", "user.name", "Sandbox Tester")
    git(work, "config", "user.email", "sandbox@example.test")
    (work / "local_only.txt").write_text("diverged\n", encoding="utf-8")
    git(work, "add", "local_only.txt")
    git(work, "commit", "-m", "diverge mirror target")
    git(work, "push", "origin", "main")
    diverged = mirror_sync(cfg, MirrorSyncOptions(), client_factory=_factory)
    assert diverged["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert diverged["summary"]["diverged"] == 1
