"""CLI argument parser definitions for mygit v2."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, NoReturn

from mygit.cli_release import register_release_commands
from mygit.cli_v22 import register_v22_commands
from mygit.errors import ConfigError
from mygit.version import __version__


class _MyGitParser(argparse.ArgumentParser):
    """ArgumentParser raising ConfigError (exit code 2) on invalid usage."""

    def error(self, message: str) -> NoReturn:
        raise ConfigError(message, hint="Run 'mygit --help' to view usage.")


def _common_flags_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    ai_grp = common.add_argument_group("AI / Automation options")
    ai_grp.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit minified JSON envelope (REQ-015, REQ-019)",
    )
    ai_grp.add_argument(
        "--pretty",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Pretty-print JSON output (implies readable indentation)",
    )
    ai_grp.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS,
        help="Alternative path to config.toml",
    )
    return common


def _add_up_flags(parser: argparse.ArgumentParser, *, default_sign: bool) -> None:
    parser.add_argument("message", nargs="?", default=None, help="Commit message")
    if not default_sign:
        parser.add_argument("--sign", action="store_true", help="GPG-sign commit")
    parser.add_argument("--tags", action="store_true", help="Push tags as well")
    parser.add_argument(
        "--all-remotes", action="store_true", help="Push to all configured remotes"
    )
    parser.add_argument(
        "--all-branches",
        action="store_true",
        help="Push all local branches instead of HEAD only",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Commit staged changes only (skip git add -A)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Plan without mutating")
    ai_grp = parser.add_argument_group("AI / Automation options")
    ai_grp.add_argument(
        "--allow-risky",
        action="store_true",
        help="Bypass [safety] pre-commit risk checks",
    )
    ai_grp.add_argument(
        "--quiet-ok",
        action="store_true",
        help="Emit minimal summary on success (full detail on failure)",
    )


def _register_daily_commands(subparsers: Any, common: argparse.ArgumentParser) -> None:
    for cmd, is_signed in (
        ("up", False),
        ("up-all", False),
        ("sup", True),
        ("sup-all", True),
    ):
        p = subparsers.add_parser(
            cmd, parents=[common], help=f"Stage, commit & push ({cmd})"
        )
        _add_up_flags(p, default_sign=is_signed)
    for cmd in ("refresh", "refresh-all"):
        p = subparsers.add_parser(cmd, parents=[common], help=f"Fetch & rebase ({cmd})")
        p.add_argument("--dry-run", action="store_true", help="Plan without mutating")
        if cmd == "refresh-all":
            p.add_argument("--workers", type=int, default=None, help="Parallel workers")
        ref_ai = p.add_argument_group("AI / Automation options")
        ref_ai.add_argument(
            "--quiet-ok", action="store_true", help="Minimal summary on OK"
        )
    for cmd in ("unlock", "unlock-all"):
        p = subparsers.add_parser(
            cmd, parents=[common], help=f"Remove stale .git/*.lock files ({cmd})"
        )
        p.add_argument("--dry-run", action="store_true", help="Plan without mutating")
    subparsers.add_parser(
        "reset-soft", parents=[common], help="git reset --soft HEAD~1"
    )
    p_hard = subparsers.add_parser(
        "reset-hard", parents=[common], help="git reset --hard HEAD~1"
    )
    p_hard.add_argument("--yes", action="store_true", help="Confirm without prompting")
    p_cfg = subparsers.add_parser(
        "config", parents=[common], help="Configure Git user.name and user.email"
    )
    p_cfg.add_argument("first_name")
    p_cfg.add_argument("last_name")
    p_cfg.add_argument("email")
    p_cfg.add_argument(
        "--local", action="store_true", help="Apply to current repo only"
    )
    p_scfg = subparsers.add_parser(
        "sconfig", parents=[common], help="Configure GPG commit signing"
    )
    p_scfg.add_argument("signing_key")
    p_scfg.add_argument(
        "--local", action="store_true", help="Apply to current repo only"
    )


def _register_worktree_commands(
    subparsers: Any, common: argparse.ArgumentParser
) -> None:
    p_wt = subparsers.add_parser("wt", parents=[common], help="Worktree management")
    wt_sub = p_wt.add_subparsers(dest="wt_action")
    p_create = wt_sub.add_parser("create", parents=[common], help="Create worktree")
    p_create.add_argument("branch")
    p_create.add_argument("--base", default=None)
    p_create.add_argument("--path", default="auto")
    p_create.add_argument(
        "--copy-file",
        action="append",
        default=[],
        help="Relative file path to copy into the new worktree (repeatable)",
    )
    p_create.add_argument(
        "--allow-risky",
        action="store_true",
        help="Allow copying files matching safety.secret_path_globs",
    )
    p_clean = wt_sub.add_parser("clean", parents=[common], help="Prune worktrees")
    p_clean.add_argument("--merged", action="store_true")
    p_clean.add_argument("--dry-run", action="store_true")
    wt_sub.add_parser("list", parents=[common], help="List worktrees")
    p_rm = wt_sub.add_parser("rm", parents=[common], help="Remove worktree")
    p_rm.add_argument("path", type=Path)
    p_rm.add_argument("--force", action="store_true")
    p_add = wt_sub.add_parser(
        "add", parents=[common], help="Add worktree (legacy alias)"
    )
    p_add.add_argument("path", type=Path)
    p_add.add_argument("branch")
    p_la = subparsers.add_parser(
        "wt-add", parents=[common], help="Legacy alias for wt add"
    )
    p_la.add_argument("path", type=Path)
    p_la.add_argument("branch")
    subparsers.add_parser("wt-list", parents=[common], help="Legacy alias for wt list")
    p_lr = subparsers.add_parser(
        "wt-rm", parents=[common], help="Legacy alias for wt rm"
    )
    p_lr.add_argument("path", type=Path)
    p_lr.add_argument("--force", action="store_true")


def _register_remote_and_mirror_commands(
    subparsers: Any, common: argparse.ArgumentParser
) -> None:
    p_push = subparsers.add_parser("push", parents=[common], help="Multi-remote push")
    p_push.add_argument("--all-remotes", action="store_true")
    p_push.add_argument("--remotes", default="")
    p_push.add_argument("--all-branches", action="store_true")
    p_push.add_argument("--tags", action="store_true")
    p_push.add_argument("--dry-run", action="store_true")
    p_push.add_argument("--retry-failed", action="store_true")
    push_ai = p_push.add_argument_group("AI / Automation options")
    push_ai.add_argument("--quiet-ok", action="store_true")

    p_rem = subparsers.add_parser("remotes", parents=[common], help="Remote management")
    rem_sub = p_rem.add_subparsers(dest="remotes_action")
    p_rsync = rem_sub.add_parser("sync", parents=[common], help="Align SSH remotes")
    p_rsync.add_argument("--providers", default="")
    p_rsync.add_argument("--repo-name", default=None)
    p_rsync.add_argument("--dry-run", action="store_true")
    p_rsync.add_argument("--force", action="store_true")

    p_mir = subparsers.add_parser("mirror", parents=[common], help="Mirroring engine")
    mir_sub = p_mir.add_subparsers(dest="mirror_action")
    p_mstat = mir_sub.add_parser(
        "status", parents=[common], help="Read-only drift audit"
    )
    p_mstat.add_argument("pipeline", nargs="?", default=None)
    p_mstat.add_argument("--repo", default=None)
    p_msync = mir_sub.add_parser("sync", parents=[common], help="Sync mirror pipelines")
    p_msync.add_argument("pipeline", nargs="?", default=None)
    p_msync.add_argument("--repo", default=None)
    p_msync.add_argument("--dry-run", action="store_true")
    p_msync.add_argument("--force", action="store_true")
    p_msync.add_argument("--prune", action="store_true")
    p_msync.add_argument("--allow-protected", action="store_true")
    p_msync.add_argument("--workers", type=int, default=None)
    p_msync.add_argument("--cache-dir", type=Path, default=None)
    msync_ai = p_msync.add_argument_group("AI / Automation options")
    msync_ai.add_argument("--quiet-ok", action="store_true")


def _register_meta_and_ai_commands(
    subparsers: Any, common: argparse.ArgumentParser
) -> None:
    p_init = subparsers.add_parser(
        "init", parents=[common], help="Generate secure config.toml (0600)"
    )
    p_init.add_argument("--force", action="store_true")
    subparsers.add_parser("doctor", parents=[common], help="Check git, SSH, and APIs")
    p_ctx = subparsers.add_parser(
        "context", parents=[common], help="Compact repository snapshot for AI agents"
    )
    p_ctx.add_argument("--recent", type=int, default=0, help="Include N recent commits")
    p_ctx.add_argument(
        "--with-diff-stat", action="store_true", help="Include tracked diff totals"
    )
    p_diff = subparsers.add_parser(
        "diff-summary",
        parents=[common],
        help="Token-efficient diff summary excluding lockfiles/binaries",
    )
    p_diff.add_argument("--base", default=None, help="Base ref to diff against")
    p_diff.add_argument("--staged", action="store_true", help="Inspect staged diff")
    p_diff.add_argument("--include-lockfiles", action="store_true")
    diff_ai = p_diff.add_argument_group("AI / Automation options")
    diff_ai.add_argument("--max-bytes", type=int, default=4096)
    diff_ai.add_argument(
        "--max-hunks",
        type=int,
        default=5,
        help="Max hunk headers per file (0 disables)",
    )
    diff_ai.add_argument(
        "--stat-only",
        action="store_true",
        help="Omit hunk headers for ultra-compact file stats",
    )
    p_log = subparsers.add_parser(
        "log-compact",
        parents=[common],
        help="Compact single-line commit log with strict byte cap",
    )
    p_log.add_argument("-n", "--limit", type=int, default=10)
    p_log.add_argument("--since", default=None, help="Base ref (since..HEAD)")
    log_ai = p_log.add_argument_group("AI / Automation options")
    log_ai.add_argument("--max-bytes", type=int, default=2048)
    p_sall = subparsers.add_parser(
        "status-all",
        parents=[common],
        help="Read-only compact status across subdirectories",
    )
    p_sall.add_argument("--only-dirty", action="store_true")
    p_sall.add_argument("--workers", type=int, default=None)
    sall_ai = p_sall.add_argument_group("AI / Automation options")
    sall_ai.add_argument("--max-bytes", type=int, default=4096)
    p_upg = subparsers.add_parser(
        "upgrade",
        parents=[common],
        help="Check PyPI for updates and upgrade safely via detected installer",
    )
    p_upg.add_argument(
        "--check", action="store_true", help="Check PyPI version without installing"
    )
    p_upg.add_argument("--yes", action="store_true", help="Confirm without prompting")
    p_cap = subparsers.add_parser(
        "capabilities", parents=[common], help="Machine-readable CLI capabilities"
    )
    p_cap.add_argument(
        "--command",
        dest="command_filter",
        default=None,
        help="Filter command catalog by name prefix (e.g. 'release', 'mirror')",
    )


def build_parser() -> _MyGitParser:
    """Build the root argument parser for mygit v2."""
    common = _common_flags_parser()
    parser = _MyGitParser(
        prog="mygit",
        description="Pure Python stdlib CLI for Git automation, multi-remote pushes, mirroring, and AI agents.",
        epilog="Documentation: https://docs-11x.tecnoconsultores.net/mygit/",
    )
    parser.add_argument("--version", action="version", version=f"mygit {__version__}")
    root_ai = parser.add_argument_group("AI / Automation options")
    root_ai.add_argument(
        "--json", action="store_true", default=False, help="Minified JSON"
    )
    root_ai.add_argument(
        "--pretty", action="store_true", default=False, help="Pretty JSON"
    )
    root_ai.add_argument(
        "--config", type=Path, default=None, help="Path to config.toml"
    )
    subparsers = parser.add_subparsers(dest="command")
    _register_daily_commands(subparsers, common)
    _register_worktree_commands(subparsers, common)
    _register_remote_and_mirror_commands(subparsers, common)
    _register_meta_and_ai_commands(subparsers, common)
    register_v22_commands(subparsers, common)
    register_release_commands(subparsers, common)
    return parser


__all__ = ["build_parser"]
