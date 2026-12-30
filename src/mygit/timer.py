"""Non-root Linux systemd --user timer management for mygit mirror sync (REQ-035)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, ExitCode
from mygit.fs_safety import atomic_write_text, strip_sensitive_env
from mygit.safety import ensure_writable

SERVICE_UNIT_NAME = "mygit-mirror.service"
TIMER_UNIT_NAME = "mygit-mirror.timer"
SYSTEMCTL_TIMEOUT_SEC = 15
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

SystemctlRunner = Callable[[list[str]], tuple[bool, str]]


@dataclass(frozen=True)
class TimerInstallOptions:
    """Options for installing a systemd --user periodic mirror timer (REQ-035)."""

    on_calendar: str = "hourly"
    pipeline: str = ""
    unit_dir: Path | None = None
    dry_run: bool = False
    config_path: Path | None = None
    mygit_bin: str = ""


def default_systemd_user_dir() -> Path:
    """Resolve default non-root systemd user unit directory (REQ-035)."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "systemd" / "user"


def _resolve_unit_dir(unit_dir: Path | None) -> Path:
    return default_systemd_user_dir() if unit_dir is None else unit_dir.expanduser()


def _validate_unit_value(field_name: str, value: str) -> str:
    if _CONTROL_CHAR_RE.search(value):
        raise ConfigError(
            f"Invalid control character in systemd unit field '{field_name}'."
        )
    return value


def _resolve_mygit_bin(options: TimerInstallOptions) -> str:
    raw = _validate_unit_value("mygit_bin", options.mygit_bin).strip()
    candidate = raw or (shutil.which("mygit") or "")
    if not candidate or not Path(candidate).is_absolute():
        raise ConfigError(
            "Could not resolve an absolute path for the 'mygit' binary.",
            hint="Ensure 'mygit' is installed in PATH or pass an absolute mygit_bin.",
        )
    return candidate


def _escape_systemd_arg(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("%", "%%")
        .replace("$", "$$")
    )
    if any(ch in value for ch in (" ", "\t", '"', "'", "\\", ";")):
        return f'"{escaped}"'
    return escaped


def _build_exec_start(options: TimerInstallOptions) -> str:
    parts = [_resolve_mygit_bin(options), "mirror", "sync", "--quiet-ok"]
    if options.config_path is not None:
        raw_cfg = str(options.config_path.expanduser())
        parts.extend(["--config", _validate_unit_value("config_path", raw_cfg)])
    pipe = _validate_unit_value("pipeline", options.pipeline).strip()
    if pipe:
        if pipe.startswith("-"):
            raise ConfigError(f"Invalid timer pipeline name: '{pipe}'.")
        parts.extend(["--", pipe])
    return " ".join(_escape_systemd_arg(part) for part in parts)


def render_service_unit(options: TimerInstallOptions) -> str:
    """Render systemd --user oneshot service unit for mygit mirror sync (REQ-035)."""
    exec_start = _build_exec_start(options)
    return (
        "[Unit]\n"
        "Description=mygit periodic mirror synchronization\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={exec_start}\n"
    )


