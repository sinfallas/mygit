"""Multi-remote push with selective retry and SSH remote sync (REQ-006, REQ-007)."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import AppConfig, ProviderConfig, build_ssh_url
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.fs_safety import (
    atomic_write_text,
    ensure_private_dir,
    read_regular_nofollow,
)
from mygit.git_runner import (
    GitRunOptions,
    list_remotes,
    require_git_repo_root,
    run_git,
    run_git_checked,
)
from mygit.safety import ensure_writable


@dataclass(frozen=True)
class PushOptions:
    """Options for multi-remote push (REQ-006)."""

    all_remotes: bool = False
    remotes: tuple[str, ...] = ()
    all_branches: bool = False
    tags: bool = False
    dry_run: bool = False
    retry_failed: bool = False
    timeout_sec: int = 300
    state_dir: Path | None = None


@dataclass(frozen=True)
class RemoteSyncOptions:
    """Options for aligning local SSH remotes (REQ-007)."""

    providers: tuple[str, ...] = ()
    dry_run: bool = False
    force: bool = False
    repo_name: str | None = None
    timeout_sec: int = 300


def _default_push_state_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "mygit" / "push-state"


def _state_file_for_repo(repo: Path, state_dir: Path | None) -> Path:
    base = state_dir or _default_push_state_dir()
    key = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:16]
    return base / f"{key}.json"


def _load_failed_remotes(state_file: Path) -> list[str]:
    try:
        raw_text, _ = read_regular_nofollow(state_file)
        raw = json.loads(raw_text)
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    items = raw.get("failed_remotes", [])
    return [str(x) for x in items if isinstance(x, str)]


def _save_failed_remotes(state_file: Path, failed: list[str]) -> None:
    if not failed:
        state_file.unlink(missing_ok=True)
        return
    ensure_private_dir(state_file.parent)
    payload = json.dumps({"failed_remotes": failed}, separators=(",", ":"))
    atomic_write_text(state_file, payload, mode=0o600)


def _validate_requested_remotes(
    requested: tuple[str, ...], available: dict[str, str]
) -> list[str]:
    missing = [r for r in requested if r not in available]
    if missing:
        raise ConfigError(
            f"Remotes not configured in repository: {', '.join(missing)}."
        )
    return list(requested)


def _retry_remotes(available: dict[str, str], state_file: Path) -> list[str]:
    return [r for r in _load_failed_remotes(state_file) if r in available]


def _default_remotes(available: dict[str, str]) -> list[str]:
    if "origin" in available:
        return ["origin"]
    return sorted(available.keys())[:1]


def _ordered_all_remotes(available: dict[str, str]) -> list[str]:
    others = sorted(name for name in available if name != "origin")
    return ["origin", *others] if "origin" in available else others


def _select_remotes(
    available: dict[str, str], options: PushOptions, state_file: Path
) -> list[str]:
    if options.retry_failed:
        return _retry_remotes(available, state_file)
    if options.remotes:
        return _validate_requested_remotes(options.remotes, available)
    if options.all_remotes:
        return _ordered_all_remotes(available)
    return _default_remotes(available)


def _run_git_push_step(
    repo: Path, args: list[str], timeout_sec: int
) -> tuple[bool, int, str]:
    opts = GitRunOptions(cwd=repo, timeout_sec=timeout_sec, allow_repo_hooks=True)
    try:
        res = run_git(args, opts)
    except MyGitError as exc:
        return False, 0, exc.message
    if res.returncode == 0:
        return True, res.duration_ms, ""
    err = res.stderr.strip() or res.stdout.strip()
    return False, res.duration_ms, err


def _has_upstream(repo: Path, *, timeout_sec: int = 300) -> bool:
    res = run_git(
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    return res.returncode == 0


def _build_branch_push_args(
    repo: Path, remote: str, *, all_branches: bool, timeout_sec: int = 300
) -> list[str]:
    if all_branches:
        return ["push", "--all", "--", remote]
    if not _has_upstream(repo, timeout_sec=timeout_sec):
        return ["push", "-u", "--", remote, "HEAD"]
    return ["push", "--", remote, "HEAD"]


def _push_single_remote(
    repo: Path, remote: str, url: str, options: PushOptions
) -> dict[str, Any]:
    if options.dry_run:
        return {
            "remote": remote,
            "url": url,
            "status": "would_push",
            "duration_ms": 0,
            "error": "",
        }
    push_args = _build_branch_push_args(
        repo,
        remote,
        all_branches=options.all_branches,
        timeout_sec=options.timeout_sec,
    )
    ok_main, duration, err = _run_git_push_step(repo, push_args, options.timeout_sec)
    if not ok_main:
        return {
            "remote": remote,
            "url": url,
            "status": "failed",
            "duration_ms": duration,
            "error": err,
        }
    if options.tags:
        ok_tags, dur_tags, err_tags = _run_git_push_step(
            repo, ["push", "--tags", "--", remote], options.timeout_sec
        )
        duration += dur_tags
        if not ok_tags:
            return {
                "remote": remote,
                "url": url,
                "status": "failed",
                "duration_ms": duration,
                "error": err_tags,
            }
    return {
        "remote": remote,
        "url": url,
        "status": "ok",
        "duration_ms": duration,
        "error": "",
    }


def _merge_failed_remotes(
    state_file: Path, attempted: set[str], newly_failed: list[str]
) -> list[str]:
    preserved = [
        name for name in _load_failed_remotes(state_file) if name not in attempted
    ]
    for name in newly_failed:
        if name not in preserved:
            preserved.append(name)
    return preserved


def _persist_push_state(
    state_file: Path, results: list[dict[str, Any]], failed_names: list[str]
) -> None:
    attempted = {str(r["remote"]) for r in results}
    merged = _merge_failed_remotes(state_file, attempted, failed_names)
    _save_failed_remotes(state_file, merged)


def _summarize_push_results(
    repo: Path, results: list[dict[str, Any]], state_file: Path, *, dry_run: bool
) -> dict[str, Any]:
    failed_names = [r["remote"] for r in results if r["status"] == "failed"]
    if not dry_run:
        _persist_push_state(state_file, results, failed_names)
    succeeded = len(results) - len(failed_names)
    code = ExitCode.PARTIAL_FAILURE if failed_names else ExitCode.OK
    return {
        "repo": str(repo.resolve()),
        "results": results,
        "succeeded": succeeded,
        "failed": len(failed_names),
        "skipped": 0,
        "exit_code": int(code),
    }


def push_repository(repo: Path, options: PushOptions) -> dict[str, Any]:
    """Push to one or more remotes recording per-remote status (REQ-006)."""
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    available = list_remotes(root, timeout_sec=options.timeout_sec)
    state_file = _state_file_for_repo(root, options.state_dir)
    selected = _select_remotes(available, options, state_file)
    if not selected:
        return {
            "repo": str(root),
            "results": [],
            "succeeded": 0,
            "failed": 0,
            "skipped": 1,
            "exit_code": int(ExitCode.OK),
        }
    results = [
        _push_single_remote(root, name, available[name], options) for name in selected
    ]
    return _summarize_push_results(root, results, state_file, dry_run=options.dry_run)


def _select_providers(
    config: AppConfig, names: tuple[str, ...]
) -> list[ProviderConfig]:
    if not names:
        return list(config.providers.values())
    missing = sorted(set(names) - set(config.providers))
    if missing:
        raise ConfigError(f"Unknown providers in --providers: {', '.join(missing)}.")
    return [config.providers[name] for name in names]


def _reconcile_existing_remote(
    repo: Path,
    name: str,
    urls: tuple[str, str],
    options: RemoteSyncOptions,
) -> dict[str, Any]:
    current, desired = urls
    if current == desired:
        return {"remote": name, "url": desired, "status": "unchanged"}
    if not options.force:
        return {
            "remote": name,
            "url": current,
            "desired_url": desired,
            "status": "conflict",
        }
    if not options.dry_run:
        run_git_checked(
            ["remote", "set-url", "--", name, desired],
            GitRunOptions(cwd=repo, timeout_sec=options.timeout_sec),
        )
    status = "would_update" if options.dry_run else "updated"
    return {"remote": name, "url": desired, "status": status}


def _sync_one_remote(
    repo: Path,
    provider: ProviderConfig,
    existing: dict[str, str],
    options: RemoteSyncOptions,
) -> dict[str, Any]:
    repo_slug = options.repo_name or repo.resolve().name
    desired_url = build_ssh_url(provider, repo_slug)
    current = existing.get(provider.name)
    if current is not None:
        return _reconcile_existing_remote(
            repo, provider.name, (current, desired_url), options
        )
    if not options.dry_run:
        run_git_checked(
            ["remote", "add", "--", provider.name, desired_url],
            GitRunOptions(cwd=repo, timeout_sec=options.timeout_sec),
        )
    status = "would_add" if options.dry_run else "added"
    return {"remote": provider.name, "url": desired_url, "status": status}


def _count_conflicts(actions: list[dict[str, Any]]) -> int:
    return sum(1 for item in actions if item["status"] == "conflict")


def sync_local_remotes(
    repo: Path, config: AppConfig, options: RemoteSyncOptions
) -> dict[str, Any]:
    """Align local repository SSH remotes with config.toml (REQ-007)."""
    if not options.dry_run:
        ensure_writable(config.safety, "remotes sync")
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    providers = _select_providers(config, options.providers)
    existing = list_remotes(root, timeout_sec=options.timeout_sec)
    actions = [_sync_one_remote(root, prov, existing, options) for prov in providers]
    conflicts = _count_conflicts(actions)
    code = ExitCode.PARTIAL_FAILURE if conflicts else ExitCode.OK
    return {
        "repo": str(root),
        "actions": actions,
        "conflicts": conflicts,
        "exit_code": int(code),
    }
