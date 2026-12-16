"""Pruebas unitarias de flujo diario, worktrees, remotos y doctor."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.config import ProviderConfig, SafetyConfig, load_config
from mygit.daily import (
    UpOptions,
    configure_identity,
    configure_signing,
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
from mygit.doctor import init_config_file, probe_ssh, run_doctor
from mygit.errors import ConfigError, ExitCode, GuardrailError
from mygit.providers.generic_ssh import GenericSSHProvider
from mygit.remotes import (
    PushOptions,
    RemoteSyncOptions,
    push_repository,
    sync_local_remotes,
)


def test_req_004_up_refresh_and_batch(tmp_path: Path) -> None:
    """REQ-004: up omite limpio, commitea y empuja cambios/tags, refresh actualiza, batch aísla fallos."""
    bare1 = init_bare_repo(tmp_path / "bare1.git")
    bare2 = init_bare_repo(tmp_path / "bare2.git")
    repo = init_local_repo(tmp_path / "workspace" / "app1", origin=bare1)
    git(repo, "remote", "add", "mirror", str(bare2))
    safety = SafetyConfig()

    clean_res = run_up_single(repo, safety, UpOptions())
    assert clean_res["status"] == "skipped_clean"

    (repo / "file.txt").write_text("v1\n", encoding="utf-8")
    dry = run_up_single(repo, safety, UpOptions(dry_run=True, all_remotes=True))
    assert dry["status"] == "would_commit_and_push"
    assert len(dry["remotes"]) == 2

    git(repo, "tag", "v0.1")
    up_res = run_up_single(
        repo, safety, UpOptions(message="feat: file", tags=True, all_remotes=True)
    )
    assert up_res["status"] == "ok"
    assert "refs/tags/v0.1" in git(bare2, "show-ref")

    # Refresh con dry-run y real
    assert run_refresh_single(repo, dry_run=True)["status"] == "would_refresh"
    assert run_refresh_single(repo)["status"] == "ok"

    # Batch omite carpetas no-git y aísla fallos
    ws = tmp_path / "workspace"
    (ws / "not_a_repo").mkdir()
    broken = init_local_repo(ws / "broken_repo")
    (broken / "x.txt").write_text("x\n", encoding="utf-8")
    git(broken, "remote", "add", "origin", str(tmp_path / "nonexistent.git"))

    batch = run_batch_subdirs(ws, lambda r: run_up_single(r, safety, UpOptions()))
    assert batch["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    statuses = {Path(e["repo"]).name: e["status"] for e in batch["entries"]}
    assert statuses["not_a_repo"] == "skipped_non_git"
    assert statuses["app1"] == "skipped_clean"
    assert statuses["broken_repo"] == "push_failed"


def test_req_005_unlock_preserves_working_tree_locks_and_maintenance(
    tmp_path: Path,
) -> None:
    """REQ-005: unlock borra solo .git/**/*.lock; reset y config/sconfig funcionan."""
    repo = init_local_repo(tmp_path / "repo")
    (repo / "Cargo.lock").write_text("keep me\n", encoding="utf-8")
    (repo / "uv.lock").write_text("keep me too\n", encoding="utf-8")
    git_lock = repo / ".git" / "index.lock"
    ref_lock = repo / ".git" / "refs" / "heads" / "main.lock"
    git_lock.write_text("", encoding="utf-8")
    ref_lock.write_text("", encoding="utf-8")

    dry = run_unlock_single(repo, dry_run=True)
    assert len(dry["locks"]) == 2
    assert git_lock.exists()

    unlocked = run_unlock_single(repo)
    assert unlocked["status"] == "ok"
    assert not git_lock.exists()
    assert not ref_lock.exists()
    assert (repo / "Cargo.lock").exists()
    assert (repo / "uv.lock").exists()

    # Reset soft y reset hard con confirmación
    (repo / "second.txt").write_text("2\n", encoding="utf-8")
    git(repo, "add", "second.txt")
    git(repo, "commit", "-m", "second")
    assert reset_revision(repo, hard=False)["mode"] == "soft"

    git(repo, "commit", "-m", "second again")
    with pytest.raises(GuardrailError):
        reset_revision(repo, hard=True, yes=False, interactive=False)
    assert reset_revision(repo, hard=True, yes=True)["mode"] == "hard"

    # config y sconfig en modo local
    id_res = configure_identity(
        "Jesus Palencia", "sinfallas@gmail.com", local_repo=repo
    )
    assert id_res["scope"] == "local"
    assert git(repo, "config", "--local", "user.name") == "Jesus Palencia"

    sign_res = configure_signing("ABC123DEF", local_repo=repo)
    assert sign_res["gpgsign"] is True
    assert git(repo, "config", "--local", "user.signingkey") == "ABC123DEF"


def test_req_018_worktrees_create_list_clean_and_rm(tmp_path: Path) -> None:
    """REQ-005, REQ-018: wt create/list/rm y wt clean --merged omite worktrees sucios."""
    repo = init_local_repo(tmp_path / "proj")
    created = wt_create(repo, "feat/clean-branch")
    assert created["created_branch"] is True
    wt_clean_path = Path(created["path"])
    assert wt_clean_path.is_dir()

    created_dirty = wt_create(
        repo, "feat/dirty-branch", path=str(tmp_path / "dirty-wt")
    )
    wt_dirty_path = Path(created_dirty["path"])
    (wt_dirty_path / "unsaved.txt").write_text("dirty\n", encoding="utf-8")

    # Legacy alias wt_add con rama existente
    git(repo, "branch", "legacy-br")
    legacy_path = tmp_path / "legacy-wt"
    assert wt_add(repo, legacy_path, "legacy-br")["status"] == "created"
    assert len(wt_list(repo)) == 4

    # Dry-run clean
    dry_clean = wt_clean(repo, merged=True, dry_run=True)
    statuses_dry = {a["branch"]: a["status"] for a in dry_clean["actions"]}
    assert statuses_dry["feat/clean-branch"] == "WOULD_REMOVE"
    assert statuses_dry["feat/dirty-branch"] == "DIRTY_SKIPPED"

    # Clean real: elimina limpios mergeados y conserva sucios
    real_clean = wt_clean(repo, merged=True, dry_run=False)
    statuses_real = {a["branch"]: a["status"] for a in real_clean["actions"]}
    assert statuses_real["feat/clean-branch"] == "REMOVED"
    assert statuses_real["feat/dirty-branch"] == "DIRTY_SKIPPED"
    assert not wt_clean_path.exists()
    assert wt_dirty_path.exists()

    # wt_rm con force sobre worktree sucio
    assert wt_rm(repo, wt_dirty_path, force=True)["status"] == "removed"
    assert not wt_dirty_path.exists()


def test_req_006_push_multi_remote_and_retry_failed(tmp_path: Path) -> None:
    """REQ-006: Push multi-remoto registra fallos y reintenta solo los fallidos."""
    ok_bare = init_bare_repo(tmp_path / "ok.git")
    later_bare = tmp_path / "later.git"
    repo = init_local_repo(tmp_path / "app", origin=ok_bare)
    git(repo, "remote", "add", "backup", str(later_bare))
    state_dir = tmp_path / "push-state"

    first = push_repository(repo, PushOptions(all_remotes=True, state_dir=state_dir))
    assert first["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert first["succeeded"] == 1
    assert first["failed"] == 1

    # Ahora creamos el bare faltante y ejecutamos --retry-failed
    init_bare_repo(later_bare)
    retry = push_repository(repo, PushOptions(retry_failed=True, state_dir=state_dir))
    assert retry["exit_code"] == int(ExitCode.OK)
    assert [r["remote"] for r in retry["results"]] == ["backup"]

    # Segundo retry sin fallidos pendientes -> skipped
    empty_retry = push_repository(
        repo, PushOptions(retry_failed=True, state_dir=state_dir)
    )
    assert empty_retry["skipped"] == 1

    # Remoto inexistente en --remotes lanza ConfigError
    with pytest.raises(ConfigError):
        push_repository(repo, PushOptions(remotes=("ghost",), state_dir=state_dir))


def test_req_007_remotes_sync_conflicts_and_force(tmp_path: Path) -> None:
    """REQ-007: Alinea remotos SSH preservando conflictos sin --force y actualizando con --force."""
    cfg_file = write_secure_config(
        tmp_path / "config.toml",
        """
