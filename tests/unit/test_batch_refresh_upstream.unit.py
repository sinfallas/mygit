"""Unit tests for batch human failure output and refresh upstream pre-checks (REQ-004)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import git, init_bare_repo, init_local_repo

from mygit.cli import run_cli
from mygit.daily import run_batch_subdirs, run_refresh_single
from mygit.errors import ExitCode, MyGitError
from mygit.human_views import format_batch_human
from mygit.version import SCHEMA_VERSION


def test_req_004_format_batch_human_summary_redaction_and_push_errors() -> None:
    """REQ-004: format_batch_human summarizes counts, redacts secrets, and flattens errors."""
    secret = "ghp_" + "A" * 24
    data = {
        "entries": [
            {"repo": "/ws/ok", "status": "ok", "exit_code": 0},
            {"repo": "/ws/non_git", "status": "skipped_non_git"},
            {"repo": "/ws/clean", "status": "skipped_clean", "exit_code": 0},
            {
                "repo": "/ws/fail_err",
                "status": "failed",
                "error": f"line one\n  token {secret}",
                "hint": f"Use safe token, not {secret}",
                "exit_code": 1,
            },
            {
                "repo": "/ws/fail_push",
                "status": "push_failed",
                "exit_code": 5,
                "push": {
                    "results": [
                        {"remote": "origin", "status": "ok", "error": ""},
                        {
                            "remote": "mirror",
                            "status": "failed",
                            "error": "remote\nrejected",
                        },
                        "not-a-dict",
                    ]
                },
            },
            {
                "repo": "/ws/fail_empty_push",
                "status": "push_failed",
                "exit_code": 5,
                "push": {"results": []},
            },
            {"repo": "/ws/fail_raw", "status": "failed", "exit_code": 1},
            "ignored-entry",
        ]
    }
    lines = format_batch_human("refresh-all", data)
    assert lines[0] == "refresh-all: PARTIAL_FAILURE (ok=1, failed=4, skipped=2)"
    joined = "\n".join(lines)
    assert secret not in joined
    assert "***REDACTED***" in joined
    assert "  /ws/fail_err: line one token ***REDACTED***" in lines
    assert "    Hint: Use safe token, not ***REDACTED***" in lines
    assert "  /ws/fail_push: mirror: remote rejected" in lines
    assert "  /ws/fail_empty_push: push_failed" in lines
    assert "  /ws/fail_raw: failed" in lines

    ok_lines = format_batch_human(
        "refresh-all", {"entries": [{"repo": "/ws/ok", "status": "ok"}]}
    )
    assert ok_lines == ["refresh-all: OK (ok=1, failed=0, skipped=0)"]


def test_req_004_run_refresh_single_upstream_and_detached_cases(tmp_path: Path) -> None:
    """REQ-004: run_refresh_single aborts safely without upstream or on detached HEAD."""
    # Case A: origin/<branch> exists, local branch lacks upstream, dirty worktree stays untouched.
    bare_a = init_bare_repo(tmp_path / "a.git")
    repo_a = init_local_repo(tmp_path / "repo_a", origin=bare_a)
    git(repo_a, "branch", "--unset-upstream")
    (repo_a / "README.md").write_text("dirty-a\n", encoding="utf-8")

    with pytest.raises(MyGitError) as exc_a:
        run_refresh_single(repo_a)
    assert exc_a.value.code == ExitCode.GENERIC_ERROR
    assert "git branch --set-upstream-to=origin/main main" in exc_a.value.hint
    assert (repo_a / "README.md").read_text(encoding="utf-8") == "dirty-a\n"
    assert git(repo_a, "stash", "list") == ""

    # Case A2: non-origin remote tracks <branch> when origin/<branch> is absent.
    bare_alt = init_bare_repo(tmp_path / "alt.git")
    repo_alt = init_local_repo(tmp_path / "repo_alt")
    git(repo_alt, "remote", "add", "upstream", str(bare_alt))
    git(repo_alt, "push", "upstream", "main")
    (repo_alt / "README.md").write_text("dirty-alt\n", encoding="utf-8")

    with pytest.raises(MyGitError) as exc_alt:
        run_refresh_single(repo_alt)
    assert exc_alt.value.code == ExitCode.GENERIC_ERROR
    assert "git branch --set-upstream-to=upstream/main main" in exc_alt.value.hint
    assert (repo_alt / "README.md").read_text(encoding="utf-8") == "dirty-alt\n"

    # Case B: branch absent on origin; origin/feat/main must not falsely match local main.
    bare_b = init_bare_repo(tmp_path / "b.git")
    repo_b = init_local_repo(tmp_path / "repo_b", origin=bare_b)
    git(repo_b, "remote", "set-head", "origin", "main")
    git(repo_b, "checkout", "-b", "feat/main")
    git(repo_b, "push", "origin", "feat/main")
    git(repo_b, "checkout", "-b", "local-only")
    (repo_b / "README.md").write_text("dirty-b\n", encoding="utf-8")

    with pytest.raises(MyGitError) as exc_b:
        run_refresh_single(repo_b)
    assert exc_b.value.code == ExitCode.GENERIC_ERROR
    assert "does not exist on origin" in exc_b.value.message
    assert "origin/HEAD (origin/main)" in exc_b.value.hint
    assert (repo_b / "README.md").read_text(encoding="utf-8") == "dirty-b\n"
    assert git(repo_b, "stash", "list") == ""

    # Case B2: origin/HEAD absent produces clean hint without parenthesized default ref.
    git(repo_b, "remote", "set-head", "origin", "--delete")
    with pytest.raises(MyGitError) as exc_b2:
        run_refresh_single(repo_b)
    assert "origin/HEAD or configure upstream tracking" in exc_b2.value.hint

    # Case B3: remote branch feat/main does not falsely match local main without origin/main.
    bare_nested = init_bare_repo(tmp_path / "nested.git")
    repo_nested = init_local_repo(tmp_path / "repo_nested")
    git(repo_nested, "remote", "add", "origin", str(bare_nested))
    git(repo_nested, "push", "origin", "main:refs/heads/feat/main")
    with pytest.raises(MyGitError) as exc_nested:
        run_refresh_single(repo_nested)
    assert "does not exist on origin" in exc_nested.value.message

    # Case C: detached HEAD aborts without pulling or autostashing.
    bare_c = init_bare_repo(tmp_path / "c.git")
    repo_c = init_local_repo(tmp_path / "repo_c", origin=bare_c)
    git(repo_c, "checkout", "--detach", "HEAD")
    (repo_c / "README.md").write_text("dirty-c\n", encoding="utf-8")

    with pytest.raises(MyGitError) as exc_c:
        run_refresh_single(repo_c)
    assert exc_c.value.code == ExitCode.GENERIC_ERROR
    assert "detached" in exc_c.value.message.lower()
    assert "git checkout" in exc_c.value.hint
    assert (repo_c / "README.md").read_text(encoding="utf-8") == "dirty-c\n"
    assert git(repo_c, "stash", "list") == ""


def test_req_004_batch_omits_empty_hint_and_refresh_all_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-004: refresh-all human, --quiet-ok, and --json surface actionable failure details."""
    ws = tmp_path / "ws"
    (ws / "not_a_repo").mkdir(parents=True)

    bare_ok = init_bare_repo(tmp_path / "ok.git")
    init_local_repo(ws / "alpha_ok", origin=bare_ok)

    bare_no_track = init_bare_repo(tmp_path / "no_track.git")
    no_track = init_local_repo(ws / "beta_no_track", origin=bare_no_track)
    git(no_track, "branch", "--unset-upstream")

    bare_absent = init_bare_repo(tmp_path / "absent.git")
    absent = init_local_repo(ws / "gamma_absent", origin=bare_absent)
    git(absent, "remote", "set-head", "origin", "main")
    git(absent, "checkout", "-b", "orphan-local")
    (absent / "README.md").write_text("keep-me\n", encoding="utf-8")

    # Plain human output on partial failure shows counts, repo names, errors, and hints.
    assert run_cli(["refresh-all"], cwd=ws) == int(ExitCode.PARTIAL_FAILURE)
    human_out = capsys.readouterr().out
    assert "refresh-all: PARTIAL_FAILURE (ok=1, failed=2, skipped=1)" in human_out
    assert "beta_no_track" in human_out
    assert "git branch --set-upstream-to=origin/main main" in human_out
    assert "gamma_absent" in human_out
    assert "does not exist on origin" in human_out
    assert "origin/HEAD (origin/main)" in human_out
    assert (absent / "README.md").read_text(encoding="utf-8") == "keep-me\n"

    # --quiet-ok must not suppress failure details on partial failure.
    assert run_cli(["refresh-all", "--quiet-ok"], cwd=ws) == int(
        ExitCode.PARTIAL_FAILURE
    )
    quiet_fail_out = capsys.readouterr().out
    assert "refresh-all: PARTIAL_FAILURE (ok=1, failed=2, skipped=1)" in quiet_fail_out
    assert "beta_no_track" in quiet_fail_out
    assert "gamma_absent" in quiet_fail_out

    # --json keeps v1.0 contract intact and propagates hint only when present.
    assert run_cli(["refresh-all", "--json"], cwd=ws) == int(ExitCode.PARTIAL_FAILURE)
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["command"] == "refresh-all"
    assert payload["ok"] is False
    assert payload["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert payload["data"]["total"] == 4
    assert payload["data"]["failed"] == 2
    assert "errors" not in payload
    assert "hints" not in payload
    by_name = {Path(e["repo"]).name: e for e in payload["data"]["entries"]}
    assert "hint" not in by_name["alpha_ok"]
    assert "hint" not in by_name["not_a_repo"]
    assert "set-upstream-to=origin/main main" in by_name["beta_no_track"]["hint"]
    assert "origin/HEAD (origin/main)" in by_name["gamma_absent"]["hint"]

    # run_batch_subdirs omits hint when MyGitError.hint is empty.
    def _fail_no_hint(_repo: Path) -> dict[str, object]:
        raise MyGitError("boom", code=ExitCode.GENERIC_ERROR)

    no_hint_batch = run_batch_subdirs(ws, _fail_no_hint)
    no_hint_row = next(
        e for e in no_hint_batch["entries"] if Path(e["repo"]).name == "alpha_ok"
    )
    assert "hint" not in no_hint_row

    # --quiet-ok on all-OK batch still stays compact.
    ok_ws = tmp_path / "ok_ws"
    bare_only_ok = init_bare_repo(tmp_path / "only_ok.git")
    init_local_repo(ok_ws / "only_ok", origin=bare_only_ok)
    assert run_cli(["refresh-all", "--quiet-ok"], cwd=ok_ws) == 0
    assert capsys.readouterr().out.strip() == "refresh-all: OK"


def test_req_004_up_all_human_reports_push_failed_and_guardrail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-004: up-all human output surfaces push_failed remote details and guardrail errors."""
    ws = tmp_path / "up_ws"
    (ws / "not_a_repo").mkdir(parents=True)

    bare = init_bare_repo(tmp_path / "clean.git")
    init_local_repo(ws / "clean_repo", origin=bare)

    broken = init_local_repo(ws / "broken_repo")
    (broken / "change.txt").write_text("x\n", encoding="utf-8")
    git(broken, "remote", "add", "origin", str(tmp_path / "missing_remote.git"))

    risky = init_local_repo(ws / "risky_repo")
    (risky / ".env").write_text("API_KEY=demo\n", encoding="utf-8")

    assert run_cli(["up-all"], cwd=ws) == int(ExitCode.PARTIAL_FAILURE)
    out = capsys.readouterr().out
    assert "up-all: PARTIAL_FAILURE (ok=0, failed=2, skipped=2)" in out
    assert "broken_repo" in out
    assert "origin:" in out
    assert "risky_repo" in out
