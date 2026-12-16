"""Secure API token resolution across env, 0600 file, and command (REQ-002, REQ-023)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess  # nosec B404
from pathlib import Path
from typing import TYPE_CHECKING

from mygit.errors import AuthNetworkError, ConfigError

if TYPE_CHECKING:
    from mygit.config import ProviderConfig

TOKEN_CMD_TIMEOUT_SEC = 10


def _read_token_file(path: Path) -> str:
    expanded = path.expanduser()
    if not expanded.is_file():
        raise AuthNetworkError(
            f"Configured token_file does not exist: {expanded}",
            hint="Create the token file with mode 0600 or update config.toml.",
        )
    mode = stat.S_IMODE(expanded.stat().st_mode)
    if mode & 0o077:
        raise ConfigError(
            f"Insecure permissions on token_file {expanded} ({oct(mode)}): expected 0600.",
            hint=f"Run: chmod 600 {expanded}",
        )
    token = expanded.read_text(encoding="utf-8").strip().splitlines()
    return token[0].strip() if token else ""


def _run_token_cmd(cmd: tuple[str, ...]) -> str:
    executable = shutil.which(cmd[0])
    if not executable:
        raise AuthNetworkError(
            f"token_cmd executable not found in PATH: {cmd[0]}",
            hint=f"Install '{cmd[0]}' or update token_cmd in config.toml.",
        )
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603
            [executable, *cmd[1:]],
            capture_output=True,
            text=True,
            timeout=TOKEN_CMD_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AuthNetworkError(f"token_cmd failed to execute: {exc}") from exc
    if completed.returncode != 0:
        raise AuthNetworkError(
            f"token_cmd exited with status {completed.returncode}.",
            hint="Verify your password manager or keyring session is unlocked.",
        )
    lines = completed.stdout.strip().splitlines()
    return lines[0].strip() if lines else ""


def _missing_token_error(provider: ProviderConfig) -> AuthNetworkError:
    sources: list[str] = []
    if provider.token_env:
        sources.append(f"env:{provider.token_env}")
    if provider.token_file is not None:
        sources.append(f"file:{provider.token_file}")
    if provider.token_cmd:
        sources.append(f"cmd:{provider.token_cmd[0]}")
    if not sources:
        return AuthNetworkError(
            f"Provider '{provider.name}' defines no token_env, token_file, or token_cmd.",
            hint="Configure token_env, token_file (0600), or token_cmd in config.toml.",
        )
    joined = ", ".join(sources)
    return AuthNetworkError(
        f"Missing authentication token for provider '{provider.name}' ({joined}).",
        hint="Export the token env var, populate the 0600 token_file, or check token_cmd.",
    )


def _from_env(provider: ProviderConfig) -> str:
    return os.environ.get(provider.token_env, "").strip() if provider.token_env else ""


def _from_file(provider: ProviderConfig) -> str:
    return _read_token_file(provider.token_file) if provider.token_file else ""


def _from_cmd(provider: ProviderConfig) -> str:
    return _run_token_cmd(provider.token_cmd) if provider.token_cmd else ""


_TOKEN_RESOLVERS = (_from_env, _from_file, _from_cmd)


def resolve_provider_token(provider: ProviderConfig) -> str:
    """Resolve token with precedence: token_env -> token_file (0600) -> token_cmd (REQ-023)."""
    for resolver in _TOKEN_RESOLVERS:
        token = resolver(provider)
        if token:
            return token
    raise _missing_token_error(provider)
