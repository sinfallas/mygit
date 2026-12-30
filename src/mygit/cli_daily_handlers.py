"""CLI handlers for daily Git workflows, push, remotes, worktrees, and maintenance."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mygit.config import AppConfig
from mygit.daily import (
    ResetOptions,
    UpOptions,
    WorktreeCreateOptions,
    configure_identity,
    configure_signing,
    create_worktree,
    reset_head,
    run_batch_subdirs,
    run_refresh_single,
    run_unlock_single,
    run_up_single,
    wt_add,
    wt_clean,
    wt_list,
    wt_rm,
)
from mygit.errors import ConfigError, ExitCode
from mygit.git_runner import require_git_repo_root
from mygit.human_views import format_batch_human, format_single_up_human
from mygit.remotes import (
    PushOptions,
    RemoteSyncOptions,
    push_repository,
    sync_local_remotes,
)
from mygit.reporting import CommandOutcome, apply_quiet_ok
from mygit.safety import ensure_writable
from mygit.worktree_ops import (
    WorktreeSeedOptions,
    seed_worktree_files,
    validate_worktree_seed_plan,
)

HandlerFn = Callable[[argparse.Namespace, AppConfig, Path], CommandOutcome]


def split_csv(value: str) -> tuple[str, ...]:
    """Split comma-separated CLI flag values dropping blank items."""
    return tuple(item.strip() for item in value.split(",") if item.strip())


def resolve_batch_workers(args: argparse.Namespace, config: AppConfig) -> int:
    """Resolve optional --workers override falling back to config defaults."""
    raw = getattr(args, "workers", None)
    return int(raw) if raw is not None else config.defaults.workers


def _build_up_options(args: argparse.Namespace, config: AppConfig) -> UpOptions:
    cmd = str(args.command)
    is_signed = cmd.startswith("sup") or bool(getattr(args, "sign", False))
    default_msg = "Signed automated update" if is_signed else "Automated update"
    return UpOptions(
        message=args.message or default_msg,
        sign=is_signed,
        tags=bool(args.tags),
        all_remotes=bool(args.all_remotes),
        all_branches=bool(args.all_branches),
        staged=bool(args.staged),
        dry_run=bool(args.dry_run),
        allow_risky=bool(args.allow_risky),
        timeout_sec=config.defaults.git_timeout_sec,
    )


def _outcome_human_lines(cmd: str, data: dict[str, Any], code: ExitCode) -> list[str]:
    if cmd.endswith("-all"):
        return format_batch_human(cmd, data)
    return format_single_up_human(cmd, data, code)


def handle_up(args: argparse.Namespace, config: AppConfig, cwd: Path) -> CommandOutcome:
    """Handle up/up-all/sup/sup-all commands."""
    cmd = str(args.command)
    opts = _build_up_options(args, config)
    if not opts.dry_run:
        ensure_writable(config.safety, cmd)
    data = (
        run_batch_subdirs(
            cwd,
            lambda r: run_up_single(r, config.safety, opts),
            timeout_sec=opts.timeout_sec,
        )
        if cmd.endswith("-all")
        else run_up_single(cwd, config.safety, opts)
    )
    code = ExitCode(int(data.get("exit_code", 0)))
    outcome = CommandOutcome(
        command=cmd,
        exit_code=code,
        data=data,
        human_lines=_outcome_human_lines(cmd, data, code),
    )
    if bool(args.quiet_ok):
        compact = {"status": data.get("status", "ok"), "failed": data.get("failed", 0)}
        return apply_quiet_ok(outcome, compact, f"{cmd}: OK")
    return outcome


def handle_refresh_unlock(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle refresh/refresh-all/unlock/unlock-all commands."""
    cmd = str(args.command)
    dry_run = bool(args.dry_run)
    if not dry_run:
        ensure_writable(config.safety, cmd)
    is_refresh = cmd.startswith("refresh")
    timeout = config.defaults.git_timeout_sec

    def _op(repo: Path) -> dict[str, Any]:
        if is_refresh:
            return run_refresh_single(repo, dry_run=dry_run, timeout_sec=timeout)
        return run_unlock_single(repo, dry_run=dry_run, timeout_sec=timeout)

    workers = resolve_batch_workers(args, config) if is_refresh else 1
    data = (
        run_batch_subdirs(cwd, _op, workers=workers, timeout_sec=timeout)
        if cmd.endswith("-all")
        else _op(cwd)
    )
    code = ExitCode(int(data.get("exit_code", 0)))
    outcome = CommandOutcome(
        command=cmd,
        exit_code=code,
        data=data,
        human_lines=_outcome_human_lines(cmd, data, code),
    )
    if bool(getattr(args, "quiet_ok", False)):
        return apply_quiet_ok(outcome, {"status": "ok"}, f"{cmd}: OK")
    return outcome


