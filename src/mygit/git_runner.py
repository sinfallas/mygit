"""Safe Git subprocess runner with timeouts and non-TTY fail-fast (REQ-002, REQ-015)."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess  # nosec B404
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mygit.errors import (
    AuthNetworkError,
    ExitCode,
    GuardrailError,
    MyGitError,
    redact_secrets,
)
from mygit.fs_safety import strip_sensitive_env

_REMOTE_HELPER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*::")
_UNSAFE_GIT_URL_RE = re.compile(r"(^-|[\x00-\x1f\x7f])")

MIRROR_REFSPECS: tuple[str, ...] = (
    "+refs/heads/*:refs/heads/*",
    "+refs/tags/*:refs/tags/*",
)
SAFE_MIRROR_PUSH_REFSPECS: tuple[str, ...] = (
    "refs/heads/*:refs/heads/*",
    "refs/tags/*:refs/tags/*",
)
_DIVERGED_TOKENS = (
    "non-fast-forward",
    "fetch first",
    "updates were rejected",
    "already exists",
)
_SSH_BATCH_FLAGS = "-o BatchMode=yes -o ConnectTimeout=15"
_AUTH_ERROR_TOKENS = (
    "permission denied",
    "could not read from remote",
    "authentication failed",
    "host key verification failed",
    "could not resolve hostname",
    "connection timed out",
    "connection refused",
)


@dataclass(frozen=True)
class GitRunOptions:
    """Execution options for Git commands."""

    cwd: Path | None = None
    timeout_sec: int = 300
    env_extra: Mapping[str, str] | None = None
    non_interactive: bool | None = None
    secrets_to_redact: tuple[str, ...] = ()


@dataclass(frozen=True)
class GitResult:
    """Structured result of a Git invocation."""

    returncode: int
    stdout: str
    stderr: str
    duration_ms: int


def is_interactive() -> bool:
    """Return True if stdin is attached to an interactive TTY (REQ-015)."""
    try:
        return bool(sys.stdin.isatty())
    except ValueError:
        return False


def _apply_non_tty_env(env: dict[str, str]) -> None:
    env["GIT_TERMINAL_PROMPT"] = "0"
    existing_ssh = env.get("GIT_SSH_COMMAND", "").strip()
    if "BatchMode=yes" not in existing_ssh:
        base_ssh = existing_ssh or "ssh"
        env["GIT_SSH_COMMAND"] = f"{base_ssh} {_SSH_BATCH_FLAGS}"


def _is_unsafe_git_url(url: str, *, allow_file_scheme: bool) -> bool:
    if not url.strip():
        return True
    if _UNSAFE_GIT_URL_RE.search(url) or _REMOTE_HELPER_RE.match(url):
        return True
    return not allow_file_scheme and url.lower().startswith("file://")


def validate_git_url(url: str, *, allow_file_scheme: bool = False) -> str:
    """Reject flag injection, ext::/remote-helper syntax, and disallowed file:// URLs."""
    if _is_unsafe_git_url(url, allow_file_scheme=allow_file_scheme):
        raise GuardrailError(
            "Blocked unsafe Git remote URL or option prefix.",
            hint="Use https://, ssh://, git://, or SCP-style user@host:repo.git URLs.",
        )
    return url


def _inject_hardened_git_config(env: dict[str, str]) -> None:
    try:
        count = max(0, int(env.get("GIT_CONFIG_COUNT", "0")))
    except ValueError:
        count = 0
    hardened: list[tuple[str, str]] = [
        ("protocol.ext.allow", "never"),
        ("core.fsmonitor", "false"),
        ("core.hooksPath", "/dev/null"),
    ]
    if "GIT_SSH_COMMAND" in env:
        hardened.append(("core.sshCommand", env["GIT_SSH_COMMAND"]))
    for key, value in hardened:
        env[f"GIT_CONFIG_KEY_{count}"] = key
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)


def build_git_env(options: GitRunOptions) -> dict[str, str]:
    """Build process environment for Git (non-TTY fail-fast, REQ-015)."""
    env = strip_sensitive_env()
    env.setdefault("LC_ALL", "C")
    non_tty = (
        options.non_interactive
        if options.non_interactive is not None
        else not is_interactive()
    )
    if non_tty:
        _apply_non_tty_env(env)
    _inject_hardened_git_config(env)
    if options.env_extra:
        env.update(options.env_extra)
    return env


