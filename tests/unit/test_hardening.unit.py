"""Unit tests for v2.0 hardening: REQ-004, REQ-006, REQ-020, REQ-022..REQ-025."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.ai_views import (
    DiffSummaryOptions,
    StatusAllOptions,
    collect_diff_summary,
    collect_status_all,
)
from mygit.cli import run_cli
from mygit.config import ProviderConfig, SafetyConfig, load_config, resolve_token
from mygit.daily import UpOptions, run_up_single
from mygit.errors import AuthNetworkError, ConfigError, ExitCode
from mygit.mirror import MirrorSyncOptions, mirror_sync
from mygit.mirror_audit import MirrorStatusOptions, mirror_status
from mygit.providers import (
    GenericSSHProvider,
    GitLabProvider,
    RepoInfo,
    normalize_target_slug,
)
from mygit.providers.base import (
    HttpRequestSpec,
    HttpResponse,
    http_json_request,
    retry_delay_sec,
)
from mygit.remotes import PushOptions, push_repository
from mygit.version import __version__


def test_req_023_token_file_and_token_cmd_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-023: Precedence env -> 0600 file -> cmd, rejecting insecure 0644 files and bad cmds."""
    tok_file = tmp_path / "gh.token"
    tok_file.write_text("file_token_value\n", encoding="utf-8")
    os.chmod(tok_file, 0o600)

    cfg_file = write_secure_config(
        tmp_path / "cfg.toml",
        f"""
[providers.gh]
type = "github"
git_host = "github.com"
username = "u"
token_env = "HARDEN_TOK_ENV"
token_file = "{tok_file}"
token_cmd = ["python3", "-c", "print('cmd_token_value')"]

[providers.gl]
type = "gitlab"
git_host = "gitlab.com"
namespace = "u"

[[mirrors]]
name = "m1"
source = "gh"
targets = ["gl"]
force_push = true
rename = {{ "Old.Repo" = "new-repo" }}
""",
    )
    cfg = load_config(cfg_file)
    prov = cfg.providers["gh"]
    assert cfg.mirrors[0].force_push is True
    assert cfg.mirrors[0].rename_map() == {"Old.Repo": "new-repo"}

    # 1. env wins over file & cmd
    monkeypatch.setenv("HARDEN_TOK_ENV", "env_token_value")
    assert resolve_token(prov) == "env_token_value"

    # 2. file wins over cmd when env unset
    monkeypatch.delenv("HARDEN_TOK_ENV")
    assert resolve_token(prov) == "file_token_value"

    # 3. insecure 0644 token_file rejected with exit code 2
    os.chmod(tok_file, 0o644)
    with pytest.raises(ConfigError) as perm_exc:
        resolve_token(prov)
    assert perm_exc.value.code == ExitCode.USAGE_OR_CONFIG

    # 4. missing token_file raises AuthNetworkError (exit 4)
    missing_prov = ProviderConfig(
        name="m",
        provider_type="github",
        git_host="github.com",
        namespace="u",
        token_file=tmp_path / "absent.token",
    )
    with pytest.raises(AuthNetworkError):
        resolve_token(missing_prov)

    # 5. token_cmd resolves when no env/file set
    cmd_prov = ProviderConfig(
        name="c",
        provider_type="github",
        git_host="github.com",
        namespace="u",
        token_cmd=("python3", "-c", "print('cmd_token_value')"),
    )
    assert resolve_token(cmd_prov) == "cmd_token_value"

    # 6. token_cmd errors (missing binary, non-zero exit, timeout, empty output)
    bad_bin = ProviderConfig(
        name="b",
        provider_type="github",
        git_host="h",
        namespace="u",
        token_cmd=("nonexistent-token-binary-xyz",),
    )
    with pytest.raises(AuthNetworkError):
        resolve_token(bad_bin)

    fail_cmd = ProviderConfig(
        name="f",
        provider_type="github",
        git_host="h",
        namespace="u",
        token_cmd=("python3", "-c", "import sys; sys.exit(2)"),
    )
    with pytest.raises(AuthNetworkError):
        resolve_token(fail_cmd)

    empty_cmd = ProviderConfig(
        name="e",
        provider_type="github",
        git_host="h",
        namespace="u",
        token_cmd=("python3", "-c", "print('')"),
    )
    with pytest.raises(AuthNetworkError):
        resolve_token(empty_cmd)

    with patch(
        "mygit.tokens.subprocess.run", side_effect=subprocess.TimeoutExpired(["x"], 10)
    ):
        with pytest.raises(AuthNetworkError):
            resolve_token(cmd_prov)

    # Invalid rename mapping rejected in config
    bad_rename = write_secure_config(
        tmp_path / "bad_rename.toml",
        '[providers.a]\ntype="github"\ngit_host="g"\nnamespace="u"\n'
        '[providers.b]\ntype="gitlab"\ngit_host="l"\nnamespace="u"\n'
        '[[mirrors]]\nname="m"\nsource="a"\ntargets=["b"]\nrename="bad"\n',
    )
    with pytest.raises(ConfigError):
        load_config(bad_rename)


