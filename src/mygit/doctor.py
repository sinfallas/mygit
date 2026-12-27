"""Secure config template initialization and environment doctor (REQ-013, REQ-038)."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mygit.config import (
    AppConfig,
    ProviderConfig,
    SafetyConfig,
    default_config_path,
    load_config,
)
from mygit.config_validation import validate_safe_identifier
from mygit.errors import ConfigError, ExitCode, MyGitError, redact_secrets
from mygit.fs_safety import (
    atomic_write_text,
    ensure_private_dir,
    strip_sensitive_env,
)
from mygit.git_runner import run_git
from mygit.providers import ProviderClient, create_provider_client
from mygit.safety import ensure_writable

_MAX_DOCTOR_PROBE_BUDGET_SEC = 60.0

DEFAULT_CONFIG_TEMPLATE = """# Declarative mygit v2 configuration (required permissions: 0600)
# Documentation: https://docs-11x.tecnoconsultores.net/mygit/guides/configuration/
[defaults]
workers = 4
git_timeout_sec = 300
http_timeout_sec = 30
# Optional persistent mirror cache directory (empty = isolated temp dir per run)
# cache_dir = "~/.cache/mygit/mirrors"

[safety]
read_only = false
protected_branches = ["main", "master", "production"]
max_file_size_mb = 10
block_secret_files = true
secret_path_globs = [".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519"]

[providers.github]
type = "github"
base_url = "https://api.github.com"
git_host = "github.com"
username = "your_username"
token_env = "MYGIT_GITHUB_TOKEN"
# Optional alternatives (precedence: token_env -> token_file -> token_cmd):
# token_file = "~/.config/mygit/tokens/github.token"
# token_cmd = ["pass", "show", "api/github"]

[providers.gitlab]
type = "gitlab"
base_url = "https://gitlab.com"
git_host = "gitlab.com"
namespace = "your_username"
token_env = "MYGIT_GITLAB_TOKEN"
# For self-hosted LAN/RFC1918 instances, opt in explicitly:
# allow_private_network = true

