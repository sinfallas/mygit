"""Round 3 convergence real-world MEDIUM proofs and seeded property-based invariants (L14)."""

from __future__ import annotations

import json
import os
import random
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from helpers import init_bare_repo, init_local_repo

from mygit.agent_init import AGENT_MARKER_START, AgentInitOptions, run_agent_init
from mygit.ai_views import (
    DiffSummaryOptions,
    _extract_hunks_by_file,
    collect_diff_summary,
)
from mygit.cli import run_cli
from mygit.config import (
    AppConfig,
    MirrorPipelineConfig,
    NotificationsConfig,
    ProviderConfig,
    SafetyConfig,
    load_config,
)
from mygit.daily import UpOptions, run_up_single
from mygit.errors import (
    AuthNetworkError,
    ConfigError,
    ExitCode,
    GuardrailError,
    redact_secrets,
)
from mygit.fs_safety import parse_ahead_behind, parse_porcelain_counts
from mygit.git_runner import (
    GitRunOptions,
    build_git_env,
    list_remotes,
    parse_ls_remote_refs,
    run_git,
    validate_git_url,
)
from mygit.http_client import HttpRequestSpec, HttpResponse
from mygit.mirror_audit import discover_source_repos
from mygit.notifications import dispatch_mirror_notifications
from mygit.providers.base import (
    RepoInfo,
    normalize_target_slug,
    parse_api_bool,
)
from mygit.providers.generic_ssh import GenericSSHProvider
from mygit.providers.gitlab import GitLabProvider
from mygit.release import _parse_editor_command
from mygit.safety import scan_working_tree
from mygit.status_views import StatusAllOptions, collect_status_all
from mygit.timer import TimerInstallOptions, render_service_unit
from mygit.workspace import WorkspaceCloneOptions, clone_provider_workspace
from mygit.worktree_ops import enrich_worktree_entry


def test_r3_git_runner_lc_all_utf8_and_spaced_remote_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-014/REQ-006: LC_ALL forced to C, non-UTF-8 git output safe, spaced remote preserved."""
    monkeypatch.setenv("LC_ALL", "es_ES.UTF-8")
    env = build_git_env(GitRunOptions(cwd=tmp_path))
    assert env["LC_ALL"] == "C"

    repo = init_local_repo(tmp_path / "repo")
    spaced_bare = init_bare_repo(tmp_path / "My Backups" / "demo.git")
    run_git(["remote", "add", "nas", str(spaced_bare)], GitRunOptions(cwd=repo))
    remotes = list_remotes(repo)
    assert remotes["nas"] == str(spaced_bare)

    # Non-UTF-8 commit message must not crash run_git with UnicodeDecodeError
    bad_msg = tmp_path / "latin1.msg"
    bad_msg.write_bytes(b"feat: caf\xe9 latin1\n")
    (repo / "latin.txt").write_text("ok\n", encoding="utf-8")
    run_git(["add", "latin.txt"], GitRunOptions(cwd=repo))
    run_git(
        ["commit", "-F", str(bad_msg), "--no-verify"],
        GitRunOptions(cwd=repo),
    )
    log_res = run_git(["log", "-1", "--format=%s"], GitRunOptions(cwd=repo))
    assert log_res.returncode == 0
    assert "caf" in log_res.stdout


def test_r3_timer_systemd_escaping_and_mygit_config_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-035/REQ-060: Escape '$' -> '$$', quote ';', and resolve MYGIT_CONFIG / relative --config."""
    unit = render_service_unit(
        TimerInstallOptions(
            mygit_bin="/usr/bin/mygit",
            config_path=tmp_path / "dir$HOME" / "cfg.toml",
            pipeline="semi;pipe",
        )
    )
    assert "$$HOME" in unit
    assert '"semi;pipe"' in unit

    cfg_file = tmp_path / "rel.toml"
    cfg_file.write_text("", encoding="utf-8")
    os.chmod(cfg_file, 0o600)
    unit_dir = tmp_path / "units"
    monkeypatch.setenv("MYGIT_CONFIG", str(cfg_file))
    with patch("mygit.timer.shutil.which", return_value="/usr/bin/mygit"):
        code = run_cli(
            [
                "timer",
                "install",
                "--dry-run",
                "--unit-dir",
                str(unit_dir),
                "--json",
            ],
            cwd=tmp_path,
        )
    assert code == int(ExitCode.OK)
    payload = json.loads(capsys.readouterr().out)
    assert str(cfg_file.resolve()) in payload["data"]["service_unit"]


