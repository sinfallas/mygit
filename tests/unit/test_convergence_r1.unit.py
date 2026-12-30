"""Round 1 convergence real-world behavioral proofs for CRITICAL/HIGH remediations."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from helpers import init_bare_repo, init_local_repo

from mygit.cli import run_cli
from mygit.config import (
    MirrorPipelineConfig,
    ProviderConfig,
    SafetyConfig,
    load_config,
)
from mygit.context import _trim_to_budget
from mygit.daily import UpOptions, run_up_single, wt_add, wt_rm
from mygit.errors import AuthNetworkError, ConfigError, ExitCode
from mygit.git_runner import GitRunOptions, run_git
from mygit.http_client import (
    HttpRequestSpec,
    HttpResponse,
    ensure_http_ok,
    http_json_request,
    redact_url,
    validate_same_origin,
)
from mygit.mirror_audit import MirrorStatusOptions, mirror_status
from mygit.providers.base import RepoInfo, parse_api_bool
from mygit.providers.bitbucket import BitbucketProvider
from mygit.providers.forgejo import ForgejoProvider
from mygit.providers.github import GitHubProvider
from mygit.providers.gitlab import GitLabProvider
from mygit.providers.local_bare import LocalBareProvider
from mygit.release import (
    ReleasePlanOptions,
    ReleaseStartOptions,
    ReleaseTagOptions,
    create_release_tag,
    plan_release,
    start_release,
)
from mygit.remotes import PushOptions, push_repository
from mygit.safety import scan_working_tree
from mygit.tokens import resolve_provider_token
from mygit.workspace import WorkspaceCloneOptions


def _fake_addrinfo(ip_str: str) -> list[Any]:
    family = socket.AF_INET6 if ":" in ip_str else socket.AF_INET
    sockaddr = (ip_str, 443, 0, 0) if family == socket.AF_INET6 else (ip_str, 443)
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]


def _run_cli_json(
    capsys: pytest.CaptureFixture[str], argv: list[str], cwd: Path
) -> tuple[int, dict[str, Any]]:
    code = run_cli([*argv, "--json"], cwd=cwd)
    out = capsys.readouterr().out.strip()
    return code, json.loads(out)


def test_r1_ssrf_nat64_translated_multicast_and_invalid_ports() -> None:
    """REQ-050: Reject NAT64, IPv4-translated, multicast, unspecified IPs, and invalid ports."""
    for bad_ip in (
        "64:ff9b::169.254.169.254",
        "64:ff9b::127.0.0.1",
        "64:ff9b::10.0.0.1",
        "::ffff:0:169.254.169.254",
        "224.0.0.1",
        "ff02::1",
        ".".join(("0", "0", "0", "0")),
        "::",
    ):
        spec = HttpRequestSpec(
            method="GET",
            url="https://api.example.com/v1/repos",
            headers={},
            allow_private_network=True,
        )
        with (
            patch(
                "mygit.http_client.socket.getaddrinfo",
                return_value=_fake_addrinfo(bad_ip),
            ),
            patch(
                "mygit.http_client.socket.create_connection",
                side_effect=AssertionError(f"must never dial blocked IP {bad_ip}"),
            ),
            pytest.raises(AuthNetworkError, match="Blocked"),
        ):
            http_json_request(spec)

    # Direct IP literal RFC 2765 metadata URL must be blocked at URL validation
    with pytest.raises(AuthNetworkError, match="Blocked"):
        http_json_request(
            HttpRequestSpec(
                method="GET",
                url="https://[::ffff:0:169.254.169.254]/latest/meta-data/",
                headers={},
                allow_private_network=True,
            )
        )

    # Invalid ports must never raise unhandled ValueError
    assert redact_url("https://user:secret@example.com:99999/path") == (
        "https://example.com/path"
    )
    with pytest.raises(AuthNetworkError, match="Invalid port"):
        http_json_request(
            HttpRequestSpec(
                method="GET", url="https://example.com:99999/api", headers={}
            )
        )
    with pytest.raises(AuthNetworkError, match="Invalid port"):
        validate_same_origin(
            "https://example.com/api", "https://example.com:abc/api?page=2"
        )


def test_r1_redact_before_slice_http_and_token_cmd(tmp_path: Path) -> None:
    """REQ-002/REQ-023: Secrets straddling slice boundary are redacted before truncation."""
    tok = "ghp_" + "Z" * 24  # qa-secret-fixture-ok
    body = ("x" * 190) + tok + " trailing"
    with pytest.raises(AuthNetworkError) as exc_info:
        ensure_http_ok(
            HttpResponse(status=500, headers={}, body=body),
            provider_name="gh",
            secrets=(tok,),
        )
    assert "ghp_" not in exc_info.value.message

    bad_cmd = tmp_path / "emit_secret_err.py"
    bad_cmd.write_text(
        "import sys; sys.stderr.write('a'*150 + 'ghp_' + 'Q'*24); sys.exit(1)\n",
        encoding="utf-8",
    )
    prov = ProviderConfig(
        name="gh",
        provider_type="github",
        git_host="github.com",
        namespace="alice",
        token_cmd=(sys.executable, str(bad_cmd)),
    )
    with pytest.raises(AuthNetworkError) as tok_exc:
        resolve_provider_token(prov)
    assert "ghp_" not in tok_exc.value.message


def test_r1_mode_checked_before_read_and_non_utf8_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-023/REQ-056: 0600 checked before reading bytes; non-UTF-8 raises ConfigError."""
    bad_tok = tmp_path / "bad.tok"
    bad_tok.write_bytes(b"\xff\xfe\xfdsecret")
    os.chmod(bad_tok, 0o644)
    prov = ProviderConfig(
        name="gh",
        provider_type="github",
        git_host="github.com",
        namespace="alice",
        token_file=bad_tok,
    )
    with pytest.raises(ConfigError, match="Insecure permissions"):
        resolve_provider_token(prov)

    os.chmod(bad_tok, 0o600)
    with pytest.raises(ConfigError, match="UTF-8"):
        resolve_provider_token(prov)

    bad_cfg = tmp_path / "config.toml"
    bad_cfg.write_bytes(b"\xff\xfe\xfd")
    os.chmod(bad_cfg, 0o644)
    with pytest.raises(ConfigError, match="Insecure permissions"):
        load_config(bad_cfg)
    os.chmod(bad_cfg, 0o600)
    with pytest.raises(ConfigError, match="Failed to read"):
        load_config(bad_cfg)

    # Doctor must recover and diagnose non-UTF-8 config instead of crashing
    code, payload = _run_cli_json(
        capsys, ["doctor", "--config", str(bad_cfg)], tmp_path
    )
    assert code != 0
    assert payload["command"] == "doctor"
    assert any(
        c["component"] == "config" and c["status"] == "FAIL"
        for c in payload["data"]["checks"]
    )


