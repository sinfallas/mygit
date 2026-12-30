"""SemVer release branch planning, creation, and annotated tagging (REQ-036, REQ-037)."""

from __future__ import annotations

import os
import shlex
import stat
import subprocess  # nosec B404
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import DEFAULT_RELEASE_BASE_BRANCHES, SafetyConfig
from mygit.daily import WorktreeCreateOptions, create_worktree
from mygit.errors import ConfigError, ExitCode, GuardrailError, MyGitError
from mygit.fs_safety import strip_sensitive_env
from mygit.git_runner import (
    GitRunOptions,
    is_interactive,
    require_git_repo_root,
    run_git,
    run_git_checked,
)
from mygit.release_notes import (
    ReleaseNotesOptions,
    collect_release_notes,
    render_notes_markdown,
)
from mygit.release_semver import (
    SemVer,
    find_next_available_version,
    find_previous_semver_tag,
    format_semver,
    list_remote_semver_refs,
    list_reserved_versions,
    list_semver_tags,
    parse_release_branch,
    resolve_release_spec,
)
from mygit.safety import ensure_writable


@dataclass(frozen=True)
class ReleasePlanOptions:
    """Options for read-only SemVer release planning (REQ-036)."""

    release_type: str
    step: int = 1
    no_fetch: bool = False
    base_branches: tuple[str, ...] = DEFAULT_RELEASE_BASE_BRANCHES
    remote: str = "origin"
    tag_prefix: str = "v"
    timeout_sec: int = 300


@dataclass(frozen=True)
class ReleaseStartOptions:
    """Options for starting a SemVer release branch/worktree (REQ-036)."""

    release_type: str
    step: int = 1
    worktree: bool = False
    no_fetch: bool = False
    dry_run: bool = False
    base_branches: tuple[str, ...] = DEFAULT_RELEASE_BASE_BRANCHES
    remote: str = "origin"
    tag_prefix: str = "v"
    timeout_sec: int = 300


@dataclass(frozen=True)
class ReleaseTagOptions:
    """Options for creating an annotated or GPG-signed release tag (REQ-037, REQ-040)."""

    no_edit: bool = False
    notes_file: Path | None = None
    sign: bool = False
    push: bool = False
    dry_run: bool = False
    no_fetch: bool = False
    remote: str = "origin"
    tag_prefix: str = "v"
    max_bytes: int = 4096
    timeout_sec: int = 300


@dataclass(frozen=True)
class TagRuntime:
    """Optional runtime hooks for interactive editor invocation (REQ-037)."""

    editor_runner: Callable[[Path], None] | None = None
    interactive: bool | None = None


@dataclass(frozen=True)
class _ReleaseTarget:
    branch: str
    version: SemVer
    tag: str


def _require_clean_repo(repo: Path, *, timeout_sec: int = 300) -> Path:
    root = require_git_repo_root(repo, timeout_sec=timeout_sec)
    status = run_git_checked(
        ["status", "--porcelain=v1"], GitRunOptions(cwd=root, timeout_sec=timeout_sec)
    )
    if status.stdout.strip():
        raise ConfigError(
            "Working tree has uncommitted or untracked changes.",
            hint="Commit, stash, or discard local changes before running release commands.",
        )
    return root


def _current_branch(repo: Path, *, timeout_sec: int = 300) -> str:
    res = run_git(
        ["branch", "--show-current"], GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    )
    return res.stdout.strip()


