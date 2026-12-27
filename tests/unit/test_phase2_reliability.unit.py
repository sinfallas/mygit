"""Phase 2 reliability, anti-symlink, redaction, concurrency, and loopback HTTP tests."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from helpers import init_local_repo, write_secure_config

from mygit.cli import run_cli
from mygit.config import (
    AppConfig,
    MirrorPipelineConfig,
    NotificationsConfig,
    ProviderConfig,
    SafetyConfig,
    load_config,
)
from mygit.doctor import init_config_file, run_doctor
from mygit.errors import (
    AuthNetworkError,
    ConfigError,
    ExitCode,
    GuardrailError,
    MyGitError,
    redact_secrets,
    redact_value,
)
from mygit.fs_safety import (
    atomic_write_text,
    parse_ahead_behind,
    parse_porcelain_counts,
    read_regular_nofollow,
    strip_sensitive_env,
    validate_workers,
)
from mygit.git_runner import GitResult, GitRunOptions, run_git
from mygit.mirror import MirrorSyncOptions, _update_bare_clone, mirror_sync
from mygit.notifications import dispatch_mirror_notifications
from mygit.providers.base import ProviderClient, RepoInfo
from mygit.providers.bitbucket import BitbucketProvider
from mygit.providers.forgejo import ForgejoProvider
from mygit.remotes import RemoteSyncOptions, sync_local_remotes
from mygit.reporting import CommandOutcome, format_json_envelope
from mygit.safety import _scan_file_content
from mygit.status_views import StatusAllOptions, _branch_from_header, collect_status_all
from mygit.timer import TimerInstallOptions, _build_exec_start, timer_remove
from mygit.worktree_ops import WorktreeSeedOptions, seed_worktree_files


class _LoopbackHandler(BaseHTTPRequestHandler):
    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/api/v1/user":
            self._send_json(200, {"login": "alice"})
            return
        if self.path.startswith("/api/v1/user/repos"):
            self._send_json(
                200,
                [{"name": "fj-app", "owner": {"login": "alice"}, "private": True}],
            )
            return
        if self.path.startswith("/2.0/repositories/team"):
            self._send_json(
                200,
                {
                    "values": [
                        {
                            "slug": "bb-app",
                            "is_private": True,
                            "full_name": "team/bb-app",
                        }
                    ]
                },
            )
            return
        self._send_json(200, {"ok": True})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        self._send_json(200, {"delivered": True})


def _start_loopback_server() -> tuple[HTTPServer, str]:
    server = HTTPServer(("127.0.0.1", 0), _LoopbackHandler)
    port = server.server_address[1]
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def test_fs_safety_atomic_nofollow_workers_and_porcelain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEG-09/ARQ-05/ARQ-09: atomic write, O_NOFOLLOW, worker caps, and porcelain."""
    secret_file = tmp_path / "state.json"
    atomic_write_text(secret_file, '{"ok":true}', mode=0o600)
    assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    text, mode = read_regular_nofollow(secret_file)
    assert text == '{"ok":true}'
    assert mode == 0o600

    link = tmp_path / "link.json"
    link.symlink_to(secret_file)
    with pytest.raises(OSError, match="symbolic links"):
        read_regular_nofollow(link)
    with pytest.raises(ConfigError):
        load_config(link)

    assert validate_workers(4) == 4
    for bad in (0, -1, 33, True):
        with pytest.raises(ConfigError):
            validate_workers(bad)

    monkeypatch.setenv("UV_PUBLISH_TOKEN", "pypi-" + "secret-token-value-1234")
    monkeypatch.setenv("MYGIT_GITHUB_TOKEN", "ghp_" + "secretvalue1234567890")
    cleaned = strip_sensitive_env()
    assert "UV_PUBLISH_TOKEN" not in cleaned
    assert "MYGIT_GITHUB_TOKEN" not in cleaned

    assert parse_ahead_behind("## main...origin/main [ahead 2, behind 1]") == (2, 1)
    assert parse_porcelain_counts(["M  a.py", " M b.py", "?? c.py"]) == {
        "staged": 1,
        "unstaged": 1,
        "untracked": 1,
    }


