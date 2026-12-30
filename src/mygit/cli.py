"""Unified English CLI entrypoint for mygit v2 (REQ-001..REQ-021)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from mygit.ai_views import (
    DiffSummaryOptions,
    LogCompactOptions,
    StatusAllOptions,
    collect_diff_summary,
    collect_log_compact,
    collect_status_all,
)
from mygit.cli_daily_handlers import (
    HandlerFn,
    handle_maintenance,
    handle_push,
    handle_refresh_unlock,
    handle_remotes,
    handle_up,
    handle_wt,
    resolve_batch_workers,
)
from mygit.cli_parser import build_parser
from mygit.cli_release import handle_release
from mygit.cli_v22 import (
    handle_agent_init,
    handle_timer,
    handle_workspace,
)
from mygit.config import (
    AppConfig,
    SafetyConfig,
    configured_token_envs,
    default_config_path,
    load_config,
)
from mygit.context import ContextOptions, collect_capabilities, collect_repo_context
from mygit.doctor import init_config_file, run_doctor
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.fs_safety import TRUTHY_ENV, scoped_extra_strip_env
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
from mygit.reporting import (
    CommandOutcome,
    EmitOptions,
    apply_quiet_ok,
    emit_outcome,
    outcome_from_error,
)
from mygit.update_notice import maybe_get_update_notice, should_check_updates
from mygit.upgrade import UpgradeOptions, run_upgrade


def _require_existing_config(config: AppConfig) -> None:
    if not config.config_path.exists():
        raise ConfigError(
            f"Configuration file not found: {config.config_path}",
            hint="Run 'mygit init' to generate a secure (0600) template.",
        )


def _handle_mirror(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    _ = cwd
    action = str(args.mirror_action or "")
    if action not in {"status", "sync"}:
        raise ConfigError("Required mirror subcommand: status | sync.")
    _require_existing_config(config)
    if action == "status":
        data = mirror_status(
            config,
            MirrorStatusOptions(pipeline_name=args.pipeline, repo_filter=args.repo),
        )
        return CommandOutcome(
            command="mirror status",
            exit_code=ExitCode(int(data["exit_code"])),
            data=data,
            human_lines=[f"Audited pipelines: {len(data['pipelines'])}"],
        )
    data = mirror_sync(
        config,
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
        data = init_config_file(
            args.config, force=bool(args.force), safety=config.safety
        )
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
            recent=int(args.recent),
            with_diff_stat=bool(args.with_diff_stat),
            timeout_sec=config.defaults.git_timeout_sec,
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
    cmd = str(args.command)
    timeout = config.defaults.git_timeout_sec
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
                timeout_sec=timeout,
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
            timeout_sec=timeout,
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
            workers=resolve_batch_workers(args, config),
            timeout_sec=config.defaults.git_timeout_sec,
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
    "up": handle_up,
    "up-all": handle_up,
    "sup": handle_up,
    "sup-all": handle_up,
    "refresh": handle_refresh_unlock,
    "refresh-all": handle_refresh_unlock,
    "unlock": handle_refresh_unlock,
    "unlock-all": handle_refresh_unlock,
    "push": handle_push,
    "remotes": handle_remotes,
    "wt": handle_wt,
    "wt-add": handle_wt,
    "wt-list": handle_wt,
    "wt-rm": handle_wt,
    "reset-soft": handle_maintenance,
    "reset-hard": handle_maintenance,
    "config": handle_maintenance,
    "sconfig": handle_maintenance,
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


def _fallback_config(config_path: Path | None) -> AppConfig:
    ro = os.environ.get("MYGIT_READ_ONLY", "").strip().lower() in TRUTHY_ENV
    cfg_path = (config_path or default_config_path()).expanduser()
    return AppConfig(config_path=cfg_path, safety=SafetyConfig(read_only=ro))


def _load_cli_config(args: argparse.Namespace) -> AppConfig:
    cmd = str(args.command)
    try:
        return load_config(args.config, require_exists=False)
    except ConfigError:
        if cmd in {"doctor", "init"}:
            return _fallback_config(args.config)
        raise


_SUBACTION_ATTRS: dict[str, tuple[str, str]] = {
    "mirror": ("mirror", "mirror_action"),
    "remotes": ("remotes", "remotes_action"),
    "wt": ("wt", "wt_action"),
    "workspace": ("workspace", "workspace_action"),
    "timer": ("timer", "timer_action"),
    "release": ("release", "release_action"),
    "rel": ("release", "release_action"),
}


def _resolve_command_label(args: argparse.Namespace) -> str:
    cmd = str(args.command)
    spec = _SUBACTION_ATTRS.get(cmd)
    if spec is None:
        return cmd
    prefix, attr = spec
    sub = getattr(args, attr, None)
    return f"{prefix} {sub}" if sub else prefix


def _dispatch_parsed(
    args: argparse.Namespace, cwd: Path
) -> tuple[CommandOutcome, bool]:
    read_only = False
    cmd_label = _resolve_command_label(args)
    try:
        config = _load_cli_config(args)
        read_only = config.safety.read_only
        handler = _DISPATCH[str(args.command)]
        with scoped_extra_strip_env(configured_token_envs(config)):
            return handler(args, config, cwd), read_only
    except MyGitError as exc:
        return outcome_from_error(cmd_label, exc), read_only
    except (OSError, ValueError) as exc:
        wrapped = MyGitError(str(exc), code=ExitCode.GENERIC_ERROR)
        return outcome_from_error(cmd_label, wrapped), read_only


def _maybe_emit_update_notice(
    command: str, *, as_json: bool, read_only: bool = False
) -> None:
    if not should_check_updates(as_json=as_json, command=command, read_only=read_only):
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
    outcome, read_only = _dispatch_parsed(args, cwd or Path.cwd())
    as_json = bool(getattr(args, "json", False))
    emit_opts = EmitOptions(
        as_json=as_json,
        pretty=bool(getattr(args, "pretty", False)),
    )
    code = emit_outcome(outcome, emit_opts)
    _maybe_emit_update_notice(str(args.command), as_json=as_json, read_only=read_only)
    return code


def main() -> None:
    """Console script entry point declared in pyproject.toml (REQ-014)."""
    raise SystemExit(run_cli())


__all__ = ["build_parser", "main", "run_cli"]
