"""CLI registration and handlers for v2.2 commands: agent-init, workspace, timer."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from mygit.agent_init import AgentInitOptions, run_agent_init
from mygit.config import AppConfig
from mygit.errors import ConfigError, ExitCode
from mygit.reporting import CommandOutcome, apply_quiet_ok
from mygit.timer import TimerInstallOptions, timer_install, timer_remove, timer_status
from mygit.workspace import WorkspaceCloneOptions, clone_provider_workspace


def _register_agent_init(subparsers: Any, common: argparse.ArgumentParser) -> None:
    p_agent = subparsers.add_parser(
        "agent-init",
        parents=[common],
        help="Emit, check, or write AI agent integration snippet",
    )
    p_agent.add_argument(
        "--format",
        dest="agent_format",
        default="agents-md",
        help="Snippet format: agents-md | claude | cursor",
    )
    p_agent.add_argument(
        "--write", type=Path, default=None, help="Target file to write/update"
    )
    p_agent.add_argument(
        "--check", action="store_true", help="Verify snippet marker presence in --write"
    )


def _register_workspace(subparsers: Any, common: argparse.ArgumentParser) -> None:
    p_ws = subparsers.add_parser(
        "workspace", parents=[common], help="Bulk workspace bootstrap operations"
    )
    ws_sub = p_ws.add_subparsers(dest="workspace_action")
    p_clone = ws_sub.add_parser(
        "clone", parents=[common], help="Clone repositories from a configured provider"
    )
    p_clone.add_argument("provider", help="Provider name from config.toml")
    p_clone.add_argument("--dir", dest="target_dir", type=Path, default=None)
    p_clone.add_argument("--include", action="append", default=[])
    p_clone.add_argument("--exclude", action="append", default=[])
    p_clone.add_argument("--include-forks", action="store_true")
    p_clone.add_argument("--include-archived", action="store_true")
    p_clone.add_argument(
        "--no-private",
        action="store_true",
        help="Exclude private repositories from workspace clone",
    )
    p_clone.add_argument("--workers", type=int, default=None)
    p_clone.add_argument("--dry-run", action="store_true")
    clone_ai = p_clone.add_argument_group("AI / Automation options")
    clone_ai.add_argument("--quiet-ok", action="store_true")


def _register_timer(subparsers: Any, common: argparse.ArgumentParser) -> None:
    p_tmr = subparsers.add_parser(
        "timer",
        parents=[common],
        help="Manage non-root systemd --user mirror sync timers",
    )
    tmr_sub = p_tmr.add_subparsers(dest="timer_action")
    p_inst = tmr_sub.add_parser(
        "install", parents=[common], help="Install and enable systemd --user timer"
    )
    p_inst.add_argument("--on-calendar", default="hourly")
    p_inst.add_argument("--pipeline", default="")
    p_inst.add_argument("--unit-dir", type=Path, default=None)
    p_inst.add_argument("--dry-run", action="store_true")
    p_stat = tmr_sub.add_parser(
        "status", parents=[common], help="Inspect systemd --user timer status"
    )
    p_stat.add_argument("--unit-dir", type=Path, default=None)
    p_rm = tmr_sub.add_parser(
        "remove", parents=[common], help="Disable and remove systemd --user timer"
    )
    p_rm.add_argument("--unit-dir", type=Path, default=None)


def register_v22_commands(subparsers: Any, common: argparse.ArgumentParser) -> None:
    """Register v2.2 subcommands (agent-init, workspace, timer) on root subparsers."""
    _register_agent_init(subparsers, common)
    _register_workspace(subparsers, common)
    _register_timer(subparsers, common)


def handle_agent_init(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle `mygit agent-init` (REQ-033)."""
    _ = cwd
    opts = AgentInitOptions(
        fmt=str(args.agent_format),
        write_path=args.write,
        check=bool(args.check),
    )
    data = run_agent_init(opts, config.safety)
    code = ExitCode(int(data["exit_code"]))
    lines = (
        [str(data["snippet"])]
        if "snippet" in data
        else [f"agent-init ({opts.fmt}): {data.get('status', data.get('present'))}"]
    )
    return CommandOutcome(
        command="agent-init", exit_code=code, data=data, human_lines=lines
    )


