"""Daily Git operations, safe maintenance, and parallel worktrees (REQ-004, REQ-005, REQ-018)."""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.fs_safety import validate_workers
from mygit.git_runner import (
    GitRunOptions,
    is_git_repo,
    list_remotes,
    run_git,
    run_git_checked,
)
from mygit.remotes import PushOptions, push_repository
from mygit.safety import enforce_pre_commit_safety, ensure_confirmed
from mygit.worktree_ops import enrich_worktree_entry


@dataclass(frozen=True)
class UpOptions:
    """Options for the daily up/sup commit-and-push workflow (REQ-004)."""

    message: str = "Automated update"
    sign: bool = False
    tags: bool = False
    all_remotes: bool = False
    all_branches: bool = False
    staged: bool = False
    dry_run: bool = False
    allow_risky: bool = False
    timeout_sec: int = 300


def _has_changes(repo: Path, *, staged_only: bool = False) -> bool:
    args = (
        ["diff", "--cached", "--name-only"]
        if staged_only
        else ["status", "--porcelain"]
    )
    res = run_git_checked(args, GitRunOptions(cwd=repo))
    return bool(res.stdout.strip())


def _planned_up(repo: Path, options: UpOptions) -> dict[str, Any]:
    remotes = sorted(list_remotes(repo).keys())
    return {
        "repo": str(repo.resolve()),
        "status": "would_commit_and_push",
        "message": options.message,
        "sign": options.sign,
        "tags": options.tags,
        "staged": options.staged,
        "all_branches": options.all_branches,
        "remotes": remotes if options.all_remotes else remotes[:1],
        "exit_code": int(ExitCode.OK),
    }


def _commit_and_push_up(repo: Path, options: UpOptions) -> dict[str, Any]:
    run_opts = GitRunOptions(cwd=repo, timeout_sec=options.timeout_sec)
    if not options.staged:
        run_git_checked(["add", "-A"], run_opts)
    commit_cmd = ["commit", "-S"] if options.sign else ["commit"]
    commit_cmd.extend(["-m", options.message])
    run_git_checked(commit_cmd, run_opts)
    push_res = push_repository(
        repo,
        PushOptions(
            all_remotes=options.all_remotes,
            all_branches=options.all_branches,
            tags=options.tags,
            timeout_sec=options.timeout_sec,
        ),
    )
    status = "ok" if push_res["exit_code"] == int(ExitCode.OK) else "push_failed"
    return {
        "repo": str(repo.resolve()),
        "status": status,
        "push": push_res,
        "exit_code": push_res["exit_code"],
    }


def run_up_single(
    repo: Path, safety: SafetyConfig, options: UpOptions
) -> dict[str, Any]:
    """Validate, optionally commit, and push changes in one repository (REQ-004)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    if not _has_changes(repo, staged_only=options.staged):
        return {
            "repo": str(repo.resolve()),
            "status": "skipped_clean",
            "exit_code": int(ExitCode.OK),
        }
    enforce_pre_commit_safety(
        repo, safety, allow_risky=options.allow_risky, staged_only=options.staged
    )
    if options.dry_run:
        return _planned_up(repo, options)
    return _commit_and_push_up(repo, options)


def run_refresh_single(
    repo: Path, *, dry_run: bool = False, timeout_sec: int = 300
) -> dict[str, Any]:
    """Run fetch --all --tags --prune followed by pull --rebase --autostash (REQ-004)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    if dry_run:
        return {
            "repo": str(repo.resolve()),
            "status": "would_refresh",
            "exit_code": int(ExitCode.OK),
        }
    opts = GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    run_git_checked(["fetch", "--all", "--tags", "--prune"], opts)
    run_git_checked(["pull", "--rebase", "--autostash"], opts)
    status_res = run_git_checked(["status", "-s"], opts)
    return {
        "repo": str(repo.resolve()),
        "status": "ok",
        "short_status": status_res.stdout.splitlines(),
        "exit_code": int(ExitCode.OK),
    }


def _list_git_lock_files(git_dir: Path) -> list[Path]:
    return sorted(p for p in git_dir.rglob("*.lock") if p.is_file())


