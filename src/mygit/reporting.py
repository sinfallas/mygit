"""Formateo determinista JSON y salida humana con soporte NO_COLOR (REQ-014, REQ-015)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, TextIO

from mygit import SCHEMA_VERSION
from mygit.errors import ExitCode, MyGitError, redact_secrets

_ANSI_GREEN = "\033[1;92m"
_ANSI_RED = "\033[0;31m"
_ANSI_YELLOW = "\033[0;33m"
_ANSI_BLUE = "\033[1;94m"
_ANSI_RESET = "\033[0m"


@dataclass
class CommandOutcome:
    """Resultado unificado de cualquier subcomando de mygit."""

    command: str
    exit_code: ExitCode = ExitCode.OK
    data: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    human_lines: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Indica si el comando terminó sin errores."""
        return self.exit_code == ExitCode.OK


def use_color(stream: TextIO | None = None) -> bool:
    """Determina si emitir colores ANSI respetando NO_COLOR y TTY (REQ-014)."""
    if os.environ.get("NO_COLOR") is not None:
        return False
    target = stream or sys.stdout
    try:
        return bool(target.isatty())
    except ValueError:
        return False


def style(text: str, tone: str, *, color: bool) -> str:
    """Aplica color ANSI mínimo según tono si color está activo."""
    if not color:
        return text
    palette = {
        "ok": _ANSI_GREEN,
        "error": _ANSI_RED,
        "warn": _ANSI_YELLOW,
        "info": _ANSI_BLUE,
    }
    prefix = palette.get(tone, "")
    return f"{prefix}{text}{_ANSI_RESET}" if prefix else text


def build_json_payload(outcome: CommandOutcome) -> dict[str, Any]:
    """Construye el envelope JSON estable v1.0 (REQ-015)."""
    return {
        "schema_version": SCHEMA_VERSION,
        "command": outcome.command,
        "ok": outcome.ok,
        "exit_code": int(outcome.exit_code),
        "data": outcome.data,
        "errors": [redact_secrets(err) for err in outcome.errors],
        "hints": outcome.hints,
    }


def format_json_envelope(outcome: CommandOutcome) -> str:
    """Serializa el resultado en JSON determinista."""
    return json.dumps(build_json_payload(outcome), ensure_ascii=False, indent=2)


def outcome_from_error(command: str, error: MyGitError) -> CommandOutcome:
    """Convierte un MyGitError tipado en un CommandOutcome consistente."""
    hints = [error.hint] if error.hint else []
    return CommandOutcome(
        command=command,
        exit_code=error.code,
        data=error.details,
        errors=[redact_secrets(error.message)],
        hints=hints,
    )


def _write_human(outcome: CommandOutcome, out: TextIO, err_out: TextIO) -> None:
    color_out = use_color(out)
    color_err = use_color(err_out)
    for line in outcome.human_lines:
        out.write(f"{line}\n")
    for err in outcome.errors:
        msg = style(f"ERROR: {redact_secrets(err)}", "error", color=color_err)
        err_out.write(f"{msg}\n")
    for hint in outcome.hints:
        msg = style(f"Sugerencia: {hint}", "warn", color=color_out)
        out.write(f"{msg}\n")


def emit_outcome(
    outcome: CommandOutcome,
    *,
    as_json: bool,
    out: TextIO | None = None,
    err_out: TextIO | None = None,
) -> int:
    """Emite la salida en JSON o formato humano y devuelve el exit code."""
    stdout_stream = out or sys.stdout
    stderr_stream = err_out or sys.stderr
    if as_json:
        stdout_stream.write(f"{format_json_envelope(outcome)}\n")
    else:
        _write_human(outcome, stdout_stream, stderr_stream)
    return int(outcome.exit_code)
