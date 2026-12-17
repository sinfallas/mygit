"""Unit tests for token-efficient AI views: diff-summary and log-compact (REQ-020, REQ-021)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import git, init_local_repo

from mygit.ai_views import (
    DiffSummaryOptions,
    LogCompactOptions,
    collect_diff_summary,
    collect_log_compact,
)
from mygit.cli import run_cli
from mygit.errors import ConfigError


def test_req_020_diff_summary_filters_lockfiles_binaries_and_enforces_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-020: diff-summary excludes lockfiles/binaries, returns hunk headers, and enforces max_bytes."""
    repo = init_local_repo(tmp_path / "app")
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    (repo / "uv.lock").write_text("v1\n", encoding="utf-8")
    (repo / "logo.bin").write_bytes(b"\x00\x01\x02\x03")
    git(repo, "add", "app.py", "uv.lock", "logo.bin")
    git(repo, "commit", "-m", "add base files")

    # Modify source, lockfile, and binary
    (repo / "app.py").write_text(
        "def greet():\n    return 'hello world'\n\ndef bye():\n    return 'bye'\n",
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text("v2\nline2\n", encoding="utf-8")
    (repo / "logo.bin").write_bytes(b"\x00\x01\x02\xff\xfe")

    summary = collect_diff_summary(repo, DiffSummaryOptions(max_bytes=4096))
    assert summary["files_total"] == 1
    assert summary["skipped_lockfiles"] == 1
    assert summary["skipped_binary"] == 1
    assert summary["files"][0]["path"] == "app.py"
    assert any(h.startswith("@@ ") for h in summary["files"][0]["hunks"])
    assert summary["truncated"] is False

    # --include-lockfiles includes uv.lock
    with_locks = collect_diff_summary(
        repo, DiffSummaryOptions(max_bytes=4096, include_lockfiles=True)
    )
    assert with_locks["files_total"] == 2
    assert with_locks["skipped_lockfiles"] == 0

    # Strict max_bytes truncation guarantee
    clipped = collect_diff_summary(repo, DiffSummaryOptions(max_bytes=160))
    encoded = json.dumps(clipped, separators=(",", ":")).encode("utf-8")
    assert len(encoded) <= 160
    assert clipped["truncated"] is True

    # --stat-only omits hunks and --max-hunks caps hunks per file
    stat_only = collect_diff_summary(
        repo, DiffSummaryOptions(max_bytes=4096, stat_only=True)
    )
    assert "hunks" not in stat_only["files"][0]

    (repo / "multi.py").write_text(
        "\n".join(f"line_{i} = {i}" for i in range(40)) + "\n", encoding="utf-8"
    )
    git(repo, "add", "multi.py")
    git(repo, "commit", "-m", "add multi")
    (repo / "multi.py").write_text(
        "\n".join(
            f"line_{i} = {i + 100}" if i in {2, 20, 35} else f"line_{i} = {i}"
            for i in range(40)
        )
        + "\n",
        encoding="utf-8",
    )
    capped = collect_diff_summary(repo, DiffSummaryOptions(max_bytes=4096, max_hunks=1))
    multi_entry = next(f for f in capped["files"] if f["path"] == "multi.py")
    assert len(multi_entry["hunks"]) == 1
    assert multi_entry["hunks_omitted"] == 2

    # Empty-hunk file (chmod-only mode change has 0 hunks -> omits "hunks" key)
    git(repo, "checkout", "--", "multi.py")
    (repo / "multi.py").chmod(0o755)
    mode_only = collect_diff_summary(repo, DiffSummaryOptions(max_bytes=4096))
    mode_entry = next(f for f in mode_only["files"] if f["path"] == "multi.py")
    assert "hunks" not in mode_entry
    git(repo, "checkout", "--", "multi.py")
    git(repo, "add", "app.py")
    assert run_cli(["diff-summary", "--staged", "--stat-only", "--json"], cwd=repo) == 0
    cli_data = json.loads(capsys.readouterr().out)["data"]
    assert cli_data["files_total"] == 1
    assert "hunks" not in cli_data["files"][0]

    # Validation errors
    with pytest.raises(ConfigError):
        collect_diff_summary(tmp_path / "not-git", DiffSummaryOptions())
    with pytest.raises(ConfigError):
        collect_diff_summary(repo, DiffSummaryOptions(max_bytes=32))
    with pytest.raises(ConfigError):
        collect_diff_summary(repo, DiffSummaryOptions(max_hunks=-1))


def test_req_021_log_compact_format_since_and_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-021: log-compact emits sha7|date|author|subject bounded to max_bytes."""
    repo = init_local_repo(tmp_path / "logrepo")
    base_sha = git(repo, "rev-parse", "HEAD")
    for idx in range(5):
        (repo / f"f{idx}.txt").write_text(f"val {idx}\n", encoding="utf-8")
        git(repo, "add", f"f{idx}.txt")
        git(repo, "commit", "-m", f"feat: add file number {idx} with description")

    res = collect_log_compact(repo, LogCompactOptions(limit=10, since=base_sha))
    assert res["total_returned"] == 5
    assert res["truncated"] is False
    parts = res["commits"][0].split("|")
    assert len(parts) == 4
    assert len(parts[0]) >= 7

    # Tight byte budget triggers truncation cleanly
    clipped = collect_log_compact(repo, LogCompactOptions(limit=10, max_bytes=150))
    raw = json.dumps(clipped, separators=(",", ":")).encode("utf-8")
    assert len(raw) <= 150
    assert clipped["truncated"] is True
    assert clipped["total_returned"] < 5

    # Long commit subjects are capped to protect token budget
    (repo / "long.txt").write_text("x\n", encoding="utf-8")
    git(repo, "add", "long.txt")
    git(repo, "commit", "-m", "feat: " + ("longword " * 30))
    long_log = collect_log_compact(repo, LogCompactOptions(limit=1))
    assert long_log["commits"][0].endswith("...")
    assert len(long_log["commits"][0]) <= 140

    # Empty repo without commits returns empty list
    empty_repo = init_local_repo(tmp_path / "empty-log", with_commit=False)
    empty_res = collect_log_compact(empty_repo, LogCompactOptions())
    assert empty_res["commits"] == []

    # CLI execution
    assert run_cli(["log-compact", "-n", "2", "--json"], cwd=repo) == 0
    cli_log = json.loads(capsys.readouterr().out)["data"]
    assert cli_log["total_returned"] == 2

    # Validation errors
    with pytest.raises(ConfigError):
        collect_log_compact(tmp_path / "missing", LogCompactOptions())
    with pytest.raises(ConfigError):
        collect_log_compact(repo, LogCompactOptions(limit=0))
