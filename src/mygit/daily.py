"""Daily Git operations, safe maintenance, and parallel worktrees (REQ-004, REQ-005, REQ-018)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.daily_refresh import (
    run_batch_subdirs as run_batch_subdirs,
)
from mygit.daily_refresh import (
    run_refresh_single as run_refresh_single,
)
from mygit.errors import ConfigError, ExitCode
from mygit.git_runner import (
    GitRunOptions,
    list_remotes,
    require_git_repo_root,
    resolve_git_dir,
    run_git,
    run_git_checked,
)
from mygit.remotes import PushOptions, push_repository
from mygit.safety import enforce_pre_commit_safety, ensure_confirmed, ensure_writable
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


@dataclass(frozen=True)
class WorktreeCreateOptions:
    """Options for creating a linked Git worktree (REQ-018)."""

    base: str | None = None
    path: str = "auto"
    timeout_sec: int = 300


@dataclass(frozen=True)
class ResetOptions:
    """Options for resetting HEAD~1 safely (REQ-005, REQ-015)."""

    hard: bool
    yes: bool = False
    interactive: bool | None = None
    timeout_sec: int = 300


@dataclass(frozen=True)
class _CleanOpts:
    dry_run: bool = False
    timeout_sec: int = 300


def _validate_ref_arg(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("-"):
        raise ConfigError(f"Invalid {label}: {value!r}")
    return cleaned


def _has_changes(
    repo: Path, *, staged_only: bool = False, timeout_sec: int = 300
) -> bool:
    args = (
        ["diff", "--cached", "--name-only"]
        if staged_only
        else ["status", "--porcelain"]
    )
    res = run_git_checked(args, GitRunOptions(cwd=repo, timeout_sec=timeout_sec))
    return bool(res.stdout.strip())


def _planned_up_remotes(
    repo: Path, *, all_remotes: bool, timeout_sec: int = 300
) -> list[str]:
    available = list_remotes(repo, timeout_sec=timeout_sec)
    if not available:
        return []
    if all_remotes:
        others = sorted(name for name in available if name != "origin")
        return ["origin", *others] if "origin" in available else others
    return ["origin"] if "origin" in available else sorted(available)[:1]


def _planned_up(repo: Path, options: UpOptions) -> dict[str, Any]:
    return {
        "repo": str(repo.resolve()),
        "status": "would_commit_and_push",
        "message": options.message,
        "sign": options.sign,
        "tags": options.tags,
        "staged": options.staged,
        "all_branches": options.all_branches,
        "remotes": _planned_up_remotes(
            repo, all_remotes=options.all_remotes, timeout_sec=options.timeout_sec
        ),
        "exit_code": int(ExitCode.OK),
    }


def _commit_and_push_up(repo: Path, options: UpOptions) -> dict[str, Any]:
    run_opts = GitRunOptions(
        cwd=repo, timeout_sec=options.timeout_sec, allow_repo_hooks=True
    )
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
    if not options.dry_run:
        ensure_writable(safety, "up")
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    if not _has_changes(
        root, staged_only=options.staged, timeout_sec=options.timeout_sec
    ):
        return {
            "repo": str(root),
            "status": "skipped_clean",
            "exit_code": int(ExitCode.OK),
        }
    enforce_pre_commit_safety(
        root, safety, allow_risky=options.allow_risky, staged_only=options.staged
    )
    if options.dry_run:
        return _planned_up(root, options)
    return _commit_and_push_up(root, options)


def _list_git_lock_files(git_dir: Path) -> list[Path]:
    return sorted(p for p in git_dir.rglob("*.lock") if p.is_file())


def _format_lock_label(lock_path: Path, root: Path, git_dir: Path) -> str:
    if lock_path.is_relative_to(root):
        return str(lock_path.relative_to(root))
    return str(lock_path.relative_to(git_dir))


def _require_git_dir(root: Path, repo: Path, timeout_sec: int) -> Path:
    git_dir = resolve_git_dir(root, timeout_sec=timeout_sec)
    if git_dir is None or not git_dir.is_dir():
        raise ConfigError(f"Could not resolve .git directory for repository: {repo}")
    return git_dir


def run_unlock_single(
    repo: Path, *, dry_run: bool = False, timeout_sec: int = 300
) -> dict[str, Any]:
    """Remove *.lock files strictly inside the real git dir (REQ-005)."""
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    git_dir = _require_git_dir(root, repo, timeout_sec)
    removed: list[str] = []
    for lock_path in _list_git_lock_files(git_dir):
        if not dry_run:
            lock_path.unlink(missing_ok=True)
        removed.append(_format_lock_label(lock_path, root, git_dir))
    return {
        "repo": str(root),
        "status": "would_unlock" if dry_run else "ok",
        "locks": removed,
        "exit_code": int(ExitCode.OK),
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


def wt_list(repo: Path, *, timeout_sec: int = 300) -> list[dict[str, Any]]:
    """List linked worktrees with enriched dirty/ahead/behind metadata (REQ-005, REQ-029)."""
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    res = run_git_checked(
        ["worktree", "list", "--porcelain"],
        GitRunOptions(cwd=root, timeout_sec=timeout_sec),
    )
    blocks = [b for b in res.stdout.strip().split("\n\n") if b.strip()]
    return [
        enrich_worktree_entry(
            _parse_worktree_block(block, idx), timeout_sec=timeout_sec
        )
        for idx, block in enumerate(blocks)
    ]


def _resolve_worktree_target(caller_dir: Path, raw_target: Path) -> Path:
    expanded = raw_target.expanduser()
    if expanded.is_absolute():
        return expanded.resolve()
    return (caller_dir / expanded).resolve()


def wt_add(
    repo: Path, target_path: Path, branch: str, *, timeout_sec: int = 300
) -> dict[str, Any]:
    """Legacy-compatible wt-add <path> <branch> helper (REQ-005)."""
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    safe_branch = _validate_ref_arg(branch, "branch")
    resolved_target = _resolve_worktree_target(repo, target_path)
    run_git_checked(
        ["worktree", "add", "--", str(resolved_target), safe_branch],
        GitRunOptions(cwd=root, timeout_sec=timeout_sec),
    )
    return {
        "path": str(resolved_target),
        "branch": safe_branch,
        "status": "created",
    }


def _safe_branch_slug(branch: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-") or "worktree"


def _branch_exists(repo: Path, branch: str, *, timeout_sec: int = 300) -> bool:
    res = run_git(
        ["show-ref", "--verify", "--", f"refs/heads/{branch}"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    return res.returncode == 0


def _build_wt_create_cmd(
    branch: str, target: Path, base: str | None, *, exists: bool
) -> list[str]:
    if exists:
        return ["worktree", "add", "--", str(target), branch]
    cmd = ["worktree", "add", "-b", branch, "--", str(target)]
    if base:
        cmd.append(_validate_ref_arg(base, "base"))
    return cmd


def create_worktree(
    repo: Path, branch: str, options: WorktreeCreateOptions | None = None
) -> dict[str, Any]:
    """Create a worktree (creating the branch if missing) and return its path (REQ-018)."""
    opts = options or WorktreeCreateOptions()
    safe_branch = _validate_ref_arg(branch, "branch")
    root = require_git_repo_root(repo, timeout_sec=opts.timeout_sec)
    target = (
        root.parent / f"{root.name}-{_safe_branch_slug(safe_branch)}"
        if opts.path == "auto"
        else _resolve_worktree_target(repo, Path(opts.path))
    )
    exists = _branch_exists(root, safe_branch, timeout_sec=opts.timeout_sec)
    cmd = _build_wt_create_cmd(safe_branch, target, opts.base, exists=exists)
    run_git_checked(cmd, GitRunOptions(cwd=root, timeout_sec=opts.timeout_sec))
    return {
        "path": str(target.resolve()),
        "branch": safe_branch,
        "created_branch": not exists,
        "status": "created",
    }


def wt_create(
    repo: Path, branch: str, *, base: str | None = None, path: str = "auto"
) -> dict[str, Any]:
    """Create a worktree (creating the branch if missing) and return its path (REQ-018)."""
    return create_worktree(repo, branch, WorktreeCreateOptions(base=base, path=path))


def wt_rm(
    repo: Path, target_path: Path, *, force: bool = False, timeout_sec: int = 300
) -> dict[str, Any]:
    """Remove a worktree safely (REQ-005)."""
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    resolved_target = _resolve_worktree_target(repo, target_path)
    cmd = ["worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.extend(["--", str(resolved_target)])
    run_git_checked(cmd, GitRunOptions(cwd=root, timeout_sec=timeout_sec))
    return {"path": str(resolved_target), "status": "removed"}


def _merged_branches(repo: Path, *, timeout_sec: int = 300) -> set[str]:
    res = run_git_checked(
        ["branch", "--merged"], GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    )
    names: set[str] = set()
    for line in res.stdout.splitlines():
        cleaned = line.lstrip("*+ ").strip()
        if cleaned:
            names.add(cleaned)
    return names


def _clean_merged_worktree(
    repo: Path, wt_path: Path, branch: str, opts: _CleanOpts
) -> dict[str, Any]:
    if _has_changes(wt_path, timeout_sec=opts.timeout_sec):
        return {"path": str(wt_path), "branch": branch, "status": "DIRTY_SKIPPED"}
    if not opts.dry_run:
        run_git_checked(
            ["worktree", "remove", "--", str(wt_path)],
            GitRunOptions(cwd=repo, timeout_sec=opts.timeout_sec),
        )
    status = "WOULD_REMOVE" if opts.dry_run else "REMOVED"
    return {"path": str(wt_path), "branch": branch, "status": status}


def _evaluate_worktree_for_clean(
    repo: Path, item: dict[str, Any], merged_set: set[str], opts: _CleanOpts
) -> dict[str, Any] | None:
    if item["is_main"] or not item["path"]:
        return None
    wt_path = Path(item["path"])
    if not wt_path.exists():
        return {"path": item["path"], "status": "PRUNABLE"}
    branch = str(item["branch"])
    if branch not in merged_set:
        return None
    return _clean_merged_worktree(repo, wt_path, branch, opts)


def _collect_merged_clean_actions(repo: Path, opts: _CleanOpts) -> list[dict[str, Any]]:
    merged_set = _merged_branches(repo, timeout_sec=opts.timeout_sec)
    actions: list[dict[str, Any]] = []
    for item in wt_list(repo, timeout_sec=opts.timeout_sec):
        outcome = _evaluate_worktree_for_clean(repo, item, merged_set, opts)
        if outcome is not None:
            actions.append(outcome)
    return actions


def wt_clean(
    repo: Path,
    *,
    merged: bool = False,
    dry_run: bool = False,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Prune orphaned or merged secondary worktrees while skipping dirty ones (REQ-018)."""
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    prune_cmd = ["worktree", "prune", "--dry-run"] if dry_run else ["worktree", "prune"]
    prune_res = run_git_checked(
        prune_cmd, GitRunOptions(cwd=root, timeout_sec=timeout_sec)
    )
    opts = _CleanOpts(dry_run=dry_run, timeout_sec=timeout_sec)
    actions = _collect_merged_clean_actions(root, opts) if merged else []
    return {
        "repo": str(root),
        "pruned_output": prune_res.stdout.splitlines(),
        "actions": actions,
        "exit_code": int(ExitCode.OK),
    }


