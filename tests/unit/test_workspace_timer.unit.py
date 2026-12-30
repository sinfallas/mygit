"""Unit tests for workspace bulk cloning (REQ-034) and systemd timers (REQ-035)."""

from __future__ import annotations

import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from helpers import init_bare_repo, init_local_repo

from mygit import timer as timer_mod
from mygit.config import AppConfig, DefaultsConfig, ProviderConfig, SafetyConfig
from mygit.errors import AuthNetworkError, ConfigError, ExitCode, GuardrailError
from mygit.git_runner import GitResult
from mygit.providers.base import ProviderClient, RepoInfo
from mygit.timer import (
    SERVICE_UNIT_NAME,
    TIMER_UNIT_NAME,
    TimerInstallOptions,
    default_systemd_user_dir,
    render_service_unit,
    render_timer_unit,
    timer_install,
    timer_remove,
    timer_status,
)
from mygit.workspace import WorkspaceCloneOptions, clone_provider_workspace


class _FakeProviderClient(ProviderClient):
    """In-memory provider stub for REQ-034 workspace cloning tests."""

    def __init__(
        self,
        config: ProviderConfig,
        repos: list[RepoInfo],
        *,
        api: bool = True,
    ) -> None:
        super().__init__(config)
        self._repos = repos
        self._api = api

    @property
    def supports_api(self) -> bool:
        return self._api

    def check_auth(self) -> dict[str, Any]:
        return {"status": "OK"}

    def list_repos(self) -> list[RepoInfo]:
        return list(self._repos)

    def get_repo(self, name: str) -> RepoInfo | None:
        return None

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        raise NotImplementedError(name)


def _make_bare_with_commit(base: Path, name: str) -> Path:
    bare = init_bare_repo(base / "remotes" / f"{name}.git")
    init_local_repo(base / "seed" / name, origin=bare)
    return bare


def _make_config(
    tmp_path: Path,
    *,
    read_only: bool = False,
    provider_type: str = "github",
) -> AppConfig:
    provider = ProviderConfig(
        name="gh",
        provider_type=provider_type,
        git_host="github.com",
        namespace="demo",
    )
    return AppConfig(
        config_path=tmp_path / "config.toml",
        defaults=DefaultsConfig(workers=2, git_timeout_sec=30, http_timeout_sec=10),
        safety=SafetyConfig(read_only=read_only),
        providers={"gh": provider},
    )


def _make_repo(
    name: str,
    url: str,
    *,
    private: bool = False,
    fork: bool = False,
    archived: bool = False,
) -> RepoInfo:
    return RepoInfo(
        name=name,
        full_path=f"demo/{name}",
        ssh_url=url,
        private=private,
        fork=fork,
        archived=archived,
    )


def _seed_workspace_repos(base: Path, names: tuple[str, ...]) -> list[RepoInfo]:
    return [_make_repo(name, str(_make_bare_with_commit(base, name))) for name in names]


def test_workspace_clone_parallel_sorted(tmp_path: Path) -> None:
    """REQ-034: clone real local bare repos in parallel in deterministic order."""
    repos = _seed_workspace_repos(tmp_path, ("z-repo", "a-repo", "m-repo"))
    cfg = _make_config(tmp_path)
    target = tmp_path / "workspace"

    def factory(prov: ProviderConfig, timeout: int) -> ProviderClient:
        return _FakeProviderClient(prov, repos)

    opts = WorkspaceCloneOptions(provider_name="gh", target_dir=target, workers=2)
    report = clone_provider_workspace(cfg, opts, client_factory=factory)

    assert report["exit_code"] == int(ExitCode.OK)
    assert report["provider"] == "gh"
    assert report["target_dir"] == str(target)
    assert [row["repo"] for row in report["results"]] == ["a-repo", "m-repo", "z-repo"]
    assert [row["status"] for row in report["results"]] == [
        "CLONED",
        "CLONED",
        "CLONED",
    ]
    assert report["summary"] == {
        "cloned": 3,
        "skipped": 0,
        "would_clone": 0,
        "failed": 0,
    }
    assert (target / "a-repo" / "README.md").is_file()
    assert (target / "m-repo" / "README.md").is_file()
    assert (target / "z-repo" / "README.md").is_file()


