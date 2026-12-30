"""Unit tests for v2.4 human ergonomics, rel alias, tag --push, and PyPI upgrade (REQ-039..REQ-041)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from helpers import git, init_bare_repo, init_local_repo

from mygit.cli import run_cli
from mygit.cli_parser import build_parser
from mygit.config import SafetyConfig
from mygit.errors import (
    AuthNetworkError,
    ConfigError,
    ExitCode,
    GuardrailError,
    MyGitError,
)
from mygit.human_views import (
    _format_counts_badge,
    format_context_human,
    format_diff_summary_human,
    format_status_all_human,
)
from mygit.providers.base import HttpRequestSpec, HttpResponse
from mygit.update_notice import (
    UPDATE_CACHE_TTL_SEC,
    NoticeOptions,
    _default_passive_fetch,
    _streams_are_tty,
    default_update_cache_path,
    maybe_get_update_notice,
    should_check_updates,
)
from mygit.upgrade import (
    InstallInfo,
    UpgradeOptions,
    UpgradeRuntime,
    detect_install_method,
    fetch_latest_pypi_version,
    is_newer_version,
    run_upgrade,
)
from mygit.version import __version__


def _json_response(payload: object, status: int = 200) -> HttpResponse:
    return HttpResponse(
        status=status,
        body=json.dumps(payload),
        headers={"content-type": "application/json"},
    )


def _const_fetcher(payload: object) -> object:
    def _fetch(_spec: HttpRequestSpec) -> HttpResponse:
        return _json_response(payload)

    return _fetch


def test_req_039_human_views_and_help_grouping(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-039: Human views show actionable details while --help groups AI options."""
    assert _format_counts_badge({}) == "dirty"

    ctx_lines = format_context_human(
        {
            "branch": "main",
            "head": "abc1234",
            "dirty": True,
            "ahead": 2,
            "behind": 1,
            "counts": {"staged": 1, "unstaged": 2, "untracked": 3},
            "remotes": {"origin": "git@github.com:u/r.git"},
            "worktrees": ["/repo"],
            "stashes": 0,
            "diff_stat": {"files": 2, "ins": 10, "del": 3},
            "recent": ["abc1234|2026-12-17|dev|feat: demo"],
        }
    )
    assert "main@abc1234 [+1 ~2 ?3] (ahead 2, behind 1)" in ctx_lines[0]
    assert any("diff: 2 file(s) +10/-3" in line for line in ctx_lines)
    assert any("abc1234|2026-12-17|dev|feat: demo" in line for line in ctx_lines)

    diff_lines = format_diff_summary_human(
        {
            "files_total": 2,
            "ins_total": 12,
            "del_total": 4,
            "truncated": True,
            "files": [
                {"path": "src/a.py", "ins": 10, "del": 4},
                {"path": "new.py", "ins": 2, "del": 0, "untracked": True},
            ],
        }
    )
    assert "[truncated]" in diff_lines[0]
    assert any("src/a.py" in line for line in diff_lines)
    assert any("new.py (untracked)" in line for line in diff_lines)

    st_lines = format_status_all_human(
        {
            "total_repos": 2,
            "dirty_repos": 1,
            "truncated": True,
            "repos": [
                {
                    "repo": "alpha",
                    "branch": "main",
                    "dirty": False,
                    "ahead": 0,
                    "behind": 0,
                    "counts": {"staged": 0, "unstaged": 0, "untracked": 0},
                },
                {
                    "repo": "beta",
                    "branch": "dev",
                    "dirty": True,
                    "ahead": 1,
                    "behind": 0,
                    "counts": {"staged": 0, "unstaged": 1, "untracked": 0},
                },
            ],
        }
    )
    assert "[truncated]" in st_lines[0]
    assert any("alpha [main] clean" in line for line in st_lines)
    assert any("beta [dev] ~1 (ahead 1)" in line for line in st_lines)

    # CLI human outputs on a real workspace
    ws = tmp_path / "ws"
    repo = init_local_repo(ws / "my-app")
    (repo / "extra.py").write_text("x = 1\n", encoding="utf-8")

    assert run_cli(["context", "--recent", "1", "--with-diff-stat"], cwd=repo) == 0
    assert "main@" in capsys.readouterr().out
    assert run_cli(["diff-summary"], cwd=repo) == 0
    assert "extra.py (untracked)" in capsys.readouterr().out
    assert run_cli(["status-all"], cwd=ws) == 0
    assert "my-app [main]" in capsys.readouterr().out

    # Grouped AI / Automation options in --help
    parser = build_parser()
    for cmd in ("up", "diff-summary"):
        with pytest.raises(SystemExit):
            parser.parse_args([cmd, "--help"])
        help_out = capsys.readouterr().out
        assert "AI / Automation options" in help_out


