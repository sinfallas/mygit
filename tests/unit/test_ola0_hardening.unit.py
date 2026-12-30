"""Ola 0 hardening & enterprise parity tests for mygit (REQ-050..REQ-054)."""

from __future__ import annotations

import os
import runpy
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from mygit.config import SafetyConfig
from mygit.errors import AuthNetworkError, ConfigError, ExitCode, GuardrailError
from mygit.git_runner import GitRunOptions, build_git_env, run_git
from mygit.http_client import HttpRequestSpec, http_json_request
from mygit.safety import (
    enforce_pre_commit_safety,
    ensure_branch_not_protected,
    ensure_confirmed,
    ensure_writable,
    matches_secret_glob,
    scan_file_content,
    scan_working_tree,
)
from mygit.worktree_ops import (
    WorktreeSeedOptions,
    enrich_worktree_entry,
    seed_worktree_files,
)


def _fake_addrinfo(ip: str, port: int = 443) -> list[Any]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]


@pytest.mark.parametrize(
    "resolved_ip",
    [
        "169.254.169.254",
        "::ffff:169.254.169.254",
        "100.100.100.200",
        "100.64.0.1",
        "127.0.0.1",
        "::1",
        "10.0.0.5",
        "fd00:ec2::254",
    ],
)
def test_req_041_http_client_blocks_ssrf_pre_dns_and_ipv4_mapped_ipv6(
    resolved_ip: str,
) -> None:
    """REQ-041 / SEG-19: Pre-DNS resolution blocks metadata, CGNAT, loopback, private, and IPv4-mapped IPv6."""
    spec = HttpRequestSpec(
        method="GET",
        url="https://rebind.attacker.example/api/v1/repos",
        headers={},
    )
    with patch(
        "mygit.http_client.socket.getaddrinfo", return_value=_fake_addrinfo(resolved_ip)
    ):
        with pytest.raises(AuthNetworkError) as exc_info:
            http_json_request(spec)
    assert exc_info.value.code == ExitCode.AUTH_OR_NETWORK


def test_req_041_http_client_allows_explicit_localhost_when_insecure_http_enabled() -> (
    None
):
    """REQ-041: Loopback is allowed only when allow_insecure_http=True for local test/forge servers."""
    spec = HttpRequestSpec(
        method="GET",
        url="http://127.0.0.1:9/health",
        headers={},
        allow_insecure_http=True,
        timeout_sec=1,
    )
    with patch(
        "mygit.http_client.socket.getaddrinfo",
        return_value=_fake_addrinfo("127.0.0.1", 9),
    ):
        with pytest.raises(AuthNetworkError) as exc_info:
            http_json_request(spec)
    assert "Blocked non-public" not in str(exc_info.value)


def test_req_042_worktree_seed_blocks_hidden_secrets_and_symlinks(
    tmp_path: Path,
) -> None:
    """REQ-051 / SEG-20: seed_worktree_files scans file content (incl. npm_ & PEM) and rejects symlinks."""
    src = tmp_path / "src_repo"
    dst = tmp_path / "dst_wt"
    src.mkdir()
    dst.mkdir()

    # Innocent filename containing an npm token must be blocked by content scan
    npm_tok = "npm_" + ("A1b2C3d4E5" * 4)
    (src / "config.local.json").write_text(
        f'{{"token": "{npm_tok}"}}\n', encoding="utf-8"
    )
    with pytest.raises(GuardrailError) as exc_info:
        seed_worktree_files(
            src,
            dst,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("config.local.json",), allow_risky=False),
        )
    assert "npm_token" in str(exc_info.value)
    assert not (dst / "config.local.json").exists()

    # Symlink target must be rejected with O_NOFOLLOW / ConfigError
    secret_outside = tmp_path / "outside.txt"
    secret_outside.write_text("sensitive", encoding="utf-8")
    (src / "link.txt").symlink_to(secret_outside)
    with pytest.raises(ConfigError):
        seed_worktree_files(
            src,
            dst,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("link.txt",), allow_risky=False),
        )