def test_r3_bare_worktree_enrichment_config_falsy_and_namespace_strip(
    tmp_path: Path,
) -> None:
    """REQ-029/REQ-056: Bare worktree enrichment safe; falsy TOML sections & bad URLs fail closed."""
    enriched = enrich_worktree_entry({"path": str(tmp_path), "bare": True})
    assert enriched["dirty"] is False
    assert enriched["missing"] is False

    for bad_toml in (
        "notifications = false\n",
        "worktree = []\n",
        'release = ""\n',
        '[release]\nbase_branches = [""]\n',
        '[release]\ntag_prefix = "-v"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "u"\nbase_url = "https://:443"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "u"\nbase_url = "https://example.com:99999"\n',
    ):
        cfg = tmp_path / "bad.toml"
        cfg.write_text(bad_toml, encoding="utf-8")
        os.chmod(cfg, 0o600)
        with pytest.raises(ConfigError):
            load_config(cfg)

    ok_cfg = tmp_path / "ok.toml"
    ok_cfg.write_text(
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "/myorg/"\n',
        encoding="utf-8",
    )
    os.chmod(ok_cfg, 0o600)
    loaded = load_config(ok_cfg)
    assert loaded.providers["gh"].namespace == "myorg"


def test_r3_agent_init_safety_conflicts_and_run_up_read_only(
    tmp_path: Path,
) -> None:
    """REQ-017/REQ-033: agent-init handles non-UTF-8 & dangling markers; run_up_single enforces read-only."""
    bad_utf8 = tmp_path / "binary.md"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    check_res = run_agent_init(
        AgentInitOptions(write_path=bad_utf8, check=True), SafetyConfig()
    )
    assert check_res["present"] is False
    with pytest.raises(ConfigError, match="UTF-8"):
        run_agent_init(AgentInitOptions(write_path=bad_utf8), SafetyConfig())

    dangling = tmp_path / "AGENTS.md"
    dangling.write_text(f"Intro\n{AGENT_MARKER_START}\nUser prose\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Malformed agent-init block"):
        run_agent_init(AgentInitOptions(write_path=dangling), SafetyConfig())

    repo = init_local_repo(tmp_path / "ro_up")
    (repo / "a.txt").write_text("hi\n", encoding="utf-8")
    with pytest.raises(GuardrailError):
        run_up_single(repo, SafetyConfig(read_only=True), UpOptions(message="feat: x"))

    # DU merge-conflict file present on disk must still be scanned for secrets
    du_repo = init_local_repo(tmp_path / "du_repo")
    tok = "ghp_" + "M" * 24  # qa-secret-fixture-ok
    (du_repo / "conflict.txt").write_text(f"token={tok}\n", encoding="utf-8")
    fake_status = subprocess.CompletedProcess(
        ["git"], 0, stdout="DU conflict.txt\0", stderr=""
    )
    with patch(
        "mygit.safety.run_git_checked",
        return_value=type("R", (), {"stdout": fake_status.stdout})(),
    ):
        findings = scan_working_tree(du_repo, SafetyConfig())
    assert any(f.path == "conflict.txt" for f in findings)