def reset_head(repo: Path, options: ResetOptions) -> dict[str, Any]:
    """Reset HEAD~1 in soft or hard mode with confirmation guardrail (REQ-005, REQ-015)."""
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    if options.hard:
        ensure_confirmed(
            "Confirm git reset --hard HEAD~1 (discards local changes)?",
            yes=options.yes,
            interactive=options.interactive,
        )
    mode = "--hard" if options.hard else "--soft"
    run_git_checked(
        ["reset", mode, "HEAD~1"],
        GitRunOptions(cwd=root, timeout_sec=options.timeout_sec),
    )
    return {"repo": str(root), "mode": mode.lstrip("-"), "status": "ok"}


def reset_revision(
    repo: Path, *, hard: bool, yes: bool = False, interactive: bool | None = None
) -> dict[str, Any]:
    """Reset HEAD~1 in soft or hard mode with confirmation guardrail (REQ-005, REQ-015)."""
    return reset_head(repo, ResetOptions(hard=hard, yes=yes, interactive=interactive))


def configure_identity(
    name: str,
    email: str,
    *,
    local_repo: Path | None = None,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Configure Git user.name and user.email globally or locally (REQ-005)."""
    target = (
        require_git_repo_root(local_repo, timeout_sec=timeout_sec)
        if local_repo is not None
        else None
    )
    scope = ["--local"] if target else ["--global"]
    opts = GitRunOptions(cwd=target, timeout_sec=timeout_sec)
    run_git_checked(["config", *scope, "--", "user.name", name], opts)
    run_git_checked(["config", *scope, "--", "user.email", email], opts)
    return {"scope": "local" if target else "global", "name": name, "email": email}


def configure_signing(
    signing_key: str,
    *,
    local_repo: Path | None = None,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Enable commit.gpgsign and set user.signingkey (REQ-005)."""
    target = (
        require_git_repo_root(local_repo, timeout_sec=timeout_sec)
        if local_repo is not None
        else None
    )
    scope = ["--local"] if target else ["--global"]
    opts = GitRunOptions(cwd=target, timeout_sec=timeout_sec)
    run_git_checked(["config", *scope, "--", "commit.gpgsign", "true"], opts)
    run_git_checked(["config", *scope, "--", "user.signingkey", signing_key], opts)
    return {
        "scope": "local" if target else "global",
        "gpgsign": True,
        "signing_key": signing_key,
    }