[providers.github]
type = "github"
git_host = "github.com"
username = "sinfallas"

[providers.gitlab]
type = "gitlab"
git_host = "gitlab.com"
namespace = "sinfallas"
""",
    )
    cfg = load_config(cfg_file)
    repo = init_local_repo(tmp_path / "mytool")
    git(repo, "remote", "add", "github", "git@github.com:old/mytool.git")

    dry = sync_local_remotes(repo, cfg, RemoteSyncOptions(dry_run=True))
    actions_dry = {a["remote"]: a["status"] for a in dry["actions"]}
    assert actions_dry == {"github": "conflict", "gitlab": "would_add"}
    assert dry["exit_code"] == int(ExitCode.PARTIAL_FAILURE)

    no_force = sync_local_remotes(repo, cfg, RemoteSyncOptions(force=False))
    assert no_force["conflicts"] == 1
    assert git(repo, "remote", "get-url", "github") == "git@github.com:old/mytool.git"
    assert (
        git(repo, "remote", "get-url", "gitlab")
        == "git@gitlab.com:sinfallas/mytool.git"
    )

    forced = sync_local_remotes(repo, cfg, RemoteSyncOptions(force=True))
    assert forced["conflicts"] == 0
    assert (
        git(repo, "remote", "get-url", "github")
        == "git@github.com:sinfallas/mytool.git"
    )

    unchanged = sync_local_remotes(repo, cfg, RemoteSyncOptions())
    assert all(a["status"] == "unchanged" for a in unchanged["actions"])


def test_req_013_init_and_doctor(tmp_path: Path) -> None:
    """REQ-013: init crea 0600 sin sobrescribir y doctor reporta PASS/FAIL/SKIPPED."""
    cfg_path = tmp_path / "conf" / "config.toml"
    created = init_config_file(cfg_path)
    assert created["mode"] == "0600"
    assert (cfg_path.stat().st_mode & 0o777) == 0o600

    with pytest.raises(ConfigError):
        init_config_file(cfg_path, force=False)
    assert init_config_file(cfg_path, force=True)["status"] == "created"

    # Doctor sin config -> SKIPPED
    no_cfg = run_doctor(tmp_path / "missing.toml")
    assert any(
        c["component"] == "config" and c["status"] == "SKIPPED"
        for c in no_cfg["checks"]
    )

    # Doctor con proveedor generic-ssh + probe SSH mockeado
    ssh_cfg = write_secure_config(
        tmp_path / "ssh.toml",
        """