def test_r1_configured_token_env_stripped_in_cli_subprocesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-052: Custom configured token_env names are stripped from CLI Git hooks."""
    repo = init_local_repo(tmp_path / "app")
    remote = init_bare_repo(tmp_path / "origin.git")
    run_git(["remote", "add", "origin", str(remote)], GitRunOptions(cwd=repo))
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\ntoken_env = "CUSTOM_FORGE_SECRET"\n',
        encoding="utf-8",
    )
    os.chmod(cfg, 0o600)

    leaked = tmp_path / "hook_env.txt"
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(
        f'#!/bin/sh\nprintf "%s" "${{CUSTOM_FORGE_SECRET:-ABSENT}}" > "{leaked}"\n',
        encoding="utf-8",
    )
    os.chmod(hook, 0o700)
    (repo / "new.txt").write_text("clean\n", encoding="utf-8")
    monkeypatch.setenv("CUSTOM_FORGE_SECRET", "super-secret-custom-val")

    code, _ = _run_cli_json(
        capsys, ["up", "feat: test hook strip", "--config", str(cfg)], repo
    )
    assert code == int(ExitCode.OK)
    assert leaked.read_text(encoding="utf-8") == "ABSENT"


def test_r1_staged_glob_symlink_and_submodule_mode_160000(tmp_path: Path) -> None:
    """REQ-055: Glob metacharacters cannot bypass staged symlink_escape; submodules skip cleanly."""
    repo = init_local_repo(tmp_path / "repo")
    # Create staged symlink with glob metacharacters '[1]'
    sym = repo / "escape[1]"
    sym.symlink_to("/etc/passwd")
    run_git(["add", "--", "escape[1]"], GitRunOptions(cwd=repo))
    findings = scan_working_tree(repo, SafetyConfig(), staged_only=True)
    assert any(f.path == "escape[1]" and f.reason == "symlink_escape" for f in findings)
    run_git(["reset", "-q", "HEAD", "--", "escape[1]"], GitRunOptions(cwd=repo))
    sym.unlink()

    # Stage a real gitlink/submodule entry (mode 160000)
    head_sha = run_git(["rev-parse", "HEAD"], GitRunOptions(cwd=repo)).stdout.strip()
    run_git(
        ["update-index", "--add", "--cacheinfo", f"160000,{head_sha},submod"],
        GitRunOptions(cwd=repo),
    )
    sub_findings = scan_working_tree(repo, SafetyConfig(), staged_only=True)
    assert not any(f.path == "submod" for f in sub_findings)


def test_r1_sec12_strict_provider_bools_and_local_bare_symlink(tmp_path: Path) -> None:
    """SEC-12/REQ-059: Fail-closed bool parsing across providers and LocalBare symlink block."""
    assert parse_api_bool({}, "private", default=True) is True
    assert parse_api_bool({"private": "false"}, "private", default=True) is False
    assert parse_api_bool({"private": "1"}, "private", default=False) is True
    with pytest.raises(AuthNetworkError):
        parse_api_bool({"private": 123}, "private", default=True)
    with pytest.raises(AuthNetworkError):
        parse_api_bool({"private": "maybe"}, "private", default=True)

    gh_cfg = ProviderConfig(
        name="gh", provider_type="github", git_host="github.com", namespace="alice"
    )
    gh = GitHubProvider(gh_cfg)
    info = gh._to_repo_info({"name": "demo", "size": None})
    assert info.private is True
    assert info.empty is False
    assert (
        gh._collect_page_repos([{"name": "demo", "owner": None}], filter_owner=True)
        == []
    )

    fj_cfg = ProviderConfig(
        name="fj", provider_type="forgejo", git_host="codeberg.org", namespace="alice"
    )
    assert ForgejoProvider(fj_cfg)._to_repo_info({"name": "demo"}).private is True

    bb_cfg = ProviderConfig(
        name="bb", provider_type="bitbucket", git_host="bitbucket.org", namespace="ws"
    )
    assert BitbucketProvider(bb_cfg)._to_repo_info({"slug": "demo"}).private is True

    gl_cfg = ProviderConfig(
        name="gl", provider_type="gitlab", git_host="gitlab.com", namespace="grp"
    )
    with pytest.raises(AuthNetworkError):
        GitLabProvider(gl_cfg)._to_repo_info(
            {"name": "demo", "path": "demo", "archived": "invalid"}
        )

    # LocalBareProvider.create_repo must refuse symlink root and symlink target
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    sym_root = tmp_path / "sym_root"
    sym_root.symlink_to(real_dir)
    lb_sym_root = LocalBareProvider(
        ProviderConfig(
            name="lb1",
            provider_type="local",
            git_host="localhost",
            namespace="backups",
            local_path=sym_root,
        )
    )
    with pytest.raises(ConfigError, match="symlink"):
        lb_sym_root.create_repo("app", private=True)

    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "app.git").symlink_to(real_dir)
    lb = LocalBareProvider(
        ProviderConfig(
            name="lb2",
            provider_type="local",
            git_host="localhost",
            namespace="backups",
            local_path=backups,
        )
    )
    with pytest.raises(ConfigError, match="symlink"):
        lb.create_repo("app", private=True)


def test_r1_release_plan_and_dry_run_do_not_mutate_git(tmp_path: Path) -> None:
    """REQ-017/REQ-036: release plan and --dry-run use read-only ls-remote (0 .git writes)."""
    remote = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "work")
    run_git(["remote", "add", "origin", str(remote)], GitRunOptions(cwd=repo))
    run_git(["push", "-u", "origin", "main"], GitRunOptions(cwd=repo))

    # Create v0.1.0 only in a second clone pushed to remote (not in local repo)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    run_git(["config", "user.email", "t@e.com"], GitRunOptions(cwd=other))
    run_git(["config", "user.name", "T"], GitRunOptions(cwd=other))
    run_git(["config", "commit.gpgsign", "false"], GitRunOptions(cwd=other))
    run_git(["tag", "-a", "v0.1.0", "-m", "v0.1.0"], GitRunOptions(cwd=other))
    run_git(["push", "origin", "v0.1.0"], GitRunOptions(cwd=other))

    fetch_head = repo / ".git" / "FETCH_HEAD"
    fetch_head.unlink(missing_ok=True)

    plan = plan_release(repo, ReleasePlanOptions(release_type="feat", no_fetch=False))
    assert plan["from_tag"] == "v0.1.0"
    assert plan["new_tag"] == "v0.2.0"
    assert not fetch_head.exists()
    assert not (repo / ".git" / "refs" / "tags" / "v0.1.0").exists()

    dry_start = start_release(
        repo,
        ReleaseStartOptions(release_type="feat", dry_run=True, no_fetch=False),
        SafetyConfig(read_only=True),
    )
    assert dry_start["status"] == "would_start"
    assert not fetch_head.exists()

    run_git(["checkout", "-b", "release/v0.2.0"], GitRunOptions(cwd=repo))
    dry_tag = create_release_tag(
        repo,
        ReleaseTagOptions(dry_run=True, no_fetch=False),
        SafetyConfig(read_only=True),
    )
    assert dry_tag["status"] == "would_tag"
    assert not fetch_head.exists()


def test_r1_push_timeout_fault_isolation_and_dry_run_origin(tmp_path: Path) -> None:
    """REQ-006/REQ-004: push isolates timeouts; up --dry-run prefers origin over alpha."""
    repo = init_local_repo(tmp_path / "repo")
    remote_alpha = init_bare_repo(tmp_path / "alpha.git")
    remote_origin = init_bare_repo(tmp_path / "origin.git")
    run_git(["remote", "add", "alpha", str(remote_alpha)], GitRunOptions(cwd=repo))
    run_git(["remote", "add", "origin", str(remote_origin)], GitRunOptions(cwd=repo))

    (repo / "x.txt").write_text("hello\n", encoding="utf-8")
    planned = run_up_single(
        repo, SafetyConfig(), UpOptions(message="feat: dry", dry_run=True)
    )
    assert planned["remotes"] == ["origin"]

    # Simulate timeout on origin while alpha succeeds
    orig_run_git = run_git

    def _timeout_origin(args: list[str], opts: GitRunOptions) -> Any:
        if args and args[0] == "push" and "origin" in args:
            raise AuthNetworkError("Git command timed out after 1s.")
        return orig_run_git(args, opts)

    state_dir = tmp_path / "state"
    with patch("mygit.remotes.run_git", side_effect=_timeout_origin):
        res = push_repository(repo, PushOptions(all_remotes=True, state_dir=state_dir))
    assert res["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert res["succeeded"] == 1
    assert res["failed"] == 1
    by_remote = {r["remote"]: r["status"] for r in res["results"]}
    assert by_remote == {"origin": "failed", "alpha": "ok"}


def test_r1_subdir_worktree_seeding_prevalidation_and_relative_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-005/REQ-018/REQ-029/REQ-056: subdir wt create pre-validates and resolves paths."""
    repo = init_local_repo(tmp_path / "repo")
    subdir = repo / "pkg" / "nested"
    subdir.mkdir(parents=True)
    (repo / "shared.env.example").write_text("OK=1\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")

    # Blocked secret copy_file must NOT create branch or worktree
    code_blk, _ = _run_cli_json(
        capsys,
        ["wt", "create", "blocked-branch", "--copy-file", ".env"],
        subdir,
    )
    assert code_blk == int(ExitCode.GUARDRAIL_BLOCKED)
    branches = run_git(["branch", "--list", "blocked-branch"], GitRunOptions(cwd=repo))
    assert branches.stdout.strip() == ""

    # Valid relative --path and repo-relative --copy-file from subdir
    code_ok, payload = _run_cli_json(
        capsys,
        [
            "wt",
            "create",
            "sub-branch",
            "--path",
            "../../../wt-from-sub",
            "--copy-file",
            "shared.env.example",
        ],
        subdir,
    )
    assert code_ok == int(ExitCode.OK)
    wt_dir = Path(payload["data"]["path"])
    assert wt_dir == (tmp_path / "wt-from-sub").resolve()
    assert (wt_dir / "shared.env.example").is_file()

    # wt_rm with relative path from subdir removes it cleanly
    removed = wt_rm(subdir, Path("../../../wt-from-sub"), force=True)
    assert removed["status"] == "removed"
    assert not wt_dir.exists()

    # Legacy wt_add with relative path from subdir
    run_git(["branch", "legacy-br"], GitRunOptions(cwd=repo))
    added = wt_add(subdir, Path("../../../wt-legacy"), "legacy-br")
    assert Path(added["path"]) == (tmp_path / "wt-legacy").resolve()
    assert Path(added["path"]).is_dir()
    wt_rm(subdir, Path("../../../wt-legacy"))