def handle_push(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle multi-remote push command."""
    opts = PushOptions(
        all_remotes=bool(args.all_remotes),
        remotes=split_csv(args.remotes),
        all_branches=bool(args.all_branches),
        tags=bool(args.tags),
        dry_run=bool(args.dry_run),
        retry_failed=bool(args.retry_failed),
        timeout_sec=config.defaults.git_timeout_sec,
    )
    if not opts.dry_run:
        ensure_writable(config.safety, "push")
    data = push_repository(cwd, opts)
    lines = [
        f"{item['remote']}: {item['status']} ({item['duration_ms']}ms)"
        for item in data["results"]
    ] or ["No remotes selected for push."]
    outcome = CommandOutcome(
        command="push",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=lines,
    )
    if bool(args.quiet_ok):
        summary = {"succeeded": data["succeeded"], "skipped": data["skipped"]}
        return apply_quiet_ok(outcome, summary, f"push: ok={data['succeeded']}")
    return outcome


def handle_remotes(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle remotes sync command reusing already-loaded config."""
    if args.remotes_action != "sync":
        raise ConfigError("Use 'mygit remotes sync'.")
    if not config.config_path.exists():
        raise ConfigError(
            f"Configuration file not found: {config.config_path}",
            hint="Run 'mygit init' to generate a secure (0600) template.",
        )
    opts = RemoteSyncOptions(
        providers=split_csv(args.providers),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        repo_name=args.repo_name,
        timeout_sec=config.defaults.git_timeout_sec,
    )
    if not opts.dry_run:
        ensure_writable(config.safety, "remotes sync")
    data = sync_local_remotes(cwd, config, opts)
    lines = [f"{a['remote']}: {a['status']} -> {a['url']}" for a in data["actions"]]
    return CommandOutcome(
        command="remotes sync",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=lines,
    )


def _wt_list_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    _ = args
    items = wt_list(cwd, timeout_sec=config.defaults.git_timeout_sec)
    lines = [f"{i['path']} [{i['branch'] or 'detached'}]" for i in items]
    return CommandOutcome(
        command="wt list", data={"worktrees": items}, human_lines=lines
    )


def _wt_create_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    ensure_writable(config.safety, "wt create")
    timeout = config.defaults.git_timeout_sec
    root = require_git_repo_root(cwd, timeout_sec=timeout)
    seed_files = (*config.worktree.copy_files, *tuple(args.copy_file))
    seed_opts = WorktreeSeedOptions(
        copy_files=seed_files, allow_risky=bool(args.allow_risky)
    )
    if seed_files:
        validate_worktree_seed_plan(root, config.safety, seed_opts)
    data = create_worktree(
        cwd,
        args.branch,
        WorktreeCreateOptions(
            base=args.base,
            path=args.path,
            timeout_sec=timeout,
        ),
    )
    if seed_files:
        data["seeded"] = seed_worktree_files(
            root, Path(data["path"]), config.safety, seed_opts
        )
    return CommandOutcome(
        command="wt create", data=data, human_lines=[f"Worktree: {data['path']}"]
    )


def _wt_clean_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    if not args.dry_run:
        ensure_writable(config.safety, "wt clean")
    data = wt_clean(
        cwd,
        merged=bool(args.merged),
        dry_run=bool(args.dry_run),
        timeout_sec=config.defaults.git_timeout_sec,
    )
    return CommandOutcome(
        command="wt clean", data=data, human_lines=["Worktrees cleaned."]
    )


def _wt_add_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    ensure_writable(config.safety, "wt add")
    data = wt_add(
        cwd, args.path, args.branch, timeout_sec=config.defaults.git_timeout_sec
    )
    return CommandOutcome(
        command="wt add", data=data, human_lines=[f"Worktree: {data['path']}"]
    )


def _wt_rm_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    ensure_writable(config.safety, "wt rm")
    data = wt_rm(
        cwd,
        args.path,
        force=bool(args.force),
        timeout_sec=config.defaults.git_timeout_sec,
    )
    return CommandOutcome(
        command="wt rm", data=data, human_lines=[f"Removed: {data['path']}"]
    )


_WT_DISPATCH: dict[str, HandlerFn] = {
    "list": _wt_list_cmd,
    "create": _wt_create_cmd,
    "clean": _wt_clean_cmd,
    "add": _wt_add_cmd,
    "rm": _wt_rm_cmd,
}


def handle_wt(args: argparse.Namespace, config: AppConfig, cwd: Path) -> CommandOutcome:
    """Handle wt subcommands and legacy aliases."""
    cmd = str(args.command)
    action = cmd.removeprefix("wt-") if cmd.startswith("wt-") else str(args.wt_action)
    handler = _WT_DISPATCH.get(action)
    if handler is None:
        raise ConfigError("Required wt subcommand: create | clean | list | rm | add.")
    return handler(args, config, cwd)


def handle_maintenance(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle reset-soft, reset-hard, config, and sconfig commands."""
    cmd = str(args.command)
    ensure_writable(config.safety, cmd)
    if cmd in {"reset-soft", "reset-hard"}:
        hard = cmd == "reset-hard"
        data = reset_head(
            cwd,
            ResetOptions(
                hard=hard,
                yes=bool(getattr(args, "yes", False)),
                timeout_sec=config.defaults.git_timeout_sec,
            ),
        )
        return CommandOutcome(
            command=cmd, data=data, human_lines=[f"Revision reset ({data['mode']})."]
        )
    local_repo = cwd if bool(args.local) else None
    if cmd == "config":
        full_name = f"{args.first_name} {args.last_name}".strip()
        data = configure_identity(
            full_name,
            args.email,
            local_repo=local_repo,
            timeout_sec=config.defaults.git_timeout_sec,
        )
        return CommandOutcome(
            command=cmd,
            data=data,
            human_lines=[f"Git identity configured ({data['scope']})."],
        )
    data = configure_signing(
        args.signing_key,
        local_repo=local_repo,
        timeout_sec=config.defaults.git_timeout_sec,
    )
    return CommandOutcome(command=cmd, data=data, human_lines=["GPG signing enabled."])


__all__ = [
    "HandlerFn",
    "handle_maintenance",
    "handle_push",
    "handle_refresh_unlock",
    "handle_remotes",
    "handle_up",
    "handle_wt",
    "resolve_batch_workers",
    "split_csv",
]
