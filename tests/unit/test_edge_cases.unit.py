"""Edge-case unit tests ensuring >= 95% branch coverage (REQ-001..REQ-021)."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.cli import main, run_cli
from mygit.config import AppConfig, ProviderConfig, SafetyConfig, load_config
from mygit.context import (
    _find_git_locks,
    _list_worktree_paths,
    _parse_ahead_behind,
    _parse_porcelain_counts,
    _stash_count,
    _trim_to_budget,
)
from mygit.daily import (
    UpOptions,
    reset_revision,
    run_batch_subdirs,
    run_refresh_single,
    run_unlock_single,
    run_up_single,
    wt_add,
    wt_clean,
    wt_create,
    wt_list,
    wt_rm,
)
from mygit.doctor import _check_git, probe_ssh, run_doctor
from mygit.errors import AuthNetworkError, ConfigError, ExitCode, MyGitError
from mygit.git_runner import GitResult, GitRunOptions, build_git_env, is_interactive
from mygit.http_client import (
    HttpRequestSpec,
    HttpResponse,
    _make_connection,
    ensure_http_ok,
    http_json_request,
)
from mygit.mirror import MirrorSyncOptions, mirror_sync
from mygit.mirror_audit import MirrorStatusOptions, mirror_status, select_pipelines
from mygit.providers import (
    GitLabProvider,
    RepoInfo,
    create_provider_client,
)
from mygit.providers.generic_ssh import GenericSSHProvider
from mygit.remotes import (
    PushOptions,
    RemoteSyncOptions,
    _load_failed_remotes,
    push_repository,
    sync_local_remotes,
)
from mygit.reporting import style, use_color
from mygit.safety import _scan_file_content, scan_working_tree


def test_req_014_req_015_cli_full_subcommand_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """REQ-014, REQ-015, REQ-017, REQ-018: Full CLI subcommands and error paths."""
    with patch("sys.argv", ["mygit"]):
        with pytest.raises(SystemExit) as sys_exc:
            main()
        assert sys_exc.value.code == 0
    capsys.readouterr()

    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "repo", origin=bare)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-m", "second")

    assert (
        run_cli(["wt", "create", "feat/cli-wt", "--base", "main", "--json"], cwd=repo)
        == 0
    )
    wt_created = json.loads(capsys.readouterr().out)["data"]["path"]
    assert run_cli(["wt", "clean", "--merged", "--dry-run", "--json"], cwd=repo) == 0
    capsys.readouterr()
    assert run_cli(["wt", "rm", wt_created, "--json"], cwd=repo) == 0
    capsys.readouterr()

    git(repo, "branch", "b2")
    wt2 = tmp_path / "wt-b2"
    assert run_cli(["wt", "add", str(wt2), "b2", "--json"], cwd=repo) == 0
    capsys.readouterr()
    assert run_cli(["wt-rm", str(wt2), "--json"], cwd=repo) == 0
    capsys.readouterr()

    assert run_cli(["wt", "--json"], cwd=repo) == 2
    assert run_cli(["remotes", "--json"], cwd=repo) == 2
    assert run_cli(["mirror", "--json"], cwd=repo) == 2
    capsys.readouterr()

    assert run_cli(["reset-soft", "--json"], cwd=repo) == 0
    capsys.readouterr()
    git(repo, "commit", "-m", "second again")
    assert run_cli(["reset-hard", "--json"], cwd=repo) == int(
        ExitCode.GUARDRAIL_BLOCKED
    )
    capsys.readouterr()
    assert run_cli(["reset-hard", "--yes", "--json"], cwd=repo) == 0
    capsys.readouterr()

    monkeypatch.setenv("MYGIT_READ_ONLY", "1")
    assert run_cli(["push", "--json"], cwd=repo) == int(ExitCode.GUARDRAIL_BLOCKED)
    capsys.readouterr()
    monkeypatch.delenv("MYGIT_READ_ONLY")

    empty_cfg = write_secure_config(
        tmp_path / "empty.toml", "[defaults]\nworkers = 1\n"
    )
    assert run_cli(["mirror", "status", "--config", str(empty_cfg), "--json"]) == 2
    assert run_cli(["mirror", "sync", "--config", str(empty_cfg), "--json"]) == 2
    capsys.readouterr()


def test_req_016_context_and_reporting_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-014, REQ-016: Context edge cases (behind, stashes, truncation) and reporting."""
    assert _parse_ahead_behind("## main...origin/main [ahead 3, behind 2]") == (3, 2)
    counts = _parse_porcelain_counts(["M  a.py", " M b.py", "MM c.py", "?? d.py", "x"])
    assert counts == {"staged": 2, "unstaged": 2, "untracked": 1}

    big_payload = {
        "repo": "/workspace/sample-repo",
        "branch": "main",
        "worktrees": [f"/very/long/path/{i}" for i in range(20)],
        "git_locks": [f".git/lock-{i}.lock" for i in range(20)],
        "remotes": {f"rem-{i}": f"git@host:ns/repo-{i}.git" for i in range(20)},
        "recent": [f"abc1234|2026-12-16|dev|commit {i}" for i in range(10)],
        "truncated": False,
    }
    med_trimmed = _trim_to_budget(big_payload, limit=640)
    assert med_trimmed["truncated"] is True
    assert len(med_trimmed["worktrees"]) == 5
    assert len(med_trimmed["recent"]) == 3
    assert len(json.dumps(med_trimmed, separators=(",", ":")).encode("utf-8")) <= 640

    tight_trimmed = _trim_to_budget(big_payload, limit=120)
    assert tight_trimmed["truncated"] is True
    assert len(json.dumps(tight_trimmed, separators=(",", ":")).encode("utf-8")) <= 120

    not_git = tmp_path / "plain"
    not_git.mkdir()
    assert _find_git_locks(not_git) == []
    assert _list_worktree_paths(not_git) == []
    assert _stash_count(not_git) == 0

    monkeypatch.delenv("NO_COLOR", raising=False)
    fake_tty = MagicMock()
    fake_tty.isatty.return_value = True
    assert use_color(fake_tty) is True
    fake_closed = MagicMock()
    fake_closed.isatty.side_effect = ValueError("closed")
    assert use_color(fake_closed) is False
    assert style("txt", "unknown", color=True) == "txt"

    with patch("sys.stdin", fake_closed):
        assert is_interactive() is False
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    env = build_git_env(GitRunOptions(non_interactive=True))
    assert env["GIT_SSH_COMMAND"] == "ssh -o BatchMode=yes"
    assert str(MyGitError("hello")) == "hello"