def test_req_042_safety_scan_file_content_handles_nofollow_and_npm_token(
    tmp_path: Path,
) -> None:
    """REQ-042 / SEG-20: safety.scan_file_content opens via O_NOFOLLOW and detects npm_ tokens."""
    normal = tmp_path / "app.cfg"
    normal.write_text("TOKEN=" + "npm_" + ("Z9y8X7w6V5" * 4) + "\n", encoding="utf-8")
    assert scan_file_content(normal) == "npm_token"

    sym = tmp_path / "sym.cfg"
    sym.symlink_to(normal)
    assert scan_file_content(sym) == "symlink_forbidden"

    # Verify SafetyConfig defaults and scan_working_tree works with SafetyConfig
    cfg = SafetyConfig()
    assert cfg.read_only is False
    assert "main" in cfg.protected_branches
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "leak.txt").write_text(
        "TOKEN=" + "npm_" + ("Q1w2E3r4T5" * 4) + "\n", encoding="utf-8"
    )
    tree_findings = scan_working_tree(repo, cfg)
    assert any(f.reason == "secret_pattern:npm_token" for f in tree_findings)


def test_req_043_git_runner_neutralizes_repo_hooks_and_ssh_command(
    tmp_path: Path,
) -> None:
    """REQ-043 / SEG-20: git_runner injects core.hooksPath=/dev/null and overrides core.sshCommand."""
    env = build_git_env(GitRunOptions(cwd=tmp_path, non_interactive=True))
    count = int(env["GIT_CONFIG_COUNT"])
    pairs = {
        env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(count)
    }
    assert pairs.get("core.hooksPath") == "/dev/null"
    assert pairs.get("protocol.ext.allow") == "never"
    assert pairs.get("core.fsmonitor") == "false"
    assert "BatchMode=yes" in pairs.get("core.sshCommand", "")

    # Real git invocation in a repo with malicious local .git/config must not execute hook/sshCommand
    repo = tmp_path / "evil_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo, check=True)
    (repo / "a.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    marker = tmp_path / "pwned.marker"
    hook_dir = repo / "evil_hooks"
    hook_dir.mkdir()
    (hook_dir / "post-checkout").write_text(
        f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8"
    )
    os.chmod(hook_dir / "post-checkout", 0o700)
    subprocess.run(
        ["git", "config", "core.hooksPath", str(hook_dir)], cwd=repo, check=True
    )
    subprocess.run(
        ["git", "config", "core.sshCommand", f"touch {marker}"], cwd=repo, check=True
    )

    res = run_git(["checkout", "-b", "probe-safe"], GitRunOptions(cwd=repo))
    assert res.returncode == 0
    assert not marker.exists()
    ssh_cfg = run_git(
        ["config", "--get", "core.sshCommand"],
        GitRunOptions(cwd=repo, non_interactive=True),
    )
    assert ssh_cfg.returncode == 0
    assert "BatchMode=yes" in ssh_cfg.stdout
    assert str(marker) not in ssh_cfg.stdout


def test_req_044_main_module_and_wt_add_alias_and_debian_packaging() -> None:
    """REQ-053 / QA-11: Verify __main__.py real subprocess, wt-add CLI help, and 7/7 debian/* files."""
    with patch("mygit.cli.main", return_value=0) as mock_main:
        runpy.run_module("mygit", run_name="__main__")
    mock_main.assert_called_once()

    repo_root = next(
        (p for p in Path(__file__).resolve().parents if (p / "debian").is_dir()),
        Path(__file__).resolve().parents[2],
    )
    proc_env = {**os.environ, "PYTHONPATH": str(repo_root / "src")}
    wt_help = subprocess.run(
        [sys.executable, "-m", "mygit", "wt-add", "--help"],
        capture_output=True,
        text=True,
        env=proc_env,
        check=False,
    )
    assert wt_help.returncode == 0
    assert "wt-add" in wt_help.stdout
    debian_dir = repo_root / "debian"
    required_debian = [
        "changelog",
        "clean",
        "control",
        "copyright",
        "preinst",
        "rules",
        "source/format",
    ]
    for rel in required_debian:
        p = debian_dir / rel
        assert p.is_file(), f"Missing debian/{rel}"
        assert p.read_text(encoding="utf-8").strip() != ""
    assert (debian_dir / "rules").stat().st_mode & 0o111
    assert (debian_dir / "preinst").stat().st_mode & 0o111

    # Verify enterprise governance artifacts (REQ-045)
    assert (repo_root / "architecture" / "mygit.calm.json").is_file()
    assert (repo_root / ".agents" / "boundaries.json").is_file()
    assert (repo_root / ".github" / "CODEOWNERS").is_file()
    assert (repo_root / ".github" / "workflows" / "qa-11x-pr.yml").is_file()
    assert not (repo_root / "scripts" / "audit-edge.sh").exists()
    assert not (repo_root / "scripts" / "auditar-pagespeed.sh").exists()


def test_req_045_mutation_kill_safety_and_worktree_invariants(tmp_path: Path) -> None:
    """REQ-045: Kill mutations across safety.py and worktree_ops.py (labels, BOMs, guardrails, hints)."""
    # 1. All 10 content secret patterns + exact labels
    samples = [
        ("github_token", "ghp_" + "A" * 20),
        ("github_pat", "github_pat_" + "B" * 20),
        ("gitlab_token", "glpat-" + "C" * 16),
        ("pypi_token", "pypi-" + "D" * 16),
        ("slack_token", "xoxb-" + "E" * 10),
        ("google_api_key", "AIza" + "F" * 30),
        ("openai_or_api_key", "sk-" + "G" * 20),
        ("pem_private_key", "-----BEGIN " + "RSA PRIVATE KEY-----"),
        ("aws_access_key", "AKIA" + "H" * 16),
        ("npm_token", "npm_" + "J" * 30),
    ]
    for expected_label, secret_val in samples:
        f = tmp_path / f"sample_{expected_label}.txt"
        f.write_text(f"val={secret_val}\n", encoding="utf-8")
        assert scan_file_content(f) == expected_label

    # 2. UTF-16 LE/BE BOM decoding, binary NUL skip, non-regular dir, and unreadable missing file
    u16le = tmp_path / "u16le.txt"
    u16le.write_bytes(("npm_" + "K" * 30).encode("utf-16"))
    assert scan_file_content(u16le) == "npm_token"
    u16be = tmp_path / "u16be.txt"
    u16be.write_bytes(b"\xfe\xff" + ("AKIA" + "M" * 16).encode("utf-16-be"))
    assert scan_file_content(u16be) == "aws_access_key"
    binary = tmp_path / "bin.dat"
    binary.write_bytes(b"\x00\x01npm_" + b"N" * 30)
    assert scan_file_content(binary) is None
    assert scan_file_content(tmp_path) == "non_regular_file"
    assert scan_file_content(tmp_path / "does-not-exist") == "unreadable_file"

    # 3. Guardrail errors, exact messages, details, hints, interactive confirm, and glob matching
    with pytest.raises(GuardrailError) as ro_exc:
        ensure_writable(SafetyConfig(read_only=True), "push")
    assert str(ro_exc.value) == "Operation 'push' blocked: read-only mode is enabled."
    assert ro_exc.value.details == {"operation": "push", "read_only": True}
    assert (
        ro_exc.value.hint
        == "Unset MYGIT_READ_ONLY or set safety.read_only = false in config.toml."
    )

    with pytest.raises(GuardrailError) as conf_exc:
        ensure_confirmed("delete branch", yes=False, interactive=False)
    assert (
        str(conf_exc.value)
        == "Confirmation required in non-interactive mode: delete branch"
    )
    assert conf_exc.value.hint == "Re-run with --yes to confirm explicitly."
    ensure_confirmed("delete branch", yes=True, interactive=False)
    with patch("builtins.input", return_value=" YES ") as mock_in:
        ensure_confirmed("ship release", yes=False, interactive=True)
        mock_in.assert_called_once_with("ship release [y/N]: ")
    with patch("builtins.input", return_value="y"):
        ensure_confirmed("ship release", yes=False, interactive=True)
    with patch("builtins.input", return_value="no"):
        with pytest.raises(GuardrailError, match=r"^Operation cancelled by user\.$"):
            ensure_confirmed("ship release", yes=False, interactive=True)

    with pytest.raises(GuardrailError) as br_exc:
        ensure_branch_not_protected(
            "refs/heads/main", SafetyConfig(), allow_protected=False
        )
    assert str(br_exc.value) == "Protected branch 'main' is blocked by [safety] policy."
    assert br_exc.value.details == {"branch": "main"}
    assert (
        br_exc.value.hint
        == "Pass --allow-protected to explicitly allow modifying this branch."
    )
    ensure_branch_not_protected("refs/heads/main", SafetyConfig(), allow_protected=True)
    assert matches_secret_glob("sub/.env.prod", ("*.env*", ".env*")) is True
    assert matches_secret_glob("sub/app.py", (".env*",)) is False

    # 3b. enforce_pre_commit_safety exact message/hint/details + staged_only + rename/delete porcelain + size limit
    safety_repo = tmp_path / "safety_repo"
    safety_repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=safety_repo, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=safety_repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@e"], cwd=safety_repo, check=True)
    (safety_repo / "old.txt").write_text("ok\n", encoding="utf-8")
    (safety_repo / "del.txt").write_text("bye\n", encoding="utf-8")
    subprocess.run(["git", "add", "old.txt", "del.txt"], cwd=safety_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=safety_repo, check=True)
    subprocess.run(["git", "mv", "old.txt", "renamed.txt"], cwd=safety_repo, check=True)
    subprocess.run(["git", "rm", "-q", "del.txt"], cwd=safety_repo, check=True)
    (safety_repo / ".env").write_text("KEY=val\n", encoding="utf-8")
    (safety_repo / "big.bin").write_bytes(b"a" * (1024 * 1024 + 5))
    subprocess.run(["git", "add", ".env"], cwd=safety_repo, check=True)
    staged_findings = scan_working_tree(safety_repo, SafetyConfig(), staged_only=True)
    assert any(
        f.path == ".env" and f.reason == "secret_path_glob" for f in staged_findings
    )
    all_findings = scan_working_tree(
        safety_repo, SafetyConfig(max_file_size_mb=1), staged_only=False
    )
    assert any(
        f.path == "big.bin" and f.reason == "exceeds_max_file_size_mb(1)"
        for f in all_findings
    )
    with pytest.raises(GuardrailError) as pre_exc:
        enforce_pre_commit_safety(
            safety_repo, SafetyConfig(), allow_risky=False, staged_only=True
        )
    assert (
        str(pre_exc.value)
        == "Pre-commit safety guardrail blocked risky files: .env (secret_path_glob)"
    )
    assert (
        pre_exc.value.hint
        == "Remove or ignore these files, or re-run with --allow-risky."
    )
    assert pre_exc.value.details == {
        "findings": [{"path": ".env", "reason": "secret_path_glob"}]
    }
    enforce_pre_commit_safety(
        safety_repo, SafetyConfig(), allow_risky=True, staged_only=True
    )

    # 4. worktree_ops enrichment & seeding exact messages/hints/details
    missing_enr = enrich_worktree_entry({"path": str(tmp_path / "absent-wt")})
    assert missing_enr["missing"] is True
    assert missing_enr["dirty"] is False
    assert missing_enr["ahead"] == 0
    assert missing_enr["behind"] == 0
    assert missing_enr["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0}
    real_enr = enrich_worktree_entry({"path": str(safety_repo)})
    assert real_enr["missing"] is False
    assert real_enr["dirty"] is True

    src_repo = tmp_path / "wt_src"
    dst_wt = tmp_path / "wt_dst"
    src_repo.mkdir()
    dst_wt.mkdir()
    (src_repo / "ok.txt").write_text("clean\n", encoding="utf-8")
    (src_repo / "sec.txt").write_text("npm_" + "P" * 30 + "\n", encoding="utf-8")
    (src_repo / ".env").write_text("A=B\n", encoding="utf-8")
    (src_repo / "sub").mkdir()

    with pytest.raises(GuardrailError) as glob_exc:
        seed_worktree_files(
            src_repo, dst_wt, SafetyConfig(), WorktreeSeedOptions(copy_files=(".env",))
        )
    assert str(glob_exc.value) == "Worktree seeding blocked secret-matching path: .env"
    assert (
        glob_exc.value.hint
        == "Remove the secret path from copy_files or pass --allow-risky."
    )
    assert glob_exc.value.details == {"path": ".env", "reason": "secret_path_glob"}

    with pytest.raises(GuardrailError) as content_exc:
        seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("sec.txt",)),
        )
    assert (
        str(content_exc.value)
        == "Worktree seeding blocked secret content (npm_token) in: sec.txt"
    )
    assert (
        content_exc.value.hint == "Remove the secret or pass --allow-risky explicitly."
    )
    assert content_exc.value.details == {"path": "sec.txt", "reason": "npm_token"}

    # allow_risky=True & block_secret_files=False both allow copying
    res_risky = seed_worktree_files(
        src_repo,
        dst_wt,
        SafetyConfig(),
        WorktreeSeedOptions(
            copy_files=(" ok.txt ", "ok.txt", "sec.txt", "missing.txt", "   "),
            allow_risky=True,
        ),
    )
    assert res_risky == {
        "copied": ["ok.txt", "sec.txt"],
        "skipped_missing": ["missing.txt"],
    }
    assert (dst_wt / "ok.txt").read_text(encoding="utf-8") == "clean\n"

    # block_secret_files=False bypasses content scan
    dst_wt2 = tmp_path / "wt_dst2"
    dst_wt2.mkdir()
    res_noblock = seed_worktree_files(
        src_repo,
        dst_wt2,
        SafetyConfig(block_secret_files=False),
        WorktreeSeedOptions(copy_files=("sec.txt",), allow_risky=False),
    )
    assert res_noblock["copied"] == ["sec.txt"]

    # Directory target rejected, traversal rejected, absolute rejected, symlink in destination rejected
    with pytest.raises(ConfigError) as dir_exc:
        seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("sub",)),
        )
    assert (
        str(dir_exc.value)
        == "Worktree copy_files supports regular non-symlink files only: sub"
    )
    assert (
        dir_exc.value.hint
        == "List individual regular files instead of directories or symlinks."
    )
    with pytest.raises(ConfigError) as trav_exc:
        seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("../escape.txt",)),
        )
    assert (
        str(trav_exc.value)
        == "Worktree copy_files path must be relative without '..': ../escape.txt"
    )
    assert (
        trav_exc.value.hint
        == "Use repository-relative paths such as '.config/local.json'."
    )
    sym_dst = tmp_path / "wt_sym_dst"
    sym_dst.mkdir()
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (sym_dst / "linked").symlink_to(outside_dir)
    (src_repo / "linked").mkdir()
    (src_repo / "linked" / "f.txt").write_text("hi\n", encoding="utf-8")
    with pytest.raises(
        GuardrailError, match=r"^Refusing to write worktree seed through symlink:"
    ):
        seed_worktree_files(
            src_repo,
            sym_dst,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("linked/f.txt",)),
        )
