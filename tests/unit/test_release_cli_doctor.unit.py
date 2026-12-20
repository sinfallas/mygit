"""Unit tests for release CLI, [release] config, and doctor ssh-agent check (REQ-036..REQ-038)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from helpers import git, init_local_repo, write_secure_config

from mygit.cli import run_cli
from mygit.config import DEFAULT_RELEASE_BASE_BRANCHES, load_config
from mygit.doctor import run_doctor
from mygit.errors import ConfigError, ExitCode


def _run_json(
    capsys: pytest.CaptureFixture[str], argv: list[str], cwd: Path
) -> tuple[int, dict[str, object]]:
    code = run_cli([*argv, "--json"], cwd=cwd)
    out = capsys.readouterr().out.strip()
    return code, json.loads(out)


def test_req_036_config_release_section_parsing(tmp_path: Path) -> None:
    """REQ-036: Parse [release] config defaults, custom values, and invalid inputs."""
    default_cfg = load_config(tmp_path / "absent.toml", require_exists=False)
    assert default_cfg.release.base_branches == DEFAULT_RELEASE_BASE_BRANCHES
    assert default_cfg.release.remote == "origin"
    assert default_cfg.release.tag_prefix == "v"

    valid = write_secure_config(
        tmp_path / "valid.toml",
        """