def test_workspace_clone_skip_exists_sequential(tmp_path: Path) -> None:
    """REQ-034: existing repo directories report SKIPPED_EXISTS sequentially."""
    target = tmp_path / "existing-ws"
    (target / "a-repo").mkdir(parents=True)
    (target / "b-repo").mkdir(parents=True)
    repos = [
        _make_repo("b-repo", str(tmp_path / "b-repo.git")),
        _make_repo("a-repo", str(tmp_path / "a-repo.git")),
    ]
    cfg = _make_config(tmp_path)
    opts = WorkspaceCloneOptions(provider_name="gh", target_dir=target, workers=1)
    report = clone_provider_workspace(
        cfg,
        opts,
        client_factory=lambda prov, _t: _FakeProviderClient(prov, repos),
    )

    assert report["exit_code"] == int(ExitCode.OK)
    assert [(r["repo"], r["status"]) for r in report["results"]] == [
        ("a-repo", "SKIPPED_EXISTS"),
        ("b-repo", "SKIPPED_EXISTS"),
    ]
    assert report["summary"] == {
        "cloned": 0,
        "skipped": 2,
        "would_clone": 0,
        "failed": 0,
    }


def test_workspace_clone_dry_run_allowed_in_read_only(tmp_path: Path) -> None:
    """REQ-034: dry-run previews WOULD_CLONE and SKIPPED_EXISTS without writing."""
    target = tmp_path / "dry-ws"
    (target / "alpha").mkdir(parents=True)
    repos = [
        _make_repo("beta", str(tmp_path / "beta.git")),
        _make_repo("alpha", str(tmp_path / "alpha.git")),
    ]
    cfg = _make_config(tmp_path, read_only=True)
    opts = WorkspaceCloneOptions(
        provider_name="gh", target_dir=target, workers=2, dry_run=True
    )
    report = clone_provider_workspace(
        cfg,
        opts,
        client_factory=lambda prov, _t: _FakeProviderClient(prov, repos),
    )

    assert report["exit_code"] == int(ExitCode.OK)
    assert [(r["repo"], r["status"]) for r in report["results"]] == [
        ("alpha", "SKIPPED_EXISTS"),
        ("beta", "WOULD_CLONE"),
    ]
    assert report["summary"] == {
        "cloned": 0,
        "skipped": 1,
        "would_clone": 1,
        "failed": 0,
    }
    assert not (target / "beta").exists()


def test_workspace_clone_filters_globs_and_flags(tmp_path: Path) -> None:
    """REQ-034: include/exclude globs and visibility/fork/archived flags filter."""
    good_bare = _make_bare_with_commit(tmp_path, "app-api")
    repos = [
        _make_repo("app-api", str(good_bare)),
        _make_repo("app-secret", str(good_bare), private=True),
        _make_repo("app-fork", str(good_bare), fork=True),
        _make_repo("app-old", str(good_bare), archived=True),
        _make_repo("app-tmp", str(good_bare)),
        _make_repo("other-tool", str(good_bare)),
    ]
    cfg = _make_config(tmp_path)
    target = tmp_path / "filtered"
    opts = WorkspaceCloneOptions(
        provider_name="gh",
        target_dir=target,
        include=("app-*",),
        exclude=("*-tmp",),
        include_private=False,
        include_forks=False,
        include_archived=False,
        workers=2,
    )
    report = clone_provider_workspace(
        cfg,
        opts,
        client_factory=lambda prov, _t: _FakeProviderClient(prov, repos),
    )

    assert report["exit_code"] == int(ExitCode.OK)
    assert [row["repo"] for row in report["results"]] == ["app-api"]
    assert report["summary"]["cloned"] == 1

    empty_opts = WorkspaceCloneOptions(
        provider_name="gh",
        target_dir=tmp_path / "empty-ws",
        include=("no-match-*",),
        dry_run=True,
    )
    empty_report = clone_provider_workspace(
        cfg,
        empty_opts,
        client_factory=lambda prov, _t: _FakeProviderClient(prov, repos),
    )
    assert empty_report["results"] == []
    assert empty_report["exit_code"] == int(ExitCode.OK)


def test_workspace_clone_partial_failure_isolation(tmp_path: Path) -> None:
    """REQ-034: failed repo clone isolates cleanly and returns PARTIAL_FAILURE (5)."""
    good_bare = _make_bare_with_commit(tmp_path, "good-repo")
    repos = [
        _make_repo("good-repo", str(good_bare)),
        _make_repo("broken-repo", str(tmp_path / "does-not-exist.git")),
    ]
    cfg = _make_config(tmp_path)
    opts = WorkspaceCloneOptions(
        provider_name="gh", target_dir=tmp_path / "partial", workers=2
    )
    report = clone_provider_workspace(
        cfg,
        opts,
        client_factory=lambda prov, _t: _FakeProviderClient(prov, repos),
    )

    assert report["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert report["summary"] == {
        "cloned": 1,
        "skipped": 0,
        "would_clone": 0,
        "failed": 1,
    }
    by_repo = {row["repo"]: row for row in report["results"]}
    assert by_repo["good-repo"]["status"] == "CLONED"
    assert by_repo["broken-repo"]["status"] == "FAILED"
    assert by_repo["broken-repo"]["detail"]


