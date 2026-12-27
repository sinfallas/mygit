"""Integration-level unit tests for v2.2 wiring (REQ-026..REQ-035)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.cli import run_cli
from mygit.config import ProviderConfig, build_ssh_url, load_config
from mygit.daily import run_batch_subdirs, run_refresh_single
from mygit.doctor import probe_ssh
from mygit.errors import ConfigError, ExitCode
from mygit.mirror import (
    MirrorStatusOptions,
    MirrorSyncOptions,
    mirror_status,
    mirror_sync,
)
from mygit.providers import (
    BitbucketProvider,
    ForgejoProvider,
    GenericSSHProvider,
    LocalBareProvider,
    RepoInfo,
    create_provider_client,
    normalize_target_slug,
)
from mygit.providers.base import HttpResponse
from mygit.status_views import StatusAllOptions, collect_status_all


def test_req_026_parallel_status_all_and_refresh_all(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-026: Parallel --workers execution preserves sorted deterministic order."""
    ws = tmp_path / "ws"
    for name in ("zeta", "alpha", "mid"):
        bare = init_bare_repo(tmp_path / f"{name}.git")
        init_local_repo(ws / name, origin=bare)
    (ws / "zeta" / "dirty.txt").write_text("x\n", encoding="utf-8")

    st = collect_status_all(ws, StatusAllOptions(workers=3))
    assert [r["repo"] for r in st["repos"]] == ["alpha", "mid", "zeta"]
    assert st["dirty_repos"] == 1
    st_seq = collect_status_all(ws, StatusAllOptions(workers=1))
    assert [r["repo"] for r in st_seq["repos"]] == ["alpha", "mid", "zeta"]

    with pytest.raises(ConfigError):
        collect_status_all(ws, StatusAllOptions(workers=0))

    batch = run_batch_subdirs(
        ws, lambda r: run_refresh_single(r, dry_run=True), workers=3
    )
    assert batch["exit_code"] == 0
    assert [Path(e["repo"]).name for e in batch["entries"]] == ["alpha", "mid", "zeta"]

    with pytest.raises(ConfigError):
        run_batch_subdirs(ws, lambda r: run_refresh_single(r, dry_run=True), workers=0)

    assert run_cli(["status-all", "--workers", "2", "--json"], cwd=ws) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["total_repos"] == 3

    assert (
        run_cli(["refresh-all", "--dry-run", "--workers", "2", "--json"], cwd=ws) == 0
    )
    ref_payload = json.loads(capsys.readouterr().out)
    assert ref_payload["data"]["total"] == 3


def test_req_027_req_028_generic_ssh_repo_and_local_bare_mirror(
    tmp_path: Path,
) -> None:
    """REQ-027, REQ-028, REQ-030: generic-ssh --repo source -> local bare target + notifications."""
    src_bare = init_bare_repo(tmp_path / "upstream" / "demo.git")
    init_local_repo(tmp_path / "work", origin=src_bare)
    backup_dir = tmp_path / "cold-backups"

    cfg_file = write_secure_config(
        tmp_path / "mirror_local.toml",
        f"""
[notifications]
heartbeat_url = "https://hc.example/ok"
webhook_url = "https://hooks.example/sync"
timeout_sec = 5

[providers.ssh_src]
type = "generic-ssh"
git_host = "git.example.test"
namespace = "org"

[providers.cold]
type = "local"
path = "{backup_dir}"

[[mirrors]]
name = "ssh-to-local"
source = "ssh_src"
targets = ["cold"]
create_missing = true
""",
    )
    cfg = load_config(cfg_file)
    assert isinstance(create_provider_client(cfg.providers["cold"]), LocalBareProvider)
    assert probe_ssh(cfg.providers["cold"])["status"] == "SKIPPED"
    assert build_ssh_url(cfg.providers["cold"], "demo").endswith("demo.git")

    def _factory(prov: ProviderConfig, timeout: int) -> Any:
        if prov.provider_type == "local":
            return LocalBareProvider(prov, timeout_sec=timeout)
        return GenericSSHProvider(prov, timeout_sec=timeout)

    def _local_url(prov: ProviderConfig, repo_slug: str) -> str:
        if prov.provider_type == "generic-ssh":
            return str(src_bare)
        return build_ssh_url(prov, repo_slug)

    with patch("mygit.mirror_audit.build_ssh_url", side_effect=_local_url):
        audit = mirror_status(
            cfg, MirrorStatusOptions(repo_filter="demo"), client_factory=_factory
        )
        assert audit["pipelines"][0]["entries"][0]["status"] == "MISSING_IN_TARGET"

        with patch(
            "mygit.notifications.http_json_request",
            return_value=HttpResponse(200, {}, '{"ok":true}'),
        ):
            synced = mirror_sync(
                cfg, MirrorSyncOptions(repo_filter="demo"), client_factory=_factory
            )

    assert synced["exit_code"] == int(ExitCode.OK)
    assert synced["summary"]["created"] == 1
    assert len(synced["notifications"]) == 2
    assert (backup_dir / "demo.git" / "HEAD").is_file()
    assert git(backup_dir / "demo.git", "rev-parse", "refs/heads/main") == git(
        src_bare, "rev-parse", "refs/heads/main"
    )


