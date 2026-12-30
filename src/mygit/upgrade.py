"""Safe PyPI version checking and installer-aware self-upgrade (REQ-041)."""

from __future__ import annotations

import subprocess  # nosec B404
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import (
    AuthNetworkError,
    ConfigError,
    ExitCode,
    MyGitError,
    redact_secrets,
)
from mygit.fs_safety import strip_sensitive_env
from mygit.http_client import (
    HttpRequestSpec,
    HttpResponse,
    ensure_http_ok,
    http_json_request,
)
from mygit.release_semver import parse_semver
from mygit.safety import ensure_confirmed, ensure_writable
from mygit.version import __version__

PYPI_METADATA_URL = "https://pypi.org/pypi/mygit-cli/json"
PACKAGE_NAME = "mygit-cli"

HttpFetcher = Callable[[HttpRequestSpec], HttpResponse]
CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class InstallInfo:
    """Detected installation method and safe upgrade action."""

    method: str
    command: tuple[str, ...]
    manual_hint: str


@dataclass(frozen=True)
class UpgradeOptions:
    """Options for `mygit upgrade [--check] [--yes]` (REQ-041)."""

    check: bool = False
    yes: bool = False
    timeout_sec: int = 10
    pypi_url: str = PYPI_METADATA_URL


@dataclass(frozen=True)
class UpgradeRuntime:
    """Optional dependency hooks for deterministic testing."""

    http_get: HttpFetcher | None = None
    runner: CommandRunner | None = None
    interactive: bool | None = None
    install_info: InstallInfo | None = None


def _is_source_checkout(pkg_file: Path) -> bool:
    repo_root = pkg_file.resolve().parent.parent.parent
    return (repo_root / ".git").exists() and (repo_root / "pyproject.toml").is_file()


def _is_system_deb_path(pkg_file: Path) -> bool:
    raw = str(pkg_file.resolve())
    return "/usr/lib/python" in raw or "/usr/share/" in raw


def _detect_isolated_tool(prefix_str: str) -> InstallInfo | None:
    if "uv/tools/" in prefix_str or "uv\\tools\\" in prefix_str:
        return InstallInfo(
            method="uv-tool",
            command=("uv", "tool", "upgrade", PACKAGE_NAME),
            manual_hint=f"uv tool upgrade {PACKAGE_NAME}",
        )
    if "pipx/venvs/" in prefix_str or "pipx\\venvs\\" in prefix_str:
        return InstallInfo(
            method="pipx",
            command=("pipx", "upgrade", PACKAGE_NAME),
            manual_hint=f"pipx upgrade {PACKAGE_NAME}",
        )
    return None


def _detect_non_isolated(pkg_file: Path, python_bin: str) -> InstallInfo:
    if _is_system_deb_path(pkg_file):
        return InstallInfo(
            method="deb-apt",
            command=(),
            manual_hint="sudo apt update && sudo apt upgrade mygit",
        )
    if _is_source_checkout(pkg_file):
        return InstallInfo(method="source", command=(), manual_hint="git pull")
    return InstallInfo(
        method="pip",
        command=(python_bin, "-m", "pip", "install", "--upgrade", PACKAGE_NAME),
        manual_hint=f"{python_bin} -m pip install --upgrade {PACKAGE_NAME}",
    )


def detect_install_method(
    pkg_file: Path | None = None,
    prefix: Path | None = None,
    python_bin: str | None = None,
) -> InstallInfo:
    """Detect how mygit was installed to avoid mutating apt/source installs (REQ-041)."""
    resolved_pkg = pkg_file if pkg_file is not None else Path(__file__)
    resolved_prefix = str(prefix if prefix is not None else Path(sys.prefix))
    isolated = _detect_isolated_tool(resolved_prefix)
    if isolated is not None:
        return isolated
    exe = python_bin if python_bin is not None else sys.executable
    return _detect_non_isolated(resolved_pkg, exe)


def is_newer_version(current: str, latest: str) -> bool:
    """Return True when latest is a strictly higher SemVer than current."""
    cur_v = parse_semver(current.strip(), prefix="")
    lat_v = parse_semver(latest.strip(), prefix="")
    return cur_v is not None and lat_v is not None and lat_v > cur_v