def test_req_004_req_005_req_018_daily_and_safety_edges(tmp_path: Path) -> None:
    """REQ-004, REQ-005, REQ-017, REQ-018: Invalid paths, rename, existing branch wt, batch error."""
    plain = tmp_path / "not-git"
    plain.mkdir()
    safety = SafetyConfig()
    for fn in (
        lambda: run_up_single(plain, safety, UpOptions()),
        lambda: run_refresh_single(plain),
        lambda: run_unlock_single(plain),
        lambda: wt_list(plain),
        lambda: wt_add(plain, tmp_path / "x", "main"),
        lambda: wt_create(plain, "feat"),
        lambda: wt_rm(plain, tmp_path / "x"),
        lambda: wt_clean(plain),
        lambda: reset_revision(plain, hard=False),
        lambda: push_repository(plain, PushOptions()),
        lambda: sync_local_remotes(
            plain, AppConfig(config_path=plain), RemoteSyncOptions()
        ),
    ):
        with pytest.raises(ConfigError):
            fn()

    repo = init_local_repo(tmp_path / "r1")
    git(repo, "branch", "existing-br")
    created = wt_create(repo, "existing-br", path=str(tmp_path / "r1-existing"))
    assert created["created_branch"] is False

    git(repo, "mv", "README.md", "DOC.md")
    assert scan_working_tree(repo, SafetyConfig(block_secret_files=False)) == []
    assert _scan_file_content(tmp_path / "nonexistent-file") == "unreadable_file"

    parent = tmp_path / "batch"
    child = init_local_repo(parent / "c1")
    (child / ".env").write_text("K=V\n", encoding="utf-8")
    res = run_batch_subdirs(parent, lambda r: run_up_single(r, safety, UpOptions()))
    assert res["failed"] == 1
    assert res["entries"][0]["exit_code"] == int(ExitCode.GUARDRAIL_BLOCKED)


