"""Operaciones diarias de Git, mantenimiento seguro y worktrees (REQ-004, REQ-005, REQ-018)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.git_runner import (
    GitRunOptions,
    is_git_repo,
    list_remotes,
    run_git,
    run_git_checked,
)
from mygit.remotes import PushOptions, push_repository
from mygit.safety import enforce_pre_commit_safety, ensure_confirmed


@dataclass(frozen=True)
class UpOptions:
    """Opciones para el flujo diario up/sup (REQ-004)."""

    message: str = "Actualizacion automatica"
    sign: bool = False
    tags: bool = False
    all_remotes: bool = False
    dry_run: bool = False
    allow_risky: bool = False
    timeout_sec: int = 300


def _has_changes(repo: Path) -> bool:
    res = run_git_checked(["status", "--porcelain"], GitRunOptions(cwd=repo))
    return bool(res.stdout.strip())


def _planned_up(repo: Path, options: UpOptions) -> dict[str, Any]:
    remotes = sorted(list_remotes(repo).keys())
    return {
        "repo": str(repo.resolve()),
        "status": "would_commit_and_push",
        "message": options.message,
        "sign": options.sign,
        "tags": options.tags,
        "remotes": remotes if options.all_remotes else remotes[:1],
        "exit_code": int(ExitCode.OK),
    }


def _commit_and_push_up(repo: Path, options: UpOptions) -> dict[str, Any]:
    run_opts = GitRunOptions(cwd=repo, timeout_sec=options.timeout_sec)
    run_git_checked(["add", "-A"], run_opts)
    commit_cmd = ["commit", "-S"] if options.sign else ["commit"]
    commit_cmd.extend(["-m", options.message])
    run_git_checked(commit_cmd, run_opts)
    push_res = push_repository(
        repo,
        PushOptions(
            all_remotes=options.all_remotes,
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
    """Ejecuta validación, commit opcional y push en un repositorio (REQ-004)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
    if not _has_changes(repo):
        return {
            "repo": str(repo.resolve()),
            "status": "skipped_clean",
            "exit_code": int(ExitCode.OK),
        }
    enforce_pre_commit_safety(repo, safety, allow_risky=options.allow_risky)
    if options.dry_run:
        return _planned_up(repo, options)
    return _commit_and_push_up(repo, options)


def run_refresh_single(
    repo: Path, *, dry_run: bool = False, timeout_sec: int = 300
) -> dict[str, Any]:
    """Ejecuta fetch --all --tags --prune y pull --rebase --autostash (REQ-004)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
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
    """Elimina exclusivamente archivos *.lock dentro de .git/ (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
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


def run_batch_subdirs(
    parent: Path, handler: Callable[[Path], dict[str, Any]]
) -> dict[str, Any]:
    """Itera subdirectorios Git aislando fallos sin abortar el lote (REQ-004)."""
    entries: list[dict[str, Any]] = []
    failed = 0
    subdirs = sorted(p for p in parent.iterdir() if p.is_dir())
    for child in subdirs:
        row, did_fail = _run_batch_child(child, handler)
        entries.append(row)
        failed += int(did_fail)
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
    return item


def wt_list(repo: Path) -> list[dict[str, Any]]:
    """Lista worktrees del repositorio con metadatos estructurados (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
    res = run_git_checked(["worktree", "list", "--porcelain"], GitRunOptions(cwd=repo))
    blocks = [b for b in res.stdout.strip().split("\n\n") if b.strip()]
    return [_parse_worktree_block(block, idx) for idx, block in enumerate(blocks)]


def wt_add(repo: Path, target_path: Path, branch: str) -> dict[str, Any]:
    """Alias compatible wt-add <ruta> <rama> (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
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
    """Crea un worktree (creando la rama si no existe) y devuelve ruta (REQ-018)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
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
    """Elimina un worktree de forma segura (REQ-005)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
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
    """Poda worktrees huérfanos o fusionados omitiendo sucios (REQ-018)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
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
    """Retrocede HEAD~1 en modo soft o hard con confirmación (REQ-005, REQ-015)."""
    if not is_git_repo(repo):
        raise ConfigError(f"El directorio no es un repositorio Git válido: {repo}")
    if hard:
        ensure_confirmed(
            "¿Confirmas git reset --hard HEAD~1 (descarta cambios locales)?",
            yes=yes,
            interactive=interactive,
        )
    mode = "--hard" if hard else "--soft"
    run_git_checked(["reset", mode, "HEAD~1"], GitRunOptions(cwd=repo))
    return {"repo": str(repo.resolve()), "mode": mode.lstrip("-"), "status": "ok"}


def configure_identity(
    name: str, email: str, *, local_repo: Path | None = None
) -> dict[str, Any]:
    """Configura user.name y user.email (global o local) (REQ-005)."""
    scope = ["--local"] if local_repo else ["--global"]
    opts = GitRunOptions(cwd=local_repo)
    run_git_checked(["config", *scope, "user.name", name], opts)
    run_git_checked(["config", *scope, "user.email", email], opts)
    return {"scope": "local" if local_repo else "global", "name": name, "email": email}


def configure_signing(
    signing_key: str, *, local_repo: Path | None = None
) -> dict[str, Any]:
    """Habilita commit.gpgsign y establece user.signingkey (REQ-005)."""
    scope = ["--local"] if local_repo else ["--global"]
    opts = GitRunOptions(cwd=local_repo)
    run_git_checked(["config", *scope, "commit.gpgsign", "true"], opts)
    run_git_checked(["config", *scope, "user.signingkey", signing_key], opts)
    return {
        "scope": "local" if local_repo else "global",
        "gpgsign": True,
        "signing_key": signing_key,
    }
