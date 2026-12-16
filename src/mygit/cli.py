"""Interfaz CLI unificada de mygit v2 (REQ-001..REQ-018)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from mygit import __version__
from mygit.config import AppConfig, load_config
from mygit.context import collect_capabilities, collect_repo_context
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
from mygit.locking import acquire_lock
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
from mygit.reporting import CommandOutcome, emit_outcome, outcome_from_error
from mygit.safety import ensure_writable

HandlerFn = Callable[[argparse.Namespace, AppConfig, Path], CommandOutcome]


class _MyGitParser(argparse.ArgumentParser):
    """ArgumentParser que convierte errores de uso en ConfigError (exit 2)."""

    def error(self, message: str) -> NoReturn:
        raise ConfigError(message, hint="Ejecuta 'mygit --help' para ver el uso.")


def _common_flags_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emitir salida estructurada en JSON (REQ-015)",
    )
    common.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS,
        help="Ruta alternativa a config.toml",
    )
    return common


def _add_up_flags(parser: argparse.ArgumentParser, *, default_sign: bool) -> None:
    parser.add_argument("message", nargs="?", default=None, help="Mensaje de commit")
    if not default_sign:
        parser.add_argument("--sign", action="store_true", help="Firmar commit con GPG")
    parser.add_argument("--tags", action="store_true", help="Empujar también tags")
    parser.add_argument(
        "--all-remotes", action="store_true", help="Empujar a todos los remotos"
    )
    parser.add_argument("--dry-run", action="store_true", help="Simular sin mutar")
    parser.add_argument(
        "--allow-risky",
        action="store_true",
        help="Omitir bloqueo pre-commit de [safety]",
    )


def _register_daily_commands(subparsers: Any, common: argparse.ArgumentParser) -> None:
    for cmd, is_signed in (
        ("up", False),
        ("up-all", False),
        ("sup", True),
        ("sup-all", True),
    ):
        p = subparsers.add_parser(cmd, parents=[common], help=f"Subida Git ({cmd})")
        _add_up_flags(p, default_sign=is_signed)
    for cmd in ("refresh", "refresh-all", "unlock", "unlock-all"):
        p = subparsers.add_parser(cmd, parents=[common], help=f"Operación {cmd}")
        p.add_argument("--dry-run", action="store_true", help="Simular sin mutar")
    subparsers.add_parser(
        "reset-soft", parents=[common], help="git reset --soft HEAD~1"
    )
    p_hard = subparsers.add_parser(
        "reset-hard", parents=[common], help="git reset --hard HEAD~1"
    )
    p_hard.add_argument("--yes", action="store_true", help="Confirmar sin interacción")
    p_cfg = subparsers.add_parser(
        "config", parents=[common], help="Configura user.name y user.email"
    )
    p_cfg.add_argument("first_name")
    p_cfg.add_argument("last_name")
    p_cfg.add_argument("email")
    p_cfg.add_argument(
        "--local", action="store_true", help="Aplicar solo al repo actual"
    )
    p_scfg = subparsers.add_parser(
        "sconfig", parents=[common], help="Configura firma GPG"
    )
    p_scfg.add_argument("signing_key")
    p_scfg.add_argument(
        "--local", action="store_true", help="Aplicar solo al repo actual"
    )


def _register_worktree_commands(
    subparsers: Any, common: argparse.ArgumentParser
) -> None:
    p_wt = subparsers.add_parser("wt", parents=[common], help="Gestión de worktrees")
    wt_sub = p_wt.add_subparsers(dest="wt_action")
    p_create = wt_sub.add_parser("create", parents=[common], help="Crear worktree")
    p_create.add_argument("branch")
    p_create.add_argument("--base", default=None)
    p_create.add_argument("--path", default="auto")
    p_clean = wt_sub.add_parser("clean", parents=[common], help="Limpiar worktrees")
    p_clean.add_argument("--merged", action="store_true")
    p_clean.add_argument("--dry-run", action="store_true")
    wt_sub.add_parser("list", parents=[common], help="Listar worktrees")
    p_rm = wt_sub.add_parser("rm", parents=[common], help="Eliminar worktree")
    p_rm.add_argument("path", type=Path)
    p_rm.add_argument("--force", action="store_true")
    p_add = wt_sub.add_parser("add", parents=[common], help="Alias wt-add")
    p_add.add_argument("path", type=Path)
    p_add.add_argument("branch")
    p_la = subparsers.add_parser("wt-add", parents=[common], help="Alias legacy wt-add")
    p_la.add_argument("path", type=Path)
    p_la.add_argument("branch")
    subparsers.add_parser("wt-list", parents=[common], help="Alias legacy wt-list")
    p_lr = subparsers.add_parser("wt-rm", parents=[common], help="Alias legacy wt-rm")
    p_lr.add_argument("path", type=Path)
    p_lr.add_argument("--force", action="store_true")


def _register_remote_and_mirror_commands(
    subparsers: Any, common: argparse.ArgumentParser
) -> None:
    p_push = subparsers.add_parser("push", parents=[common], help="Push multi-remoto")
    p_push.add_argument("--all-remotes", action="store_true")
    p_push.add_argument("--remotes", default="")
    p_push.add_argument("--tags", action="store_true")
    p_push.add_argument("--dry-run", action="store_true")
    p_push.add_argument("--retry-failed", action="store_true")

    p_rem = subparsers.add_parser(
        "remotes", parents=[common], help="Gestión de remotos"
    )
    rem_sub = p_rem.add_subparsers(dest="remotes_action")
    p_rsync = rem_sub.add_parser("sync", parents=[common], help="Alinear remotos SSH")
    p_rsync.add_argument("--providers", default="")
    p_rsync.add_argument("--repo-name", default=None)
    p_rsync.add_argument("--dry-run", action="store_true")
    p_rsync.add_argument("--force", action="store_true")

    p_mir = subparsers.add_parser("mirror", parents=[common], help="Motor de mirroring")
    mir_sub = p_mir.add_subparsers(dest="mirror_action")
    p_mstat = mir_sub.add_parser(
        "status", parents=[common], help="Auditoría de desfase"
    )
    p_mstat.add_argument("pipeline", nargs="?", default=None)
    p_mstat.add_argument("--repo", default=None)
    p_msync = mir_sub.add_parser("sync", parents=[common], help="Sincronizar espejos")
    p_msync.add_argument("pipeline", nargs="?", default=None)
    p_msync.add_argument("--repo", default=None)
    p_msync.add_argument("--dry-run", action="store_true")
    p_msync.add_argument("--prune", action="store_true")
    p_msync.add_argument("--allow-protected", action="store_true")
    p_msync.add_argument("--workers", type=int, default=None)


def _register_meta_commands(subparsers: Any, common: argparse.ArgumentParser) -> None:
    p_init = subparsers.add_parser(
        "init", parents=[common], help="Generar config.toml seguro (0600)"
    )
    p_init.add_argument("--force", action="store_true")
    subparsers.add_parser("doctor", parents=[common], help="Diagnóstico git/SSH/API")
    subparsers.add_parser("context", parents=[common], help="Snapshot compacto para IA")
    subparsers.add_parser(
        "capabilities", parents=[common], help="Autodescubrimiento de capacidades"
    )


def build_parser() -> _MyGitParser:
    """Construye el parser raíz de mygit v2."""
    common = _common_flags_parser()
    parser = _MyGitParser(
        prog="mygit",
        description="CLI Python stdlib para Git diario, multi-remoto y mirroring.",
    )
    parser.add_argument("--version", action="version", version=f"mygit {__version__}")
    parser.add_argument(
        "--json", action="store_true", default=False, help="Salida JSON"
    )
    parser.add_argument("--config", type=Path, default=None, help="Ruta config.toml")
    subparsers = parser.add_subparsers(dest="command")
    _register_daily_commands(subparsers, common)
    _register_worktree_commands(subparsers, common)
    _register_remote_and_mirror_commands(subparsers, common)
    _register_meta_commands(subparsers, common)
    return parser


def _split_csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _build_up_options(args: argparse.Namespace, config: AppConfig) -> UpOptions:
    cmd = str(args.command)
    is_signed = cmd.startswith("sup") or bool(getattr(args, "sign", False))
    default_msg = (
        "Actualizacion automatica firmada" if is_signed else "Actualizacion automatica"
    )
    return UpOptions(
        message=args.message or default_msg,
        sign=is_signed,
        tags=bool(args.tags),
        all_remotes=bool(args.all_remotes),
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
    with acquire_lock(f"{cmd}:{cwd.resolve()}"):
        data = (
            run_batch_subdirs(cwd, lambda r: run_up_single(r, config.safety, opts))
            if cmd.endswith("-all")
            else run_up_single(cwd, config.safety, opts)
        )
    code = ExitCode(int(data.get("exit_code", 0)))
    return CommandOutcome(
        command=cmd, exit_code=code, data=data, human_lines=[f"{cmd}: {code.name}"]
    )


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

    with acquire_lock(f"{cmd}:{cwd.resolve()}"):
        data = run_batch_subdirs(cwd, _op) if cmd.endswith("-all") else _op(cwd)
    code = ExitCode(int(data.get("exit_code", 0)))
    return CommandOutcome(
        command=cmd, exit_code=code, data=data, human_lines=[f"{cmd}: {code.name}"]
    )


def _handle_push(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    opts = PushOptions(
        all_remotes=bool(args.all_remotes),
        remotes=_split_csv(args.remotes),
        tags=bool(args.tags),
        dry_run=bool(args.dry_run),
        retry_failed=bool(args.retry_failed),
        timeout_sec=config.defaults.git_timeout_sec,
    )
    if not opts.dry_run:
        ensure_writable(config.safety, "push")
    with acquire_lock(f"push:{cwd.resolve()}"):
        data = push_repository(cwd, opts)
    lines = [
        f"{item['remote']}: {item['status']} ({item['duration_ms']}ms)"
        for item in data["results"]
    ] or ["Sin remotos seleccionados para push."]
    return CommandOutcome(
        command="push",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=lines,
    )


def _handle_remotes(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    if args.remotes_action != "sync":
        raise ConfigError("Usa 'mygit remotes sync'.")
    loaded = load_config(config.config_path, require_exists=True)
    opts = RemoteSyncOptions(
        providers=_split_csv(args.providers),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        repo_name=args.repo_name,
    )
    if not opts.dry_run:
        ensure_writable(loaded.safety, "remotes sync")
    with acquire_lock(f"remotes-sync:{cwd.resolve()}"):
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
        command="wt clean", data=data, human_lines=["Worktrees verificados."]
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
        command="wt rm", data=data, human_lines=[f"Eliminado: {data['path']}"]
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
        raise ConfigError("Subcomando wt requerido: create | clean | list | rm | add.")
    return handler(args, config, cwd)


def _handle_maintenance(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    cmd = str(args.command)
    ensure_writable(config.safety, cmd)
    if cmd in {"reset-soft", "reset-hard"}:
        hard = cmd == "reset-hard"
        with acquire_lock(f"{cmd}:{cwd.resolve()}"):
            data = reset_revision(cwd, hard=hard, yes=bool(getattr(args, "yes", False)))
        return CommandOutcome(
            command=cmd,
            data=data,
            human_lines=[f"Revisión retrocedida ({data['mode']})."],
        )
    local_repo = cwd if bool(args.local) else None
    if cmd == "config":
        full_name = f"{args.first_name} {args.last_name}".strip()
        data = configure_identity(full_name, args.email, local_repo=local_repo)
        return CommandOutcome(
            command=cmd,
            data=data,
            human_lines=[f"Identidad Git configurada ({data['scope']})."],
        )
    data = configure_signing(args.signing_key, local_repo=local_repo)
    return CommandOutcome(
        command=cmd, data=data, human_lines=["Firma GPG configurada."]
    )


def _handle_mirror(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    _ = cwd
    action = str(args.mirror_action or "")
    if action not in {"status", "sync"}:
        raise ConfigError("Subcomando mirror requerido: status | sync.")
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
            human_lines=[f"Pipelines auditados: {len(data['pipelines'])}"],
        )
    data = mirror_sync(
        loaded,
        MirrorSyncOptions(
            pipeline_name=args.pipeline,
            repo_filter=args.repo,
            dry_run=bool(args.dry_run),
            prune=bool(args.prune),
            allow_protected=bool(args.allow_protected),
            workers=args.workers,
        ),
    )
    summary = data["summary"]
    line = (
        f"Mirror sync -> synced={summary['synced']} created={summary['created']} "
        f"skipped={summary['skipped']} failed={summary['failed']}"
    )
    return CommandOutcome(
        command="mirror sync",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[line],
    )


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
            human_lines=[f"Config creada en {data['path']} (0600)."],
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
        data = collect_repo_context(cwd)
        line = f"{data['branch']}@{data['head']} dirty={data['dirty']} remotes={len(data['remotes'])}"
        return CommandOutcome(command="context", data=data, human_lines=[line])
    data = collect_capabilities(config)
    return CommandOutcome(
        command="capabilities",
        data=data,
        human_lines=[f"mygit {data['version']} ({len(data['commands'])} comandos)"],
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
}


def _dispatch_parsed(args: argparse.Namespace, cwd: Path) -> CommandOutcome:
    try:
        config = load_config(args.config, require_exists=False)
        handler = _DISPATCH[str(args.command)]
        return handler(args, config, cwd)
    except MyGitError as exc:
        return outcome_from_error(str(args.command), exc)


def run_cli(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """Ejecuta el ciclo completo de CLI devolviendo el código de salida semántico."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except MyGitError as exc:
        return emit_outcome(
            outcome_from_error("cli", exc), as_json="--json" in raw_argv
        )
    if not args.command:
        parser.print_help()
        return int(ExitCode.OK)
    outcome = _dispatch_parsed(args, cwd or Path.cwd())
    return emit_outcome(outcome, as_json=bool(getattr(args, "json", False)))


def main() -> None:
    """Punto de entrada console_scripts de pyproject.toml (REQ-014)."""
    raise SystemExit(run_cli())
