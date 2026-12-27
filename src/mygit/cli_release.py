"""CLI registration and handlers for SemVer release commands (REQ-036, REQ-037)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from mygit.config import AppConfig
from mygit.errors import ConfigError, ExitCode
from mygit.release import (
    ReleasePlanOptions,
    ReleaseStartOptions,
    ReleaseTagOptions,
    create_release_tag,
    plan_release,
    start_release,
)
from mygit.release_notes import (
    ReleaseNotesOptions,
    collect_release_notes,
    render_notes_markdown,
)
from mygit.reporting import CommandOutcome, apply_quiet_ok


def _register_plan(rel_sub: Any, common: argparse.ArgumentParser) -> None:
    p_plan = rel_sub.add_parser(
        "plan",
        parents=[common],
        help="Compute collision-free next SemVer version and branch name",
    )
    p_plan.add_argument(
        "release_type",
        help="Release type: major|minor|patch|feat|fix|hotfix|rls",
    )
    p_plan.add_argument("--step", type=int, default=1, help="Version increment (>= 1)")
    p_plan.add_argument(
        "--no-fetch",
        action="store_true",
        help="Skip fetching remote refs before planning",
    )


def _register_start(rel_sub: Any, common: argparse.ArgumentParser) -> None:
    p_start = rel_sub.add_parser(
        "start",
        parents=[common],
        help="Create SemVer release branch (or worktree) and persist metadata",
    )
    p_start.add_argument(
        "release_type",
        help="Release type: major|minor|patch|feat|fix|hotfix|rls",
    )
    p_start.add_argument("--step", type=int, default=1, help="Version increment (>= 1)")
    p_start.add_argument(
        "--worktree",
        action="store_true",
        help="Create the release branch in an isolated Git worktree",
    )
    p_start.add_argument(
        "--no-fetch",
        action="store_true",
        help="Skip fetching remote refs before starting",
    )
    p_start.add_argument("--dry-run", action="store_true", help="Plan without mutating")
    start_ai = p_start.add_argument_group("AI / Automation options")
    start_ai.add_argument(
        "--quiet-ok",
        action="store_true",
        help="Emit minimal summary on success (full detail on failure)",
    )


def _register_notes(rel_sub: Any, common: argparse.ArgumentParser) -> None:
    p_notes = rel_sub.add_parser(
        "notes",
        parents=[common],
        help="Generate grouped Conventional Commits release notes",
    )
    p_notes.add_argument(
        "--from", dest="from_ref", default=None, help="Starting tag/ref"
    )
    p_notes.add_argument("--to", dest="to_ref", default="HEAD", help="Target ref")
    notes_ai = p_notes.add_argument_group("AI / Automation options")
    notes_ai.add_argument(
        "--max-bytes", type=int, default=4096, help="Maximum serialized JSON bytes"
    )
    notes_ai.add_argument(
        "--include-markdown",
        action="store_true",
        help="Include rendered Markdown string alongside grouped sections in JSON",
    )


def _register_tag(rel_sub: Any, common: argparse.ArgumentParser) -> None:
    p_tag = rel_sub.add_parser(
        "tag",
        parents=[common],
        help="Create annotated or GPG-signed SemVer tag on current release branch",
    )
    p_tag.add_argument(
        "--no-edit",
        action="store_true",
        help="Use generated release notes without opening GIT_EDITOR",
    )
    p_tag.add_argument(
        "--notes-file",
        type=Path,
        default=None,
        help="Read release notes from an existing file instead of generating/editing",
    )
    p_tag.add_argument("--sign", action="store_true", help="Create GPG-signed tag (-s)")
    p_tag.add_argument(
        "--push",
        action="store_true",
        help="Push the release branch (-u) and created tag to [release].remote",
    )
    p_tag.add_argument(
        "--dry-run", action="store_true", help="Preview tag without creating"
    )
    p_tag.add_argument(
        "--no-fetch",
        action="store_true",
        help="Skip fetching remote refs before tagging",
    )
    ai_grp = p_tag.add_argument_group("AI / Automation options")
    ai_grp.add_argument(
        "--max-bytes", type=int, default=4096, help="Maximum generated notes JSON bytes"
    )
    ai_grp.add_argument(
        "--quiet-ok",
        action="store_true",
        help="Emit minimal summary on success (full detail on failure)",
    )


def register_release_commands(
    subparsers: Any,
    common: argparse.ArgumentParser,
) -> None:
    """Register `mygit release` (alias `rel`) subcommands (REQ-036, REQ-037, REQ-040)."""
    p_rel = subparsers.add_parser(
        "release",
        aliases=["rel"],
        parents=[common],
        help="SemVer release planning, notes, and tagging (alias: rel)",
    )
    rel_sub = p_rel.add_subparsers(dest="release_action")
    _register_plan(rel_sub, common)
    _register_start(rel_sub, common)
    _register_notes(rel_sub, common)
    _register_tag(rel_sub, common)


def _handle_plan(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    rel = config.release
    data = plan_release(
        cwd,
        ReleasePlanOptions(
            release_type=str(args.release_type),
            step=int(args.step),
            no_fetch=bool(args.no_fetch),
            base_branches=rel.base_branches,
            remote=rel.remote,
            tag_prefix=rel.tag_prefix,
            timeout_sec=config.defaults.git_timeout_sec,
        ),
    )
    line = f"plan: {data['from_tag']} -> {data['new_tag']} ({data['new_branch']})"
    return CommandOutcome(
        command="release plan",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[line, *data.get("warnings", [])],
    )


def _handle_start(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    rel = config.release
    data = start_release(
        cwd,
        ReleaseStartOptions(
            release_type=str(args.release_type),
            step=int(args.step),
            worktree=bool(args.worktree),
            no_fetch=bool(args.no_fetch),
            dry_run=bool(args.dry_run),
            base_branches=rel.base_branches,
            remote=rel.remote,
            tag_prefix=rel.tag_prefix,
            timeout_sec=config.defaults.git_timeout_sec,
        ),
        config.safety,
    )
    line = f"{data['status']}: {data['new_branch']} ({data['new_tag']})"
    outcome = CommandOutcome(
        command="release start",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[line, *data.get("warnings", [])],
    )
    if bool(args.quiet_ok):
        summary = {
            "branch": data["new_branch"],
            "tag": data["new_tag"],
            "status": data["status"],
        }
        return apply_quiet_ok(outcome, summary, line)
    return outcome


def _handle_notes(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    data = collect_release_notes(
        cwd,
        ReleaseNotesOptions(
            from_ref=args.from_ref,
            to_ref=str(args.to_ref),
            max_bytes=int(args.max_bytes),
            tag_prefix=config.release.tag_prefix,
            include_markdown=bool(args.include_markdown),
            timeout_sec=config.defaults.git_timeout_sec,
        ),
    )
    markdown = render_notes_markdown(data["sections"]).strip()
    lines = markdown.splitlines() if markdown else ["No matching Conventional Commits."]
    return CommandOutcome(command="release notes", data=data, human_lines=lines)


def _tag_quiet_summary(data: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "tag": data["tag"],
        "signed": data["signed"],
        "status": data["status"],
    }
    if data.get("pushed"):
        summary["pushed"] = True
    return summary


def _handle_tag(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    rel = config.release
    data = create_release_tag(
        cwd,
        ReleaseTagOptions(
            no_edit=bool(args.no_edit),
            notes_file=args.notes_file,
            sign=bool(args.sign),
            push=bool(args.push),
            dry_run=bool(args.dry_run),
            no_fetch=bool(args.no_fetch),
            remote=rel.remote,
            tag_prefix=rel.tag_prefix,
            max_bytes=int(args.max_bytes),
            timeout_sec=config.defaults.git_timeout_sec,
        ),
        config.safety,
    )
    suffix = " & pushed" if data.get("pushed") else ""
    line = (
        f"{data['status']}{suffix}: {data['tag']} (from {data['base_tag'] or 'root'})"
    )
    outcome = CommandOutcome(
        command="release tag",
        exit_code=ExitCode(int(data["exit_code"])),
        data=data,
        human_lines=[line, *data.get("warnings", [])],
    )
    if bool(args.quiet_ok):
        return apply_quiet_ok(outcome, _tag_quiet_summary(data), line)
    return outcome


_RELEASE_DISPATCH = {
    "plan": _handle_plan,
    "start": _handle_start,
    "notes": _handle_notes,
    "tag": _handle_tag,
}


def handle_release(
    args: argparse.Namespace, config: AppConfig, cwd: Path
) -> CommandOutcome:
    """Dispatch `mygit release plan|start|notes|tag` (REQ-036, REQ-037)."""
    handler = _RELEASE_DISPATCH.get(str(args.release_action))
    if handler is None:
        raise ConfigError("Required release subcommand: plan | start | notes | tag.")
    return handler(args, config, cwd)


__all__ = ["handle_release", "register_release_commands"]