def test_r3_gitlab_pagination_probe_diff_summary_status_all_and_cli_wrapping(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-008/REQ-015/REQ-020/REQ-025/REQ-057: GitLab X-Next-Page/403, diff.noprefix, status-all timeout, CLI JSON wrap."""
    gl = GitLabProvider(
        ProviderConfig(
            name="gl",
            provider_type="gitlab",
            git_host="gitlab.com",
            namespace="grp",
            token_env="GL_T",
        )
    )
    with (
        patch.object(
            gl,
            "_raw_request",
            return_value=(HttpResponse(403, {}, '{"message":"forbidden"}'), "tok"),
        ),
        pytest.raises(AuthNetworkError, match="403"),
    ):
        gl.list_repos()

    with (
        patch.object(
            gl,
            "_raw_request",
            return_value=(
                HttpResponse(200, {"x-next-page": "1&evil=1"}, "[]"),
                "tok",
            ),
        ),
        pytest.raises(AuthNetworkError, match="X-Next-Page"),
    ):
        gl._collect_paginated("https://gitlab.com/api/v4/users/grp/projects")

    # diff-summary with diff.noprefix=true and --base matching tracked filename
    repo = init_local_repo(tmp_path / "diff_repo")
    run_git(["config", "diff.noprefix", "true"], GitRunOptions(cwd=repo))
    (repo / "README.md").write_text("# updated\nline2\n", encoding="utf-8")
    summary = collect_diff_summary(repo, DiffSummaryOptions())
    assert summary["files"][0]["hunks"]
    with pytest.raises(ConfigError):
        collect_diff_summary(repo, DiffSummaryOptions(base="README.md"))

    # status-all isolates per-repo timeout without crashing batch
    parent = tmp_path / "batch"
    parent.mkdir()
    init_local_repo(parent / "ok_repo")
    bad_repo = init_local_repo(parent / "slow_repo")
    orig_run_git = run_git

    def _timeout_slow(args: list[str], opts: GitRunOptions) -> Any:
        if opts.cwd == bad_repo and args and args[0] == "status":
            raise AuthNetworkError("Timed out (1s) running git status.")
        return orig_run_git(args, opts)

    with patch("mygit.status_views.run_git", side_effect=_timeout_slow):
        status_data = collect_status_all(parent, StatusAllOptions(workers=2))
    by_name = {r["repo"]: r for r in status_data["repos"]}
    assert by_name["ok_repo"]["dirty"] is False
    assert "Timed out" in by_name["slow_repo"]["error"]

    # CLI wraps unexpected OSError into valid JSON envelope with full subcommand label
    with patch("mygit.cli_v22.timer_status", side_effect=OSError("disk full")):
        code = run_cli(["timer", "status", "--json"], cwd=tmp_path)
    assert code == int(ExitCode.GENERIC_ERROR)
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["ok"] is False
    assert err_payload["command"] == "timer status"

    # Malformed GIT_EDITOR quotes raise ConfigError instead of ValueError
    with pytest.raises(ConfigError, match="Malformed GIT_EDITOR"):
        _parse_editor_command('vim "unclosed')


def test_r3_workspace_dangling_symlink_generic_ssh_filters_and_notifications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-027/REQ-034/REQ-060: Dangling symlink block, generic-ssh filters, ntfy verify_tls/redaction."""
    # 1. workspace clone refuses dangling symlink destination
    dest_dir = tmp_path / "ws"
    dest_dir.mkdir()
    (dest_dir / "app").symlink_to(dest_dir / "redirected")

    class _OneRepoClient:
        config = ProviderConfig(
            name="gh", provider_type="github", git_host="github.com", namespace="u"
        )
        supports_api = True

        def list_repos(self) -> list[RepoInfo]:
            return [RepoInfo("app", "u/app", "https://example.com/u/app.git", False)]

    cfg = AppConfig(
        config_path=tmp_path / "c.toml",
        providers={"gh": _OneRepoClient.config},
    )
    res = clone_provider_workspace(
        cfg,
        WorkspaceCloneOptions(provider_name="gh", target_dir=dest_dir),
        client_factory=lambda _p, _t: _OneRepoClient(),  # type: ignore[arg-type,return-value]
    )
    assert res["summary"]["failed"] == 1
    assert "symlink" in res["results"][0]["detail"]
    assert not (dest_dir / "redirected").exists()

    # 2. generic-ssh --repo honors pipeline exclude/include_private filters
    ssh_client = GenericSSHProvider(
        ProviderConfig(
            name="s", provider_type="generic-ssh", git_host="git.lan", namespace="u"
        )
    )
    pipe = MirrorPipelineConfig(
        name="p", source="s", targets=("d",), exclude=("secret-*",)
    )
    assert discover_source_repos(ssh_client, pipe, "secret-app") == []
    assert len(discover_source_repos(ssh_client, pipe, "public-app")) == 1

    # 3. notifications forwards verify_tls=False, allow_private_network=True, redacts Bearer token on failure
    secret_tok = "ntfy_bearer_secret_99999"  # qa-secret-fixture-ok
    monkeypatch.setenv("MY_NTFY_TOK", secret_tok)
    seen_specs: list[HttpRequestSpec] = []

    def _fail_http(spec: HttpRequestSpec, **_kw: Any) -> HttpResponse:
        seen_specs.append(spec)
        raise AuthNetworkError(f"failed with {secret_tok}")

    notif_cfg = NotificationsConfig(
        ntfy_url="https://ntfy.corp.local/ops",
        allow_private_network=True,
        verify_tls=False,
        token_env="MY_NTFY_TOK",
    )
    with patch("mygit.notifications.http_json_request", side_effect=_fail_http):
        outcomes = dispatch_mirror_notifications(
            notif_cfg,
            {"summary": {"synced": 1, "created": 0, "skipped": 0, "failed": 0}},
        )
    assert len(seen_specs) == 1
    assert seen_specs[0].verify_tls is False
    assert seen_specs[0].allow_private_network is True
    assert outcomes[0]["status"] == "failed"
    assert secret_tok not in outcomes[0]["detail"]


def test_l14_seeded_slug_and_redaction_properties() -> None:
    """L14: Deterministic seeded property-based invariants for slugifiers and redaction."""
    rng = random.Random(20261230)  # noqa: S311  # nosec B311
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-/@: \t"

    # 1. Slug normalization idempotence and safety (no leading/trailing - or ., non-empty)
    for _ in range(150):
        raw = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 32)))
        for forge in ("gitlab", "bitbucket"):
            slug = normalize_target_slug(raw, forge)
            assert slug
            assert not slug.startswith(("-", "."))
            assert not slug.endswith(("-", "."))
            assert normalize_target_slug(slug, forge) == slug

    # 2. redact_secrets always removes explicit long secrets regardless of position
    for _ in range(100):
        secret = "tok_" + "".join(rng.choice("abcdef0123456789") for _ in range(24))
        prefix = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        suffix = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        redacted = redact_secrets(f"{prefix}{secret}{suffix}", (secret,))
        assert secret not in redacted


