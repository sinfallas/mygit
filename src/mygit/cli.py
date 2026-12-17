"""Unified English CLI entrypoint for mygit v2 (REQ-001..REQ-021)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from mygit.ai_views import (
    DiffSummaryOptions,
    LogCompactOptions,
    StatusAllOptions,
    collect_diff_summary,
    collect_log_compact,
    collect_status_all,
)
from mygit.cli_parser import build_parser
from mygit.cli_release import handle_release
from mygit.cli_v22 import (
    handle_agent_init,
    handle_timer,
    handle_workspace,
)
from mygit.config import AppConfig, load_config
from mygit.context import ContextOptions, collect_capabilities, collect_repo_context
from mygit.daily import (
    UpOptions,
    configure_identity,
    configure_signing,
    reset_revision,
    run_batch_subdirs,
    run_refresh_single,
    run_unlock_single,
    run_up_single,
    wt_add,
    wt_clean,
    wt_create,
    wt_list,
    wt_rm,
)
from mygit.doctor import init_config_file, run_doctor
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.human_views import (
    format_context_human,
    format_diff_summary_human,
    format_status_all_human,
)
from mygit.mirror import (
    MirrorStatusOptions,
    MirrorSyncOptions,
    mirror_status,
    mirror_sync,
)
from mygit.remotes import (
    PushOptions,
    RemoteSyncOptions,
    push_repository,
    sync_local_remotes,
)
from mygit.reporting import (
    CommandOutcome,
    EmitOptions,
    apply_quiet_ok,
    emit_outcome,
    outcome_from_error,
)
from mygit.safety import ensure_writable
from mygit.update_notice import maybe_get_update_notice, should_check_updates
from mygit.upgrade import UpgradeOptions, run_upgrade
from mygit.worktree_ops import WorktreeSeedOptions, seed_worktree_files

HandlerFn = Callable[[argparse.Namespace, AppConfig, Path], CommandOutcome]


def _split_csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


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


def _handle_up(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    cmd = str(args.command)
    opts = _build_up_options(args, config)
    if not opts.dry_run:
        ensure_writable(config.safety, cmd)
    data = (
        run_batch_subdirs(cwd, lambda r: run_up_single(r, config.safety, opts))
        if cmd.endswith("-all")
        else run_up_single(cwd, config.safety, opts)
    )
    code = ExitCode(int(data.get("exit_code", 0)))
    outcome = CommandOutcome(
        command=cmd, exit_code=code, data=data, human_lines=[f"{cmd}: {code.name}"]
    )
    if bool(args.quiet_ok):
        compact = {"status": data.get("status", "ok"), "failed": data.get("failed", 0)}
        return apply_quiet_ok(outcome, compact, f"{cmd}: OK")
    return outcome


def _resolve_batch_workers(args: argparse.Namespace, config: AppConfig) -> int:
    raw = getattr(args, "workers", None)
    return int(raw) if raw is not None else config.defaults.workers


def _handle_refresh_unlock(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    cmd = str(args.command)
    dry_run = bool(args.dry_run)
    if not dry_run:
        ensure_writable(config.safety, cmd)
    is_refresh = cmd.startswith("refresh")
    timeout = config.defaults.git_timeout_sec

    def _op(repo: Path) -> dict[str, Any]:
        if is_refresh:
            return run_refresh_single(repo, dry_run=dry_run, timeout_sec=timeout)
        return run_unlock_single(repo, dry_run=dry_run)

    workers = _resolve_batch_workers(args, config) if is_refresh else 1
    data = (
        run_batch_subdirs(cwd, _op, workers=workers)
        if cmd.endswith("-all")
        else _op(cwd)
    )
    code = ExitCode(int(data.get("exit_code", 0)))
    outcome = CommandOutcome(
        command=cmd, exit_code=code, data=data, human_lines=[f"{cmd}: {code.name}"]
    )
    if bool(getattr(args, "quiet_ok", False)):
        return apply_quiet_ok(outcome, {"status": "ok"}, f"{cmd}: OK")
    return outcome


def _handle_push(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    opts = PushOptions(
        all_remotes=bool(args.all_remotes),
        remotes=_split_csv(args.remotes),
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


def _handle_remotes(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    if args.remotes_action != "sync":
        raise ConfigError("Use 'mygit remotes sync'.")
    loaded = load_config(config.config_path, require_exists=True)
    opts = RemoteSyncOptions(
        providers=_split_csv(args.providers),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        repo_name=args.repo_name,
    )
    if not opts.dry_run:
        ensure_writable(loaded.safety, "remotes sync")
    data = sync_local_remotes(cwd, loaded, opts)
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
    _ = (args, config)
    items = wt_list(cwd)
    lines = [f"{i['path']} [{i['branch'] or 'detached'}]" for i in items]
    return CommandOutcome(
        command="wt list", data={"worktrees": items}, human_lines=lines
    )


def _wt_create_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    ensure_writable(config.safety, "wt create")
    data = wt_create(cwd, args.branch, base=args.base, path=args.path)
    seed_files = (*config.worktree.copy_files, *tuple(args.copy_file))
    if seed_files:
        opts = WorktreeSeedOptions(
            copy_files=seed_files, allow_risky=bool(args.allow_risky)
        )
        data["seeded"] = seed_worktree_files(
            cwd, Path(data["path"]), config.safety, opts
        )
    return CommandOutcome(
        command="wt create", data=data, human_lines=[f"Worktree: {data['path']}"]
    )


def _wt_clean_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    if not args.dry_run:
        ensure_writable(config.safety, "wt clean")
    data = wt_clean(cwd, merged=bool(args.merged), dry_run=bool(args.dry_run))
    return CommandOutcome(
        command="wt clean", data=data, human_lines=["Worktrees cleaned."]
    )


def _wt_add_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    ensure_writable(config.safety, "wt add")
    data = wt_add(cwd, args.path, args.branch)
    return CommandOutcome(
        command="wt add", data=data, human_lines=[f"Worktree: {data['path']}"]
    )


def _wt_rm_cmd(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    ensure_writable(config.safety, "wt rm")
    data = wt_rm(cwd, args.path, force=bool(args.force))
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


def _handle_wt(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    cmd = str(args.command)
    action = cmd.removeprefix("wt-") if cmd.startswith("wt-") else str(args.wt_action)
    handler = _WT_DISPATCH.get(action)
    if handler is None:
        raise ConfigError("Required wt subcommand: create | clean | list | rm | add.")
    return handler(args, config, cwd)


def _handle_maintenance(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    cmd = str(args.command)
    ensure_writable(config.safety, cmd)
    if cmd in {"reset-soft", "reset-hard"}:
        hard = cmd == "reset-hard"
        data = reset_revision(cwd, hard=hard, yes=bool(getattr(args, "yes", False)))
        return CommandOutcome(
            command=cmd, data=data, human_lines=[f"Revision reset ({data['mode']})."]
        )
    local_repo = cwd if bool(args.local) else None
    if cmd == "config":
        full_name = f"{args.first_name} {args.last_name}".strip()
        data = configure_identity(full_name, args.email, local_repo=local_repo)
        return CommandOutcome(
            command=cmd,
            data=data,
            human_lines=[f"Git identity configured ({data['scope']})."],
        )
    data = configure_signing(args.signing_key, local_repo=local_repo)
    return CommandOutcome(command=cmd, data=data, human_lines=["GPG signing enabled."])


def _handle_mirror(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    _ = cwd
    action = str(args.mirror_action or "")
    if action not in {"status", "sync"}:
        raise ConfigError("Required mirror subcommand: status | sync.")
    loaded = load_config(config.config_path, require_exists=True)
    if action == "status":
        data = mirror_status(
            loaded,
            MirrorStatusOptions(pipeline_name=args.pipeline, repo_filter=args.repo),
        )
        return CommandOutcome(
            command="mirror status",
            exit_code=ExitCode(int(data["exit_code"])),
            data=data,
            human_lines=[f"Audited pipelines: {len(data['pipelines'])}"],
        )
    data = mirror_sync(
        loaded,
        MirrorSyncOptions(
            pipeline_name=args.pipeline,
            repo_filter=args.repo,
            dry_run=bool(args.dry_run),
            force=bool(args.force),
            prune=bool(args.prune),
            allow_protected=bool(args.allow_protected),
            workers=args.workers,
            cache_dir=args.cache_dir,
        ),
    )
    summary = data["summary"]
    line = (
        f"Mirror sync -> synced={summary['synced']} created={summary['created']} "
        f"skipped={summary['skipped']} diverged={summary['diverged']} "
        f"failed={summary['failed']}"
    )
    outcome = CommandOutcome(
        command="mirror sync",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[line],
    )
    if bool(args.quiet_ok):
        return apply_quiet_ok(outcome, {"summary": summary}, line)
    return outcome


def _handle_meta(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    cmd = str(args.command)
    if cmd == "init":
        ensure_writable(config.safety, "init")
        data = init_config_file(args.config, force=bool(args.force))
        return CommandOutcome(
            command="init",
            data=data,
            human_lines=[f"Config created at {data['path']} (0600)."],
        )
    if cmd == "doctor":
        data = run_doctor(args.config)
        lines = [
            f"[{c['status']}] {c['component']}: {c['detail']}" for c in data["checks"]
        ]
        return CommandOutcome(
            command="doctor",
            exit_code=ExitCode(int(data["exit_code"])),
            data=data,
            human_lines=lines,
        )
    if cmd == "context":
        ctx_opts = ContextOptions(
            recent=int(args.recent), with_diff_stat=bool(args.with_diff_stat)
        )
        data = collect_repo_context(cwd, ctx_opts)
        return CommandOutcome(
            command="context", data=data, human_lines=format_context_human(data)
        )
    data = collect_capabilities(
        config, command_filter=getattr(args, "command_filter", None)
    )
    return CommandOutcome(
        command="capabilities",
        data=data,
        human_lines=[f"mygit {data['version']} ({len(data['commands'])} commands)"],
    )


def _handle_ai_views(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    _ = config
    cmd = str(args.command)
    if cmd == "diff-summary":
        data = collect_diff_summary(
            cwd,
            DiffSummaryOptions(
                base=args.base,
                staged=bool(args.staged),
                max_bytes=int(args.max_bytes),
                include_lockfiles=bool(args.include_lockfiles),
                stat_only=bool(args.stat_only),
                max_hunks=int(args.max_hunks),
            ),
        )
        return CommandOutcome(
            command=cmd, data=data, human_lines=format_diff_summary_human(data)
        )
    data = collect_log_compact(
        cwd,
        LogCompactOptions(
            limit=int(args.limit),
            since=args.since,
            max_bytes=int(args.max_bytes),
        ),
    )
    return CommandOutcome(
        command=cmd, data=data, human_lines=list(data["commits"]) or ["No commits."]
    )


def _handle_status_all(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    data = collect_status_all(
        cwd,
        StatusAllOptions(
            only_dirty=bool(args.only_dirty),
            max_bytes=int(args.max_bytes),
            workers=_resolve_batch_workers(args, config),
        ),
    )
    return CommandOutcome(
        command="status-all", data=data, human_lines=format_status_all_human(data)
    )


def _handle_upgrade(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    _ = cwd
    data = run_upgrade(
        UpgradeOptions(
            check=bool(args.check),
            yes=bool(args.yes),
            timeout_sec=min(config.defaults.http_timeout_sec, 10),
        ),
        config.safety,
    )
    line = (
        f"upgrade ({data['install_method']}): {data['status']} "
        f"{data['current_version']} -> {data['latest_version']}"
    )
    lines = [line]
    if data["status"] in {"update_available", "manual_required"}:
        lines.append(f"Run: {data['upgrade_command']}")
    return CommandOutcome(
        command="upgrade",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=lines,
    )


_DISPATCH: dict[str, HandlerFn] = {
    "up": _handle_up,
    "up-all": _handle_up,
    "sup": _handle_up,
    "sup-all": _handle_up,
    "refresh": _handle_refresh_unlock,
    "refresh-all": _handle_refresh_unlock,
    "unlock": _handle_refresh_unlock,
    "unlock-all": _handle_refresh_unlock,
    "push": _handle_push,
    "remotes": _handle_remotes,
    "wt": _handle_wt,
    "wt-add": _handle_wt,
    "wt-list": _handle_wt,
    "wt-rm": _handle_wt,
    "reset-soft": _handle_maintenance,
    "reset-hard": _handle_maintenance,
    "config": _handle_maintenance,
    "sconfig": _handle_maintenance,
    "mirror": _handle_mirror,
    "init": _handle_meta,
    "doctor": _handle_meta,
    "context": _handle_meta,
    "capabilities": _handle_meta,
    "diff-summary": _handle_ai_views,
    "log-compact": _handle_ai_views,
    "status-all": _handle_status_all,
    "agent-init": handle_agent_init,
    "workspace": handle_workspace,
    "timer": handle_timer,
    "release": handle_release,
    "rel": handle_release,
    "upgrade": _handle_upgrade,
}


def _dispatch_parsed(args: argparse.Namespace, cwd: Path) -> CommandOutcome:
    try:
        config = load_config(args.config, require_exists=False)
        handler = _DISPATCH[str(args.command)]
        return handler(args, config, cwd)
    except MyGitError as exc:
        return outcome_from_error(str(args.command), exc)


def _maybe_emit_update_notice(command: str, *, as_json: bool) -> None:
    if not should_check_updates(as_json=as_json, command=command):
        return
    notice = maybe_get_update_notice()
    if notice:
        sys.stderr.write(f"{notice}\n")


def run_cli(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """Run the full CLI lifecycle and return a semantic exit code."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except MyGitError as exc:
        opts = EmitOptions(as_json="--json" in raw_argv, pretty="--pretty" in raw_argv)
        return emit_outcome(outcome_from_error("cli", exc), opts)
    if not args.command:
        parser.print_help()
        return int(ExitCode.OK)
    outcome = _dispatch_parsed(args, cwd or Path.cwd())
    as_json = bool(getattr(args, "json", False))
    emit_opts = EmitOptions(
        as_json=as_json,
        pretty=bool(getattr(args, "pretty", False)),
    )
    code = emit_outcome(outcome, emit_opts)
    _maybe_emit_update_notice(str(args.command), as_json=as_json)
    return code


def main() -> None:
    """Console script entry point declared in pyproject.toml (REQ-014)."""
    raise SystemExit(run_cli())


__all__ = ["build_parser", "main", "run_cli"]