def run_unlock_single(repo: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Remove *.lock files strictly inside .git/ without touching worktree files (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    locks = _list_git_lock_files(repo / ".git")
    removed: list[str] = []
    for lock_path in locks:
        if not dry_run:
            lock_path.unlink(missing_ok=True)
        removed.append(str(lock_path.relative_to(repo)))
    return {
        "repo": str(repo.resolve()),
        "status": "would_unlock" if dry_run else "ok",
        "locks": removed,
        "exit_code": int(ExitCode.OK),
    }


def _run_batch_child(
    child: Path, handler: Callable[[Path], dict[str, Any]]
) -> tuple[dict[str, Any], bool]:
    if not is_git_repo(child):
        return {"repo": str(child.resolve()), "status": "skipped_non_git"}, False
    try:
        res = handler(child)
        return res, int(res.get("exit_code", 0)) != 0
    except MyGitError as exc:
        row = {
            "repo": str(child.resolve()),
            "status": "failed",
            "error": exc.message,
            "exit_code": int(exc.code),
        }
        return row, True


def _exec_batch_children(
    subdirs: list[Path],
    handler: Callable[[Path], dict[str, Any]],
    workers: int,
) -> list[tuple[dict[str, Any], bool]]:
    bounded = validate_workers(workers)
    if bounded > 1 and len(subdirs) > 1:
        with ThreadPoolExecutor(max_workers=bounded) as pool:
            return list(
                pool.map(lambda child: _run_batch_child(child, handler), subdirs)
            )
    return [_run_batch_child(child, handler) for child in subdirs]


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
) -> dict[str, Any]:
    """Iterate Git subdirectories isolating per-repo failures (REQ-004, REQ-026)."""
    if workers < 1:
        raise ConfigError("workers must be >= 1.")
    pairs = _exec_batch_children(_list_child_dirs(parent), handler, workers)
    entries, failed = _tally_batch_pairs(pairs)
    code = ExitCode.PARTIAL_FAILURE if failed else ExitCode.OK
    return {
        "parent": str(parent.resolve()),
        "entries": entries,
        "total": len(entries),
        "failed": failed,
        "exit_code": int(code),
    }


_WORKTREE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("worktree ", "path"),
    ("HEAD ", "head"),
    ("branch refs/heads/", "branch"),
)


def _apply_worktree_line(item: dict[str, Any], line: str) -> None:
    for prefix, field in _WORKTREE_PREFIXES:
        if line.startswith(prefix):
            item[field] = line.removeprefix(prefix).strip()
            return
    if line == "bare":
        item["bare"] = True
    elif line.startswith("prunable"):
        item["prunable"] = True


def _parse_worktree_block(block: str, index: int) -> dict[str, Any]:
    item: dict[str, Any] = {
        "path": "",
        "head": "",
        "branch": "",
        "bare": False,
        "prunable": False,
        "is_main": index == 0,
    }
    for line in block.splitlines():
        _apply_worktree_line(item, line)
    item["head"] = str(item["head"])[:7]
    return item