def _build_workspace_options(
    args: argparse.Namespace, loaded: AppConfig, cwd: Path
) -> WorkspaceCloneOptions:
    workers = int(args.workers) if args.workers is not None else loaded.defaults.workers
    target_dir = args.target_dir if args.target_dir is not None else cwd
    return WorkspaceCloneOptions(
        provider_name=str(args.provider),
        target_dir=target_dir,
        include=tuple(args.include),
        exclude=tuple(args.exclude),
        include_private=not bool(getattr(args, "no_private", False)),
        include_forks=bool(args.include_forks),
        include_archived=bool(args.include_archived),
        workers=workers,
        dry_run=bool(args.dry_run),
    )


def handle_workspace(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle `mygit workspace clone` (REQ-034)."""
    if args.workspace_action != "clone":
        raise ConfigError("Required workspace subcommand: clone.")
    if not config.config_path.exists():
        raise ConfigError(
            f"Configuration file not found: {config.config_path}",
            hint="Run 'mygit init' to generate a secure (0600) template.",
        )
    data = clone_provider_workspace(config, _build_workspace_options(args, config, cwd))
    s = data["summary"]
    line = (
        f"Workspace clone -> cloned={s['cloned']} skipped={s['skipped']} "
        f"would_clone={s['would_clone']} failed={s['failed']}"
    )
    outcome = CommandOutcome(
        command="workspace clone",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[line],
    )
    if bool(args.quiet_ok):
        return apply_quiet_ok(outcome, {"summary": s}, line)
    return outcome


def _resolve_timer_config_path(args: argparse.Namespace) -> Path | None:
    raw = args.config
    if raw is None:
        env_cfg = os.environ.get("MYGIT_CONFIG", "").strip()
        raw = Path(env_cfg) if env_cfg else None
    if raw is None:
        return None
    return Path(raw).expanduser().resolve()


def _timer_install_cmd(args: argparse.Namespace, config: AppConfig) -> CommandOutcome:
    opts = TimerInstallOptions(
        on_calendar=str(args.on_calendar),
        pipeline=str(args.pipeline),
        unit_dir=args.unit_dir,
        dry_run=bool(args.dry_run),
        config_path=_resolve_timer_config_path(args),
    )
    data = timer_install(opts, config.safety)
    return CommandOutcome(
        command="timer install",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[f"Timer install: {data['status']} ({data['unit_dir']})"],
    )


def _timer_status_cmd(args: argparse.Namespace, config: AppConfig) -> CommandOutcome:
    _ = config
    data = timer_status(unit_dir=args.unit_dir)
    line = (
        f"Timer installed={data['installed']} enabled={data['enabled']} "
        f"active={data['active']}"
    )
    return CommandOutcome(command="timer status", data=data, human_lines=[line])


def _timer_remove_cmd(args: argparse.Namespace, config: AppConfig) -> CommandOutcome:
    data = timer_remove(config.safety, unit_dir=args.unit_dir)
    return CommandOutcome(
        command="timer remove",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[f"Timer removed: {len(data['removed'])} unit file(s)."],
    )


_TIMER_DISPATCH = {
    "install": _timer_install_cmd,
    "status": _timer_status_cmd,
    "remove": _timer_remove_cmd,
}


def handle_timer(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Handle `mygit timer install|status|remove` (REQ-035)."""
    _ = cwd
    handler = _TIMER_DISPATCH.get(str(args.timer_action))
    if handler is None:
        raise ConfigError("Required timer subcommand: install | status | remove.")
    return handler(args, config)


__all__ = [
    "handle_agent_init",
    "handle_timer",
    "handle_workspace",
    "register_v22_commands",
]