def test_workspace_clone_redacts_failure_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-034: sanitize stdout fallback, default message, and MyGitError exceptions."""
    fake_secret = "ghp_" + "A" * 24
    calls = iter(
        [
            GitResult(
                returncode=1, stdout=f"leak {fake_secret}", stderr="", duration_ms=1
            ),
            GitResult(returncode=1, stdout="", stderr="", duration_ms=1),
        ]
    )

    def fake_run_git(args: list[str], options: Any = None) -> GitResult:
        try:
            return next(calls)
        except StopIteration as exc:
            raise AuthNetworkError(f"timeout with {fake_secret}") from exc

    monkeypatch.setattr("mygit.workspace.run_git", fake_run_git)
    cfg = _make_config(tmp_path)
    repos = [
        _make_repo("r1", "ssh://example/r1.git"),
        _make_repo("r2", "ssh://example/r2.git"),
        _make_repo("r3", "ssh://example/r3.git"),
    ]
    opts = WorkspaceCloneOptions(
        provider_name="gh", target_dir=tmp_path / "errs", workers=1
    )
    report = clone_provider_workspace(
        cfg,
        opts,
        client_factory=lambda prov, _t: _FakeProviderClient(prov, repos),
    )

    assert report["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    details = [row["detail"] for row in report["results"]]
    assert fake_secret not in details[0]
    assert "***REDACTED***" in details[0]
    assert details[1] == "git clone failed"
    assert fake_secret not in details[2]
    assert "***REDACTED***" in details[2]


def test_workspace_clone_validation_and_read_only_guard(tmp_path: Path) -> None:
    """REQ-034: reject bad workers, missing/non-API provider, and read_only=True."""
    cfg = _make_config(tmp_path)
    target = tmp_path / "ws"
    bad_workers = WorkspaceCloneOptions(
        provider_name="gh", target_dir=target, workers=0
    )
    missing_prov = WorkspaceCloneOptions(provider_name="unknown", target_dir=target)
    normal_opts = WorkspaceCloneOptions(provider_name="gh", target_dir=target)

    with pytest.raises(ConfigError, match="workers"):
        clone_provider_workspace(cfg, bad_workers)

    with pytest.raises(ConfigError, match="not found"):
        clone_provider_workspace(cfg, missing_prov)

    ssh_cfg = _make_config(tmp_path, provider_type="generic-ssh")
    with pytest.raises(ConfigError, match="does not support repository listing"):
        clone_provider_workspace(ssh_cfg, normal_opts)

    ro_cfg = _make_config(tmp_path, read_only=True)
    with pytest.raises(GuardrailError) as exc_info:
        clone_provider_workspace(ro_cfg, normal_opts)
    assert exc_info.value.code == ExitCode.GUARDRAIL_BLOCKED


def test_timer_default_dir_and_unit_rendering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-035: default unit dir honors XDG_CONFIG_HOME and renders valid units."""
    xdg_dir = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))
    assert default_systemd_user_dir() == xdg_dir / "systemd" / "user"

    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert default_systemd_user_dir() == Path.home() / ".config" / "systemd" / "user"

    monkeypatch.setattr("mygit.timer.shutil.which", lambda _: "/usr/local/bin/mygit")
    svc_detected = render_service_unit(TimerInstallOptions())
    assert "Type=oneshot" in svc_detected
    assert "ExecStart=/usr/local/bin/mygit mirror sync --quiet-ok" in svc_detected

    monkeypatch.setattr("mygit.timer.shutil.which", lambda _: None)
    with pytest.raises(ConfigError, match="absolute path"):
        render_service_unit(TimerInstallOptions())

    cfg_path = tmp_path / "my dir" / "config.toml"
    custom = TimerInstallOptions(
        on_calendar="daily",
        pipeline="gh-to-gl",
        config_path=cfg_path,
        mygit_bin="/opt/bin/mygit",
    )
    svc_custom = render_service_unit(custom)
    assert f'"{cfg_path}"' in svc_custom
    assert svc_custom.rstrip().endswith("-- gh-to-gl")

    tmr = render_timer_unit(custom)
    assert "OnCalendar=daily" in tmr
    assert "Persistent=true" in tmr
    assert "RandomizedDelaySec=120" in tmr
    assert "WantedBy=timers.target" in tmr