def test_req_024_http_backoff_gitlab_namespace_and_slug_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-024: Retries 429/503 with Retry-After cap, direct GitLab namespace lookup, and slug rules."""
    assert retry_delay_sec({"retry-after": "2"}, 0) == 2.0
    assert retry_delay_sec({"retry-after": "999"}, 0) == 10.0
    assert retry_delay_sec({"retry-after": "not-a-number"}, 1) == 1.0

    delays: list[float] = []
    responses = [
        HttpResponse(429, {"retry-after": "1.5"}, "rate limited"),
        HttpResponse(503, {}, "unavailable"),
        HttpResponse(200, {}, '{"ok":true}'),
    ]
    with patch("mygit.providers.base._single_http_call", side_effect=responses):
        resp = http_json_request(
            HttpRequestSpec(method="GET", url="https://api.example/x", headers={}),
            max_attempts=3,
            sleeper=delays.append,
        )
    assert resp.status == 200
    assert delays == [1.5, 1.0]

    # Direct GitLab namespace lookup avoids search pagination
    gl = GitLabProvider(
        ProviderConfig(
            name="gl",
            provider_type="gitlab",
            git_host="git.local",
            namespace="org/sub",
            token_env="T_GL",
        )
    )
    monkeypatch.setenv("T_GL", "tok123456")
    with patch.object(
        gl,
        "_raw_request",
        return_value=(
            HttpResponse(200, {}, '{"id": 99, "full_path": "org/sub"}'),
            "tok123456",
        ),
    ) as raw_mock:
        assert gl._resolve_namespace_id() == 99
        assert "/namespaces/org%2Fsub" in raw_mock.call_args[0][1]

    # Slug normalization & rename map
    assert normalize_target_slug(".Legacy.git", "gitlab") == "Legacy"
    assert normalize_target_slug("-bad@name.atom", "gitlab") == "bad-name"
    assert normalize_target_slug("...", "gitlab") == "repo"
    assert normalize_target_slug(".dotfiles", "github") == ".dotfiles"
    assert (
        normalize_target_slug(".Legacy.git", "gitlab", {".Legacy.git": "custom-slug"})
        == "custom-slug"
    )


class _HardenStubClient(GenericSSHProvider):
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


def test_req_022_mirror_safe_fast_forward_diverged_and_force_guard(
    tmp_path: Path,
) -> None:
    """REQ-022, REQ-024: Safe fast-forward reports DIVERGED; --force enforces protected guard."""
    src_bare = init_bare_repo(tmp_path / "src.git")
    src_work = init_local_repo(tmp_path / "src-work", origin=src_bare)

    dst_bare = init_bare_repo(tmp_path / "dst.git")
    dst_work = init_local_repo(tmp_path / "dst-work", origin=dst_bare)
    (dst_work / "gitlab_only.txt").write_text("diverged\n", encoding="utf-8")
    git(dst_work, "add", "gitlab_only.txt")
    git(dst_work, "commit", "-m", "diverged commit on target")
    git(dst_work, "push", "origin", "main")
    dst_sha_before = git(dst_bare, "rev-parse", "refs/heads/main")
    src_sha = git(src_work, "rev-parse", "HEAD")

    cfg_file = write_secure_config(
        tmp_path / "div.toml",
        """
