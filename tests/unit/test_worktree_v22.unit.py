"""Unit tests for worktree status enrichment and safe file seeding (REQ-029)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from helpers import git, init_bare_repo, init_local_repo

from mygit.config import SafetyConfig
from mygit.daily import wt_create, wt_list
from mygit.errors import ConfigError, ExitCode, GuardrailError
from mygit.git_runner import GitResult, GitRunOptions
from mygit.worktree_ops import (
    WorktreeSeedOptions,
    enrich_worktree_entry,
    seed_worktree_files,
)


def test_req_029_enrich_worktree_entry_clean_and_dirty_with_ahead_behind(
    tmp_path: Path,
) -> None:
    """REQ-029: enrich_worktree_entry reports clean, dirty counts, ahead, and behind."""
    origin = init_bare_repo(tmp_path / "origin.git")
    main_repo = init_local_repo(tmp_path / "repo", origin=origin)
    created = wt_create(main_repo, "feat/wt-status")
    feat_wt = Path(created["path"])
    git(feat_wt, "push", "-u", "origin", "feat/wt-status")

    entries = wt_list(main_repo)
    assert len(entries) == 2
    assert entries[0]["is_main"] is True
    assert entries[1]["branch"] == "feat/wt-status"

    # Clean worktree
    clean_main = enrich_worktree_entry(entries[0])
    assert clean_main["path"] == entries[0]["path"]
    assert clean_main["head"] == entries[0]["head"]
    assert clean_main["branch"] == "main"
    assert clean_main["is_main"] is True
    assert clean_main["dirty"] is False
    assert clean_main["ahead"] == 0
    assert clean_main["behind"] == 0
    assert clean_main["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0}
    assert clean_main["missing"] is False

    # Dirty worktree with staged + unstaged + untracked + ahead commits
    (feat_wt / "c1.txt").write_text("first\n", encoding="utf-8")
    git(feat_wt, "add", "c1.txt")
    git(feat_wt, "commit", "-m", "feat: commit one")
    (feat_wt / "c2.txt").write_text("second\n", encoding="utf-8")
    git(feat_wt, "add", "c2.txt")
    git(feat_wt, "commit", "-m", "feat: commit two")

    (feat_wt / "staged.txt").write_text("staged\n", encoding="utf-8")
    git(feat_wt, "add", "staged.txt")
    (feat_wt / "README.md").write_text("# modified\n", encoding="utf-8")
    (feat_wt / "untracked.txt").write_text("untracked\n", encoding="utf-8")

    dirty_feat = enrich_worktree_entry(entries[1])
    assert dirty_feat["branch"] == "feat/wt-status"
    assert dirty_feat["dirty"] is True
    assert dirty_feat["ahead"] == 2
    assert dirty_feat["behind"] == 0
    assert dirty_feat["counts"] == {"staged": 1, "unstaged": 1, "untracked": 1}
    assert dirty_feat["missing"] is False

    # Diverged worktree showing both ahead and behind relative to upstream
    (main_repo / "upstream.txt").write_text("remote\n", encoding="utf-8")
    git(main_repo, "add", "upstream.txt")
    git(main_repo, "commit", "-m", "upstream commit")
    git(main_repo, "push", "origin", "main")
    git(main_repo, "reset", "--hard", "HEAD~1")
    (main_repo / "local.txt").write_text("local\n", encoding="utf-8")
    git(main_repo, "add", "local.txt")
    git(main_repo, "commit", "-m", "local diverged commit")

    diverged_main = enrich_worktree_entry(entries[0])
    assert diverged_main["dirty"] is False
    assert diverged_main["ahead"] == 1
    assert diverged_main["behind"] == 1
    assert diverged_main["missing"] is False


def test_req_029_enrich_worktree_entry_missing_and_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-029: missing/orphaned worktrees and empty status output degrade safely."""
    orphan_entry = {
        "path": str(tmp_path / "orphaned-wt"),
        "head": "deadbeef",
        "branch": "feat/orphan",
        "is_main": False,
        "prunable": True,
    }
    enriched_orphan = enrich_worktree_entry(orphan_entry)
    assert enriched_orphan["path"] == orphan_entry["path"]
    assert enriched_orphan["head"] == "deadbeef"
    assert enriched_orphan["branch"] == "feat/orphan"
    assert enriched_orphan["is_main"] is False
    assert enriched_orphan["prunable"] is True
    assert enriched_orphan["dirty"] is False
    assert enriched_orphan["ahead"] == 0
    assert enriched_orphan["behind"] == 0
    assert enriched_orphan["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0}
    assert enriched_orphan["missing"] is True
    assert "missing" not in orphan_entry

    blank_entry = {"path": "   ", "head": "", "branch": "", "is_main": False}
    enriched_blank = enrich_worktree_entry(blank_entry)
    assert enriched_blank["missing"] is True
    assert enriched_blank["dirty"] is False

    plain_dir = tmp_path / "not-a-git-dir"
    plain_dir.mkdir()
    non_git_entry = {
        "path": str(plain_dir),
        "head": "",
        "branch": "",
        "is_main": False,
    }
    enriched_plain = enrich_worktree_entry(non_git_entry)
    assert enriched_plain["missing"] is False
    assert enriched_plain["dirty"] is False
    assert enriched_plain["ahead"] == 0
    assert enriched_plain["behind"] == 0
    assert enriched_plain["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0}

    def _fake_run_git(
        args: Sequence[str], options: GitRunOptions | None = None
    ) -> GitResult:
        assert args[0] == "status"
        assert options is not None
        return GitResult(
            returncode=0,
            stdout="## main\n\nM  changed.txt\n",
            stderr="",
            duration_ms=1,
        )

    monkeypatch.setattr("mygit.worktree_ops.run_git", _fake_run_git)
    enriched_short = enrich_worktree_entry(non_git_entry)
    assert enriched_short["dirty"] is True
    assert enriched_short["counts"] == {"staged": 1, "unstaged": 0, "untracked": 0}


def test_req_029_seed_worktree_files_copies_nested_and_skips_missing(
    tmp_path: Path,
) -> None:
    """REQ-029: seed_worktree_files copies nested files, dedupes, and skips missing."""
    src_repo = tmp_path / "src-repo"
    target_wt = tmp_path / "target-wt"
    (src_repo / ".config").mkdir(parents=True)
    target_wt.mkdir()
    local_cfg = src_repo / ".config" / "local.json"
    local_cfg.write_text('{"env": "dev"}\n', encoding="utf-8")
    (src_repo / "env.example").write_text("PORT=8080\n", encoding="utf-8")

    result = seed_worktree_files(
        src_repo,
        target_wt,
        SafetyConfig(),
        WorktreeSeedOptions(
            copy_files=(
                "",
                "   ",
                ".config/local.json",
                "env.example",
                ".config/local.json",
                "missing/optional.txt",
            )
        ),
    )
    assert result == {
        "copied": [".config/local.json", "env.example"],
        "skipped_missing": ["missing/optional.txt"],
    }
    copied_json = (target_wt / ".config" / "local.json").read_text(encoding="utf-8")
    assert copied_json == '{"env": "dev"}\n'
    assert (target_wt / "env.example").read_text(encoding="utf-8") == "PORT=8080\n"

    empty_res = seed_worktree_files(
        src_repo, target_wt, SafetyConfig(), WorktreeSeedOptions()
    )
    assert empty_res == {"copied": [], "skipped_missing": []}


def test_req_029_seed_worktree_files_blocks_secrets_unless_allowed(
    tmp_path: Path,
) -> None:
    """REQ-029: secret paths fail with GuardrailError (exit 6) unless allowed."""
    src_repo = tmp_path / "src-repo"
    target_wt = tmp_path / "target-wt"
    (src_repo / "certs").mkdir(parents=True)
    target_wt.mkdir()
    (src_repo / "env.example").write_text("APP=demo\n", encoding="utf-8")
    (src_repo / ".env").write_text("SECRET_MARKER=never-read\n", encoding="utf-8")
    (src_repo / "certs" / "tls.key").write_text("KEY_BODY\n", encoding="utf-8")

    with pytest.raises(GuardrailError) as env_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("env.example", ".env")),
        )
    assert env_exc.value.code == ExitCode.GUARDRAIL_BLOCKED
    assert ".env" in str(env_exc.value)
    assert "SECRET_MARKER" not in str(env_exc.value)
    assert not (target_wt / ".env").exists()
    assert not (target_wt / "env.example").exists()

    with pytest.raises(GuardrailError) as key_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("certs/tls.key",)),
        )
    assert key_exc.value.code == ExitCode.GUARDRAIL_BLOCKED
    assert "certs/tls.key" in str(key_exc.value)
    assert not (target_wt / "certs" / "tls.key").exists()

    allowed = seed_worktree_files(
        src_repo,
        target_wt,
        SafetyConfig(),
        WorktreeSeedOptions(copy_files=(".env", "certs/tls.key"), allow_risky=True),
    )
    assert allowed == {"copied": [".env", "certs/tls.key"], "skipped_missing": []}
    copied_env = (target_wt / ".env").read_text(encoding="utf-8")
    assert copied_env == "SECRET_MARKER=never-read\n"
    assert (target_wt / "certs" / "tls.key").read_text(encoding="utf-8") == "KEY_BODY\n"

    target_wt_policy = tmp_path / "target-wt-policy"
    target_wt_policy.mkdir()
    policy_off = seed_worktree_files(
        src_repo,
        target_wt_policy,
        SafetyConfig(block_secret_files=False),
        WorktreeSeedOptions(copy_files=(".env",), allow_risky=False),
    )
    assert policy_off == {"copied": [".env"], "skipped_missing": []}
    assert (target_wt_policy / ".env").exists()