@pytest.mark.parametrize(
    "options",
    [
        TimerInstallOptions(on_calendar="hourly\nExecStart=/bin/sh"),
        TimerInstallOptions(on_calendar="   "),
        TimerInstallOptions(pipeline="main\r\nUser=root"),
        TimerInstallOptions(config_path=Path("/etc/mygit/bad\nline.toml")),
        TimerInstallOptions(mygit_bin="/usr/bin/mygit\x00evil"),
    ],
)
def test_timer_rejects_directive_injection_and_empty_schedule(
    options: TimerInstallOptions, tmp_path: Path
) -> None:
    """REQ-035: control characters and empty schedules raise ConfigError."""
    opts = TimerInstallOptions(
        on_calendar=options.on_calendar,
        pipeline=options.pipeline,
        unit_dir=tmp_path / "units",
        dry_run=True,
        config_path=options.config_path,
        mygit_bin=options.mygit_bin,
    )
    with pytest.raises(ConfigError):
        timer_install(opts, SafetyConfig())


def test_timer_install_dry_run_and_real_install(tmp_path: Path) -> None:
    """REQ-035: dry-run previews units; real install writes 0644 files and enables."""
    unit_dir = tmp_path / "systemd-user"
    dry_opts = TimerInstallOptions(
        on_calendar="hourly",
        pipeline="backup",
        unit_dir=unit_dir,
        dry_run=True,
        mygit_bin="/usr/bin/mygit",
    )
    preview = timer_install(dry_opts, SafetyConfig(read_only=True))
    expected_exec = "ExecStart=/usr/bin/mygit mirror sync --quiet-ok -- backup"
    assert preview["status"] == "would_install"
    assert preview["exit_code"] == int(ExitCode.OK)
    assert expected_exec in preview["service_unit"]
    assert "OnCalendar=hourly" in preview["timer_unit"]
    assert not unit_dir.exists()

    calls: list[list[str]] = []

    def ok_runner(args: list[str]) -> tuple[bool, str]:
        calls.append(args)
        return True, "ok"

    real_opts = TimerInstallOptions(
        on_calendar="hourly",
        pipeline="backup",
        unit_dir=unit_dir,
        mygit_bin="/usr/bin/mygit",
    )
    installed = timer_install(real_opts, SafetyConfig(), systemctl_runner=ok_runner)
    assert installed["status"] == "installed"
    assert installed["systemctl_enabled"] is True
    assert installed["exit_code"] == int(ExitCode.OK)
    assert calls == [["daemon-reload"], ["enable", "--now", TIMER_UNIT_NAME]]

    svc_file = unit_dir / SERVICE_UNIT_NAME
    tmr_file = unit_dir / TIMER_UNIT_NAME
    assert svc_file.is_file()
    assert tmr_file.is_file()
    assert stat.S_IMODE(svc_file.stat().st_mode) == 0o644
    assert stat.S_IMODE(tmr_file.stat().st_mode) == 0o644


def test_timer_install_fallbacks_when_systemctl_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-035: container/no-systemd fallback writes units with ExitCode.PARTIAL_FAILURE (5)."""
    unit_dir = tmp_path / "no-systemd"

    def raise_fnf(*_args: Any, **_kwargs: Any) -> Any:
        raise FileNotFoundError("systemctl not found")

    monkeypatch.setattr("mygit.timer.shutil.which", lambda _: None)
    monkeypatch.setattr("mygit.timer.subprocess.run", raise_fnf)

    opts = TimerInstallOptions(unit_dir=unit_dir, mygit_bin="/usr/bin/mygit")
    res = timer_install(opts, SafetyConfig())
    assert res["status"] == "installed_units_only"
    assert res["systemctl_enabled"] is False
    assert res["systemctl_detail"] == "systemctl not available"
    assert res["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert (unit_dir / SERVICE_UNIT_NAME).is_file()
    assert (unit_dir / TIMER_UNIT_NAME).is_file()

    def enable_fails(args: list[str]) -> tuple[bool, str]:
        if args == ["daemon-reload"]:
            return True, ""
        return False, "unit failed to enable"

    res2 = timer_install(opts, SafetyConfig(), systemctl_runner=enable_fails)
    assert res2["status"] == "installed_units_only"
    assert res2["systemctl_detail"] == "unit failed to enable"
    assert res2["exit_code"] == int(ExitCode.PARTIAL_FAILURE)


def test_run_systemctl_subprocess_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-035: verify default systemctl wrapper stdout, stderr, and timeout paths."""
    monkeypatch.setattr("mygit.timer.shutil.which", lambda _: "/usr/bin/systemctl")

    monkeypatch.setattr(
        "mygit.timer.subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="active\n", stderr=""
        ),
    )
    assert timer_mod._run_systemctl(["is-active", TIMER_UNIT_NAME]) == (True, "active")

    monkeypatch.setattr(
        "mygit.timer.subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="bus offline\n"
        ),
    )
    assert timer_mod._run_systemctl(["is-active", TIMER_UNIT_NAME]) == (
        False,
        "bus offline",
    )

    def raise_timeout(*_args: Any, **_kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=["systemctl"], timeout=15)

    monkeypatch.setattr("mygit.timer.subprocess.run", raise_timeout)
    assert timer_mod._run_systemctl(["daemon-reload"]) == (
        False,
        "systemctl timed out after 15s",
    )