def test_req_006_req_007_req_013_remotes_and_doctor_edges(tmp_path: Path) -> None:
    """REQ-006, REQ-007, REQ-013: Corrupt push state, alt default remote, tag fail, doctor FAIL."""
    bad_state = tmp_path / "corrupt.json"
    bad_state.write_text("{not-json", encoding="utf-8")
    assert _load_failed_remotes(bad_state) == []

    bare = init_bare_repo(tmp_path / "alt.git")
    repo = init_local_repo(tmp_path / "alt-work")
    git(repo, "remote", "add", "alt", str(bare))
    res = push_repository(repo, PushOptions(state_dir=tmp_path / "st"))
    assert res["succeeded"] == 1
    assert res["results"][0]["remote"] == "alt"

    with patch(
        "mygit.remotes._run_git_push_step",
        side_effect=[(True, 5, ""), (False, 3, "tag rejected")],
    ):
        tag_fail = push_repository(
            repo, PushOptions(tags=True, state_dir=tmp_path / "st")
        )
        assert tag_fail["failed"] == 1

    cfg_file = write_secure_config(
        tmp_path / "rem.toml",
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nusername = "u"\n',
    )
    cfg = load_config(cfg_file)
    with pytest.raises(ConfigError):
        sync_local_remotes(repo, cfg, RemoteSyncOptions(providers=("nope",)))
    git(repo, "remote", "add", "gh", "git@github.com:other/alt-work.git")
    upd = sync_local_remotes(repo, cfg, RemoteSyncOptions(force=True, dry_run=True))
    assert upd["actions"][0]["status"] == "would_update"

    with patch("mygit.doctor.run_git", side_effect=MyGitError("no git")):
        assert _check_git()["status"] == "FAIL"
    with patch("mygit.doctor.run_git", return_value=GitResult(1, "", "err", 1)):
        assert _check_git()["status"] == "FAIL"

    prov = ProviderConfig(
        name="gh",
        provider_type="github",
        git_host="github.com",
        namespace="u",
        token_env="MISSING_TOK",
    )
    with patch("mygit.doctor.shutil.which", return_value="/usr/bin/ssh"):
        with patch(
            "mygit.doctor.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["ssh"], 1),
        ):
            assert probe_ssh(prov)["status"] == "FAIL"
        with patch(
            "mygit.doctor.subprocess.run",
            return_value=subprocess.CompletedProcess(
                ["ssh"], 255, "", "Permission denied"
            ),
        ):
            assert probe_ssh(prov)["status"] == "FAIL"

    bad_cfg = tmp_path / "badperm.toml"
    bad_cfg.write_text("[defaults]\nworkers = 1\n", encoding="utf-8")
    os.chmod(bad_cfg, 0o644)
    doc_bad = run_doctor(bad_cfg)
    assert doc_bad["exit_code"] == int(ExitCode.AUTH_OR_NETWORK)

    good_cfg = write_secure_config(
        tmp_path / "good.toml",
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nusername = "u"\ntoken_env = "NO_SUCH_TOK"\n',
    )
    doc_fail_api = run_doctor(
        good_cfg,
        ssh_probe=lambda p: {
            "component": f"ssh:{p.name}",
            "status": "PASS",
            "detail": "ok",
        },
    )
    assert any(
        c["component"] == "api:gh" and c["status"] == "FAIL"
        for c in doc_fail_api["checks"]
    )

    fake_client = MagicMock()
    fake_client.supports_api = True
    fake_client.check_auth.return_value = {"login": "u"}
    doc_pass_api = run_doctor(
        good_cfg,
        client_factory=lambda p, t: fake_client,
        ssh_probe=lambda p: {
            "component": f"ssh:{p.name}",
            "status": "PASS",
            "detail": "ok",
        },
    )
    assert doc_pass_api["exit_code"] == int(ExitCode.OK)


class _MirrorStubClient(GenericSSHProvider):
    def __init__(self, c: ProviderConfig, m: dict[str, RepoInfo]) -> None:
        super().__init__(c)
        self._m = m

    @property
    def supports_api(self) -> bool:
        return True

    def list_repos(self) -> list[RepoInfo]:
        return list(self._m.values())

    def get_repo(self, name: str) -> RepoInfo | None:
        return self._m.get(name)