def test_req_040_rel_alias_and_release_tag_push(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-040: Short 'rel' alias works without duplicating capabilities; tag --push pushes branch & tag."""
    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "app", origin=bare)

    # capabilities lists --push and upgrade without duplicating 'rel'
    assert run_cli(["capabilities", "--json"], cwd=repo) == 0
    caps = json.loads(capsys.readouterr().out)["data"]
    names = [c["name"] for c in caps["commands"]]
    assert "rel" not in names
    assert "upgrade" in names
    rel_tag_entry = next(c for c in caps["commands"] if c["name"] == "release tag")
    assert "--push" in rel_tag_entry["flags"]

    # rel alias for plan & start
    assert run_cli(["rel", "plan", "feat", "--no-fetch", "--json"], cwd=repo) == 0
    plan = json.loads(capsys.readouterr().out)["data"]
    assert plan["new_tag"] == "v0.1.0"

    assert (
        run_cli(
            ["rel", "start", "feat", "--no-fetch", "--quiet-ok", "--json"], cwd=repo
        )
        == 0
    )
    capsys.readouterr()

    (repo / "feat.py").write_text("ok = True\n", encoding="utf-8")
    git(repo, "add", "feat.py")
    git(repo, "commit", "-m", "feat: add push option")

    # --push --dry-run previews without pushing
    assert (
        run_cli(["rel", "tag", "--push", "--dry-run", "--no-fetch", "--json"], cwd=repo)
        == 0
    )
    dry = json.loads(capsys.readouterr().out)["data"]
    assert dry["status"] == "would_tag"
    assert dry["pushed"] is False
    assert "refs/tags/v0.1.0" not in git(bare, "show-ref")

    # MYGIT_READ_ONLY=1 blocks tag --push with exit 6
    monkeypatch.setenv("MYGIT_READ_ONLY", "1")
    rc_ro = run_cli(
        ["rel", "tag", "--push", "--no-edit", "--no-fetch", "--json"], cwd=repo
    )
    capsys.readouterr()
    assert rc_ro == int(ExitCode.GUARDRAIL_BLOCKED)
    monkeypatch.delenv("MYGIT_READ_ONLY", raising=False)

    # --push --no-edit --quiet-ok creates tag and pushes both branch and tag
    assert (
        run_cli(
            ["rel", "tag", "--push", "--no-edit", "--no-fetch", "--quiet-ok", "--json"],
            cwd=repo,
        )
        == 0
    )
    pushed_res = json.loads(capsys.readouterr().out)["data"]
    assert pushed_res == {
        "tag": "v0.1.0",
        "signed": False,
        "status": "tagged",
        "pushed": True,
    }
    remote_refs = git(bare, "show-ref")
    assert "refs/heads/release/v0.1.0" in remote_refs
    assert "refs/tags/v0.1.0" in remote_refs

    # Non-quiet human output with --push on patch branch
    git(repo, "checkout", "main")
    assert run_cli(["rel", "start", "fix", "--no-fetch"], cwd=repo) == 0
    capsys.readouterr()
    assert run_cli(["rel", "tag", "--push", "--no-edit", "--no-fetch"], cwd=repo) == 0
    assert "tagged & pushed: v0.1.1" in capsys.readouterr().out


def test_req_041_install_detection_pypi_fetch_and_upgrade(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-041: Detect install methods, check PyPI over HTTPS, and run safe upgrades."""
    uv_info = detect_install_method(
        pkg_file=tmp_path / "pkg.py",
        prefix=Path("/home/user/.local/share/uv/tools/mygit-cli"),
    )
    assert uv_info.method == "uv-tool"
    assert uv_info.command == ("uv", "tool", "upgrade", "mygit-cli")

    pipx_info = detect_install_method(
        pkg_file=tmp_path / "pkg.py",
        prefix=Path("/home/user/.local/share/pipx/venvs/mygit-cli"),
    )
    assert pipx_info.method == "pipx"
    assert pipx_info.command == ("pipx", "upgrade", "mygit-cli")

    deb_info = detect_install_method(
        pkg_file=Path("/usr/lib/python3/dist-packages/mygit/upgrade.py"),
        prefix=Path("/usr"),
    )
    assert deb_info.method == "deb-apt"
    assert deb_info.command == ()
    assert "apt upgrade mygit" in deb_info.manual_hint

    src_root = tmp_path / "src-checkout"
    (src_root / ".git").mkdir(parents=True)
    (src_root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    src_pkg = src_root / "src" / "mygit" / "upgrade.py"
    src_pkg.parent.mkdir(parents=True)
    src_pkg.write_text("", encoding="utf-8")
    src_info = detect_install_method(pkg_file=src_pkg, prefix=tmp_path / "venv")
    assert src_info.method == "source"
    assert src_info.command == ()

    pip_info = detect_install_method(
        pkg_file=tmp_path / "site" / "mygit" / "upgrade.py",
        prefix=tmp_path / "venv",
        python_bin="/usr/bin/python3",
    )
    assert pip_info.method == "pip"
    assert pip_info.command[:4] == ("/usr/bin/python3", "-m", "pip", "install")

    # SemVer comparison
    assert is_newer_version("2.4.0", "2.5.0") is True
    assert is_newer_version("2.4.0", "2.4.0") is False
    assert is_newer_version("2.4.0", "bad") is False


def test_req_041_pypi_fetch_and_safe_upgrade_execution(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-041: Validate HTTPS PyPI fetch, read-only/confirmation guards, and installer execution."""
    uv_info = detect_install_method(
        pkg_file=tmp_path / "pkg.py",
        prefix=Path("/home/user/.local/share/uv/tools/mygit-cli"),
    )
    deb_info = detect_install_method(
        pkg_file=Path("/usr/lib/python3/dist-packages/mygit/upgrade.py"),
        prefix=Path("/usr"),
    )

    # PyPI fetch validation
    with pytest.raises(ConfigError, match="https://"):
        fetch_latest_pypi_version("http://pypi.org/pypi/mygit-cli/json")

    with pytest.raises(AuthNetworkError):
        fetch_latest_pypi_version(http_get=_const_fetcher(["not-a-dict"]))  # type: ignore[arg-type]

    with pytest.raises(AuthNetworkError):
        fetch_latest_pypi_version(http_get=_const_fetcher({"info": "oops"}))  # type: ignore[arg-type]

    same_ver = _const_fetcher({"info": {"version": __version__}})
    newer_ver = _const_fetcher({"info": {"version": "9.9.0"}})

    # Check mode: up to date vs update available
    up_to_date = run_upgrade(
        UpgradeOptions(check=True),
        SafetyConfig(),
        UpgradeRuntime(http_get=same_ver, install_info=uv_info),  # type: ignore[arg-type]
    )
    assert up_to_date["status"] == "up_to_date"
    assert up_to_date["update_available"] is False

    avail = run_upgrade(
        UpgradeOptions(check=True),
        SafetyConfig(),
        UpgradeRuntime(http_get=newer_ver, install_info=uv_info),  # type: ignore[arg-type]
    )
    assert avail["status"] == "update_available"
    assert avail["latest_version"] == "9.9.0"

    # Read-only blocks mutation
    with pytest.raises(GuardrailError):
        run_upgrade(
            UpgradeOptions(yes=True),
            SafetyConfig(read_only=True),
            UpgradeRuntime(http_get=newer_ver, install_info=uv_info),  # type: ignore[arg-type]
        )

    # deb-apt refuses to mutate and returns manual_required
    manual = run_upgrade(
        UpgradeOptions(yes=True),
        SafetyConfig(),
        UpgradeRuntime(http_get=newer_ver, install_info=deb_info),  # type: ignore[arg-type]
    )
    assert manual["status"] == "manual_required"
    assert "apt upgrade mygit" in manual["upgrade_command"]

    # Non-TTY without --yes fails fast with exit 6
    with pytest.raises(GuardrailError):
        run_upgrade(
            UpgradeOptions(yes=False),
            SafetyConfig(),
            UpgradeRuntime(
                http_get=newer_ver,  # type: ignore[arg-type]
                install_info=uv_info,
                interactive=False,
            ),
        )

    # Successful upgrade via runner
    ran_cmds: list[list[str]] = []

    def _ok_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        ran_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="upgraded\n", stderr="")

    upgraded = run_upgrade(
        UpgradeOptions(yes=True),
        SafetyConfig(),
        UpgradeRuntime(
            http_get=newer_ver,  # type: ignore[arg-type]
            runner=_ok_runner,
            install_info=uv_info,
            interactive=False,
        ),
    )
    assert upgraded["status"] == "upgraded"
    assert ran_cmds == [["uv", "tool", "upgrade", "mygit-cli"]]

    # Runner failure & OSError paths + default subprocess runner
    with pytest.raises(MyGitError, match="exit 1"):
        run_upgrade(
            UpgradeOptions(yes=True),
            SafetyConfig(),
            UpgradeRuntime(
                http_get=newer_ver,  # type: ignore[arg-type]
                runner=lambda cmd: subprocess.CompletedProcess(
                    cmd, 1, stdout="", stderr="network error"
                ),
                install_info=uv_info,
            ),
        )

    with pytest.raises(MyGitError, match="failed to run"):
        run_upgrade(
            UpgradeOptions(yes=True),
            SafetyConfig(),
            UpgradeRuntime(
                http_get=newer_ver,  # type: ignore[arg-type]
                runner=lambda _cmd: (_ for _ in ()).throw(OSError("uv not found")),
                install_info=uv_info,
            ),
        )

    with patch(
        "mygit.upgrade.subprocess.run",
        return_value=subprocess.CompletedProcess(["uv"], 0, stdout="ok", stderr=""),
    ):
        via_default = run_upgrade(
            UpgradeOptions(yes=True),
            SafetyConfig(),
            UpgradeRuntime(http_get=newer_ver, install_info=uv_info),  # type: ignore[arg-type]
        )
    assert via_default["status"] == "upgraded"

    # CLI upgrade --check human & JSON paths
    with patch("mygit.upgrade.http_json_request", side_effect=newer_ver):
        assert run_cli(["upgrade", "--check"], cwd=tmp_path) == 0
        human_upg = capsys.readouterr().out
        assert "update_available" in human_upg
        assert "Run:" in human_upg

    with patch("mygit.upgrade.http_json_request", side_effect=same_ver):
        assert run_cli(["upgrade", "--check", "--json"], cwd=tmp_path) == 0
        json_upg = json.loads(capsys.readouterr().out)
        assert json_upg["data"]["status"] == "up_to_date"
        assert "exit_code" not in json_upg["data"]


def test_req_041_passive_24h_update_notice_and_zero_ai_impact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-041: 24h cached passive notice runs ONLY for human TTYs (0 calls for --json/agents)."""
    for var in ("MYGIT_NO_UPDATE_CHECK", "MYGIT_READ_ONLY", "CI"):
        monkeypatch.delenv(var, raising=False)

    assert should_check_updates(as_json=True, command="context", is_tty=True) is False
    assert should_check_updates(as_json=False, command="upgrade", is_tty=True) is False
    assert should_check_updates(as_json=False, command="context", is_tty=False) is False
    assert should_check_updates(as_json=False, command="context", is_tty=True) is True

    monkeypatch.setenv("MYGIT_NO_UPDATE_CHECK", "1")
    assert should_check_updates(as_json=False, command="context", is_tty=True) is False
    monkeypatch.delenv("MYGIT_NO_UPDATE_CHECK")

    # Closed stream ValueError guard in _streams_are_tty
    class _BrokenStream:
        def isatty(self) -> bool:
            raise ValueError("closed")

    with patch("mygit.update_notice.sys.stdout", _BrokenStream()):
        assert _streams_are_tty() is False

    # Default cache path respects XDG_CACHE_HOME
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert (
        default_update_cache_path() == tmp_path / "xdg" / "mygit" / "update-check.json"
    )
    monkeypatch.delenv("XDG_CACHE_HOME")
    assert default_update_cache_path().name == "update-check.json"

    # Cache lifecycle: fetch once, reuse within 24h, refresh after TTL
    cache_file = tmp_path / "cache" / "update-check.json"
    fetch_count = 0

    def _fetcher() -> str:
        nonlocal fetch_count
        fetch_count += 1
        return "9.9.0"

    pipx_info = InstallInfo(
        "pipx", ("pipx", "upgrade", "mygit-cli"), "pipx upgrade mygit-cli"
    )
    deb_info = InstallInfo("deb-apt", (), "sudo apt update && sudo apt upgrade mygit")

    n1 = maybe_get_update_notice(
        NoticeOptions(
            cache_path=cache_file, now=1000.0, fetcher=_fetcher, install_info=pipx_info
        )
    )
    assert n1 is not None
    assert "run 'mygit upgrade'" in n1
    assert fetch_count == 1
    assert (cache_file.stat().st_mode & 0o777) == 0o600

    # Within 24h -> cache hit, 0 HTTP calls, tailored for deb-apt
    n2 = maybe_get_update_notice(
        NoticeOptions(
            cache_path=cache_file,
            now=1000.0 + 3600.0,
            fetcher=_fetcher,
            install_info=deb_info,
        )
    )
    assert n2 is not None
    assert "sudo apt update && sudo apt upgrade mygit" in n2
    assert fetch_count == 1

    # Expired TTL -> re-fetches
    maybe_get_update_notice(
        NoticeOptions(
            cache_path=cache_file,
            now=1000.0 + UPDATE_CACHE_TTL_SEC + 10.0,
            fetcher=_fetcher,
            install_info=pipx_info,
        )
    )
    assert fetch_count == 2

    # Corrupt cache file degrades gracefully
    cache_file.write_text("{corrupt", encoding="utf-8")
    assert (
        maybe_get_update_notice(
            NoticeOptions(
                cache_path=cache_file,
                now=2000.0,
                fetcher=lambda: __version__,
                install_info=pipx_info,
            )
        )
        is None
    )

    # Offline fetcher fails silently -> None
    assert (
        maybe_get_update_notice(
            NoticeOptions(
                cache_path=tmp_path / "offline.json",
                now=2000.0,
                fetcher=lambda: (_ for _ in ()).throw(AuthNetworkError("offline")),
                install_info=pipx_info,
            )
        )
        is None
    )

    # Unwritable cache path (directory in place of file) degrades silently
    dir_as_cache = tmp_path / "cache-dir"
    dir_as_cache.mkdir()
    assert (
        maybe_get_update_notice(
            NoticeOptions(
                cache_path=dir_as_cache,
                now=2000.0,
                fetcher=lambda: "9.9.0",
                install_info=pipx_info,
            )
        )
        is not None
    )

    # Default passive fetcher helper
    with patch("mygit.update_notice.fetch_latest_pypi_version", return_value="9.9.0"):
        assert _default_passive_fetch() == "9.9.0"

    # CLI integration: --json NEVER triggers passive notice; TTY emits 1 line to stderr
    repo = init_local_repo(tmp_path / "notice-repo")
    with patch("mygit.cli.maybe_get_update_notice") as mock_notice:
        assert run_cli(["context", "--json"], cwd=repo) == 0
        captured_json = capsys.readouterr()
        assert captured_json.err == ""
        mock_notice.assert_not_called()

    with patch("mygit.cli.should_check_updates", return_value=True):
        with patch(
            "mygit.cli.maybe_get_update_notice",
            return_value="Update available: mygit 2.4.0 -> 9.9.0 (run 'mygit upgrade')",
        ):
            assert run_cli(["context"], cwd=repo) == 0
            captured_tty = capsys.readouterr()
            assert "Update available: mygit 2.4.0 -> 9.9.0" in captured_tty.err
            assert "Update available" not in captured_tty.out

    with patch("mygit.cli.should_check_updates", return_value=True):
        with patch("mygit.cli.maybe_get_update_notice", return_value=None):
            assert run_cli(["context"], cwd=repo) == 0
            assert capsys.readouterr().err == ""