def test_seg_06_extended_redaction_and_reporting() -> None:
    """SEG-06: redact Basic auth, pypi, Slack, AIza, sk-, PEM, and nested data."""
    pypi_fixture = "pypi-" + "AgEIcHlwaS5vcmcCJDEyMzQ1Njc4OTA"
    samples = [
        "Authorization: Basic dXNlcjpwYXNz",
        pypi_fixture,
        "AKIA" + "1234567890ABCDEF",
        "xoxb-" + "1234567890-abcdef",
        "AIza" + "SyA12345678901234567890123456789",
        "sk-" + "1234567890abcdefghijklmno",
        "-----BEGIN " + "PRIVATE KEY-----\nabc\n-----END " + "PRIVATE KEY-----",
    ]
    for sample in samples:
        out = redact_secrets(sample)
        assert "***REDACTED***" in out
    nested = redact_value({"k": [pypi_fixture]})
    assert nested == {"k": ["***REDACTED***"]}
    env = format_json_envelope(
        CommandOutcome(
            command="test",
            data={"detail": "Authorization: Basic dXNlcjpwYXNz"},
            hints=[f"token {pypi_fixture}"],
        )
    )
    assert "dXNlcjpwYXNz" not in env
    assert "pypi-AgEI" not in env


def test_seg_07_and_seg_05_safety_fail_closed_and_symlink_seed(tmp_path: Path) -> None:
    """SEG-07/SEG-05: unreadable file fails closed, UTF-16 scanned, symlink seed blocked."""
    assert _scan_file_content(tmp_path / "does-not-exist.txt") == "unreadable_file"

    utf16_secret = tmp_path / "creds.txt"
    utf16_secret.write_bytes(
        ("TOKEN=" + "pypi-" + "AgEIcHlwaS5vcmcCJDEyMzQ1Njc4OTA").encode("utf-16")
    )
    assert _scan_file_content(utf16_secret) == "pypi_token"

    src = tmp_path / "src"
    wt = tmp_path / "wt"
    src.mkdir()
    wt.mkdir()
    (src / ".env").write_text("SECRET=1", encoding="utf-8")
    (src / "safe.txt").symlink_to(src / ".env")
    with pytest.raises(ConfigError, match="regular non-symlink"):
        seed_worktree_files(
            src,
            wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("safe.txt",)),
        )

    outside = tmp_path / "outside.txt"
    outside.write_text("original", encoding="utf-8")
    (src / "ok.txt").write_text("hello", encoding="utf-8")
    (wt / "ok.txt").symlink_to(outside)
    with pytest.raises(GuardrailError, match="symlink"):
        seed_worktree_files(
            src,
            wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("ok.txt",)),
        )
    assert outside.read_text(encoding="utf-8") == "original"


def test_seg_10_timer_systemd_escaping_and_remove_exit_5(tmp_path: Path) -> None:
    """SEG-10: systemd ExecStart escapes %, quotes spaces, adds --, and fails with exit 5."""
    opts = TimerInstallOptions(
        mygit_bin="/opt/my git/mygit",
        config_path=tmp_path / "100%" / "cfg.toml",
        pipeline="daily-sync",
    )
    exec_start = _build_exec_start(opts)
    assert '"/opt/my git/mygit"' in exec_start
    assert "100%%" in exec_start
    assert "-- daily-sync" in exec_start

    with pytest.raises(ConfigError, match="Invalid timer pipeline"):
        _build_exec_start(
            TimerInstallOptions(pipeline="--force", mygit_bin="/usr/bin/mygit")
        )

    udir = tmp_path / "units"
    udir.mkdir()
    (udir / "mygit-mirror.service").write_text("[Unit]\n", encoding="utf-8")
    res = timer_remove(
        SafetyConfig(),
        unit_dir=udir,
        systemctl_runner=lambda _a: (False, "bus down"),
    )
    assert res["exit_code"] == int(ExitCode.PARTIAL_FAILURE)


