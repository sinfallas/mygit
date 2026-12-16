"""Wrapper seguro sobre Git con timeouts y soporte no-TTY (REQ-002, REQ-011, REQ-015)."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mygit.errors import AuthNetworkError, ExitCode, MyGitError, redact_secrets

MIRROR_REFSPECS: tuple[str, ...] = (
    "+refs/heads/*:refs/heads/*",
    "+refs/tags/*:refs/tags/*",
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
    """Opciones de ejecución para comandos Git."""

    cwd: Path | None = None
    timeout_sec: int = 300
    env_extra: Mapping[str, str] | None = None
    non_interactive: bool | None = None
    secrets_to_redact: tuple[str, ...] = ()


@dataclass(frozen=True)
class GitResult:
    """Resultado estructurado de una invocación a Git."""

    returncode: int
    stdout: str
    stderr: str
    duration_ms: int


def is_interactive() -> bool:
    """Indica si stdin es una terminal interactiva (REQ-015)."""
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


def build_git_env(options: GitRunOptions) -> dict[str, str]:
    """Construye el entorno de proceso para Git (no-TTY fail-fast, REQ-015)."""
    env = dict(os.environ)
    env.setdefault("LC_ALL", "C")
    non_tty = (
        options.non_interactive
        if options.non_interactive is not None
        else not is_interactive()
    )
    if non_tty:
        _apply_non_tty_env(env)
    if options.env_extra:
        env.update(options.env_extra)
    return env


def _resolve_binary(name: str) -> str:
    binary = shutil.which(name)
    if not binary:
        raise MyGitError(
            f"No se encontró el ejecutable requerido '{name}' en PATH.",
            code=ExitCode.GENERIC_ERROR,
            hint=f"Instala '{name}' y asegúrate de que esté disponible en PATH.",
        )
    return binary


def run_git(args: Sequence[str], options: GitRunOptions | None = None) -> GitResult:
    """Ejecuta un subcomando Git con argumentos en lista y redacta secretos en errores."""
    opts = options or GitRunOptions()
    git_bin = _resolve_binary("git")
    cmd = [git_bin, *args]
    env = build_git_env(opts)
    started = time.monotonic()
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603
            cmd,
            cwd=str(opts.cwd) if opts.cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=opts.timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AuthNetworkError(
            f"Tiempo agotado ({opts.timeout_sec}s) ejecutando git {args[0] if args else ''}.",
            hint="Verifica conectividad o incrementa defaults.git_timeout_sec.",
        ) from exc
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return GitResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=redact_secrets(completed.stderr, opts.secrets_to_redact),
        duration_ms=elapsed_ms,
    )


def classify_git_error(stderr: str) -> ExitCode:
    """Clasifica un error de Git como fallo de red/auth o error genérico."""
    lower = stderr.lower()
    if any(token in lower for token in _AUTH_ERROR_TOKENS):
        return ExitCode.AUTH_OR_NETWORK
    return ExitCode.GENERIC_ERROR


def run_git_checked(
    args: Sequence[str], options: GitRunOptions | None = None
) -> GitResult:
    """Ejecuta Git y lanza MyGitError tipado si el código de salida es != 0."""
    result = run_git(args, options)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "error desconocido"
        raise MyGitError(
            f"git {' '.join(args[:2])} falló: {detail}",
            code=classify_git_error(detail),
        )
    return result


def is_git_repo(path: Path) -> bool:
    """Verifica si una carpeta contiene un repositorio Git válido (REQ-004)."""
    if not path.is_dir():
        return False
    git_marker = path / ".git"
    if not git_marker.exists():
        return False
    res = run_git(["rev-parse", "--is-inside-work-tree"], GitRunOptions(cwd=path))
    return res.returncode == 0 and res.stdout.strip() == "true"


def list_remotes(repo: Path) -> dict[str, str]:
    """Devuelve un mapa {nombre_remoto: push_url} del repositorio local."""
    res = run_git_checked(["remote", "-v"], GitRunOptions(cwd=repo))
    remotes: dict[str, str] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(push)":
            remotes[parts[0]] = parts[1]
    return remotes


def parse_ls_remote_refs(output: str) -> dict[str, str]:
    """Extrae refs portables (heads y tags) ignorando refs internos y peeled ^{}."""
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
    """Consulta refs/heads/* y refs/tags/* de una URL remota vía git ls-remote."""
    res = run_git_checked(
        ["ls-remote", "--heads", "--tags", url],
        GitRunOptions(timeout_sec=timeout_sec),
    )
    return parse_ls_remote_refs(res.stdout)