def test_req_031_req_032_config_factory_and_slug_normalization(
    tmp_path: Path,
) -> None:
    """REQ-031, REQ-032: Config parsing & factory instantiation for forgejo/bitbucket + validation."""
    cfg_file = write_secure_config(
        tmp_path / "forges.toml",
        """
[worktree]
copy_files = ["env.example"]

[providers.cb]
type = "forgejo"
git_host = "codeberg.org"
namespace = "alice"
token_env = "CB_TOK"

[providers.bb]
type = "bitbucket"
git_host = "bitbucket.org"
namespace = "teamws"
auth_username = "alice"
token_env = "BB_TOK"
""",
    )
    cfg = load_config(cfg_file)
    assert isinstance(create_provider_client(cfg.providers["cb"]), ForgejoProvider)
    assert isinstance(create_provider_client(cfg.providers["bb"]), BitbucketProvider)
    assert cfg.worktree.copy_files == ("env.example",)
    assert normalize_target_slug("My.App!", "bitbucket") == "my.app"
    assert normalize_target_slug("!!!", "bitbucket") == "repo"

    bad_local = write_secure_config(
        tmp_path / "bad_local.toml", '[providers.b]\ntype = "local"\n'
    )
    with pytest.raises(ConfigError):
        load_config(bad_local)

    bad_notif = write_secure_config(
        tmp_path / "bad_notif.toml",
        '[notifications]\nheartbeat_url = "http://insecure.example/ping"\n',
    )
    with pytest.raises(ConfigError):
        load_config(bad_notif)

    bad_notif_type = write_secure_config(
        tmp_path / "bad_nt.toml", 'notifications = "nope"\n'
    )
    with pytest.raises(ConfigError):
        load_config(bad_notif_type)

    bad_notif_timeout = write_secure_config(
        tmp_path / "bad_to.toml", "[notifications]\ntimeout_sec = 0\n"
    )
    with pytest.raises(ConfigError):
        load_config(bad_notif_timeout)

    bad_wt = write_secure_config(tmp_path / "bad_wt.toml", 'worktree = "nope"\n')
    with pytest.raises(ConfigError):
        load_config(bad_wt)


