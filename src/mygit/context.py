"""Snapshot compacto de contexto y autodescubrimiento para agentes IA (REQ-016)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mygit import SCHEMA_VERSION, __version__
from mygit.config import AppConfig
from mygit.errors import EXIT_CODE_DESCRIPTIONS, ConfigError
from mygit.git_runner import GitRunOptions, is_git_repo, list_remotes, run_git

MAX_CONTEXT_BYTES = 4096

COMMAND_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "name": "up",
        "mutates": True,
        "flags": [
            "--sign",
            "--tags",
            "--all-remotes",
            "--dry-run",
            "--allow-risky",
            "--json",
        ],
    },
    {
        "name": "up-all",
        "mutates": True,
        "flags": [
            "--sign",
            "--tags",
            "--all-remotes",
            "--dry-run",
            "--allow-risky",
            "--json",
        ],
    },
    {
        "name": "sup",
        "mutates": True,
        "flags": ["--tags", "--all-remotes", "--dry-run", "--allow-risky", "--json"],
    },
    {
        "name": "sup-all",
        "mutates": True,
        "flags": ["--tags", "--all-remotes", "--dry-run", "--allow-risky", "--json"],
    },
    {"name": "refresh", "mutates": True, "flags": ["--dry-run", "--json"]},
    {"name": "refresh-all", "mutates": True, "flags": ["--dry-run", "--json"]},
    {"name": "unlock", "mutates": True, "flags": ["--dry-run", "--json"]},
    {"name": "unlock-all", "mutates": True, "flags": ["--dry-run", "--json"]},
    {
        "name": "push",
        "mutates": True,
        "flags": [
            "--all-remotes",
            "--remotes",
            "--tags",
            "--dry-run",
            "--retry-failed",
            "--json",
        ],
    },
    {
        "name": "remotes sync",
        "mutates": True,
        "flags": ["--providers", "--dry-run", "--force", "--json"],
    },
    {"name": "wt create", "mutates": True, "flags": ["--base", "--path", "--json"]},
    {"name": "wt clean", "mutates": True, "flags": ["--merged", "--dry-run", "--json"]},
    {"name": "wt list", "mutates": False, "flags": ["--json"]},
    {"name": "wt rm", "mutates": True, "flags": ["--force", "--json"]},
    {"name": "reset-soft", "mutates": True, "flags": ["--json"]},
    {"name": "reset-hard", "mutates": True, "flags": ["--yes", "--json"]},
    {"name": "config", "mutates": True, "flags": ["--json"]},
    {"name": "sconfig", "mutates": True, "flags": ["--json"]},
    {"name": "init", "mutates": True, "flags": ["--force", "--json"]},
    {"name": "doctor", "mutates": False, "flags": ["--json"]},
    {"name": "mirror status", "mutates": False, "flags": ["--repo", "--json"]},
    {
        "name": "mirror sync",
        "mutates": True,
        "flags": [
            "--repo",
            "--dry-run",
            "--prune",
            "--allow-protected",
            "--workers",
            "--json",
        ],
    },
    {"name": "context", "mutates": False, "flags": ["--json"]},
    {"name": "capabilities", "mutates": False, "flags": ["--json"]},
)


def _extract_bracket_metric(bracket: str, prefix: str) -> int:
    for part in bracket.split(","):
        piece = part.strip()
        if piece.startswith(prefix):
            return int(piece.split()[1])
    return 0


def _parse_ahead_behind(header: str) -> tuple[int, int]:
    if "[" not in header or "]" not in header:
        return 0, 0
    bracket = header.split("[", 1)[1].split("]", 1)[0]
    return (
        _extract_bracket_metric(bracket, "ahead "),
        _extract_bracket_metric(bracket, "behind "),
    )


def _increment_status_counts(counts: dict[str, int], code: str) -> None:
    if code == "??":
        counts["untracked"] += 1
        return
    if code[0] != " ":
        counts["staged"] += 1
    if code[1] != " ":
        counts["unstaged"] += 1


def _parse_porcelain_counts(lines: list[str]) -> dict[str, int]:
    counts = {"staged": 0, "unstaged": 0, "untracked": 0}
    for line in lines:
        if len(line) >= 2:
            _increment_status_counts(counts, line[:2])
    return counts


def _list_worktree_paths(repo: Path) -> list[str]:
    res = run_git(["worktree", "list", "--porcelain"], GitRunOptions(cwd=repo))
    if res.returncode != 0:
        return []
    return [
        line.removeprefix("worktree ").strip()
        for line in res.stdout.splitlines()
        if line.startswith("worktree ")
    ]


def _find_git_locks(repo: Path) -> list[str]:
    git_dir = repo / ".git"
    if not git_dir.is_dir():
        return []
    return sorted(
        str(p.relative_to(repo)) for p in git_dir.rglob("*.lock") if p.is_file()
    )


def _stash_count(repo: Path) -> int:
    res = run_git(["stash", "list"], GitRunOptions(cwd=repo))
    if res.returncode != 0:
        return 0
    return len([line for line in res.stdout.splitlines() if line.strip()])


def _head_info(repo: Path) -> tuple[str, str]:
    branch_res = run_git(["rev-parse", "--abbrev-ref", "HEAD"], GitRunOptions(cwd=repo))
    head_res = run_git(["rev-parse", "--short", "HEAD"], GitRunOptions(cwd=repo))
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    head = head_res.stdout.strip() if head_res.returncode == 0 else ""
    return branch, head


def _trim_to_budget(
    payload: dict[str, Any], limit: int = MAX_CONTEXT_BYTES
) -> dict[str, Any]:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) <= limit:
        return payload
    trimmed = dict(payload)
    trimmed["worktrees"] = trimmed.get("worktrees", [])[:5]
    trimmed["git_locks"] = trimmed.get("git_locks", [])[:5]
    trimmed["remotes"] = dict(list(trimmed.get("remotes", {}).items())[:5])
    trimmed["truncated"] = True
    return trimmed


def collect_repo_context(repo: Path) -> dict[str, Any]:
    """Recopila un snapshot compacto <= 4096 bytes del repositorio (REQ-016)."""
    if not is_git_repo(repo):
        raise ConfigError(
            f"El directorio no es un repositorio Git válido: {repo}",
            hint="Ejecuta el comando dentro de un repositorio Git.",
        )
    status_res = run_git(["status", "-b", "--porcelain=v1"], GitRunOptions(cwd=repo))
    lines = status_res.stdout.splitlines()
    header = lines[0] if lines else ""
    ahead, behind = _parse_ahead_behind(header)
    counts = _parse_porcelain_counts(lines[1:])
    branch, head = _head_info(repo)
    payload: dict[str, Any] = {
        "repo": str(repo.resolve()),
        "branch": branch,
        "head": head,
        "dirty": sum(counts.values()) > 0,
        "ahead": ahead,
        "behind": behind,
        "counts": counts,
        "remotes": list_remotes(repo),
        "worktrees": _list_worktree_paths(repo),
        "stashes": _stash_count(repo),
        "git_locks": _find_git_locks(repo),
        "truncated": False,
    }
    return _trim_to_budget(payload)


def collect_capabilities(config: AppConfig) -> dict[str, Any]:
    """Expone capacidades, comandos, exit codes y política safety (REQ-016)."""
    return {
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "commands": list(COMMAND_CATALOG),
        "exit_codes": EXIT_CODE_DESCRIPTIONS,
        "safety": {
            "read_only": config.safety.read_only,
            "protected_branches": list(config.safety.protected_branches),
            "max_file_size_mb": config.safety.max_file_size_mb,
            "block_secret_files": config.safety.block_secret_files,
        },
    }
