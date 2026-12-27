"""Unit tests for SemVer release planning, notes, and tagging (REQ-036, REQ-037)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from helpers import git, init_bare_repo, init_local_repo

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, ExitCode, GuardrailError, MyGitError
from mygit.git_runner import GitResult
from mygit.release import (
    ReleasePlanOptions,
    ReleaseStartOptions,
    ReleaseTagOptions,
    TagRuntime,
    create_release_tag,
    plan_release,
    start_release,
)
from mygit.release_notes import (
    ReleaseNotesOptions,
    _parse_log_records,
    collect_release_notes,
)
from mygit.release_semver import (
    _extract_remote_branch,
    bump_semver,
    find_next_available_version,
    find_previous_semver_tag,
    format_semver,
    list_reserved_versions,
    list_semver_tags,
    parse_release_branch,
    parse_semver,
    resolve_release_spec,
)


def test_req_036_semver_parsing_bumping_and_reservations(tmp_path: Path) -> None:
    """REQ-036: Validate SemVer parsing, bumps, branch parsing, and ref reservation scan."""
    assert resolve_release_spec("major") == ("major", "release")
    assert resolve_release_spec("rls") == ("major", "release")
    assert resolve_release_spec("minor") == ("minor", "release")
    assert resolve_release_spec("feat") == ("minor", "release")
    assert resolve_release_spec("patch") == ("patch", "bugfix")
    assert resolve_release_spec("fix") == ("patch", "bugfix")
    assert resolve_release_spec("hotfix") == ("patch", "hotfix")
    with pytest.raises(ConfigError):
        resolve_release_spec("invalid")

    assert parse_semver("v1.2.3") == (1, 2, 3)
    assert parse_semver("rel-2.0.0", prefix="rel-") == (2, 0, 0)
    assert parse_semver("v1.2") is None
    assert format_semver((1, 2, 3)) == "v1.2.3"

    assert bump_semver((1, 2, 3), "major", 2) == (3, 0, 0)
    assert bump_semver((1, 2, 3), "minor", 1) == (1, 3, 0)
    assert bump_semver((1, 2, 3), "patch", 3) == (1, 2, 6)
    with pytest.raises(ConfigError):
        bump_semver((1, 0, 0), "patch", 0)
    with pytest.raises(ConfigError):
        bump_semver((1, 0, 0), "unknown", 1)

    assert parse_release_branch("release/v1.2.0") == ("release", (1, 2, 0), "v1.2.0")
    assert parse_release_branch("bugfix/v1.2.1") == ("bugfix", (1, 2, 1), "v1.2.1")
    assert parse_release_branch("hotfix/v1.2.2") == ("hotfix", (1, 2, 2), "v1.2.2")
    assert parse_release_branch("feat/v1.2.0") is None
    assert parse_release_branch("release/bad") is None
    assert parse_release_branch("main") is None
    assert _extract_remote_branch("refs/remotes/malformed") == ""

    next_v, skipped = find_next_available_version(
        (1, 0, 0), "minor", 1, {(1, 1, 0), (1, 2, 0)}
    )
    assert next_v == (1, 3, 0)
    assert skipped == [(1, 1, 0), (1, 2, 0)]

    tags = [((1, 0, 0), "v1.0.0"), ((2, 0, 0), "v2.0.0")]
    assert find_previous_semver_tag(tags, (1, 0, 1)) == "v1.0.0"
    assert find_previous_semver_tag(tags, (1, 0, 0)) is None

    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "app", origin=bare)
    git(repo, "tag", "v1.0.0")
    git(repo, "tag", "non-semver")
    git(repo, "branch", "release/v1.1.0")
    git(repo, "branch", "release/v1.2.0")
    git(repo, "push", "origin", "release/v1.2.0")
    git(repo, "branch", "-D", "release/v1.2.0")

    assert list_semver_tags(repo) == [((1, 0, 0), "v1.0.0")]
    reserved = list_reserved_versions(repo)
    assert {(1, 0, 0), (1, 1, 0), (1, 2, 0)}.issubset(reserved)


def test_req_036_plan_and_start_release_edge_cases(tmp_path: Path) -> None:
    """REQ-036: Plan/start enforce clean repo, allowed base, collision skip, fetch warning, worktree, read-only."""
    not_repo = tmp_path / "plain"
    not_repo.mkdir()
    with pytest.raises(ConfigError):
        plan_release(not_repo, ReleasePlanOptions(release_type="feat"))

    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "proj", origin=bare)

    # Zero tags starts from v0.0.0 -> v0.1.0
    zero_plan = plan_release(repo, ReleasePlanOptions(release_type="feat"))
    assert zero_plan["from_tag"] == "v0.0.0"
    assert zero_plan["has_previous_tag"] is False
    assert zero_plan["new_tag"] == "v0.1.0"
    assert zero_plan["new_branch"] == "release/v0.1.0"

    # Ancestor tag on main produces zero ancestor warnings (omitted when empty)
    git(repo, "tag", "v0.1.0")
    ancestor_plan = plan_release(
        repo, ReleasePlanOptions(release_type="patch", no_fetch=True)
    )
    assert ancestor_plan["new_tag"] == "v0.1.1"
    assert "warnings" not in ancestor_plan
    assert "skipped_reserved" not in ancestor_plan

    # Dirty working tree rejected
    dirty = repo / "dirty.txt"
    dirty.write_text("temp\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="uncommitted"):
        plan_release(repo, ReleasePlanOptions(release_type="feat"))
    dirty.unlink()

    # Disallowed branch & detached HEAD rejected
    git(repo, "checkout", "-b", "feature/other")
    with pytest.raises(ConfigError, match="allowed release base"):
        plan_release(repo, ReleasePlanOptions(release_type="feat"))
    head_sha = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "--detach", head_sha)
    with pytest.raises(ConfigError, match="detached HEAD"):
        plan_release(repo, ReleasePlanOptions(release_type="feat"))
    git(repo, "checkout", "main")

    # Non-ancestor tag warning + skipped reserved versions
    git(repo, "checkout", "-b", "side-release")
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    git(repo, "add", "side.txt")
    git(repo, "commit", "-m", "feat: side")
    git(repo, "tag", "v1.0.0")
    git(repo, "checkout", "main")
    git(repo, "branch", "release/v1.1.0")

    # Broken remote produces non-fatal fetch warning
    git(repo, "remote", "set-url", "origin", str(tmp_path / "missing-remote.git"))
    warn_plan = plan_release(repo, ReleasePlanOptions(release_type="feat"))
    assert warn_plan["new_tag"] == "v1.2.0"
    assert warn_plan["skipped_reserved"] == ["v1.1.0"]
    assert any("Could not fetch" in w for w in warn_plan["warnings"])
    assert any("not an ancestor" in w for w in warn_plan["warnings"])

    # Read-only blocks start_release unless dry_run
    with pytest.raises(GuardrailError):
        start_release(
            repo,
            ReleaseStartOptions(release_type="feat", no_fetch=True),
            SafetyConfig(read_only=True),
        )
    dry_start = start_release(
        repo,
        ReleaseStartOptions(release_type="feat", no_fetch=True, dry_run=True),
        SafetyConfig(read_only=True),
    )
    assert dry_start["status"] == "would_start"
    assert dry_start["new_branch"] == "release/v1.2.0"

    # Worktree start keeps main repo on main and writes metadata
    wt_res = start_release(
        repo,
        ReleaseStartOptions(release_type="hotfix", worktree=True, no_fetch=True),
        SafetyConfig(),
    )
    assert wt_res["status"] == "started"
    assert wt_res["new_branch"] == "hotfix/v1.0.1"
    assert Path(wt_res["path"]).is_dir()
    assert git(repo, "branch", "--show-current") == "main"
    assert git(repo, "config", "branch.hotfix/v1.0.1.mygit-release-base") == "main"
    assert git(repo, "config", "branch.hotfix/v1.0.1.mygit-release-type") == "hotfix"

    # Direct branch start switches current repo to release/v1.2.0
    br_res = start_release(
        repo,
        ReleaseStartOptions(release_type="feat", no_fetch=True),
        SafetyConfig(),
    )
    assert br_res["status"] == "started"
    assert br_res["new_branch"] == "release/v1.2.0"
    assert git(repo, "branch", "--show-current") == "release/v1.2.0"
    assert git(repo, "config", "branch.release/v1.2.0.mygit-release-type") == "feat"


def test_req_037_release_notes_grouping_and_budget(tmp_path: Path) -> None:
    """REQ-037: Groups Conventional Commits excluding merges and enforces max_bytes."""
    not_repo = tmp_path / "nope"
    not_repo.mkdir()
    with pytest.raises(ConfigError):
        collect_release_notes(not_repo, ReleaseNotesOptions())

    repo = init_local_repo(tmp_path / "notes-repo")
    with pytest.raises(ConfigError, match="max_bytes"):
        collect_release_notes(repo, ReleaseNotesOptions(max_bytes=64))

    # Zero tags falls back to repo root
    root_notes = collect_release_notes(repo, ReleaseNotesOptions())
    assert root_notes["from_ref"] == ""
    assert root_notes["total_commits"] == 0

    git(repo, "tag", "v1.0.0")
    commits = [
        ("f1.txt", "feat(api)!: drop legacy endpoint"),
        ("f2.txt", "feat: add release planner\n\nBREAKING CHANGE: config schema"),
        ("f3.txt", "feat(cli): add release subcommand"),
        ("f4.txt", "fix: handle empty notes"),
        ("f5.txt", "perf: cache semver tags"),
        ("f6.txt", "refactor: split release helpers"),
        ("f7.txt", "chore: " + ("metadata " * 25)),
        ("f8.txt", "misc commit without conventional prefix"),
    ]
    for fname, msg in commits:
        (repo / fname).write_text(f"{fname}\n", encoding="utf-8")
        git(repo, "add", fname)
        git(repo, "commit", "-m", msg)

    # Add a merge commit that MUST be excluded by --no-merges
    git(repo, "checkout", "-b", "merge-branch", "HEAD~1")
    (repo / "m.txt").write_text("merge\n", encoding="utf-8")
    git(repo, "add", "m.txt")
    git(repo, "commit", "-m", "feat: branch commit")
    git(repo, "checkout", "main")
    git(repo, "merge", "--no-ff", "merge-branch", "-m", "feat: merge commit ignored")

    notes = collect_release_notes(repo, ReleaseNotesOptions())
    assert notes["from_ref"] == "v1.0.0"
    assert notes["truncated"] is False
    assert "markdown" not in notes
    assert len(notes["sections"]["Breaking Changes"]) == 2
    assert len(notes["sections"]["Features"]) == 2
    assert len(notes["sections"]["Fixes"]) == 1
    assert len(notes["sections"]["Performance"]) == 1
    assert len(notes["sections"]["Refactor"]) == 1
    assert len(notes["sections"]["Chores"]) == 1
    assert "..." in notes["sections"]["Chores"][0]

    notes_md = collect_release_notes(repo, ReleaseNotesOptions(include_markdown=True))
    assert "merge commit ignored" not in notes_md["markdown"]
    assert "#### Breaking Changes" in notes_md["markdown"]

    # Tight byte budget triggers truncation and strictly respects max_bytes
    tight = collect_release_notes(repo, ReleaseNotesOptions(max_bytes=280))
    assert tight["truncated"] is True
    encoded = json.dumps(tight, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    assert len(encoded) <= 280

    # Invalid range fails closed with ConfigError (exit 2)
    with pytest.raises(ConfigError, match="Invalid release notes git range"):
        collect_release_notes(repo, ReleaseNotesOptions(from_ref="nonexistent-tag"))

    # Record parser handles empty and malformed chunks cleanly
    assert _parse_log_records("\x1e bad-without-sep \x1eabc\x1fsub\x1fbody\x1e") == [
        ("abc", "sub", "body")
    ]


def test_req_037_create_release_tag_workflows(tmp_path: Path) -> None:
    """REQ-037: Release tag validates branch, prevents duplicates, guards non-TTY, supports verbatim/sign/file."""
    repo = init_local_repo(tmp_path / "tag-repo")

    # Read-only blocks tagging unless dry_run
    with pytest.raises(GuardrailError):
        create_release_tag(
            repo, ReleaseTagOptions(no_edit=True), SafetyConfig(read_only=True)
        )

    # Main branch is not a release branch
    with pytest.raises(ConfigError, match="not a release branch"):
        create_release_tag(repo, ReleaseTagOptions(no_edit=True), SafetyConfig())

    # Start first release with 0 prior tags (base_tag == "" -> root)
    start_release(
        repo, ReleaseStartOptions(release_type="feat", no_fetch=True), SafetyConfig()
    )
    # Dry-run on zero-tag release with no conventional commits (header-only notes)
    dry0 = create_release_tag(
        repo,
        ReleaseTagOptions(dry_run=True, no_fetch=True),
        SafetyConfig(read_only=True),
    )
    assert dry0["status"] == "would_tag"
    assert dry0["tag"] == "v0.1.0"
    assert dry0["base_tag"] == ""
    assert "From: root" in dry0["notes"]

    # Non-TTY without --no-edit or --notes-file fails fast with exit 6
    with pytest.raises(GuardrailError):
        create_release_tag(
            repo,
            ReleaseTagOptions(no_fetch=True),
            SafetyConfig(),
            TagRuntime(interactive=False),
        )

    # Interactive editor clearing file raises ConfigError and creates no tag
    with pytest.raises(ConfigError, match="empty"):
        create_release_tag(
            repo,
            ReleaseTagOptions(no_fetch=True),
            SafetyConfig(),
            TagRuntime(
                interactive=True,
                editor_runner=lambda p: p.write_text("   \n", encoding="utf-8"),
            ),
        )
    assert git(repo, "tag", "--list") == ""

    # Interactive editor keeping Markdown headings preserves '#' via --cleanup=verbatim
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-m", "feat: first capability")
    tagged = create_release_tag(
        repo,
        ReleaseTagOptions(no_fetch=True),
        SafetyConfig(),
        TagRuntime(
            interactive=True,
            editor_runner=lambda p: p.write_text(
                p.read_text(encoding="utf-8") + "\n# Verbatim Heading\n",
                encoding="utf-8",
            ),
        ),
    )
    assert tagged["status"] == "tagged"
    assert tagged["exit_code"] == int(ExitCode.OK)
    assert "notes" not in tagged
    assert tagged["notes_bytes"] > 0
    assert "warnings" not in tagged
    tag_msg = git(repo, "tag", "-n99", "v0.1.0")
    assert "#### Features" in tag_msg
    assert "# Verbatim Heading" in tag_msg

    # Duplicate tag rejected with ConfigError
    with pytest.raises(ConfigError, match="already exists"):
        create_release_tag(
            repo, ReleaseTagOptions(no_edit=True, no_fetch=True), SafetyConfig()
        )

    # Parallel higher tag v2.0.0 must NOT become base for bugfix/v0.1.1
    git(repo, "checkout", "main")
    git(repo, "tag", "v2.0.0")
    git(repo, "checkout", "-b", "bugfix/v0.1.1")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-m", "fix: patch bug")

    notes_file = tmp_path / "custom-notes.md"
    notes_file.write_text("Release v0.1.1\n\n# Custom Note\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Could not read notes file"):
        create_release_tag(
            repo,
            ReleaseTagOptions(notes_file=tmp_path / "missing.md", no_fetch=True),
            SafetyConfig(),
        )
    git(repo, "remote", "add", "origin", str(tmp_path / "broken-remote.git"))
    from_file = create_release_tag(
        repo,
        ReleaseTagOptions(notes_file=notes_file, no_fetch=False),
        SafetyConfig(),
    )
    assert from_file["base_tag"] == "v0.1.0"
    assert from_file["warnings"]
    assert "# Custom Note" in git(repo, "tag", "-n99", "v0.1.1")


def _make_checked_stub(
    real_checked: object,
    editor_str: str,
    recorded: list[list[str]] | None = None,
) -> object:
    def _inner(args: list[str], options: object = None) -> GitResult:
        if recorded is not None:
            recorded.append(list(args))
        if args[:2] == ["var", "GIT_EDITOR"]:
            return GitResult(returncode=0, stdout=editor_str, stderr="", duration_ms=1)
        if args[0] == "tag" and recorded is not None:
            return GitResult(returncode=0, stdout="", stderr="", duration_ms=1)
        return real_checked(args, options)  # type: ignore[operator,no-any-return]

    return _inner


def _make_sub_run_stub(
    real_run: object,
    target_bin: str,
    returncode: int,
    recorded: list[list[str]] | None = None,
) -> object:
    def _inner(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[0] == target_bin:
            if recorded is not None:
                recorded.append(list(cmd))
            return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr="")
        return real_run(cmd, **kwargs)  # type: ignore[operator,no-any-return]

    return _inner


def test_req_037_default_editor_and_gpg_sign_invocation(tmp_path: Path) -> None:
    """REQ-037: Verify argument-list GIT_EDITOR invocation and GPG -s tag flag."""
    repo = init_local_repo(tmp_path / "sign-repo")
    git(repo, "checkout", "-b", "release/v1.0.0")
    real_checked = __import__(
        "mygit.release", fromlist=["run_git_checked"]
    ).run_git_checked
    real_sub_run = subprocess.run

    # Empty GIT_EDITOR -> ConfigError
    with patch(
        "mygit.release.run_git_checked",
        side_effect=_make_checked_stub(real_checked, ""),
    ):
        with pytest.raises(ConfigError, match="empty command"):
            create_release_tag(
                repo,
                ReleaseTagOptions(no_fetch=True),
                SafetyConfig(),
                TagRuntime(interactive=True),
            )

    # Editor non-zero exit -> MyGitError
    with patch(
        "mygit.release.run_git_checked",
        side_effect=_make_checked_stub(real_checked, "true"),
    ):
        with patch(
            "mygit.release.subprocess.run",
            side_effect=_make_sub_run_stub(real_sub_run, "true", 1),
        ):
            with pytest.raises(MyGitError, match="Editor exited"):
                create_release_tag(
                    repo,
                    ReleaseTagOptions(no_fetch=True),
                    SafetyConfig(),
                    TagRuntime(interactive=True),
                )

    # Successful default GIT_EDITOR + GPG -s tag invocation
    calls: list[list[str]] = []
    editor_cmds: list[list[str]] = []
    with patch(
        "mygit.release.run_git_checked",
        side_effect=_make_checked_stub(real_checked, "nano -w", calls),
    ):
        with patch(
            "mygit.release.subprocess.run",
            side_effect=_make_sub_run_stub(real_sub_run, "nano", 0, editor_cmds),
        ):
            res = create_release_tag(
                repo,
                ReleaseTagOptions(sign=True, no_fetch=True),
                SafetyConfig(),
                TagRuntime(interactive=True),
            )
    assert res["signed"] is True
    assert editor_cmds
    assert editor_cmds[0][:2] == ["nano", "-w"]
    tag_cmds = [cmd for cmd in calls if cmd[0] == "tag"]
    assert tag_cmds
    assert tag_cmds[0][:4] == ["tag", "-s", "v1.0.0", "--cleanup=verbatim"]