def render_timer_unit(options: TimerInstallOptions) -> str:
    """Render systemd --user timer unit for mygit mirror sync (REQ-035)."""
    schedule = _validate_unit_value("on_calendar", options.on_calendar).strip()
    if not schedule:
        raise ConfigError("Timer on_calendar schedule must be a non-empty string.")
    return (
        "[Unit]\n"
        "Description=Run mygit mirror sync periodically\n\n"
        "[Timer]\n"
        f"OnCalendar={schedule}\n"
        "Persistent=true\n"
        "RandomizedDelaySec=120\n"
        f"Unit={SERVICE_UNIT_NAME}\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def _default_systemctl(args: list[str]) -> tuple[bool, str]:
    systemctl_bin = shutil.which("systemctl") or "systemctl"
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603
            [systemctl_bin, "--user", *args],
            capture_output=True,
            text=True,
            timeout=SYSTEMCTL_TIMEOUT_SEC,
            env=strip_sensitive_env(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"systemctl timed out after {SYSTEMCTL_TIMEOUT_SEC}s"
    except OSError:
        return False, "systemctl not available"
    output = (completed.stdout or completed.stderr).strip()
    return completed.returncode == 0, output


def _run_systemctl(
    args: list[str], runner: SystemctlRunner | None = None
) -> tuple[bool, str]:
    if runner is not None:
        return runner(args)
    return _default_systemctl(args)


def _write_unit_file(path: Path, content: str) -> None:
    atomic_write_text(path, content, mode=0o644)


def _activate_timer(systemctl_runner: SystemctlRunner | None) -> tuple[bool, str]:
    reloaded, reload_msg = _run_systemctl(["daemon-reload"], systemctl_runner)
    if not reloaded:
        return False, reload_msg
    return _run_systemctl(["enable", "--now", TIMER_UNIT_NAME], systemctl_runner)


def timer_install(
    options: TimerInstallOptions,
    safety: SafetyConfig,
    *,
    systemctl_runner: SystemctlRunner | None = None,
) -> dict[str, Any]:
    """Install systemd --user timer and service units for mirror sync (REQ-035)."""
    if not options.dry_run:
        ensure_writable(safety, "timer install")
    udir = _resolve_unit_dir(options.unit_dir)
    service_text = render_service_unit(options)
    timer_text = render_timer_unit(options)
    if options.dry_run:
        return {
            "status": "would_install",
            "unit_dir": str(udir),
            "service_unit": service_text,
            "timer_unit": timer_text,
            "exit_code": int(ExitCode.OK),
        }
    udir.mkdir(parents=True, exist_ok=True)
    service_path, timer_path = udir / SERVICE_UNIT_NAME, udir / TIMER_UNIT_NAME
    _write_unit_file(service_path, service_text)
    _write_unit_file(timer_path, timer_text)
    enabled, detail = _activate_timer(systemctl_runner)
    code = ExitCode.OK if enabled else ExitCode.PARTIAL_FAILURE
    return {
        "status": "installed" if enabled else "installed_units_only",
        "unit_dir": str(udir),
        "service_path": str(service_path),
        "timer_path": str(timer_path),
        "systemctl_enabled": enabled,
        "systemctl_detail": detail,
        "exit_code": int(code),
    }


def _state_label(value: str) -> str:
    return value if value else "unknown"


def timer_status(
    unit_dir: Path | None = None,
    *,
    systemctl_runner: SystemctlRunner | None = None,
) -> dict[str, Any]:
    """Inspect installation and runtime state of the systemd user timer (REQ-035)."""
    udir = _resolve_unit_dir(unit_dir)
    service_exists = (udir / SERVICE_UNIT_NAME).is_file()
    timer_exists = (udir / TIMER_UNIT_NAME).is_file()
    enabled, enabled_state = _run_systemctl(
        ["is-enabled", TIMER_UNIT_NAME], systemctl_runner
    )
    active, active_state = _run_systemctl(
        ["is-active", TIMER_UNIT_NAME], systemctl_runner
    )
    return {
        "unit_dir": str(udir),
        "service_exists": service_exists,
        "timer_exists": timer_exists,
        "installed": service_exists and timer_exists,
        "enabled": enabled,
        "enabled_state": _state_label(enabled_state),
        "active": active,
        "active_state": _state_label(active_state),
        "exit_code": int(ExitCode.OK),
    }


def _remove_unit_files(udir: Path) -> list[str]:
    removed: list[str] = []
    for name in (TIMER_UNIT_NAME, SERVICE_UNIT_NAME):
        path = udir / name
        if path.exists():
            path.unlink()
            removed.append(str(path))
    return removed


def _absent_remove_result(udir: Path) -> dict[str, Any]:
    return {
        "status": "absent",
        "unit_dir": str(udir),
        "removed": [],
        "systemctl_disabled": False,
        "systemctl_reloaded": False,
        "systemctl_detail": "Timer unit files were not installed.",
        "exit_code": int(ExitCode.OK),
    }


def _has_installed_units(udir: Path) -> bool:
    return any((udir / name).exists() for name in (TIMER_UNIT_NAME, SERVICE_UNIT_NAME))


def timer_remove(
    safety: SafetyConfig,
    unit_dir: Path | None = None,
    *,
    systemctl_runner: SystemctlRunner | None = None,
) -> dict[str, Any]:
    """Disable and remove systemd --user timer and service units (REQ-035)."""
    ensure_writable(safety, "timer remove")
    udir = _resolve_unit_dir(unit_dir)
    if not _has_installed_units(udir):
        return _absent_remove_result(udir)
    disabled, disable_detail = _run_systemctl(
        ["disable", "--now", TIMER_UNIT_NAME], systemctl_runner
    )
    removed = _remove_unit_files(udir)
    reloaded, reload_detail = _run_systemctl(["daemon-reload"], systemctl_runner)
    code = ExitCode.OK if (disabled and reloaded) else ExitCode.PARTIAL_FAILURE
    return {
        "status": "removed",
        "unit_dir": str(udir),
        "removed": removed,
        "systemctl_disabled": disabled,
        "systemctl_reloaded": reloaded,
        "systemctl_detail": disable_detail or reload_detail,
        "exit_code": int(code),
    }


__all__ = [
    "SERVICE_UNIT_NAME",
    "TIMER_UNIT_NAME",
    "SystemctlRunner",
    "TimerInstallOptions",
    "default_systemd_user_dir",
    "render_service_unit",
    "render_timer_unit",
    "timer_install",
    "timer_remove",
    "timer_status",
]