def test_l14_seeded_parser_and_url_invariants() -> None:
    """L14: Deterministic seeded fuzz invariants for porcelain, ls-remote, URL, bool & hunk parsers."""
    rng = random.Random(20261231)  # noqa: S311  # nosec B311

    # 3. parse_porcelain_counts & parse_ahead_behind non-negative totals on arbitrary fuzz input
    for _ in range(100):
        lines = [
            "".join(rng.choice(" MADRCU?!x/a.py ") for _ in range(rng.randint(0, 20)))
            for _ in range(rng.randint(0, 12))
        ]
        counts = parse_porcelain_counts(lines)
        assert all(v >= 0 for v in counts.values())
        a, b = parse_ahead_behind(
            f"## main...origin/main [ahead {rng.randint(0, 99)}, behind {rng.randint(0, 99)}]"
        )
        assert a >= 0
        assert b >= 0

    # 4. parse_ls_remote_refs excludes peeled ^{} and non-head/tag refs
    sample_refs = "\n".join(
        [
            "a" * 40 + "\trefs/heads/main",
            "b" * 40 + "\trefs/tags/v1.0.0",
            "c" * 40 + "\trefs/tags/v1.0.0^{}",
            "d" * 40 + "\trefs/pull/42/head",
            "malformed_line",
        ]
    )
    parsed = parse_ls_remote_refs(sample_refs)
    assert set(parsed) == {"refs/heads/main", "refs/tags/v1.0.0"}

    # 5. validate_git_url always rejects leading '-', control chars, ext::, and file://
    for bad in ("-upload-pack=x", "ext::sh -c id", "file:///etc/passwd", "ssh://a\nb"):
        with pytest.raises(GuardrailError):
            validate_git_url(bad)

    # 6. parse_api_bool deterministic strictness & _extract_hunks_by_file never crashes
    assert parse_api_bool({"k": "true"}, "k", default=False) is True
    assert parse_api_bool({"k": "0"}, "k", default=True) is False
    hunks = _extract_hunks_by_file(
        "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@ def f():\n"
    )
    assert hunks == {"x.py": ["@@ -1,2 +1,3 @@ def f():"]}