def test_r1_mirror_status_detects_private_to_public_visibility_mismatch(
    tmp_path: Path,
) -> None:
    """REQ-009: mirror status flags private source -> public target as ERROR."""
    src_repo = RepoInfo("sec", "org/sec", "git@src:org/sec.git", private=True)
    dst_repo = RepoInfo("sec", "org/sec", "git@dst:org/sec.git", private=False)

    class _StubClient:
        def __init__(self, name: str, repos: list[RepoInfo]) -> None:
            self.config = ProviderConfig(
                name=name,
                provider_type="github",
                git_host="github.com",
                namespace="org",
            )
            self._repos = {r.name: r for r in repos}
            self.supports_api = True

        def list_repos(self) -> list[RepoInfo]:
            return list(self._repos.values())

        def get_repo(self, name: str) -> RepoInfo | None:
            return self._repos.get(name)

    from mygit.config import AppConfig

    cfg = AppConfig(
        config_path=tmp_path / "config.toml",
        providers={
            "src": ProviderConfig(
                name="src",
                provider_type="github",
                git_host="github.com",
                namespace="org",
            ),
            "dst": ProviderConfig(
                name="dst",
                provider_type="github",
                git_host="github.com",
                namespace="org",
            ),
        },
        mirrors=(MirrorPipelineConfig(name="p", source="src", targets=("dst",)),),
    )
    clients = {
        "src": _StubClient("src", [src_repo]),
        "dst": _StubClient("dst", [dst_repo]),
    }
    report = mirror_status(
        cfg,
        MirrorStatusOptions(),
        client_factory=lambda p, _t: clients[p.name],  # type: ignore[arg-type,return-value]
        refs_fetcher=lambda _url, _t: {"refs/heads/main": "abc1234"},
    )
    row = report["pipelines"][0]["entries"][0]
    assert row["status"] == "ERROR"
    assert row["visibility_mismatch"] is True
    assert row["target_private"] is False