[defaults]
workers = 1

[safety]
protected_branches = ["main"]

[providers.gh]
type = "github"
git_host = "github.com"
namespace = "u"

[providers.gl]
type = "gitlab"
git_host = "gitlab.com"
namespace = "u"

[[mirrors]]
name = "gh-gl"
source = "gh"
targets = ["gl"]
create_missing = false
rename = { "Source.App" = "source-app" }
""",
    )
    cfg = load_config(cfg_file)
    src_map = {
        "Source.App": RepoInfo("Source.App", "u/Source.App", str(src_bare), True)
    }
    dst_map = {
        "source-app": RepoInfo("source-app", "u/source-app", str(dst_bare), True)
    }

    def _factory(prov: ProviderConfig, _t: int) -> Any:
        return _HardenStubClient(prov, src_map if prov.name == "gh" else dst_map)

    # Audit uses rename map to match target_repo == source-app
    st = mirror_status(cfg, MirrorStatusOptions(), client_factory=_factory)
    entry = st["pipelines"][0]["entries"][0]
    assert entry["target_repo"] == "source-app"
    assert entry["status"] == "OUT_OF_DATE"

    # 1. Default safe push detects DIVERGED (exit 5) without overwriting target
    safe_res = mirror_sync(cfg, MirrorSyncOptions(), client_factory=_factory)
    assert safe_res["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert safe_res["summary"]["diverged"] == 1
    assert safe_res["results"][0]["status"] == "DIVERGED"
    assert git(dst_bare, "rev-parse", "refs/heads/main") == dst_sha_before

    # 2. --force without --allow-protected blocked on protected 'main' (exit 6)
    blocked = mirror_sync(
        cfg,
        MirrorSyncOptions(force=True, allow_protected=False),
        client_factory=_factory,
    )
    assert blocked["exit_code"] == int(ExitCode.GUARDRAIL_BLOCKED)
    assert git(dst_bare, "rev-parse", "refs/heads/main") == dst_sha_before

    # 3. --force --allow-protected overwrites cleanly (exit 0)
    forced = mirror_sync(
        cfg,
        MirrorSyncOptions(force=True, allow_protected=True),
        client_factory=_factory,
    )
    assert forced["exit_code"] == int(ExitCode.OK)
    assert git(dst_bare, "rev-parse", "refs/heads/main") == src_sha


def test_req_004_req_006_head_only_push_all_branches_and_staged_up(
    tmp_path: Path,
) -> None:
    """REQ-004, REQ-006: Default push sends HEAD only (-u if new); up --staged ignores untracked."""
    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "repo", origin=bare)

    # Create unpushed local WIP branch while staying on main
    git(repo, "branch", "wip/local-only")
    (repo / "staged.txt").write_text("clean staged\n", encoding="utf-8")
    (repo / ".env").write_text("UNTRACKED_SECRET=1\n", encoding="utf-8")

    # --staged with nothing staged skips cleanly even with untracked .env present
    safety = SafetyConfig()
    assert (
        run_up_single(repo, safety, UpOptions(staged=True))["status"] == "skipped_clean"
    )

    # Stage only staged.txt -> up --staged succeeds without touching untracked .env or wip branch
    git(repo, "add", "staged.txt")
    res = run_up_single(repo, safety, UpOptions(message="feat: staged", staged=True))
    assert res["status"] == "ok"
    assert (repo / ".env").exists()
    assert "wip/local-only" not in git(bare, "show-ref")

    # Switch to new branch without upstream -> default push sets upstream (-u) for HEAD only
    git(repo, "checkout", "wip/local-only")
    push_head = push_repository(repo, PushOptions(state_dir=tmp_path / "st"))
    assert push_head["succeeded"] == 1
    assert "refs/heads/wip/local-only" in git(bare, "show-ref")

    # --all-branches pushes another unpushed branch too
    git(repo, "branch", "extra-branch")
    push_all = push_repository(
        repo, PushOptions(all_branches=True, state_dir=tmp_path / "st")
    )
    assert push_all["succeeded"] == 1
    assert "refs/heads/extra-branch" in git(bare, "show-ref")


def test_req_020_req_025_untracked_diff_summary_and_status_all(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-020, REQ-025: diff-summary includes untracked files and status-all scans read-only."""
    workspace = tmp_path / "ws"
    bare = init_bare_repo(tmp_path / "b1.git")
    r_clean = init_local_repo(workspace / "alpha-clean", origin=bare)
    r_dirty = init_local_repo(workspace / "beta-dirty")
    (workspace / "notes-non-git").mkdir(parents=True)

    # Untracked text file, untracked lockfile, and untracked binary
    (r_dirty / "brand_new.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    (r_dirty / "Cargo.lock").write_text("lock\n", encoding="utf-8")
    (r_dirty / "blob.bin").write_bytes(b"\x00\x01\x02")

    diff_data = collect_diff_summary(r_dirty, DiffSummaryOptions(max_bytes=4096))
    assert diff_data["untracked_total"] == 1
    assert diff_data["skipped_lockfiles"] == 1
    assert diff_data["skipped_binary"] == 1
    assert diff_data["files"][0]["path"] == "brand_new.py"
    assert diff_data["files"][0]["untracked"] is True
    assert diff_data["files"][0]["ins"] == 2

    # Make alpha-clean 1 commit ahead of origin; make beta-dirty have staged+unstaged+untracked
    (r_clean / "ahead.txt").write_text("ahead\n", encoding="utf-8")
    git(r_clean, "add", "ahead.txt")
    git(r_clean, "commit", "-m", "ahead commit")

    (r_dirty / "README.md").write_text("modified\n", encoding="utf-8")
    (r_dirty / "staged_new.txt").write_text("staged\n", encoding="utf-8")
    git(r_dirty, "add", "staged_new.txt")

    # status-all across workspace
    assert r_clean.is_dir()
    all_st = collect_status_all(workspace, StatusAllOptions(only_dirty=False))
    assert all_st["total_repos"] == 2
    assert all_st["dirty_repos"] == 1
    assert all_st["skipped_non_git"] == 1
    assert all_st["repos"][0]["ahead"] == 1
    assert all_st["repos"][1]["counts"]["staged"] == 1
    assert all_st["repos"][1]["counts"]["unstaged"] == 1

    dirty_only = collect_status_all(workspace, StatusAllOptions(only_dirty=True))
    assert [r["repo"] for r in dirty_only["repos"]] == ["beta-dirty"]

    clipped = collect_status_all(workspace, StatusAllOptions(max_bytes=140))
    assert clipped["truncated"] is True

    # CLI execution + validation errors
    assert run_cli(["status-all", "--only-dirty", "--json"], cwd=workspace) == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["data"]["dirty_repos"] == 1

    with pytest.raises(ConfigError):
        collect_status_all(tmp_path / "missing-dir", StatusAllOptions())
    with pytest.raises(ConfigError):
        collect_status_all(workspace, StatusAllOptions(max_bytes=32))


def test_root_mygit_launcher_executes_cli() -> None:
    """Root ./mygit executable launcher runs the CLI directly from checkout."""
    launcher = Path(__file__).resolve().parents[2] / "mygit"
    assert launcher.is_file()
    res = subprocess.run(
        [str(launcher), "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert res.returncode == 0
    assert __version__ in res.stdout