def _resolve_binary(name: str) -> str:
    binary = shutil.which(name)
    if not binary:
        raise MyGitError(
            f"Required executable '{name}' was not found in PATH.",
            code=ExitCode.GENERIC_ERROR,
            hint=f"Install '{name}' and ensure it is available in PATH.",
        )
    return binary


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    proc.communicate()


def run_git(args: Sequence[str], options: GitRunOptions | None = None) -> GitResult:
    """Execute a Git subcommand in its own session and redact stdout/stderr secrets."""
    opts = options or GitRunOptions()
    cmd = [_resolve_binary("git"), *args]
    env = build_git_env(opts)
    started = time.monotonic()
    with subprocess.Popen(  # noqa: S603  # nosec B603
        cmd,
        cwd=str(opts.cwd) if opts.cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=opts.timeout_sec)
        except subprocess.TimeoutExpired as exc:
            _terminate_process_group(proc)
            subcmd = args[0] if args else ""
            raise AuthNetworkError(
                f"Timed out ({opts.timeout_sec}s) running git {subcmd}.",
                hint="Check network connectivity or increase defaults.git_timeout_sec.",
            ) from exc
        returncode = proc.returncode
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return GitResult(
        returncode=returncode,
        stdout=redact_secrets(stdout, opts.secrets_to_redact),
        stderr=redact_secrets(stderr, opts.secrets_to_redact),
        duration_ms=elapsed_ms,
    )


def is_non_fast_forward_error(stderr: str) -> bool:
    """Return True if Git push stderr indicates non-fast-forward divergence (REQ-022)."""
    lower = stderr.lower()
    return any(token in lower for token in _DIVERGED_TOKENS)


def classify_git_error(stderr: str) -> ExitCode:
    """Classify Git failure stderr as auth/network vs generic error."""
    lower = stderr.lower()
    if any(token in lower for token in _AUTH_ERROR_TOKENS):
        return ExitCode.AUTH_OR_NETWORK
    return ExitCode.GENERIC_ERROR


def run_git_checked(
    args: Sequence[str], options: GitRunOptions | None = None
) -> GitResult:
    """Execute Git and raise typed MyGitError when exit status is non-zero."""
    result = run_git(args, options)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise MyGitError(
            f"git {' '.join(args[:2])} failed: {detail}",
            code=classify_git_error(detail),
        )
    return result


def is_git_repo(path: Path) -> bool:
    """Return True if directory is a valid Git working tree (REQ-004)."""
    if not path.is_dir():
        return False
    if not (path / ".git").exists():
        return False
    res = run_git(["rev-parse", "--is-inside-work-tree"], GitRunOptions(cwd=path))
    return res.returncode == 0 and res.stdout.strip() == "true"


def list_remotes(repo: Path) -> dict[str, str]:
    """Return {remote_name: push_url} for the local repository."""
    res = run_git_checked(["remote", "-v"], GitRunOptions(cwd=repo))
    remotes: dict[str, str] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(push)":
            remotes[parts[0]] = parts[1]
    return remotes


def parse_ls_remote_refs(output: str) -> dict[str, str]:
    """Parse portable refs (heads/tags) excluding internal refs and peeled ^{}."""
    refs: dict[str, str] = {}
    for line in output.splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        sha, ref = parts[0], parts[1]
        if ref.endswith("^{}"):
            continue
        if ref.startswith(("refs/heads/", "refs/tags/")):
            refs[ref] = sha
    return refs


def ls_remote_refs(url: str, timeout_sec: int = 60) -> dict[str, str]:
    """Query refs/heads/* and refs/tags/* from a remote URL via git ls-remote."""
    safe_url = validate_git_url(url)
    res = run_git_checked(
        ["ls-remote", "--heads", "--tags", "--", safe_url],
        GitRunOptions(timeout_sec=timeout_sec),
    )
    return parse_ls_remote_refs(res.stdout)