def test_req_008_providers_http_and_tls_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-008: HTTP errors, TLS verified/unverified connections, and GitLab namespace None."""
    with pytest.raises(ConfigError):
        create_provider_client(
            ProviderConfig(
                name="x", provider_type="unknown", git_host="h", namespace="u"
            )
        )

    https_spec = HttpRequestSpec(
        method="GET", url="https://example.com/a", headers={}, verify_tls=True
    )
    fake_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]
    with patch("mygit.http_client.socket.getaddrinfo", return_value=fake_dns):
        conn_v = _make_connection(urlsplit(https_spec.url), https_spec)
        assert isinstance(conn_v, http.client.HTTPSConnection)
        conn_v.close()
        https_nv = HttpRequestSpec(
            method="GET", url="https://example.com/a", headers={}, verify_tls=False
        )
        conn_nv = _make_connection(urlsplit(https_nv.url), https_nv)
        assert isinstance(conn_nv, http.client.HTTPSConnection)
        conn_nv.close()

    with pytest.raises(AuthNetworkError):
        http_json_request(
            HttpRequestSpec(method="GET", url="http://example.com/a", headers={})
        )
    with patch("mygit.http_client._make_connection") as mk:
        mk.return_value.request.side_effect = OSError("conn refused secret1234")
        with pytest.raises(AuthNetworkError) as net_exc:
            http_json_request(
                HttpRequestSpec(
                    method="GET",
                    url="https://example.com/a",
                    headers={},
                    secrets=("secret1234",),
                )
            )
        assert "secret1234" not in net_exc.value.message

    assert ensure_http_ok(HttpResponse(200, {}, ""), provider_name="p") == {}
    with pytest.raises(AuthNetworkError):
        ensure_http_ok(HttpResponse(200, {}, "{bad-json"), provider_name="p")

    gl_prov = GitLabProvider(
        ProviderConfig(
            name="gl",
            provider_type="gitlab",
            git_host="gl",
            namespace="other",
            token_env="T",
        )
    )
    monkeypatch.setenv("T", "tok123456")
    with patch.object(
        gl_prov, "_raw_request", return_value=(HttpResponse(200, {}, "[]"), "tok123456")
    ):
        assert gl_prov._resolve_namespace_id() is None

    empty_cfg = AppConfig(config_path=tmp_path / "x.toml")
    with pytest.raises(ConfigError):
        select_pipelines(empty_cfg, None)


def test_req_009_req_010_req_011_mirror_out_of_date_parallel_and_opt_in_cache(
    tmp_path: Path,
) -> None:
    """REQ-009..REQ-012: Mirror OUT_OF_DATE, workers=2 parallel, prune, and opt-in persistent cache_dir."""
    src1 = init_bare_repo(tmp_path / "src1.git")
    w1 = init_local_repo(tmp_path / "w1", origin=src1)
    src2 = init_bare_repo(tmp_path / "src2.git")
    init_local_repo(tmp_path / "w2", origin=src2)
    dst1 = init_bare_repo(tmp_path / "dst1.git")
    dst2 = init_bare_repo(tmp_path / "dst2.git")
    git(w1, "push", str(dst1), "main")
    git(dst1, "branch", "stale-feature")
    (w1 / "next.txt").write_text("v2\n", encoding="utf-8")
    git(w1, "add", "next.txt")
    git(w1, "commit", "-m", "v2")
    git(w1, "push", "origin", "main")

    cfg_file = write_secure_config(
        tmp_path / "m.toml",
        """
[defaults]
workers = 2

[providers.s]
type = "github"
git_host = "github.com"
namespace = "u"

[providers.d]
type = "gitlab"
git_host = "gitlab.com"
namespace = "u"

[[mirrors]]
name = "p1"
source = "s"
targets = ["d"]
create_missing = false
prune = false
""",
    )
    cfg = load_config(cfg_file)
    with pytest.raises(ConfigError):
        select_pipelines(cfg, "unknown")

    src_map = {
        "r1": RepoInfo("r1", "u/r1", str(src1), private=True),
        "r2": RepoInfo("r2", "u/r2", str(src2), private=True),
        "r3": RepoInfo("r3", "u/r3", str(src2), private=True),
    }
    dst_map: dict[str, RepoInfo] = {
        "r1": RepoInfo("r1", "u/r1", str(dst1), private=True),
        "r2": RepoInfo("r2", "u/r2", str(dst2), private=True),
    }

    def _factory(prov: ProviderConfig, _t: int) -> Any:
        return _MirrorStubClient(prov, src_map if prov.name == "s" else dst_map)

    st = mirror_status(cfg, MirrorStatusOptions(), client_factory=_factory)
    st_map = {e["repo"]: e["status"] for e in st["pipelines"][0]["entries"]}
    assert st_map["r1"] == "OUT_OF_DATE"
    assert st_map["r3"] == "MISSING_IN_TARGET"

    dry = mirror_sync(cfg, MirrorSyncOptions(dry_run=True), client_factory=_factory)
    dry_map = {r["repo"]: r["status"] for r in dry["results"]}
    assert dry_map["r1"] == "WOULD_SYNC"
    assert dry_map["r3"] == "SKIPPED"

    # Parallel sync using isolated temp directories + prune non-protected branch
    sy1 = mirror_sync(
        cfg,
        MirrorSyncOptions(prune=True, workers=2),
        client_factory=_factory,
    )
    assert sy1["exit_code"] == int(ExitCode.OK)
    assert "stale-feature" not in git(dst1, "show-ref")

    # Opt-in persistent --cache-dir populated and reused on second run
    opt_cache = tmp_path / "opt-cache"
    sy2 = mirror_sync(
        cfg,
        MirrorSyncOptions(repo_filter="r1", workers=1, cache_dir=opt_cache),
        client_factory=_factory,
    )
    assert sy2["summary"]["synced"] == 1
    assert (opt_cache / "s" / "r1.git").is_dir()

    sy3 = mirror_sync(
        cfg,
        MirrorSyncOptions(repo_filter="r1", workers=1, cache_dir=opt_cache),
        client_factory=_factory,
    )
    assert sy3["summary"]["synced"] == 1
