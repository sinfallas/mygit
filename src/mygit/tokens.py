"""Secure API token resolution across env, 0600 file, and command (REQ-002, REQ-023)."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import TYPE_CHECKING

from mygit.errors import AuthNetworkError, ConfigError, redact_secrets
from mygit.fs_safety import read_regular_nofollow, strip_sensitive_env

if TYPE_CHECKING:
    from mygit.config import ProviderConfig

TOKEN_CMD_TIMEOUT_SEC = 10


def _read_token_file(path: Path) -> str:
    expanded = path.expanduser()
    try:
        content, _ = read_regular_nofollow(
            expanded, reject_mode_mask=0o077, mode_label="token_file"
        )
    except OSError as exc:
        raise AuthNetworkError(
            f"Configured token_file does not exist or is invalid: {expanded}",
            hint="Create a regular token file with mode 0600 or update config.toml.",
        ) from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"Configured token_file is not valid UTF-8: {expanded}",
            hint="Store a plain UTF-8 token in token_file with mode 0600.",
        ) from exc
    token = content.strip().splitlines()
    return token[0].strip() if token else ""


def _exec_token_subprocess(
    executable: str, cmd: tuple[str, ...]
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # noqa: S603  # nosec B603
            [executable, *cmd[1:]],
            capture_output=True,
            text=True,
            env=strip_sensitive_env(),
            timeout=TOKEN_CMD_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AuthNetworkError(
            f"token_cmd '{cmd[0]}' timed out after {TOKEN_CMD_TIMEOUT_SEC}s."
        ) from exc
    except OSError as exc:
        raise AuthNetworkError(
            f"token_cmd '{cmd[0]}' failed to execute: {exc}"
        ) from exc


def _run_token_cmd(cmd: tuple[str, ...]) -> str:
    executable = shutil.which(cmd[0])
    if not executable:
        raise AuthNetworkError(
            f"token_cmd executable not found in PATH: {cmd[0]}",
            hint=f"Install '{cmd[0]}' or update token_cmd in config.toml.",
        )
    completed = _exec_token_subprocess(executable, cmd)
    if completed.returncode != 0:
        detail = redact_secrets(completed.stderr.strip())[:160]
        suffix = f": {detail}" if detail else ""
        raise AuthNetworkError(
            f"token_cmd exited with status {completed.returncode}{suffix}.",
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