def test_req_029_seed_worktree_files_rejects_traversal_absolute_symlink_and_dir(
    tmp_path: Path,
) -> None:
    """REQ-029: absolute, '..', symlink-escape, and directory paths fail (exit 2)."""
    src_repo = tmp_path / "src-repo"
    target_wt = tmp_path / "target-wt"
    (src_repo / "nested_dir").mkdir(parents=True)
    target_wt.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (src_repo / "escape_link").symlink_to(outside)

    with pytest.raises(ConfigError) as abs_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=(str(outside),)),
        )
    assert abs_exc.value.code == ExitCode.USAGE_OR_CONFIG

    with pytest.raises(ConfigError) as trav_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("../outside.txt",)),
        )
    assert trav_exc.value.code == ExitCode.USAGE_OR_CONFIG

    with pytest.raises(ConfigError) as nested_trav_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("nested_dir/../../outside.txt",)),
        )
    assert nested_trav_exc.value.code == ExitCode.USAGE_OR_CONFIG

    with pytest.raises(ConfigError) as symlink_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("escape_link",)),
        )
    assert symlink_exc.value.code == ExitCode.USAGE_OR_CONFIG

    with pytest.raises(ConfigError) as dir_exc:
        seed_worktree_files(
            src_repo,
            target_wt,
            SafetyConfig(),
            WorktreeSeedOptions(copy_files=("nested_dir",)),
        )
    assert dir_exc.value.code == ExitCode.USAGE_OR_CONFIG