def _has_remote(repo: Path, remote: str, *, timeout_sec: int = 300) -> bool:
    res = run_git(
        ["remote", "get-url", "--", remote],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    return res.returncode == 0


def _sync_remote_refs(
    repo: Path, remote: str, *, no_fetch: bool, timeout_sec: int = 300
) -> list[str]:
    if no_fetch or not _has_remote(repo, remote, timeout_sec=timeout_sec):
        return []
    opts = GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    prune_res = run_git(["fetch", "--quiet", "--prune", "--", remote], opts)
    tags_res = run_git(["fetch", "--quiet", "--tags", "--", remote], opts)
    if prune_res.returncode != 0 or tags_res.returncode != 0:
        return [f"Could not fetch from '{remote}'; using local refs."]
    return []


def _ancestor_warnings(
    repo: Path, from_tag: str | None, base_branch: str, *, timeout_sec: int = 300
) -> list[str]:
    if from_tag is None:
        return []
    res = run_git(
        ["merge-base", "--is-ancestor", from_tag, "HEAD"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    if res.returncode != 0:
        return [
            f"Latest tag {from_tag} is not an ancestor of {base_branch}; "
            "keeping forward numbering."
        ]
    return []


def _require_allowed_base(
    repo: Path, base_branches: tuple[str, ...], *, timeout_sec: int = 300
) -> str:
    branch = _current_branch(repo, timeout_sec=timeout_sec)
    if branch not in base_branches:
        label = branch if branch else "detached HEAD"
        allowed = ", ".join(base_branches)
        raise ConfigError(
            f"Current branch '{label}' is not an allowed release base.",
            hint=f"Switch to one of: {allowed} (or customize [release].base_branches).",
        )
    return branch


def _attach_optional_lists(
    payload: dict[str, Any], skipped: list[str], warnings: list[str]
) -> dict[str, Any]:
    if skipped:
        payload["skipped_reserved"] = skipped
    if warnings:
        payload["warnings"] = warnings
    return payload


def _probe_remote_refs(
    repo: Path, options: ReleasePlanOptions
) -> tuple[list[tuple[SemVer, str]], set[SemVer], list[str]]:
    if options.no_fetch or not _has_remote(
        repo, options.remote, timeout_sec=options.timeout_sec
    ):
        return [], set(), []
    return list_remote_semver_refs(
        repo,
        options.remote,
        options.tag_prefix,
        timeout_sec=options.timeout_sec,
    )


def _merge_latest_semver(
    local_tags: list[tuple[SemVer, str]],
    remote_tags: list[tuple[SemVer, str]],
) -> tuple[SemVer, str | None, bool]:
    local_names = {tag for _, tag in local_tags}
    merged = sorted({*local_tags, *remote_tags}, key=lambda item: item[0])
    if not merged:
        return (0, 0, 0), None, False
    ver, tag = merged[-1]
    return ver, tag, tag in local_names


def plan_release(repo: Path, options: ReleasePlanOptions) -> dict[str, Any]:
    """Compute collision-free next SemVer tag and branch name read-only (REQ-036)."""
    bump_kind, branch_prefix = resolve_release_spec(options.release_type)
    root = _require_clean_repo(repo, timeout_sec=options.timeout_sec)
    base_branch = _require_allowed_base(
        root, options.base_branches, timeout_sec=options.timeout_sec
    )
    remote_tags, remote_reserved, warnings = _probe_remote_refs(root, options)
    local_tags = list_semver_tags(
        root, options.tag_prefix, timeout_sec=options.timeout_sec
    )
    from_ver, from_tag, is_local_tag = _merge_latest_semver(local_tags, remote_tags)
    if is_local_tag:
        warnings.extend(
            _ancestor_warnings(
                root, from_tag, base_branch, timeout_sec=options.timeout_sec
            )
        )
    reserved = (
        list_reserved_versions(
            root, options.tag_prefix, timeout_sec=options.timeout_sec
        )
        | remote_reserved
    )
    next_ver, skipped = find_next_available_version(
        from_ver, bump_kind, options.step, reserved
    )
    new_tag = format_semver(next_ver, options.tag_prefix)
    base_display = (
        from_tag
        if from_tag is not None
        else format_semver((0, 0, 0), options.tag_prefix)
    )
    payload: dict[str, Any] = {
        "base_branch": base_branch,
        "release_type": options.release_type.strip().lower(),
        "bump_kind": bump_kind,
        "from_tag": base_display,
        "has_previous_tag": from_tag is not None,
        "new_tag": new_tag,
        "new_branch": f"{branch_prefix}/{new_tag}",
        "exit_code": int(ExitCode.OK),
    }
    skipped_tags = [format_semver(v, options.tag_prefix) for v in skipped]
    return _attach_optional_lists(payload, skipped_tags, warnings)


def _create_release_branch(
    repo: Path, plan: dict[str, Any], *, worktree: bool, timeout_sec: int = 300
) -> str:
    branch = str(plan["new_branch"])
    opts = GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    if worktree:
        created = create_worktree(
            repo, branch, WorktreeCreateOptions(timeout_sec=timeout_sec)
        )
        target_path = str(created["path"])
    else:
        run_git_checked(["checkout", "-b", branch], opts)
        target_path = str(repo.resolve())
    run_git_checked(
        [
            "config",
            "--",
            f"branch.{branch}.mygit-release-base",
            str(plan["base_branch"]),
        ],
        opts,
    )
    run_git_checked(
        [
            "config",
            "--",
            f"branch.{branch}.mygit-release-type",
            str(plan["release_type"]),
        ],
        opts,
    )
    return target_path


def start_release(
    repo: Path, options: ReleaseStartOptions, safety: SafetyConfig
) -> dict[str, Any]:
    """Create a SemVer release branch (or worktree) and persist metadata (REQ-036)."""
    if not options.dry_run:
        ensure_writable(safety, "release start")
    root = require_git_repo_root(repo, timeout_sec=options.timeout_sec)
    sync_warnings: list[str] = []
    if not options.dry_run:
        sync_warnings = _sync_remote_refs(
            root,
            options.remote,
            no_fetch=options.no_fetch,
            timeout_sec=options.timeout_sec,
        )
    plan = plan_release(
        root,
        ReleasePlanOptions(
            release_type=options.release_type,
            step=options.step,
            no_fetch=True if not options.dry_run else options.no_fetch,
            base_branches=options.base_branches,
            remote=options.remote,
            tag_prefix=options.tag_prefix,
            timeout_sec=options.timeout_sec,
        ),
    )
    if sync_warnings:
        plan["warnings"] = [*sync_warnings, *plan.get("warnings", [])]
    if options.dry_run:
        return {**plan, "worktree": options.worktree, "status": "would_start"}
    target_path = _create_release_branch(
        root, plan, worktree=options.worktree, timeout_sec=options.timeout_sec
    )
    return {
        **plan,
        "worktree": options.worktree,
        "path": target_path,
        "status": "started",
    }


def _git_config_get(repo: Path, key: str, *, timeout_sec: int = 300) -> str:
    res = run_git(
        ["config", "--get", key], GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    )
    return res.stdout.strip() if res.returncode == 0 else ""


def _build_default_tag_notes(
    repo: Path,
    target: _ReleaseTarget,
    base_tag: str | None,
    *,
    timeout_sec: int = 300,
) -> str:
    base_branch = _git_config_get(
        repo, f"branch.{target.branch}.mygit-release-base", timeout_sec=timeout_sec
    )
    rel_type = _git_config_get(
        repo, f"branch.{target.branch}.mygit-release-type", timeout_sec=timeout_sec
    )
    header = [f"Release {target.tag}", ""]
    if base_branch:
        header.append(f"Base branch: {base_branch}")
    if rel_type:
        header.append(f"Type: {rel_type}")
    header.append(f"From: {base_tag or 'root'}")
    return "\n".join(header)


_MAX_NOTES_FILE_BYTES = 1024 * 1024


def _open_notes_nofollow(target: Path) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
    try:
        fd = os.open(str(target), flags)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ConfigError(f"Notes file must be a regular file: '{target}'.")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read(_MAX_NOTES_FILE_BYTES + 1)
    except OSError as exc:
        raise ConfigError(f"Could not read notes file '{target}': {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)


def _read_notes_file(path: Path) -> str:
    target = path.expanduser()
    raw = _open_notes_nofollow(target)
    if len(raw) > _MAX_NOTES_FILE_BYTES:
        raise ConfigError(
            f"Notes file '{target}' exceeds {_MAX_NOTES_FILE_BYTES} bytes."
        )
    return raw.decode("utf-8", errors="replace")


def _compose_tag_notes(
    repo: Path, target: _ReleaseTarget, options: ReleaseTagOptions
) -> tuple[str | None, str]:
    tags = list_semver_tags(repo, options.tag_prefix, timeout_sec=options.timeout_sec)
    base_tag = find_previous_semver_tag(tags, target.version)
    if options.notes_file is not None:
        return base_tag, _read_notes_file(options.notes_file)
    notes_data = collect_release_notes(
        repo,
        ReleaseNotesOptions(
            from_ref=base_tag or "",
            to_ref="HEAD",
            max_bytes=options.max_bytes,
            tag_prefix=options.tag_prefix,
            timeout_sec=options.timeout_sec,
        ),
    )
    header = _build_default_tag_notes(
        repo, target, base_tag, timeout_sec=options.timeout_sec
    )
    markdown = render_notes_markdown(notes_data["sections"]).strip()
    body = f"{header}\n\n{markdown}\n" if markdown else f"{header}\n"
    return base_tag, body


def _parse_editor_command(raw_editor: str) -> list[str]:
    try:
        cmd = shlex.split(raw_editor.strip())
    except ValueError as exc:
        raise ConfigError(f"Malformed GIT_EDITOR command: {exc}") from exc
    if not cmd:
        raise ConfigError("GIT_EDITOR resolved to an empty command.")
    return cmd


def _invoke_git_editor(
    repo: Path, notes_path: Path, *, timeout_sec: int = 300
) -> None:
    editor_res = run_git_checked(
        ["var", "GIT_EDITOR"], GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    )
    cmd = _parse_editor_command(editor_res.stdout)
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603
            [*cmd, str(notes_path)],
            cwd=str(repo),
            env=strip_sensitive_env(),
            check=False,
        )
    except OSError as exc:
        raise MyGitError(f"Could not launch GIT_EDITOR '{cmd[0]}': {exc}") from exc
    if completed.returncode != 0:
        raise MyGitError(f"Editor exited with code {completed.returncode}.")


def _run_interactive_editor(
    repo: Path, notes_path: Path, runtime: TagRuntime, *, timeout_sec: int = 300
) -> None:
    tty = runtime.interactive if runtime.interactive is not None else is_interactive()
    if not tty:
        raise GuardrailError(
            "Interactive editor is blocked in non-TTY mode for 'release tag'.",
            hint="Pass --no-edit to use generated notes or --notes-file PATH.",
        )
    if runtime.editor_runner is not None:
        runtime.editor_runner(notes_path)
        return
    _invoke_git_editor(repo, notes_path, timeout_sec=timeout_sec)


def _apply_tag_with_runtime(
    repo: Path,
    target: _ReleaseTarget,
    spec: tuple[str, ReleaseTagOptions],
    runtime: TagRuntime,
) -> str:
    notes_text, options = spec
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix="mygit-release-", suffix=".txt", delete=False
    ) as handle:
        handle.write(notes_text)
        tmp_path = Path(handle.name)
    try:
        if not options.no_edit and options.notes_file is None:
            _run_interactive_editor(
                repo, tmp_path, runtime, timeout_sec=options.timeout_sec
            )
        final_notes = tmp_path.read_text(encoding="utf-8")
        if not final_notes.strip():
            raise ConfigError("Release notes are empty; tag was not created.")
        flag = "-s" if options.sign else "-a"
        run_git_checked(
            ["tag", flag, target.tag, "--cleanup=verbatim", "-F", str(tmp_path)],
            GitRunOptions(
                cwd=repo, timeout_sec=options.timeout_sec, allow_repo_hooks=True
            ),
        )
        return final_notes
    finally:
        tmp_path.unlink(missing_ok=True)


def _resolve_release_target(
    repo: Path, tag_prefix: str, *, timeout_sec: int = 300
) -> _ReleaseTarget:
    branch = _current_branch(repo, timeout_sec=timeout_sec)
    parsed = parse_release_branch(branch, tag_prefix)
    if parsed is None:
        label = branch if branch else "detached HEAD"
        raise ConfigError(
            f"Current branch '{label}' is not a release branch.",
            hint=f"Switch to a release|bugfix|hotfix/{tag_prefix}X.Y.Z branch.",
        )
    return _ReleaseTarget(branch=branch, version=parsed[1], tag=parsed[2])


def _ensure_tag_absent(repo: Path, tag: str, *, timeout_sec: int = 300) -> None:
    exists = run_git(
        ["show-ref", "--verify", "--quiet", "--", f"refs/tags/{tag}"],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    if exists.returncode == 0:
        raise ConfigError(f"Tag '{tag}' already exists.")


def _tag_payload(
    target: _ReleaseTarget,
    base_tag: str | None,
    notes: str,
    meta: tuple[bool, list[str], str],
) -> dict[str, Any]:
    signed, warnings, status = meta
    payload: dict[str, Any] = {
        "tag": target.tag,
        "base_tag": base_tag or "",
        "branch": target.branch,
        "signed": signed,
        "status": status,
        "exit_code": int(ExitCode.OK),
    }
    if status == "would_tag":
        payload["notes"] = notes
    else:
        payload["notes_bytes"] = len(notes.encode("utf-8"))
    if warnings:
        payload["warnings"] = warnings
    return payload


def _push_release_refs(
    repo: Path, remote: str, target: _ReleaseTarget, *, timeout_sec: int = 300
) -> None:
    opts = GitRunOptions(cwd=repo, timeout_sec=timeout_sec, allow_repo_hooks=True)
    run_git_checked(["push", "-u", "--", remote, target.branch], opts)
    run_git_checked(["push", "--", remote, target.tag], opts)


def _attach_push_state(
    payload: dict[str, Any], *, push: bool, dry_run: bool
) -> dict[str, Any]:
    if push:
        payload["pushed"] = not dry_run
    return payload


def _finalize_release_tag(
    repo: Path,
    target: _ReleaseTarget,
    spec: tuple[str, ReleaseTagOptions],
    runtime: TagRuntime | None,
) -> str:
    _notes, options = spec
    active_runtime = runtime if runtime is not None else TagRuntime()
    final_notes = _apply_tag_with_runtime(repo, target, spec, active_runtime)
    if options.push:
        _push_release_refs(
            repo, options.remote, target, timeout_sec=options.timeout_sec
        )
    return final_notes


def _probe_dry_run_tag_remote(
    repo: Path, target_tag: str, options: ReleaseTagOptions
) -> list[str]:
    if options.no_fetch or not _has_remote(
        repo, options.remote, timeout_sec=options.timeout_sec
    ):
        return []
    remote_tags, _, warnings = list_remote_semver_refs(
        repo,
        options.remote,
        options.tag_prefix,
        timeout_sec=options.timeout_sec,
    )
    if any(tag == target_tag for _, tag in remote_tags):
        raise ConfigError(
            f"Release tag '{target_tag}' already exists on remote '{options.remote}'.",
            hint="Start a new release branch with 'mygit release start'.",
        )
    return warnings


def _resolve_tag_sync_warnings(
    repo: Path, target_tag: str, options: ReleaseTagOptions
) -> list[str]:
    if options.dry_run:
        return _probe_dry_run_tag_remote(repo, target_tag, options)
    return _sync_remote_refs(
        repo,
        options.remote,
        no_fetch=options.no_fetch,
        timeout_sec=options.timeout_sec,
    )


def create_release_tag(
    repo: Path,
    options: ReleaseTagOptions,
    safety: SafetyConfig,
    runtime: TagRuntime | None = None,
) -> dict[str, Any]:
    """Create an annotated or GPG-signed release tag on a release branch (REQ-037, REQ-040)."""
    if not options.dry_run:
        ensure_writable(safety, "release tag")
    root = _require_clean_repo(repo, timeout_sec=options.timeout_sec)
    target = _resolve_release_target(
        root, options.tag_prefix, timeout_sec=options.timeout_sec
    )
    warnings = _resolve_tag_sync_warnings(root, target.tag, options)
    _ensure_tag_absent(root, target.tag, timeout_sec=options.timeout_sec)
    base_tag, notes = _compose_tag_notes(root, target, options)
    if options.dry_run:
        preview = _tag_payload(
            target, base_tag, notes, (options.sign, warnings, "would_tag")
        )
        return _attach_push_state(preview, push=options.push, dry_run=True)
    final_notes = _finalize_release_tag(root, target, (notes, options), runtime)
    result = _tag_payload(
        target, base_tag, final_notes, (options.sign, warnings, "tagged")
    )
    return _attach_push_state(result, push=options.push, dry_run=False)


__all__ = [
    "ReleasePlanOptions",
    "ReleaseStartOptions",
    "ReleaseTagOptions",
    "TagRuntime",
    "create_release_tag",
    "plan_release",
    "start_release",
]