def _extract_pypi_version(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    info = payload.get("info")
    if not isinstance(info, dict):
        return ""
    return str(info.get("version", "")).strip()


def fetch_latest_pypi_version(
    pypi_url: str = PYPI_METADATA_URL,
    timeout_sec: int = 10,
    http_get: HttpFetcher | None = None,
) -> str:
    """Query PyPI JSON metadata over HTTPS and return latest SemVer string (REQ-041)."""
    if not pypi_url.startswith("https://"):
        raise ConfigError("PyPI metadata URL must use https://.")
    requester = http_get if http_get is not None else http_json_request
    resp = requester(
        HttpRequestSpec(
            method="GET",
            url=pypi_url,
            headers={
                "Accept": "application/json",
                "User-Agent": f"mygit/{__version__}",
            },
            timeout_sec=timeout_sec,
        )
    )
    latest = _extract_pypi_version(ensure_http_ok(resp, provider_name="pypi"))
    if parse_semver(latest, prefix="") is None:
        raise AuthNetworkError(f"Unexpected version metadata from PyPI: '{latest}'.")
    return latest


def _default_run_command(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    env = strip_sensitive_env()
    env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    return subprocess.run(  # noqa: S603  # nosec B603
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )


def _format_cmd_failure(completed: subprocess.CompletedProcess[str]) -> str:
    detail = completed.stderr.strip() or completed.stdout.strip() or "unknown error"
    return (
        f"Upgrade failed (exit {completed.returncode}): {redact_secrets(detail)[:200]}"
    )


def _execute_upgrade_command(info: InstallInfo, runtime: UpgradeRuntime) -> None:
    runner = runtime.runner if runtime.runner is not None else _default_run_command
    try:
        completed = runner(list(info.command))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MyGitError(
            f"Upgrade command failed to run: {exc}",
            hint=f"Run manually: {info.manual_hint}",
        ) from exc
    if completed.returncode != 0:
        raise MyGitError(
            _format_cmd_failure(completed),
            hint=f"Run manually: {info.manual_hint}",
        )


def _upgrade_payload(
    latest: str, info: InstallInfo, status: str, *, update_available: bool
) -> dict[str, Any]:
    return {
        "current_version": __version__,
        "latest_version": latest,
        "update_available": update_available,
        "install_method": info.method,
        "upgrade_command": info.manual_hint,
        "status": status,
        "exit_code": int(ExitCode.OK),
    }


def _apply_upgrade(
    latest: str,
    info: InstallInfo,
    options: UpgradeOptions,
    runtime: UpgradeRuntime,
) -> dict[str, Any]:
    if not info.command:
        return _upgrade_payload(latest, info, "manual_required", update_available=True)
    ensure_confirmed(
        f"Upgrade mygit {__version__} -> {latest} via '{info.manual_hint}'?",
        yes=options.yes,
        interactive=runtime.interactive,
    )
    _execute_upgrade_command(info, runtime)
    return _upgrade_payload(latest, info, "upgraded", update_available=True)


def _check_result(latest: str, info: InstallInfo, *, newer: bool) -> dict[str, Any]:
    status = "update_available" if newer else "up_to_date"
    return _upgrade_payload(latest, info, status, update_available=newer)


def _resolve_upgrade_runtime(runtime: UpgradeRuntime | None) -> UpgradeRuntime:
    return runtime if runtime is not None else UpgradeRuntime()


def run_upgrade(
    options: UpgradeOptions,
    safety: SafetyConfig,
    runtime: UpgradeRuntime | None = None,
) -> dict[str, Any]:
    """Check for PyPI updates and optionally upgrade via detected installer (REQ-041)."""
    if not options.check:
        ensure_writable(safety, "upgrade")
    rt = _resolve_upgrade_runtime(runtime)
    info = rt.install_info or detect_install_method()
    latest = fetch_latest_pypi_version(
        pypi_url=options.pypi_url,
        timeout_sec=options.timeout_sec,
        http_get=rt.http_get,
    )
    newer = is_newer_version(__version__, latest)
    if options.check or not newer:
        return _check_result(latest, info, newer=newer)
    return _apply_upgrade(latest, info, options, rt)


__all__ = [
    "PACKAGE_NAME",
    "PYPI_METADATA_URL",
    "InstallInfo",
    "UpgradeOptions",
    "UpgradeRuntime",
    "detect_install_method",
    "fetch_latest_pypi_version",
    "is_newer_version",
    "run_upgrade",
]