def test_r1_workspace_no_private_context_trim_and_daily_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-004/REQ-005/REQ-016/REQ-057/REQ-059: --no-private, string trim, sup/unlock-all."""
    # 1. workspace clone --no-private CLI flag wiring (REQ-059)
    captured: list[WorkspaceCloneOptions] = []

    def _fake_clone(_cfg: Any, opts: WorkspaceCloneOptions) -> dict[str, Any]:
        captured.append(opts)
        return {
            "provider": "gh",
            "dir": str(tmp_path),
            "summary": {"cloned": 0, "skipped": 0, "would_clone": 0, "failed": 0},
            "results": [],
            "exit_code": int(ExitCode.OK),
        }

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\n',
        encoding="utf-8",
    )
    os.chmod(cfg, 0o600)
    with patch("mygit.cli_v22.clone_provider_workspace", side_effect=_fake_clone):
        code, _ = _run_cli_json(
            capsys,
            ["workspace", "clone", "gh", "--no-private", "--config", str(cfg)],
            tmp_path,
        )
    assert code == int(ExitCode.OK)
    assert len(captured) == 1
    assert captured[0].include_private is False

    # 2. _trim_strings_to_limit reached when repo + branch exceed budget (REQ-016/REQ-057)
    huge = {
        "repo": "/a/" + ("segment-" * 30),
        "branch": "feature/" + ("very-long-branch-" * 20),
        "head": "abc1234",
        "dirty": False,
        "ahead": 0,
        "behind": 0,
        "counts": {"staged": 0, "unstaged": 0, "untracked": 0},
        "remotes": {},
        "worktrees": [],
        "stashes": 0,
        "git_locks": [],
        "truncated": False,
    }
    trimmed = _trim_to_budget(huge, limit=260)
    encoded = json.dumps(trimmed, separators=(",", ":")).encode("utf-8")
    assert len(encoded) <= 260
    assert trimmed["truncated"] is True

    # 3. sup, sup-all, unlock-all, up --sign CLI coverage (REQ-004/REQ-005)
    parent = tmp_path / "batch"
    parent.mkdir()
    r1 = init_local_repo(parent / "r1")
    (r1 / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    code_u, payload_u = _run_cli_json(capsys, ["unlock-all"], parent)
    assert code_u == int(ExitCode.OK)
    assert payload_u["data"]["total"] == 1
    assert payload_u["data"]["failed"] == 0
    assert not (r1 / ".git" / "index.lock").exists()

    (r1 / "file.txt").write_text("signed\n", encoding="utf-8")
    code_sup, payload_sup = _run_cli_json(
        capsys, ["sup", "feat: signed", "--dry-run"], r1
    )
    assert code_sup == int(ExitCode.OK)
    assert payload_sup["data"]["sign"] is True

    code_sup_all, payload_sup_all = _run_cli_json(
        capsys, ["sup-all", "feat: batch signed", "--dry-run"], parent
    )
    assert code_sup_all == int(ExitCode.OK)
    assert payload_sup_all["data"]["entries"][0]["sign"] is True

    # up --sign invokes commit -S path
    seen_cmds: list[list[str]] = []
    orig_checked = __import__(
        "mygit.daily", fromlist=["run_git_checked"]
    ).run_git_checked

    def _spy_checked(args: list[str], opts: GitRunOptions) -> Any:
        seen_cmds.append(list(args))
        if args[:2] == ["commit", "-S"]:
            return orig_checked(["commit", *args[2:]], opts)
        return orig_checked(args, opts)

    with patch("mygit.daily.run_git_checked", side_effect=_spy_checked):
        res_sign = run_up_single(
            r1, SafetyConfig(), UpOptions(message="feat: gpg", sign=True)
        )
    assert res_sign["exit_code"] == int(ExitCode.OK)
    assert any(cmd[:2] == ["commit", "-S"] for cmd in seen_cmds)


def test_r1_real_python_module_subprocess_and_compose_debian_manifests(
    tmp_path: Path,
) -> None:
    """REQ-053/REQ-054: Real python3 -m mygit exit codes (0/2/6), compose & debian checks."""
    repo_root = next(
        (p for p in Path(__file__).resolve().parents if (p / "debian").is_dir()),
        Path(__file__).resolve().parents[2],
    )
    env = {**os.environ, "PYTHONPATH": str(repo_root / "src")}

    ok_proc = subprocess.run(
        [sys.executable, "-m", "mygit", "capabilities", "--json"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert ok_proc.returncode == 0
    cap_data = json.loads(ok_proc.stdout)
    assert cap_data["ok"] is True

    bad_proc = subprocess.run(
        [sys.executable, "-m", "mygit", "--nonexistent-flag", "--json"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert bad_proc.returncode == int(ExitCode.USAGE_OR_CONFIG)

    ro_repo = init_local_repo(tmp_path / "ro_repo")
    (ro_repo / "a.txt").write_text("x\n", encoding="utf-8")
    ro_proc = subprocess.run(
        [sys.executable, "-m", "mygit", "up", "feat: blocked", "--json"],
        cwd=ro_repo,
        capture_output=True,
        text=True,
        env={**env, "MYGIT_READ_ONLY": "1"},
        check=False,
    )
    assert ro_proc.returncode == int(ExitCode.GUARDRAIL_BLOCKED)

    # Verify root docker-compose.qa.yml hardening invariants & debian PPA buildability
    compose_text = (repo_root / "docker-compose.qa.yml").read_text(encoding="utf-8")
    for token in (
        "@sha256:",
        "network_mode: none",
        "read_only: true",
        'restart: "no"',
        "no-new-privileges:true",
        "ALL",
        "mem_limit:",
        "pids_limit:",
    ):
        assert token in compose_text, f"Missing hardening directive {token}"

    control_text = (repo_root / "debian" / "control").read_text(encoding="utf-8")
    assert "git <!nocheck>" in control_text
    assert "openssl <!nocheck>" in control_text
    rules_text = (repo_root / "debian" / "rules").read_text(encoding="utf-8")
    assert "override_dh_auto_test" in rules_text
    assert "addopts=" in rules_text
    assert "{dir}/tests/unit" in rules_text
    assert run_cli([]) == 0


def _extract_calm_snippet(run_text: str) -> str:
    import textwrap

    marker = "python3 -c '"
    assert marker in run_text
    body = run_text.split(marker, 1)[1].rsplit("'", 1)[0]
    if "\n" not in body:
        return body
    first, rest = body.split("\n", 1)
    return f"{first}\n{textwrap.dedent(rest)}"


def test_r2_pr_workflow_yaml_and_calm_snippet_execute_cleanly() -> None:
    """REQ-054: .github/workflows/qa-11x-pr.yml is valid YAML and its CALM script passes."""
    import importlib.util

    repo_root = next(
        (p for p in Path(__file__).resolve().parents if (p / "debian").is_dir()),
        Path(__file__).resolve().parents[2],
    )
    wf_path = repo_root / ".github" / "workflows" / "qa-11x-pr.yml"
    wf_text = wf_path.read_text(encoding="utf-8")
    candidates: list[str] = [_extract_calm_snippet(wf_text)]
    if importlib.util.find_spec("yaml") is not None:
        import yaml

        parsed = yaml.safe_load(wf_text)
        assert isinstance(parsed, dict)
        steps = parsed["jobs"]["qa-11x-gate"]["steps"]
        calm_step = next(s for s in steps if "CALM" in s.get("name", ""))
        candidates.append(_extract_calm_snippet(str(calm_step["run"])))
    for snippet in candidates:
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr


def test_r2_release_remote_base_parity_and_dry_run_duplicate_tag(
    tmp_path: Path,
) -> None:
    """REQ-036/REQ-037: plan_release uses remote base tag; dry-run rejects remote duplicate."""
    remote = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "work")
    run_git(["remote", "add", "origin", str(remote)], GitRunOptions(cwd=repo))
    run_git(["tag", "-a", "v1.0.0", "-m", "v1.0.0"], GitRunOptions(cwd=repo))
    run_git(["push", "-u", "origin", "main", "--tags"], GitRunOptions(cwd=repo))

    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    run_git(["config", "user.email", "t@e.com"], GitRunOptions(cwd=other))
    run_git(["config", "user.name", "T"], GitRunOptions(cwd=other))
    run_git(["config", "commit.gpgsign", "false"], GitRunOptions(cwd=other))
    run_git(["tag", "-a", "v2.0.0", "-m", "v2.0.0"], GitRunOptions(cwd=other))
    run_git(["push", "origin", "v2.0.0"], GitRunOptions(cwd=other))

    plan = plan_release(repo, ReleasePlanOptions(release_type="patch", no_fetch=False))
    assert plan["from_tag"] == "v2.0.0"
    assert plan["new_tag"] == "v2.0.1"
    assert not (repo / ".git" / "FETCH_HEAD").exists()

    # Dry-run tag on release/v2.0.0 must reject because v2.0.0 already exists on origin
    run_git(["checkout", "-b", "release/v2.0.0"], GitRunOptions(cwd=repo))
    with pytest.raises(ConfigError, match="already exists on remote"):
        create_release_tag(
            repo,
            ReleaseTagOptions(dry_run=True, no_fetch=False),
            SafetyConfig(read_only=True),
        )
    assert not (repo / ".git" / "FETCH_HEAD").exists()


def test_r2_provider_json_shapes_local_bare_symlinks_upgrade_and_fifos(
    tmp_path: Path,
) -> None:
    """REQ-050/REQ-059/REQ-041: Malformed provider JSON, LocalBare symlinks, upgrade redact, FIFOs."""
    from mygit.ai_views import _read_regular_bytes_bounded
    from mygit.providers.base import (
        require_api_dict,
        require_api_list,
        require_repo_name,
    )
    from mygit.release import _open_notes_nofollow
    from mygit.safety import scan_file_content
    from mygit.upgrade import _format_cmd_failure

    # 1. Provider JSON shape & missing name guards
    with pytest.raises(AuthNetworkError):
        require_api_dict([], "gh")
    with pytest.raises(AuthNetworkError):
        require_api_list({}, "gh")
    with pytest.raises(AuthNetworkError):
        require_repo_name({}, "gh")

    # 2. LocalBareProvider rejects symlink root in ALL 4 methods
    real_dir = tmp_path / "real_bare"
    real_dir.mkdir()
    sym_root = tmp_path / "sym_bare"
    sym_root.symlink_to(real_dir)
    lb = LocalBareProvider(
        ProviderConfig(
            name="lb",
            provider_type="local",
            git_host="localhost",
            namespace="backups",
            local_path=sym_root,
        )
    )
    for fn in (
        lb.check_auth,
        lb.list_repos,
        lambda: lb.get_repo("app"),
        lambda: lb.create_repo("app", private=True),
    ):
        with pytest.raises(ConfigError, match="symlink"):
            fn()

    # 3. upgrade._format_cmd_failure redacts credentials BEFORE slicing [:200]
    secret_url = "https://alice:SuperSecretPass99@pypi.internal/simple"
    fake_proc = subprocess.CompletedProcess(
        ["pip"], 1, stdout="", stderr=("x" * 175) + secret_url
    )
    formatted = _format_cmd_failure(fake_proc)
    assert "SuperSecret" not in formatted

    # 4. Real FIFO paths return/raise immediately without hanging (O_NONBLOCK)
    fifo = tmp_path / "trap.fifo"
    os.mkfifo(fifo)
    assert _read_regular_bytes_bounded(fifo) is None
    assert scan_file_content(fifo) == "non_regular_file"
    with pytest.raises(ConfigError, match="regular file"):
        _open_notes_nofollow(fifo)
