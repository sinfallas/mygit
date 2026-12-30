"""Upstream pre-checks, safe refreshes, and parallel batch iteration (REQ-004, REQ-026)."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mygit.errors import ExitCode, MyGitError
from mygit.fs_safety import validate_workers
from mygit.git_runner import (
    GitRunOptions,
    is_git_repo,
    require_git_repo_root,
    run_git,
    run_git_checked,
)


def _matching_remote_ref(raw_ref: str, branch: str) -> str:
    parts = raw_ref.strip().split("/", 3)
    if len(parts) == 4 and parts[3] == branch:
        return f"{parts[2]}/{parts[3]}"
    return ""


def _find_remote_tracking_ref(branch: str, opts: GitRunOptions) -> str:
    origin_ref = f"origin/{branch}"
    check = run_git(
        ["show-ref", "--verify", "--quiet", f"refs/remotes/{origin_ref}"], opts
    )
    if check.returncode == 0:
        return origin_ref
    refs = run_git(["for-each-ref", "--format=%(refname)", "refs/remotes"], opts)
    matches = [
        ref
        for raw_ref in refs.stdout.splitlines()
        if (ref := _matching_remote_ref(raw_ref, branch))
    ]
    return min(matches, default="")


def _missing_upstream_hint(branch: str, opts: GitRunOptions) -> str:
    origin_head = run_git(
        ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], opts
    )
    default_ref = origin_head.stdout.strip() if origin_head.returncode == 0 else ""
    detail = f" ({default_ref})" if default_ref else ""
    return (
        f"Check the default remote branch via origin/HEAD{detail} "
        f"or configure upstream tracking for '{branch}'."
    )


def ensure_refresh_upstream(opts: GitRunOptions) -> None:
    """Abort refresh before pull/autostash when HEAD is detached or lacks upstream."""
    branch_res = run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], opts)
    if branch_res.returncode != 0:
        raise MyGitError(
            "Cannot refresh: HEAD is detached (no active branch).",
            code=ExitCode.GENERIC_ERROR,
            hint="Checkout a branch (e.g., git checkout <branch>) before running refresh.",
        )
    upstream_res = run_git(
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], opts
    )
    if upstream_res.returncode == 0:
        return
    branch = branch_res.stdout.strip()
    remote_ref = _find_remote_tracking_ref(branch, opts)
    if remote_ref:
        raise MyGitError(
            f"Cannot refresh: branch '{branch}' has no upstream configured.",
            code=ExitCode.GENERIC_ERROR,
            hint=f"Run: git branch --set-upstream-to={remote_ref} {branch}",
        )
    raise MyGitError(
        f"Cannot refresh: branch '{branch}' has no upstream and does not exist on origin.",
        code=ExitCode.GENERIC_ERROR,
        hint=_missing_upstream_hint(branch, opts),
    )


def run_refresh_single(
    repo: Path, *, dry_run: bool = False, timeout_sec: int = 300
) -> dict[str, Any]:
    """Run fetch --all --tags --prune followed by pull --rebase --autostash (REQ-004)."""
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    if dry_run:
        return {
            "repo": str(root),
            "status": "would_refresh",
            "exit_code": int(ExitCode.OK),
        }
    opts = GitRunOptions(cwd=root, timeout_sec=timeout_sec)
    run_git_checked(["fetch", "--all", "--tags", "--prune"], opts)
    ensure_refresh_upstream(opts)
    run_git_checked(["pull", "--rebase", "--autostash"], opts)
    status_res = run_git_checked(["status", "-s"], opts)
    return {
        "repo": str(root),
        "status": "ok",
        "short_status": status_res.stdout.splitlines(),
        "exit_code": int(ExitCode.OK),
    }


def _run_batch_child(
    child: Path,
    handler: Callable[[Path], dict[str, Any]],
    timeout_sec: int = 300,
) -> tuple[dict[str, Any], bool]:
    try:
        if not is_git_repo(child, timeout_sec=timeout_sec):
            return {"repo": str(child.resolve()), "status": "skipped_non_git"}, False
        res = handler(child)
        return res, int(res.get("exit_code", 0)) != 0
    except MyGitError as exc:
        row: dict[str, Any] = {
            "repo": str(child.resolve()),
            "status": "failed",
            "error": exc.message,
            "exit_code": int(exc.code),
        }
        if exc.hint:
            row["hint"] = exc.hint
        return row, True


def _exec_batch_children(
    subdirs: list[Path],
    handler: Callable[[Path], dict[str, Any]],
    workers: int,
    timeout_sec: int = 300,
) -> list[tuple[dict[str, Any], bool]]:
    bounded = validate_workers(workers)
    if bounded > 1 and len(subdirs) > 1:
        with ThreadPoolExecutor(max_workers=bounded) as pool:
            return list(
                pool.map(
                    lambda child: _run_batch_child(child, handler, timeout_sec), subdirs
                )
            )
    return [_run_batch_child(child, handler, timeout_sec) for child in subdirs]


def _list_child_dirs(parent: Path) -> list[Path]:
    return sorted(p for p in parent.iterdir() if p.is_dir())


def _tally_batch_pairs(
    pairs: list[tuple[dict[str, Any], bool]],
) -> tuple[list[dict[str, Any]], int]:
    entries: list[dict[str, Any]] = []
    failed = 0
    for row, did_fail in pairs:
        entries.append(row)
        failed += int(did_fail)
    return entries, failed


def run_batch_subdirs(
    parent: Path,
    handler: Callable[[Path], dict[str, Any]],
    *,
    workers: int = 1,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Iterate Git subdirectories isolating per-repo failures (REQ-004, REQ-026)."""
    bounded = validate_workers(workers)
    pairs = _exec_batch_children(_list_child_dirs(parent), handler, bounded, timeout_sec)
    entries, failed = _tally_batch_pairs(pairs)
    code = ExitCode.PARTIAL_FAILURE if failed else ExitCode.OK
    return {
        "parent": str(parent.resolve()),
        "entries": entries,
        "total": len(entries),
        "failed": failed,
        "exit_code": int(code),
    }


__all__ = ["ensure_refresh_upstream", "run_batch_subdirs", "run_refresh_single"]