def wt_list(repo: Path) -> list[dict[str, Any]]:
    """List linked worktrees with enriched dirty/ahead/behind metadata (REQ-005, REQ-029)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    res = run_git_checked(["worktree", "list", "--porcelain"], GitRunOptions(cwd=repo))
    blocks = [b for b in res.stdout.strip().split("\n\n") if b.strip()]
    return [
        enrich_worktree_entry(_parse_worktree_block(block, idx))
        for idx, block in enumerate(blocks)
    ]


def wt_add(repo: Path, target_path: Path, branch: str) -> dict[str, Any]:
    """Legacy-compatible wt-add <path> <branch> helper (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    run_git_checked(
        ["worktree", "add", str(target_path), branch], GitRunOptions(cwd=repo)
    )
    return {
        "path": str(target_path.resolve()),
        "branch": branch,
        "status": "created",
    }


def _safe_branch_slug(branch: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-") or "worktree"


def _branch_exists(repo: Path, branch: str) -> bool:
    res = run_git(
        ["show-ref", "--verify", f"refs/heads/{branch}"], GitRunOptions(cwd=repo)
    )
    return res.returncode == 0


def wt_create(
    repo: Path, branch: str, *, base: str | None = None, path: str = "auto"
) -> dict[str, Any]:
    """Create a worktree (creating the branch if missing) and return its path (REQ-018)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    resolved_repo = repo.resolve()
    target = (
        resolved_repo.parent / f"{resolved_repo.name}-{_safe_branch_slug(branch)}"
        if path == "auto"
        else Path(path).expanduser()
    )
    exists = _branch_exists(resolved_repo, branch)
    cmd = ["worktree", "add"]
    if not exists:
        cmd.extend(["-b", branch, str(target)])
        if base:
            cmd.append(base)
    else:
        cmd.extend([str(target), branch])
    run_git_checked(cmd, GitRunOptions(cwd=resolved_repo))
    return {
        "path": str(target.resolve()),
        "branch": branch,
        "created_branch": not exists,
        "status": "created",
    }


def wt_rm(repo: Path, target_path: Path, *, force: bool = False) -> dict[str, Any]:
    """Remove a worktree safely (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    cmd = ["worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(str(target_path))
    run_git_checked(cmd, GitRunOptions(cwd=repo))
    return {"path": str(target_path), "status": "removed"}


def _merged_branches(repo: Path) -> set[str]:
    res = run_git_checked(["branch", "--merged"], GitRunOptions(cwd=repo))
    names: set[str] = set()
    for line in res.stdout.splitlines():
        cleaned = line.lstrip("*+ ").strip()
        if cleaned:
            names.add(cleaned)
    return names


def _clean_merged_worktree(
    repo: Path, wt_path: Path, branch: str, *, dry_run: bool
) -> dict[str, Any]:
    if _has_changes(wt_path):
        return {"path": str(wt_path), "branch": branch, "status": "DIRTY_SKIPPED"}
    if not dry_run:
        run_git_checked(["worktree", "remove", str(wt_path)], GitRunOptions(cwd=repo))
    status = "WOULD_REMOVE" if dry_run else "REMOVED"
    return {"path": str(wt_path), "branch": branch, "status": status}


def _evaluate_worktree_for_clean(
    repo: Path, item: dict[str, Any], merged_set: set[str], dry_run: bool
) -> dict[str, Any] | None:
    if item["is_main"] or not item["path"]:
        return None
    wt_path = Path(item["path"])
    if not wt_path.exists():
        return {"path": item["path"], "status": "PRUNABLE"}
    branch = str(item["branch"])
    if branch not in merged_set:
        return None
    return _clean_merged_worktree(repo, wt_path, branch, dry_run=dry_run)


def _collect_merged_clean_actions(repo: Path, *, dry_run: bool) -> list[dict[str, Any]]:
    merged_set = _merged_branches(repo)
    actions: list[dict[str, Any]] = []
    for item in wt_list(repo):
        outcome = _evaluate_worktree_for_clean(repo, item, merged_set, dry_run)
        if outcome is not None:
            actions.append(outcome)
    return actions


def wt_clean(
    repo: Path, *, merged: bool = False, dry_run: bool = False
) -> dict[str, Any]:
    """Prune orphaned or merged secondary worktrees while skipping dirty ones (REQ-018)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    prune_cmd = ["worktree", "prune", "--dry-run"] if dry_run else ["worktree", "prune"]
    prune_res = run_git_checked(prune_cmd, GitRunOptions(cwd=repo))
    actions = _collect_merged_clean_actions(repo, dry_run=dry_run) if merged else []
    return {
        "repo": str(repo.resolve()),
        "pruned_output": prune_res.stdout.splitlines(),
        "actions": actions,
        "exit_code": int(ExitCode.OK),
    }


def reset_revision(
    repo: Path, *, hard: bool, yes: bool = False, interactive: bool | None = None
) -> dict[str, Any]:
    """Reset HEAD~1 in soft or hard mode with confirmation guardrail (REQ-005, REQ-015)."""
    if not is_git_repo(repo):
        raise ConfigError(f"Directory is not a valid Git repository: {repo}")
    if hard:
        ensure_confirmed(
            "Confirm git reset --hard HEAD~1 (discards local changes)?",
            yes=yes,
            interactive=interactive,
        )
    mode = "--hard" if hard else "--soft"
    run_git_checked(["reset", mode, "HEAD~1"], GitRunOptions(cwd=repo))
    return {"repo": str(repo.resolve()), "mode": mode.lstrip("-"), "status": "ok"}


def configure_identity(
    name: str, email: str, *, local_repo: Path | None = None
) -> dict[str, Any]:
    """Configure Git user.name and user.email globally or locally (REQ-005)."""
    scope = ["--local"] if local_repo else ["--global"]
    opts = GitRunOptions(cwd=local_repo)
    run_git_checked(["config", *scope, "user.name", name], opts)
    run_git_checked(["config", *scope, "user.email", email], opts)
    return {"scope": "local" if local_repo else "global", "name": name, "email": email}


def configure_signing(
    signing_key: str, *, local_repo: Path | None = None
) -> dict[str, Any]:
    """Enable commit.gpgsign and set user.signingkey (REQ-005)."""
    scope = ["--local"] if local_repo else ["--global"]
    opts = GitRunOptions(cwd=local_repo)
    run_git_checked(["config", *scope, "commit.gpgsign", "true"], opts)
    run_git_checked(["config", *scope, "user.signingkey", signing_key], opts)
    return {
        "scope": "local" if local_repo else "global",
        "gpgsign": True,
        "signing_key": signing_key,
    }