[providers.lp]
type = "generic-ssh"
git_host = "git.launchpad.net"
namespace = "~sinfallas"
""",
    )
    ok_doc = run_doctor(
        ssh_cfg,
        client_factory=lambda p, t: GenericSSHProvider(p, t),
        ssh_probe=lambda p: {
            "component": f"ssh:{p.name}",
            "status": "PASS",
            "detail": "ok",
        },
    )
    assert ok_doc["exit_code"] == int(ExitCode.OK)
    assert any(
        c["component"] == "api:lp" and c["status"] == "SKIPPED"
        for c in ok_doc["checks"]
    )

    # probe_ssh con saludo estándar de GitHub/GitLab
    prov = ProviderConfig(
        name="gh", provider_type="github", git_host="github.com", namespace="u"
    )
    fake_proc = subprocess.CompletedProcess(
        args=["ssh"],
        returncode=1,
        stdout="",
        stderr="Hi sinfallas! You've successfully authenticated",
    )
    with patch("mygit.doctor.shutil.which", return_value="/usr/bin/ssh"):
        with patch("mygit.doctor.subprocess.run", return_value=fake_proc):
            assert probe_ssh(prov)["status"] == "PASS"
    with patch("mygit.doctor.shutil.which", return_value=None):
        assert probe_ssh(prov)["status"] == "FAIL"