[release]
base_branches = ["main", "staging", "develop"]
remote = "upstream"
tag_prefix = "rel-"
""",
    )
    loaded = load_config(valid, require_exists=True)
    assert loaded.release.base_branches == ("main", "staging", "develop")
    assert loaded.release.remote == "upstream"
    assert loaded.release.tag_prefix == "rel-"

    for idx, bad_toml in enumerate(
        (
            'release = "invalid"\n',
            "[release]\nbase_branches = []\n",
            '[release]\nremote = "   "\n',
            '[release]\ntag_prefix = ""\n',
        )
    ):
        bad_file = write_secure_config(tmp_path / f"bad_{idx}.toml", bad_toml)
        with pytest.raises(ConfigError):
            load_config(bad_file, require_exists=True)


def test_req_036_req_037_cli_release_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-036, REQ-037: End-to-end CLI flow for release plan, start, notes, tag, and capabilities."""
    repo = init_local_repo(tmp_path / "cli-rel")
    cfg = write_secure_config(
        tmp_path / "config.toml",
        '[release]\nbase_branches = ["main", "master", "staging"]\n',
    )

    # Missing release subcommand -> exit 2
    code, missing_env = _run_json(capsys, ["release", "--config", str(cfg)], repo)
    assert code == int(ExitCode.USAGE_OR_CONFIG)
    assert missing_env["ok"] is False

    # capabilities lists release subcommands and supports --command filter
    code, caps = _run_json(
        capsys, ["capabilities", "--command", "release", "--config", str(cfg)], repo
    )
    assert code == int(ExitCode.OK)
    names = {c["name"] for c in caps["data"]["commands"]}  # type: ignore[index]
    assert names == {"release plan", "release start", "release notes", "release tag"}

    # release plan (minified JSON omits redundant exit_code/empty lists)
    code, plan = _run_json(
        capsys, ["release", "plan", "feat", "--no-fetch", "--config", str(cfg)], repo
    )
    assert code == int(ExitCode.OK)
    assert plan["data"]["new_tag"] == "v0.1.0"  # type: ignore[index]
    assert "exit_code" not in plan["data"]  # type: ignore[operator]

    # release notes with no conventional commits (human output path too)
    assert run_cli(["release", "notes", "--config", str(cfg)], cwd=repo) == 0
    assert "No matching Conventional Commits." in capsys.readouterr().out

    # release start --dry-run
    code, dry_start = _run_json(
        capsys,
        ["release", "start", "feat", "--dry-run", "--no-fetch", "--config", str(cfg)],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert dry_start["data"]["status"] == "would_start"  # type: ignore[index]

    # MYGIT_READ_ONLY=1 blocks release start
    monkeypatch.setenv("MYGIT_READ_ONLY", "1")
    code, blocked = _run_json(
        capsys,
        ["release", "start", "feat", "--no-fetch", "--config", str(cfg)],
        repo,
    )
    assert code == int(ExitCode.GUARDRAIL_BLOCKED)
    assert blocked["exit_code"] == int(ExitCode.GUARDRAIL_BLOCKED)
    monkeypatch.delenv("MYGIT_READ_ONLY", raising=False)

    # release start --quiet-ok creates branch with minimal summary
    code, started = _run_json(
        capsys,
        [
            "release",
            "start",
            "feat",
            "--no-fetch",
            "--quiet-ok",
            "--config",
            str(cfg),
        ],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert started["data"] == {
        "branch": "release/v0.1.0",
        "tag": "v0.1.0",
        "status": "started",
    }

    # Commit a conventional feature and check release notes (compact + --include-markdown + human)
    (repo / "feature.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "feature.py")
    git(repo, "commit", "-m", "feat(core): launch v0.1.0")
    code, notes = _run_json(capsys, ["release", "notes", "--config", str(cfg)], repo)
    assert code == int(ExitCode.OK)
    assert "markdown" not in notes["data"]  # type: ignore[operator]
    assert "launch v0.1.0" in notes["data"]["sections"]["Features"][0]  # type: ignore[index]

    code, notes_md = _run_json(
        capsys,
        ["release", "notes", "--include-markdown", "--config", str(cfg)],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert "#### Features" in notes_md["data"]["markdown"]  # type: ignore[index]
    assert run_cli(["release", "notes", "--config", str(cfg)], cwd=repo) == 0
    assert "#### Features" in capsys.readouterr().out

    # release tag --dry-run
    code, dry_tag = _run_json(
        capsys,
        ["release", "tag", "--dry-run", "--no-fetch", "--config", str(cfg)],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert dry_tag["data"]["status"] == "would_tag"  # type: ignore[index]

    # release tag without --no-edit in non-TTY -> exit 6
    with patch("mygit.release.is_interactive", return_value=False):
        code, non_tty = _run_json(
            capsys, ["release", "tag", "--no-fetch", "--config", str(cfg)], repo
        )
    assert code == int(ExitCode.GUARDRAIL_BLOCKED)
    assert non_tty["ok"] is False

    # release tag --no-edit --quiet-ok creates annotated tag with minimal JSON
    code, tagged = _run_json(
        capsys,
        [
            "release",
            "tag",
            "--no-edit",
            "--no-fetch",
            "--quiet-ok",
            "--config",
            str(cfg),
        ],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert tagged["data"] == {"tag": "v0.1.0", "signed": False, "status": "tagged"}
    assert "v0.1.0" in git(repo, "tag", "--list")

    # Non-quiet release start + non-quiet release tag on patch branch
    git(repo, "checkout", "main")
    code, started_full = _run_json(
        capsys,
        ["release", "start", "fix", "--no-fetch", "--config", str(cfg)],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert started_full["data"]["new_branch"] == "bugfix/v0.1.1"  # type: ignore[index]
    code, tagged_full = _run_json(
        capsys,
        ["release", "tag", "--no-edit", "--no-fetch", "--config", str(cfg)],
        repo,
    )
    assert code == int(ExitCode.OK)
    assert tagged_full["data"]["tag"] == "v0.1.1"  # type: ignore[index]
    assert tagged_full["data"]["notes_bytes"] > 0  # type: ignore[index]


def test_req_038_doctor_ssh_agent_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-038: doctor performs read-only ssh-agent diagnostic reporting PASS or SKIPPED."""
    missing_cfg = tmp_path / "missing.toml"

    # 1. SSH_AUTH_SOCK unset -> SKIPPED
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    doc_no_sock = run_doctor(missing_cfg)
    agent_checks = [c for c in doc_no_sock["checks"] if c["component"] == "ssh-agent"]
    assert len(agent_checks) == 1
    assert agent_checks[0]["status"] == "SKIPPED"
    assert doc_no_sock["exit_code"] == int(ExitCode.OK)

    # 2. SSH_AUTH_SOCK set, ssh-add missing -> SKIPPED
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "fake-agent.sock"))
    with patch("mygit.doctor.shutil.which", return_value=None):
        doc_no_bin = run_doctor(missing_cfg)
    agent_no_bin = next(
        c for c in doc_no_bin["checks"] if c["component"] == "ssh-agent"
    )
    assert agent_no_bin["status"] == "SKIPPED"

    # 3. Loaded keys -> PASS with key count
    loaded_proc = subprocess.CompletedProcess(
        args=["ssh-add", "-l"],
        returncode=0,
        stdout="256 SHA256:aaa user@host (ED25519)\n4096 SHA256:bbb other@host (RSA)\n",
        stderr="",
    )
    import shutil

    real_which = shutil.which

    def which_ssh_add(name: str) -> str | None:
        return "/usr/bin/ssh-add" if name == "ssh-add" else real_which(name)

    with patch("mygit.doctor.shutil.which", side_effect=which_ssh_add):
        with patch("mygit.doctor.subprocess.run", return_value=loaded_proc):
            doc_pass = run_doctor(missing_cfg)
    agent_pass = next(c for c in doc_pass["checks"] if c["component"] == "ssh-agent")
    assert agent_pass["status"] == "PASS"
    assert "2 key(s)" in agent_pass["detail"]

    # 4. Agent active but no identities (rc=1) -> SKIPPED
    empty_proc = subprocess.CompletedProcess(
        args=["ssh-add", "-l"],
        returncode=1,
        stdout="The agent has no identities.\n",
        stderr="",
    )
    with patch("mygit.doctor.shutil.which", side_effect=which_ssh_add):
        with patch("mygit.doctor.subprocess.run", return_value=empty_proc):
            doc_empty = run_doctor(missing_cfg)
    agent_empty = next(c for c in doc_empty["checks"] if c["component"] == "ssh-agent")
    assert agent_empty["status"] == "SKIPPED"

    # 5. TimeoutExpired -> SKIPPED (never hangs or fails doctor)
    with patch("mygit.doctor.shutil.which", side_effect=which_ssh_add):
        with patch(
            "mygit.doctor.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["ssh-add", "-l"], timeout=5),
        ):
            doc_to = run_doctor(missing_cfg)
    agent_to = next(c for c in doc_to["checks"] if c["component"] == "ssh-agent")
    assert agent_to["status"] == "SKIPPED"

    # 6. CLI doctor --json surfaces ssh-agent component cleanly
    code, env = _run_json(capsys, ["doctor", "--config", str(missing_cfg)], tmp_path)
    assert code == int(ExitCode.OK)
    comps = [c["component"] for c in env["data"]["checks"]]  # type: ignore[index]
    assert "ssh-agent" in comps
