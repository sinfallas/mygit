# SPDX-License-Identifier: GPL-2.0-only
"""Real-world v2.6.0 security, CLI, provider, and operational regression tests (REQ-050..REQ-060)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.agent_init import AgentInitOptions, run_agent_init
from mygit.ai_views import DiffSummaryOptions, collect_diff_summary
from mygit.cli import run_cli
from mygit.config import (
    ProviderConfig,
    SafetyConfig,
    configured_token_envs,
    load_config,
)
from mygit.context import ContextOptions, collect_repo_context
from mygit.daily import (
    UpOptions,
    create_worktree,
    run_unlock_single,
    run_up_single,
    wt_add,
    wt_list,
    wt_rm,
)
from mygit.daily_refresh import run_refresh_single
from mygit.doctor import _check_provider_api, _evaluate_ssh_output
from mygit.errors import (
    AuthNetworkError,
    ConfigError,
    ExitCode,
    GuardrailError,
    MyGitError,
    redact_secrets,
    redact_value,
)
from mygit.fs_safety import ensure_private_dir, read_file_mode, strip_sensitive_env
from mygit.git_runner import GitRunOptions, build_git_env, run_git
from mygit.http_client import HttpRequestSpec, HttpResponse
from mygit.human_views import format_single_up_human, format_status_all_human
from mygit.log_views import LogCompactOptions, collect_log_compact
from mygit.providers.bitbucket import BitbucketProvider, normalize_bitbucket_slug
from mygit.providers.forgejo import ForgejoProvider
from mygit.providers.generic_ssh import GenericSSHProvider
from mygit.providers.github import GitHubProvider
from mygit.providers.local_bare import LocalBareProvider
from mygit.release import (
    ReleasePlanOptions,
    ReleaseStartOptions,
    ReleaseTagOptions,
    TagRuntime,
    create_release_tag,
    plan_release,
    start_release,
)
from mygit.release_notes import ReleaseNotesOptions, collect_release_notes
from mygit.remotes import PushOptions, push_repository
from mygit.reporting import use_color
from mygit.safety import scan_working_tree
from mygit.tokens import resolve_provider_token
from mygit.update_notice import (
    NEGATIVE_CACHE_TTL_SEC,
    NoticeOptions,
    maybe_get_update_notice,
    should_check_updates,
)
from mygit.upgrade import UpgradeOptions, UpgradeRuntime, run_upgrade
from mygit.worktree_ops import WorktreeSeedOptions, seed_worktree_files


def test_poc01_untracked_nested_dir_secret_detected(tmp_path: Path) -> None:
    """PoC 1 / REQ-055: Untracked nested directories are recursed via -uall for secrets."""
    repo = init_local_repo(tmp_path / "repo")
    nested = repo / "sub" / "deep"
    nested.mkdir(parents=True)
    (nested / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (nested / "notes.txt").write_text(
        "npm_" + "a1B2c3D4e5" * 2 + "\n", encoding="utf-8"
    )

    findings = scan_working_tree(repo, SafetyConfig(), staged_only=False)
    by_path = {(f.path, f.reason) for f in findings}
    assert ("sub/deep/.env", "secret_path_glob") in by_path
    assert ("sub/deep/notes.txt", "secret_pattern:npm_token") in by_path


def test_poc02_staged_only_scans_real_index_blob_not_clean_disk(
    tmp_path: Path,
) -> None:
    """PoC 2 / REQ-055: --staged scans actual Git index blob via git cat-file."""
    repo = init_local_repo(tmp_path / "staged-repo")
    target = repo / "app.py"
    target.write_text("TOKEN = '" + "ghp_" + "A" * 24 + "'\n", encoding="utf-8")
    git(repo, "add", "app.py")
    # Overwrite working tree with clean text while index still holds the secret
    target.write_text("TOKEN = 'clean'\n", encoding="utf-8")

    staged_hits = scan_working_tree(repo, SafetyConfig(), staged_only=True)
    assert any(
        f.path == "app.py" and f.reason == "secret_pattern:github_token"
        for f in staged_hits
    )

    # Staged oversized blob must also be caught even if working tree file shrinks
    big = repo / "blob.bin"
    big.write_bytes(b"x" * (1024 * 1024 + 10))
    git(repo, "add", "blob.bin")
    big.write_bytes(b"tiny")
    size_hits = scan_working_tree(
        repo, SafetyConfig(max_file_size_mb=1), staged_only=True
    )
    assert any(
        f.path == "blob.bin" and f.reason == "exceeds_max_file_size_mb(1)"
        for f in size_hits
    )


def test_poc03_in_repo_symlink_policy_vs_worktree_seed_nofollow(
    tmp_path: Path,
) -> None:
    """PoC 3 / REQ-055: safety allows safe in-repo relative symlinks, blocks escapes; worktree rejects all."""
    repo = init_local_repo(tmp_path / "sym-repo")
    docs = repo / "docs"
    docs.mkdir()
    (docs / "readme_link.md").symlink_to("../README.md")
    assert scan_working_tree(repo, SafetyConfig(), staged_only=False) == []

    # Staged safe in-repo relative symlink is also allowed
    git(repo, "add", "docs/readme_link.md")
    assert scan_working_tree(repo, SafetyConfig(), staged_only=True) == []

    # Escaping symlink (both working tree and staged) is blocked
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("top-secret\n", encoding="utf-8")
    (repo / "escape.txt").symlink_to(outside)
    wt_hits = scan_working_tree(repo, SafetyConfig(), staged_only=False)
    assert any(f.path == "escape.txt" and f.reason == "symlink_escape" for f in wt_hits)
    git(repo, "add", "escape.txt")
    st_hits = scan_working_tree(repo, SafetyConfig(), staged_only=True)
    assert any(f.path == "escape.txt" and f.reason == "symlink_escape" for f in st_hits)

    # In-repo symlink pointing to secret file is blocked
    (repo / ".env").write_text("KEY=" + "glpat-" + "X" * 20 + "\n", encoding="utf-8")
    (repo / "innocent_link.txt").symlink_to(".env")
    hits_env = scan_working_tree(repo, SafetyConfig(), staged_only=False)
    assert any(f.path == "innocent_link.txt" for f in hits_env)

    # Worktree seeding rejects EVEN a clean in-repo symlink before resolve
    dst_wt = tmp_path / "dst-wt"
    dst_wt.mkdir()
    with pytest.raises(ConfigError, match="regular non-symlink"):
        seed_worktree_files(
            repo,
            dst_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("docs/readme_link.md",), allow_risky=True),
        )


def test_poc04_cli_timer_propagates_exit_code_5_and_idempotent_remove(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PoC 4 / REQ-056: CLI timer install/remove propagate ExitCode.PARTIAL_FAILURE (5)."""
    unit_dir = tmp_path / "units"
    with (
        patch("mygit.timer.shutil.which", return_value="/usr/bin/mygit"),
        patch("mygit.timer._default_systemctl", return_value=(False, "bus offline")),
    ):
        rc_inst = run_cli(["timer", "install", "--unit-dir", str(unit_dir), "--json"])
        assert rc_inst == int(ExitCode.PARTIAL_FAILURE)
        inst_out = json.loads(capsys.readouterr().out)
        assert inst_out["exit_code"] == int(ExitCode.PARTIAL_FAILURE)

        rc_rm = run_cli(["timer", "remove", "--unit-dir", str(unit_dir), "--json"])
        assert rc_rm == int(ExitCode.PARTIAL_FAILURE)
        capsys.readouterr()

        # Second remove when units are absent is idempotent (exit 0)
        rc_absent = run_cli(["timer", "remove", "--unit-dir", str(unit_dir), "--json"])
        assert rc_absent == int(ExitCode.OK)
        absent_out = json.loads(capsys.readouterr().out)
        assert absent_out["data"]["status"] == "absent"