def test_qa_06_status_views_error_and_branch_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA-06/ARQ-05: status-all surfaces git status failures and parses header branches."""
    assert _branch_from_header("## main...origin/main [ahead 1]") == "main"
    assert _branch_from_header("## No commits yet on develop") == "develop"
    assert _branch_from_header("## HEAD (no branch)") == "HEAD"

    parent = tmp_path / "repos"
    parent.mkdir()
    init_local_repo(parent / "alpha")
    monkeypatch.setattr(
        "mygit.status_views.run_git",
        lambda _args, _opts=None: GitResult(128, "", "corrupt index", 1),
    )
    res = collect_status_all(parent, StatusAllOptions(workers=2))
    assert res["repos"][0]["dirty"] is True
    assert res["repos"][0]["error"] == "corrupt index"


def test_qa_06_git_runner_stdout_redaction_and_mirror_show_ref_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEG-06/SEG-15/ARQ-05: stdout redacted, show-ref error raised, workers=0 rejected."""
    res = run_git(
        ["--version"],
        GitRunOptions(secrets_to_redact=("version",)),
    )
    assert res.returncode == 0
    assert "***REDACTED***" in res.stdout

    bare = tmp_path / "cache" / "src" / "repo.git"
    bare.mkdir(parents=True)
    monkeypatch.setattr(
        "mygit.mirror.run_git_checked",
        lambda *_a, **_k: GitResult(0, "", "", 1),
    )
    monkeypatch.setattr(
        "mygit.mirror.run_git",
        lambda *_a, **_k: GitResult(128, "", "fatal: corrupt refs", 1),
    )
    with pytest.raises(MyGitError, match="show-ref failed"):
        _update_bare_clone(bare, "https://github.com/org/repo.git", 10)

    src_cfg = ProviderConfig("s", "github", "github.com", "a")
    dst_cfg = ProviderConfig("d", "gitlab", "gitlab.com", "b")
    app = AppConfig(
        config_path=tmp_path / "c.toml",
        providers={"s": src_cfg, "d": dst_cfg},
        mirrors=(MirrorPipelineConfig("m", "s", ("d",)),),
    )

    class _EmptyClient(ProviderClient):
        def check_auth(self) -> dict[str, Any]:
            return {}

        def list_repos(self) -> list[RepoInfo]:
            return []

        def get_repo(self, name: str) -> RepoInfo | None:
            return None

        def create_repo(
            self, name: str, *, private: bool, description: str = ""
        ) -> RepoInfo:
            raise AssertionError("unused")

    with pytest.raises(ConfigError):
        mirror_sync(
            app,
            MirrorSyncOptions(workers=0),
            client_factory=lambda cfg, _t: _EmptyClient(cfg, 10),
        )