def test_timer_status_absent_partial_and_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-035: timer_status reports absent, partial, and active timer states."""
    xdg_dir = tmp_path / "xdg-status"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))

    absent = timer_status(
        systemctl_runner=lambda _args: (False, "systemctl not available")
    )
    assert absent["installed"] is False
    assert absent["service_exists"] is False
    assert absent["timer_exists"] is False
    assert absent["exit_code"] == int(ExitCode.OK)

    udir = xdg_dir / "systemd" / "user"
    udir.mkdir(parents=True)
    (udir / SERVICE_UNIT_NAME).write_text("[Unit]\n", encoding="utf-8")
    partial = timer_status(udir, systemctl_runner=lambda _args: (False, ""))
    assert partial["service_exists"] is True
    assert partial["timer_exists"] is False
    assert partial["installed"] is False
    assert partial["enabled_state"] == "unknown"
    assert partial["active_state"] == "unknown"

    (udir / TIMER_UNIT_NAME).write_text("[Timer]\n", encoding="utf-8")

    def active_runner(args: list[str]) -> tuple[bool, str]:
        return (True, "enabled") if args[0] == "is-enabled" else (True, "active")

    active = timer_status(udir, systemctl_runner=active_runner)
    assert active["installed"] is True
    assert active["enabled"] is True
    assert active["enabled_state"] == "enabled"
    assert active["active"] is True
    assert active["active_state"] == "active"


def test_timer_remove_cleans_units_and_handles_absent(tmp_path: Path) -> None:
    """REQ-035: timer_remove disables timer, removes unit files, and handles absent."""
    udir = tmp_path / "systemd-rm"
    udir.mkdir(parents=True)
    (udir / SERVICE_UNIT_NAME).write_text("[Unit]\n", encoding="utf-8")
    (udir / TIMER_UNIT_NAME).write_text("[Timer]\n", encoding="utf-8")

    removed_calls: list[list[str]] = []

    def rm_runner(args: list[str]) -> tuple[bool, str]:
        removed_calls.append(args)
        return True, "" if args[0] == "disable" else "reloaded"

    removed = timer_remove(SafetyConfig(), udir, systemctl_runner=rm_runner)
    assert removed["status"] == "removed"
    assert len(removed["removed"]) == 2
    assert removed["systemctl_detail"] == "reloaded"
    assert removed["exit_code"] == int(ExitCode.OK)
    assert removed_calls == [
        ["disable", "--now", TIMER_UNIT_NAME],
        ["daemon-reload"],
    ]
    assert not (udir / SERVICE_UNIT_NAME).exists()
    assert not (udir / TIMER_UNIT_NAME).exists()

    again = timer_remove(
        SafetyConfig(), udir, systemctl_runner=lambda _a: (False, "no")
    )
    assert again["status"] == "absent"
    assert again["removed"] == []
    assert again["exit_code"] == int(ExitCode.OK)


def test_timer_read_only_blocks_install_and_remove(tmp_path: Path) -> None:
    """REQ-035: read_only=True blocks mutating timer_install and timer_remove (6)."""
    safety = SafetyConfig(read_only=True)
    unit_dir = tmp_path / "ro-units"

    with pytest.raises(GuardrailError) as install_exc:
        timer_install(TimerInstallOptions(unit_dir=unit_dir), safety)
    assert install_exc.value.code == ExitCode.GUARDRAIL_BLOCKED

    with pytest.raises(GuardrailError) as remove_exc:
        timer_remove(safety, unit_dir)
    assert remove_exc.value.code == ExitCode.GUARDRAIL_BLOCKED