def test_req_029_req_033_req_034_req_035_cli_v22_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-029, REQ-033, REQ-034, REQ-035: CLI wiring for wt seeding, agent-init, workspace, timer."""
    bare = init_bare_repo(tmp_path / "app.git")
    repo = init_local_repo(tmp_path / "app", origin=bare)
    (repo / "env.example").write_text("MODE=dev\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")

    # REQ-029: enriched wt list + wt create --copy-file
    assert run_cli(["wt", "list", "--json"], cwd=repo) == 0
    wt_data = json.loads(capsys.readouterr().out)["data"]["worktrees"]
    assert wt_data[0]["dirty"] is True
    assert wt_data[0]["counts"]["untracked"] == 2

    wt_target = tmp_path / "wt-seeded"
    assert (
        run_cli(
            [
                "wt",
                "create",
                "feat/seed",
                "--path",
                str(wt_target),
                "--copy-file",
                "env.example",
                "--json",
            ],
            cwd=repo,
        )
        == 0
    )
    seed_out = json.loads(capsys.readouterr().out)["data"]
    assert seed_out["seeded"]["copied"] == ["env.example"]
    assert (wt_target / "env.example").is_file()

    # REQ-033: agent-init preview, write, check
    agents_file = tmp_path / "AGENTS.md"
    assert run_cli(["agent-init", "--format", "claude", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["bytes"] <= 2048

    assert run_cli(["agent-init", "--write", str(agents_file), "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "created"
    assert (
        run_cli(
            ["agent-init", "--write", str(agents_file), "--check", "--json"], cwd=repo
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["data"]["present"] is True

    # REQ-034: workspace clone CLI + missing subcommand error
    assert run_cli(["workspace", "--json"], cwd=repo) == 2
    capsys.readouterr()

    ws_cfg = write_secure_config(
        tmp_path / "ws.toml",
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "u"\n',
    )
    fake_repo = RepoInfo("app", "u/app", str(bare), False)
    with patch(
        "mygit.workspace.create_provider_client",
        return_value=_StubApiProvider(load_config(ws_cfg).providers["gh"], [fake_repo]),
    ):
        dest_dir = tmp_path / "cloned"
        assert (
            run_cli(
                [
                    "workspace",
                    "clone",
                    "gh",
                    "--config",
                    str(ws_cfg),
                    "--dir",
                    str(dest_dir),
                    "--quiet-ok",
                    "--json",
                ],
                cwd=repo,
            )
            == 0
        )
        ws_out = json.loads(capsys.readouterr().out)["data"]
        assert ws_out["summary"]["cloned"] == 1
        assert (dest_dir / "app" / ".git").is_dir()

        assert (
            run_cli(
                [
                    "workspace",
                    "clone",
                    "gh",
                    "--config",
                    str(ws_cfg),
                    "--dir",
                    str(dest_dir),
                    "--dry-run",
                    "--json",
                ],
                cwd=repo,
            )
            == 0
        )
        ws_verbose = json.loads(capsys.readouterr().out)["data"]
        assert ws_verbose["summary"]["skipped"] == 1

    # REQ-035: timer CLI install (dry-run & real into tmp unit_dir), status, remove, invalid
    assert run_cli(["timer", "--json"], cwd=repo) == 2
    capsys.readouterr()

    unit_dir = tmp_path / "systemd-user"
    with (
        patch("mygit.timer.shutil.which", return_value="/usr/bin/mygit"),
        patch("mygit.timer._default_systemctl", return_value=(True, "enabled")),
    ):
        assert (
            run_cli(
                [
                    "timer",
                    "install",
                    "--unit-dir",
                    str(unit_dir),
                    "--on-calendar",
                    "daily",
                    "--json",
                ],
                cwd=repo,
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["data"]["status"] == "installed"

        assert (
            run_cli(
                ["timer", "status", "--unit-dir", str(unit_dir), "--json"], cwd=repo
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["data"]["installed"] is True

        assert (
            run_cli(
                ["timer", "remove", "--unit-dir", str(unit_dir), "--json"], cwd=repo
            )
            == 0
        )
        assert len(json.loads(capsys.readouterr().out)["data"]["removed"]) == 2


class _StubApiProvider(GenericSSHProvider):
    def __init__(self, cfg: ProviderConfig, repos: list[RepoInfo]) -> None:
        super().__init__(cfg)
        self._repos = repos

    @property
    def supports_api(self) -> bool:
        return True

    def list_repos(self) -> list[RepoInfo]:
        return list(self._repos)