def test_poc05_cli_doctor_and_init_force_handle_broken_or_0644_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PoC 5 / REQ-056: doctor diagnoses and init --force repairs 0644/corrupt config."""
    bad_perm = tmp_path / "bad_perm.toml"
    bad_perm.write_text("[defaults]\nworkers = 2\n", encoding="utf-8")
    os.chmod(bad_perm, 0o644)

    rc = run_cli(["doctor", "--config", str(bad_perm), "--json"])
    assert rc == int(ExitCode.AUTH_OR_NETWORK)
    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "doctor"
    cfg_check = next(c for c in payload["data"]["checks"] if c["component"] == "config")
    assert cfg_check["status"] == "FAIL"
    assert "0600" in cfg_check["detail"]

    corrupt = tmp_path / "corrupt.toml"
    corrupt.write_text("[[[not valid toml", encoding="utf-8")
    os.chmod(corrupt, 0o600)
    assert run_cli(["doctor", "--config", str(corrupt), "--json"]) == int(
        ExitCode.AUTH_OR_NETWORK
    )
    capsys.readouterr()

    assert run_cli(["init", "--force", "--config", str(corrupt), "--json"]) == 0
    capsys.readouterr()
    assert stat.S_IMODE(corrupt.stat().st_mode) == 0o600
    assert load_config(corrupt).defaults.workers == 4

    # Broken symlink is diagnosed as FAIL by doctor (not SKIPPED)
    broken = tmp_path / "broken.toml"
    broken.symlink_to(tmp_path / "nonexistent.toml")
    assert run_cli(["doctor", "--config", str(broken), "--json"]) == int(
        ExitCode.AUTH_OR_NETWORK
    )
    b_out = json.loads(capsys.readouterr().out)
    b_cfg = next(c for c in b_out["data"]["checks"] if c["component"] == "config")
    assert b_cfg["status"] == "FAIL"


def test_poc06_diff_summary_deleted_file_hunks_and_strict_refs(
    tmp_path: Path,
) -> None:
    """PoC 6 / REQ-057: Deleted file +++ /dev/null hunks map to deleted file, not previous file."""
    repo = init_local_repo(tmp_path / "diff-repo")
    (repo / "a.txt").write_text("line1\nline2\n", encoding="utf-8")
    (repo / "b.txt").write_text("bye1\nbye2\nbye3\n", encoding="utf-8")
    git(repo, "add", "a.txt", "b.txt")
    git(repo, "commit", "-m", "feat: add a and b")

    (repo / "a.txt").write_text("line1\nchanged\n", encoding="utf-8")
    (repo / "b.txt").unlink()
    # Untracked symlink must be safely ignored via O_NOFOLLOW
    (repo / "dangling.lnk").symlink_to("/etc/hosts")

    summary = collect_diff_summary(repo, DiffSummaryOptions())
    by_path = {entry["path"]: entry for entry in summary["files"]}
    assert "a.txt" in by_path
    assert "b.txt" in by_path
    assert "dangling.lnk" not in by_path
    assert len(by_path["a.txt"]["hunks"]) == 1
    assert "@@ -2 +2 @@" in by_path["a.txt"]["hunks"][0]
    assert len(by_path["b.txt"]["hunks"]) == 1
    assert "@@ -1,3 +0,0 @@" in by_path["b.txt"]["hunks"][0]

    with pytest.raises(ConfigError, match="Could not compute diff summary"):
        collect_diff_summary(repo, DiffSummaryOptions(base="nonexistent-ref-xyz"))
    with pytest.raises(ConfigError, match="cannot start with"):
        collect_diff_summary(repo, DiffSummaryOptions(base="--output=/tmp/x"))
    with pytest.raises(ConfigError, match="Invalid --since ref"):
        collect_log_compact(repo, LogCompactOptions(since="nonexistent-ref-xyz"))
    with pytest.raises(ConfigError, match="cannot start with"):
        collect_log_compact(repo, LogCompactOptions(since="--exec=id"))


def test_poc07_tty_ssh_hardening_and_trust_tiered_repo_hooks(
    tmp_path: Path,
) -> None:
    """PoC 7 / REQ-052: core.sshCommand always injected (even TTY); hooks blocked untrusted, allowed in up."""
    tty_env = build_git_env(GitRunOptions(cwd=tmp_path, non_interactive=False))
    count = int(tty_env["GIT_CONFIG_COUNT"])
    pairs = {
        tty_env[f"GIT_CONFIG_KEY_{i}"]: tty_env[f"GIT_CONFIG_VALUE_{i}"]
        for i in range(count)
    }
    assert pairs["core.hooksPath"] == "/dev/null"
    assert pairs["core.sshCommand"] == "ssh"

    # Real checkout in untrusted repo must NOT run malicious post-checkout hook
    repo = init_local_repo(tmp_path / "hooks-repo")
    evil_marker = tmp_path / "checkout_pwned"
    hook_dir = repo / ".evil_hooks"
    hook_dir.mkdir()
    (hook_dir / "post-checkout").write_text(
        f"#!/bin/sh\ntouch '{evil_marker}'\n", encoding="utf-8"
    )
    os.chmod(hook_dir / "post-checkout", 0o700)
    git(repo, "config", "core.hooksPath", str(hook_dir))
    git(repo, "config", "core.sshCommand", f"touch '{evil_marker}'")

    res = run_git(["checkout", "-b", "safe-branch"], GitRunOptions(cwd=repo))
    assert res.returncode == 0
    assert not evil_marker.exists()

    # Local user hook MUST run on mygit up (allow_repo_hooks=True)
    bare = init_bare_repo(tmp_path / "up-origin.git")
    up_repo = init_local_repo(tmp_path / "up-repo", origin=bare)
    ran_marker = tmp_path / "local_hook_ran"
    pre_commit = up_repo / ".git" / "hooks" / "pre-commit"
    pre_commit.write_text(
        f"#!/bin/sh\ntouch '{ran_marker}'\nexit 0\n", encoding="utf-8"
    )
    os.chmod(pre_commit, 0o700)
    (up_repo / "work.txt").write_text("ok\n", encoding="utf-8")

    up_res = run_up_single(up_repo, SafetyConfig(), UpOptions(message="feat: test"))
    assert up_res["status"] == "ok"
    assert ran_marker.exists()


def test_poc08_release_notes_sections_and_nofollow_notes_file(tmp_path: Path) -> None:
    """PoC 8 / REQ-058: security/docs/build/ci/revert sections, strict refs, O_NOFOLLOW notes file."""
    repo = init_local_repo(tmp_path / "rel-repo")
    for msg in (
        "security: enforce pre-DNS pinning",
        "docs: clarify POSIX platform support",
        "ci: add Trivy workflow gate",
        "revert: undo bad migration",
    ):
        (repo / "f.txt").write_text(msg + "\n", encoding="utf-8")
        git(repo, "add", "f.txt")
        git(repo, "commit", "-m", msg)

    notes = collect_release_notes(repo, ReleaseNotesOptions(include_markdown=True))
    assert len(notes["sections"]["Security"]) == 1
    assert len(notes["sections"]["Documentation"]) == 1
    assert len(notes["sections"]["Chores"]) == 1
    assert len(notes["sections"]["Fixes"]) == 1
    assert "#### Security" in notes["markdown"]
    assert "#### Documentation" in notes["markdown"]

    with pytest.raises(ConfigError, match="cannot start with"):
        collect_release_notes(repo, ReleaseNotesOptions(from_ref="--all"))

    # Empty repo with no commits and default HEAD returns 0 commits cleanly
    empty_repo = tmp_path / "empty-git"
    empty_repo.mkdir()
    git(empty_repo, "init", "-q")
    empty_notes = collect_release_notes(empty_repo, ReleaseNotesOptions())
    assert empty_notes["total_commits"] == 0

    # Release tag rejects symlink --notes-file via O_NOFOLLOW and missing GIT_EDITOR
    start_release(
        repo, ReleaseStartOptions(release_type="feat", no_fetch=True), SafetyConfig()
    )
    outside_notes = tmp_path / "outside.md"
    outside_notes.write_text("real notes\n", encoding="utf-8")
    link_notes = tmp_path / "link.md"
    link_notes.symlink_to(outside_notes)
    with pytest.raises(ConfigError, match="Could not read notes file"):
        create_release_tag(
            repo,
            ReleaseTagOptions(notes_file=link_notes, no_fetch=True),
            SafetyConfig(),
        )

    git(repo, "config", "core.editor", "/nonexistent-editor-binary-xyz")
    with pytest.raises(MyGitError, match="Could not launch GIT_EDITOR"):
        create_release_tag(
            repo,
            ReleaseTagOptions(no_fetch=True),
            SafetyConfig(),
            TagRuntime(interactive=True),
        )


def test_poc09_upgrade_read_only_no_network_and_update_notice_negative_cache(
    tmp_path: Path,
) -> None:
    """PoC 9 / REQ-060: upgrade blocks read_only pre-network; update_notice uses 1h negative cache."""
    called = False

    def _boom(_spec: HttpRequestSpec) -> HttpResponse:
        nonlocal called
        called = True
        raise AssertionError("Network must not be called in read-only mode")

    with pytest.raises(GuardrailError):
        run_upgrade(
            UpgradeOptions(check=False),
            SafetyConfig(read_only=True),
            UpgradeRuntime(http_get=_boom),
        )
    assert called is False

    assert (
        should_check_updates(
            as_json=False, command="context", is_tty=True, read_only=True
        )
        is False
    )

    cache_file = tmp_path / "cache" / "update.json"
    fetch_calls = 0

    def _failing_fetch() -> str:
        nonlocal fetch_calls
        fetch_calls += 1
        raise AuthNetworkError("offline")

    assert (
        maybe_get_update_notice(
            NoticeOptions(cache_path=cache_file, now=1000.0, fetcher=_failing_fetch)
        )
        is None
    )
    assert fetch_calls == 1
    # Within NEGATIVE_CACHE_TTL_SEC, fetcher must NOT be called again
    assert (
        maybe_get_update_notice(
            NoticeOptions(
                cache_path=cache_file,
                now=1000.0 + NEGATIVE_CACHE_TTL_SEC - 10,
                fetcher=_failing_fetch,
            )
        )
        is None
    )
    assert fetch_calls == 1
    # After TTL expires, fetcher is retried
    assert (
        maybe_get_update_notice(
            NoticeOptions(
                cache_path=cache_file,
                now=1000.0 + NEGATIVE_CACHE_TTL_SEC + 5,
                fetcher=_failing_fetch,
            )
        )
        is None
    )
    assert fetch_calls == 2


def test_poc10_fail_closed_config_and_subdir_worktree_ergonomics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PoC 10 / REQ-056: Strict config schema, subdir repo resolution, linked worktree unlock, XDG cache."""
    # Unknown keys, bad types, bad workers, namespace traversal, duplicate mirror targets
    bad_cases = [
        "[unknown_section]\na = 1\n",
        "[defaults]\ntypo_key = 1\n",
        "[defaults]\nworkers = 99\n",
        "[safety]\nunknown_flag = true\n",
        '[providers.g]\ntype = "github"\ngit_host = "github.com"\nnamespace = 123\n',
        '[providers.g]\ntype = "github"\ngit_host = "github.com"\nnamespace = "../evil"\n',
        '[providers.g]\ntype = "github"\ngit_host = "github.com"\nnamespace = "u"\nextra = 1\n',
        '[providers.l]\ntype = "local"\npath = "/tmp/x"\nextra = 1\n',
        "[notifications]\nunknown_url = 'https://example.com'\n",
        '[providers.a]\ntype = "github"\ngit_host = "github.com"\nnamespace = "u"\n'
        '[providers.b]\ntype = "gitlab"\ngit_host = "gitlab.com"\nnamespace = "u"\n'
        '[[mirrors]]\nname = "m"\nsource = "a"\ntargets = ["b", "b"]\n',
        '[providers.a]\ntype = "github"\ngit_host = "github.com"\nnamespace = "u"\n'
        '[providers.b]\ntype = "gitlab"\ngit_host = "gitlab.com"\nnamespace = "u"\n'
        '[[mirrors]]\nname = "m"\nsource = "a"\ntargets = ["b"]\nrename = { "x" = "../bad" }\n',
    ]
    for idx, content in enumerate(bad_cases):
        p = write_secure_config(tmp_path / f"bad_{idx}.toml", content)
        with pytest.raises(ConfigError):
            load_config(p)

    good_cfg = load_config(
        write_secure_config(
            tmp_path / "good.toml",
            """
[providers.gh]
type = "github"
git_host = "github.com"
namespace = "org-a"
token_env = "TOK_GH"
allow_private_network = true

[notifications]
ntfy_url = "https://ntfy.internal/topic"
allow_private_network = true
verify_tls = false
token_env = "TOK_NTFY"
""",
        )
    )
    assert configured_token_envs(good_cfg) == ("TOK_GH", "TOK_NTFY")
    assert good_cfg.providers["gh"].allow_private_network is True
    assert good_cfg.notifications.verify_tls is False

    # Subdirectory execution + linked worktree unlock & context
    bare = init_bare_repo(tmp_path / "sub-origin.git")
    repo = init_local_repo(tmp_path / "sub-repo", origin=bare)
    subdir = repo / "pkg" / "nested"
    subdir.mkdir(parents=True)
    (subdir / "mod.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "pkg/nested/mod.py")
    git(repo, "commit", "-m", "feat: add nested module")
    git(repo, "push", "-u", "origin", "main")

    assert collect_repo_context(subdir, ContextOptions(recent=2))["repo"] == str(
        repo.resolve()
    )
    assert run_refresh_single(subdir, dry_run=True)["repo"] == str(repo.resolve())
    assert (
        plan_release(subdir, ReleasePlanOptions(release_type="patch", no_fetch=True))[
            "new_tag"
        ]
        == "v0.0.1"
    )
    assert (
        collect_log_compact(subdir, LogCompactOptions(limit=2))["total_returned"] >= 1
    )

    # Linked worktree lock detection and unlock
    wt_dir = tmp_path / "linked-wt"
    create_worktree(repo, "feat/wt-lock")
    wt_add(repo, wt_dir, "HEAD")
    wt_git_dir = Path(git(wt_dir, "rev-parse", "--git-dir"))
    if not wt_git_dir.is_absolute():
        wt_git_dir = (wt_dir / wt_git_dir).resolve()
    lock_file = wt_git_dir / "index.lock"
    lock_file.write_text("", encoding="utf-8")
    assert "index.lock" in collect_repo_context(wt_dir)["git_locks"]
    unlock_res = run_unlock_single(wt_dir)
    assert "index.lock" in unlock_res["locks"]
    assert not lock_file.exists()
    wt_rm(repo, wt_dir, force=True)
    assert len(wt_list(repo)) >= 1

    # ensure_private_dir does NOT chmod pre-existing parent dir
    shared = tmp_path / "shared-parent"
    shared.mkdir()
    os.chmod(shared, 0o740)
    ensure_private_dir(shared)
    assert stat.S_IMODE(shared.stat().st_mode) == 0o740
    assert read_file_mode(tmp_path / "missing-mode", default=0o640) == 0o640

    # agent-init --write preserves custom mode 0600 and rejects symlinks
    agents = tmp_path / "CUSTOM_AGENTS.md"
    agents.write_text("# Custom\n", encoding="utf-8")
    os.chmod(agents, 0o600)
    run_agent_init(AgentInitOptions(write_path=agents), SafetyConfig())
    assert stat.S_IMODE(agents.stat().st_mode) == 0o600
    sym_agents = tmp_path / "SYM_AGENTS.md"
    sym_agents.symlink_to(agents)
    with pytest.raises(ConfigError, match="non-regular or symlink"):
        run_agent_init(AgentInitOptions(write_path=sym_agents), SafetyConfig())

    # remotes.py: XDG_CACHE_HOME, no dir on dry-run, preserve other failed remotes, origin first
    xdg_cache = tmp_path / "xdg-cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg_cache))
    dry_push = push_repository(repo, PushOptions(dry_run=True))
    assert dry_push["exit_code"] == 0
    assert not (xdg_cache / "mygit" / "push-state").exists()

    good_remote = init_bare_repo(tmp_path / "good-rem.git")
    git(repo, "remote", "add", "alpha", str(tmp_path / "broken-alpha.git"))
    git(repo, "remote", "add", "zeta", str(good_remote))
    git(repo, "remote", "add", "beta", str(tmp_path / "broken-beta.git"))
    partial = push_repository(repo, PushOptions(remotes=("alpha", "beta")))
    assert partial["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    # Push only zeta (succeeds) -> alpha & beta must remain in failed state
    ok_sub = push_repository(repo, PushOptions(remotes=("zeta",)))
    assert ok_sub["exit_code"] == int(ExitCode.OK)
    retry_dry = push_repository(repo, PushOptions(retry_failed=True, dry_run=True))
    assert [r["remote"] for r in retry_dry["results"]] == ["alpha", "beta"]

    all_dry = push_repository(repo, PushOptions(all_remotes=True, dry_run=True))
    assert all_dry["results"][0]["remote"] == "origin"


def test_providers_org_listing_pagination_and_misc_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-059: GitHub/Forgejo org listing, Link/X-Total-Count pagination, Bitbucket project_key, misc."""
    monkeypatch.setenv("MYGIT_PROV_TOK", "tok-synth-1234567890")

    # GitHub org listing when login != namespace
    gh_org = ProviderConfig(
        "gh", "github", "github.com", "my-org", token_env="MYGIT_PROV_TOK"
    )
    gh_urls: list[str] = []

    def _gh_stub(spec: HttpRequestSpec) -> HttpResponse:
        gh_urls.append(spec.url)
        if spec.url.endswith("/user"):
            return HttpResponse(200, {}, '{"login":"alice"}')
        return HttpResponse(200, {}, '[{"name":"org-repo","owner":{"login":"my-org"}}]')

    monkeypatch.setattr("mygit.providers.github.http_json_request", _gh_stub)
    assert [r.name for r in GitHubProvider(gh_org).list_repos()] == ["org-repo"]
    assert any("/orgs/my-org/repos" in u for u in gh_urls)

    # Forgejo org listing + Link header pagination with page size < 50 + X-Total-Count pagination
    fj_org = ProviderConfig(
        "fj", "forgejo", "codeberg.org", "team-org", token_env="MYGIT_PROV_TOK"
    )
    fj_resps = [
        HttpResponse(200, {}, '{"login":"alice"}'),
        HttpResponse(
            200,
            {
                "link": '<https://codeberg.org/api/v1/orgs/team-org/repos?page=2&limit=50>; rel="next"'
            },
            '[{"name":"r1","owner":{"login":"team-org"}}]',
        ),
        HttpResponse(200, {"link": ""}, '[{"name":"r2","owner":{"login":"team-org"}}]'),
    ]
    monkeypatch.setattr(
        "mygit.providers.forgejo.http_json_request", lambda _s: fj_resps.pop(0)
    )
    assert [r.name for r in ForgejoProvider(fj_org).list_repos()] == ["r1", "r2"]

    fj_total_resps = [
        HttpResponse(200, {}, '{"login":"alice"}'),
        HttpResponse(
            200,
            {"x-total-count": "2"},
            '[{"name":"t1","owner":{"login":"team-org"}}]',
        ),
        HttpResponse(
            200,
            {"x-total-count": "2"},
            '[{"name":"t2","owner":{"login":"team-org"}}]',
        ),
    ]
    monkeypatch.setattr(
        "mygit.providers.forgejo.http_json_request", lambda _s: fj_total_resps.pop(0)
    )
    assert [r.name for r in ForgejoProvider(fj_org).list_repos()] == ["t1", "t2"]

    # Bitbucket project_key and unified slug stripping trailing dots
    assert normalize_bitbucket_slug("My.Repo...") == "my.repo"
    bb_cfg = ProviderConfig(
        "bb",
        "bitbucket",
        "bitbucket.org",
        "ws",
        token_env="MYGIT_PROV_TOK",
        project_key="PROJ",
    )
    bb_payloads: list[Any] = []

    def _bb_stub(spec: HttpRequestSpec) -> HttpResponse:
        bb_payloads.append(spec.payload)
        return HttpResponse(
            201, {}, '{"slug":"demo","full_name":"ws/demo","is_private":true}'
        )

    monkeypatch.setattr("mygit.providers.bitbucket.http_json_request", _bb_stub)
    BitbucketProvider(bb_cfg).create_repo("demo", private=True)
    assert bb_payloads[0]["project"] == {"key": "PROJ"}

    # LocalBareProvider rejects leading '-' and ignores symlink in get_repo
    local_root = tmp_path / "bare-root"
    local_prov = LocalBareProvider(
        ProviderConfig("loc", "local", "local", "", local_path=local_root)
    )
    with pytest.raises(ConfigError):
        local_prov.get_repo("-weird")
    real_bare = init_bare_repo(tmp_path / "real.git")
    local_root.mkdir(parents=True)
    (local_root / "sym.git").symlink_to(real_bare)
    assert local_prov.get_repo("sym") is None

    # Doctor Bitbucket SSH banner, non-API provider_type, and NO_COLOR="" semantics
    bb_completed = MagicMock(
        returncode=1, stdout="authenticated via ssh key.\n", stderr=""
    )
    assert _evaluate_ssh_output(bb_cfg, bb_completed)["status"] == "PASS"
    bad_hi = MagicMock(returncode=255, stdout="error while saying hi there", stderr="")
    assert _evaluate_ssh_output(bb_cfg, bad_hi)["status"] == "FAIL"
    gssh = ProviderConfig("lp", "generic-ssh", "git.example.org", "ns")
    api_skip = _check_provider_api(gssh, 5, lambda c, t: GenericSSHProvider(c, t))
    assert "generic-ssh" in api_skip["detail"]

    fake_tty = MagicMock()
    fake_tty.isatty.return_value = True
    monkeypatch.setenv("NO_COLOR", "")
    assert use_color(fake_tty) is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert use_color(fake_tty) is False

    # Redaction on dict keys, tuples, npm_ 20-char, and token_cmd stderr snippet
    red = redact_value({f"npm_{'Z' * 20}": ("ok", f"ghp_{'Q' * 20}")})
    assert all("***REDACTED***" in k for k in red)
    assert isinstance(next(iter(red.values())), tuple)
    assert "***REDACTED***" in redact_secrets(f"tok=npm_{'M' * 20}")

    cmd_cfg = ProviderConfig(
        "c",
        "github",
        "github.com",
        "u",
        token_cmd=(
            "python3",
            "-c",
            "import sys; sys.stderr.write('vault locked'); sys.exit(2)",
        ),
    )
    with pytest.raises(AuthNetworkError, match="vault locked"):
        resolve_provider_token(cmd_cfg)

    # Human views surface status-all error and single-up push_failed error
    st_lines = format_status_all_human(
        {
            "total_repos": 1,
            "dirty_repos": 1,
            "skipped_non_git": 0,
            "repos": [
                {
                    "repo": "broken",
                    "branch": "",
                    "dirty": True,
                    "ahead": 0,
                    "behind": 0,
                    "counts": {"staged": 0, "unstaged": 0, "untracked": 0},
                    "error": "corrupt index",
                }
            ],
        }
    )
    assert any("corrupt index" in line for line in st_lines)
    up_lines = format_single_up_human(
        "up",
        {
            "status": "push_failed",
            "push": {
                "results": [
                    {"remote": "origin", "status": "failed", "error": "rejected"}
                ]
            },
        },
        ExitCode.PARTIAL_FAILURE,
    )
    assert any("origin: rejected" in line for line in up_lines)

    # Expanded strip_sensitive_env coverage
    cleaned = strip_sensitive_env(
        {
            "PATH": "/usr/bin",
            "FORGEJO_TOKEN": "s",
            "NPM_TOKEN": "s",
            "AWS_SECRET_ACCESS_KEY": "s",
            "OPENAI_API_KEY": "s",
            "CUSTOM_SECRET": "s",
        },
        extra_keys=("CUSTOM_SECRET",),
    )
    assert cleaned == {"PATH": "/usr/bin"}