def test_seg_14_service_layer_read_only_and_doctor_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEG-14/QA-06: service-layer ensure_writable + doctor global probe budget."""
    ro = SafetyConfig(read_only=True)
    with pytest.raises(GuardrailError):
        init_config_file(tmp_path / "cfg.toml", safety=ro)

    repo = init_local_repo(tmp_path / "repo")
    app = AppConfig(config_path=tmp_path / "cfg.toml", safety=ro)
    with pytest.raises(GuardrailError):
        sync_local_remotes(repo, app, RemoteSyncOptions())

    cfg_path = write_secure_config(
        tmp_path / "doctor.toml",
        '[providers.a]\ntype = "github"\ngit_host = "github.com"\nnamespace = "a"\n'
        '[providers.b]\ntype = "gitlab"\ngit_host = "gitlab.com"\nnamespace = "b"\n',
    )
    monkeypatch.setattr("mygit.doctor._MAX_DOCTOR_PROBE_BUDGET_SEC", 0.0)
    doc = run_doctor(
        cfg_path,
        ssh_probe=lambda p: {"component": p.name, "status": "PASS", "detail": "ok"},
    )
    assert any("timeout budget exhausted" in c["detail"] for c in doc["checks"])


def test_qa_05_real_loopback_http_forgejo_bitbucket_notifications(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QA-05: real stdlib HTTP loopback calls for Forgejo, Bitbucket, and notifications."""
    server, base = _start_loopback_server()
    try:
        monkeypatch.setenv("MYGIT_LB_TOK", "tok-loopback-synthetic-1234")
        fj = ForgejoProvider(
            ProviderConfig(
                name="fj",
                provider_type="forgejo",
                git_host="127.0.0.1",
                namespace="alice",
                base_url=base,
                token_env="MYGIT_LB_TOK",
                allow_insecure_http=True,
            )
        )
        assert [r.name for r in fj.list_repos()] == ["fj-app"]

        bb = BitbucketProvider(
            ProviderConfig(
                name="bb",
                provider_type="bitbucket",
                git_host="127.0.0.1",
                namespace="team",
                base_url=f"{base}/2.0",
                token_env="MYGIT_LB_TOK",
                allow_insecure_http=True,
            )
        )
        assert [r.name for r in bb.list_repos()] == ["bb-app"]

        notifs = dispatch_mirror_notifications(
            NotificationsConfig(
                heartbeat_url=f"{base}/hc",
                webhook_url=f"{base}/hook",
                ntfy_url=f"{base}/ntfy",
                allow_insecure_http=True,
                timeout_sec=5,
            ),
            {"exit_code": 0, "summary": {"synced": 1}},
            dry_run=False,
        )
        assert len(notifs) == 3
        assert all(n["status"] == "ok" for n in notifs)
    finally:
        server.shutdown()
        server.server_close()


def test_qa_02_cli_read_only_and_quiet_ok(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """QA-02: cover cli ensure_writable gates and --quiet-ok paths."""
    cfg_path = write_secure_config(tmp_path / "ro.toml", "[safety]\nread_only = true\n")
    repo = init_local_repo(tmp_path / "r")
    for args in (
        ["up", "--config", str(cfg_path), "--json"],
        ["refresh", "--config", str(cfg_path), "--json"],
        ["remotes", "sync", "--config", str(cfg_path), "--json"],
        ["wt", "clean", "--config", str(cfg_path), "--json"],
    ):
        assert run_cli(args, cwd=repo) == int(ExitCode.GUARDRAIL_BLOCKED)
    _ = capsys.readouterr()

    rw_cfg = write_secure_config(tmp_path / "rw.toml", "[safety]\nread_only = false\n")
    assert (
        run_cli(
            ["refresh", "--config", str(rw_cfg), "--dry-run", "--quiet-ok", "--json"],
            cwd=repo,
        )
        == 0
    )
    assert run_cli(
        ["mirror", "status", "--config", str(tmp_path / "missing.toml")], cwd=repo
    ) == int(ExitCode.USAGE_OR_CONFIG)
    assert (
        run_cli(
            ["up", "--config", str(rw_cfg), "--dry-run", "--quiet-ok", "--json"],
            cwd=repo,
        )
        == 0
    )
    assert (
        run_cli(
            ["push", "--config", str(rw_cfg), "--dry-run", "--quiet-ok", "--json"],
            cwd=repo,
        )
        == 0
    )
    _ = capsys.readouterr()


def test_qa_06_git_runner_killpg_terminates_timed_out_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA-06: run_git uses start_new_session and kills timed-out process groups."""
    fake_git = tmp_path / "fake-git"
    fake_git.write_text("#!/bin/sh\nsleep 3\n", encoding="utf-8")
    os.chmod(fake_git, 0o700)
    monkeypatch.setattr("mygit.git_runner._resolve_binary", lambda _name: str(fake_git))
    started = time.monotonic()
    with pytest.raises(AuthNetworkError, match=r"Timed out \(1s\) running git fetch"):
        run_git(["fetch"], GitRunOptions(timeout_sec=1))
    assert (time.monotonic() - started) < 2.5