[[mirrors]]
name = "github-to-gitlab"
source = "github"
targets = ["gitlab"]
include_private = true
include_forks = false
include_archived = false
exclude = []
create_missing = true
force_push = false
prune = false
# Optional explicit target repo renames:
# rename = { "Legacy.Repo" = "legacy-repo" }
"""

_SSH_AUTH_SUCCESS_HINTS = (
    "successfully authenticated",
    "welcome to gitlab",
    "authenticated via ssh key",
    "logged in as ",
)

ClientFactory = Callable[[ProviderConfig, int], ProviderClient]


def _ensure_can_create_config(target: Path, *, force: bool) -> None:
    present = target.exists() or target.is_symlink()
    if present and not force:
        raise ConfigError(
            f"Configuration file already exists: {target}",
            hint="Pass --force to overwrite it.",
        )


def init_config_file(
    path: Path | None = None,
    *,
    force: bool = False,
    safety: SafetyConfig | None = None,
) -> dict[str, Any]:
    """Create config.toml template with strict 0600 permissions (REQ-013)."""
    if safety is not None:
        ensure_writable(safety, "init")
    target = (path or default_config_path()).expanduser()
    _ensure_can_create_config(target, force=force)
    ensure_private_dir(target.parent)
    atomic_write_text(target, DEFAULT_CONFIG_TEMPLATE, mode=0o600)
    return {"path": str(target), "mode": "0600", "status": "created"}


def _check_git() -> dict[str, Any]:
    try:
        res = run_git(["--version"])
    except MyGitError as exc:
        return {"component": "git", "status": "FAIL", "detail": exc.message}
    if res.returncode == 0:
        return {"component": "git", "status": "PASS", "detail": res.stdout.strip()}
    return {"component": "git", "status": "FAIL", "detail": res.stderr.strip()}


def _evaluate_ssh_agent_result(
    completed: subprocess.CompletedProcess[str],
) -> dict[str, Any]:
    lines = completed.stdout.strip().splitlines()
    if completed.returncode == 0 and lines:
        return {
            "component": "ssh-agent",
            "status": "PASS",
            "detail": f"{len(lines)} key(s) loaded in ssh-agent",
        }
    return {
        "component": "ssh-agent",
        "status": "SKIPPED",
        "detail": "No identities loaded or ssh-agent unavailable",
    }


def _check_ssh_agent() -> dict[str, Any]:
    """Read-only diagnostic check for SSH_AUTH_SOCK and loaded keys (REQ-038)."""
    sock = os.environ.get("SSH_AUTH_SOCK", "").strip()
    ssh_add_bin = shutil.which("ssh-add")
    if not sock or not ssh_add_bin:
        return {
            "component": "ssh-agent",
            "status": "SKIPPED",
            "detail": "SSH_AUTH_SOCK not set or ssh-add not found",
        }
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603
            [ssh_add_bin, "-l"],
            capture_output=True,
            text=True,
            timeout=5,
            env=strip_sensitive_env(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {
            "component": "ssh-agent",
            "status": "SKIPPED",
            "detail": "ssh-add -l timed out or could not execute",
        }
    return _evaluate_ssh_agent_result(completed)


def _matches_ssh_success(lower: str) -> bool:
    if any(h in lower for h in _SSH_AUTH_SUCCESS_HINTS):
        return True
    return any(line.startswith("hi ") for line in lower.splitlines())


def _evaluate_ssh_output(
    provider: ProviderConfig, completed: subprocess.CompletedProcess[str]
) -> dict[str, Any]:
    combined = redact_secrets(f"{completed.stdout}\n{completed.stderr}".strip())
    if completed.returncode == 0 or _matches_ssh_success(combined.lower()):
        return {
            "component": f"ssh:{provider.name}",
            "status": "PASS",
            "detail": "SSH OK",
        }
    return {
        "component": f"ssh:{provider.name}",
        "status": "FAIL",
        "detail": combined[:160] or f"exit {completed.returncode}",
    }


def probe_ssh(provider: ProviderConfig, timeout_sec: int = 10) -> dict[str, Any]:
    """Check SSH connectivity in non-interactive BatchMode=yes."""
    if provider.provider_type == "local":
        return {
            "component": f"ssh:{provider.name}",
            "status": "SKIPPED",
            "detail": "local bare provider uses filesystem path",
        }
    ssh_bin = shutil.which("ssh")
    if not ssh_bin:
        return {
            "component": f"ssh:{provider.name}",
            "status": "FAIL",
            "detail": "Executable 'ssh' not found in PATH.",
        }
    validate_safe_identifier(provider.ssh_user, "ssh_user", forbid_colon=True)
    validate_safe_identifier(provider.git_host, "git_host")
    cmd = [
        ssh_bin,
        "-T",
        "-p",
        str(provider.ssh_port),
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={timeout_sec}",
        "--",
        f"{provider.ssh_user}@{provider.git_host}",
    ]
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec + 5,
            env=strip_sensitive_env(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "component": f"ssh:{provider.name}",
            "status": "FAIL",
            "detail": redact_secrets(str(exc)),
        }
    return _evaluate_ssh_output(provider, completed)


def _check_provider_api(
    provider: ProviderConfig, timeout_sec: int, factory: ClientFactory
) -> dict[str, Any]:
    client = factory(provider, timeout_sec)
    if not client.supports_api:
        return {
            "component": f"api:{provider.name}",
            "status": "SKIPPED",
            "detail": f"{provider.provider_type} provider has no REST API",
        }
    try:
        info = client.check_auth()
        return {
            "component": f"api:{provider.name}",
            "status": "PASS",
            "detail": redact_secrets(str(info)),
        }
    except MyGitError as exc:
        return {
            "component": f"api:{provider.name}",
            "status": "FAIL",
            "detail": exc.message,
        }


def _check_providers(
    config: AppConfig,
    *,
    ssh_probe: Callable[[ProviderConfig], dict[str, Any]],
    factory: ClientFactory,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    deadline = time.monotonic() + _MAX_DOCTOR_PROBE_BUDGET_SEC
    for provider in config.providers.values():
        if time.monotonic() >= deadline:
            checks.append(
                {
                    "component": f"provider:{provider.name}",
                    "status": "SKIPPED",
                    "detail": "Global doctor probe timeout budget exhausted",
                }
            )
            continue
        checks.append(ssh_probe(provider))
        checks.append(
            _check_provider_api(provider, config.defaults.http_timeout_sec, factory)
        )
    return checks


def _check_config_section(
    target_cfg: Path,
    ssh_probe: Callable[[ProviderConfig], dict[str, Any]],
    factory: ClientFactory,
) -> list[dict[str, Any]]:
    if not target_cfg.exists() and not target_cfg.is_symlink():
        return [
            {
                "component": "config",
                "status": "SKIPPED",
                "detail": f"Missing {target_cfg} (run 'mygit init')",
            }
        ]
    try:
        config = load_config(target_cfg, require_exists=True)
    except MyGitError as exc:
        return [{"component": "config", "status": "FAIL", "detail": exc.message}]
    return [
        {"component": "config", "status": "PASS", "detail": str(target_cfg)},
        *_check_providers(config, ssh_probe=ssh_probe, factory=factory),
    ]


def run_doctor(
    config_path: Path | None = None,
    *,
    client_factory: ClientFactory = create_provider_client,
    ssh_probe: Callable[[ProviderConfig], dict[str, Any]] = probe_ssh,
) -> dict[str, Any]:
    """Run environment diagnostics across git, config, SSH, and APIs (REQ-013)."""
    target_cfg = (config_path or default_config_path()).expanduser()
    checks = [
        _check_git(),
        _check_ssh_agent(),
        *_check_config_section(target_cfg, ssh_probe, client_factory),
    ]
    failed = len([item for item in checks if item["status"] == "FAIL"])
    code = ExitCode.AUTH_OR_NETWORK if failed else ExitCode.OK
    return {"checks": checks, "failed": failed, "exit_code": int(code)}
