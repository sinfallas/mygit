"""Minified JSON envelopes, --quiet-ok, and NO_COLOR human output (REQ-014, REQ-015, REQ-019)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, TextIO

from mygit.errors import ExitCode, MyGitError, redact_secrets, redact_value
from mygit.version import SCHEMA_VERSION

_ANSI_GREEN = "\033[1;92m"
_ANSI_RED = "\033[0;31m"
_ANSI_YELLOW = "\033[0;33m"
_ANSI_BLUE = "\033[1;94m"
_ANSI_RESET = "\033[0m"


@dataclass
class CommandOutcome:
    """Unified command outcome for JSON and human rendering."""

    command: str
    exit_code: ExitCode = ExitCode.OK
    data: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    human_lines: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Return True when the command succeeded."""
        return self.exit_code == ExitCode.OK


@dataclass(frozen=True)
class EmitOptions:
    """Output rendering preferences."""

    as_json: bool = False
    pretty: bool = False
    out: TextIO | None = None
    err_out: TextIO | None = None


def use_color(stream: TextIO | None = None) -> bool:
    """Determine whether ANSI color is allowed, respecting NO_COLOR (REQ-014)."""
    if os.environ.get("NO_COLOR") is not None:
        return False
    target = stream or sys.stdout
    try:
        return bool(target.isatty())
    except ValueError:
        return False


def style(text: str, tone: str, *, color: bool) -> str:
    """Apply ANSI styling when color is enabled."""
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


def _redact_list(items: list[str]) -> list[str]:
    return [redact_secrets(item) for item in items]


def _optional_envelope_fields(
    outcome: CommandOutcome, *, include_empty: bool
) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    redacted_errors = _redact_list(outcome.errors)
    if redacted_errors or include_empty:
        extra["errors"] = redacted_errors
    redacted_hints = _redact_list(outcome.hints)
    if redacted_hints or include_empty:
        extra["hints"] = redacted_hints
    return extra


def _compact_data(outcome: CommandOutcome, *, include_empty: bool) -> dict[str, Any]:
    redacted = redact_value(outcome.data)
    if include_empty or redacted.get("exit_code") != int(outcome.exit_code):
        return dict(redacted)
    compacted = dict(redacted)
    compacted.pop("exit_code", None)
    return compacted


def build_json_payload(
    outcome: CommandOutcome, *, include_empty: bool = False
) -> dict[str, Any]:
    """Build stable JSON envelope v1.0, omitting empty lists by default (REQ-015, REQ-019)."""
    return {
        "schema_version": SCHEMA_VERSION,
        "command": outcome.command,
        "ok": outcome.ok,
        "exit_code": int(outcome.exit_code),
        "data": _compact_data(outcome, include_empty=include_empty),
        **_optional_envelope_fields(outcome, include_empty=include_empty),
    }


def format_json_envelope(outcome: CommandOutcome, *, pretty: bool = False) -> str:
    """Serialize envelope minified by default for LLM token efficiency (REQ-019)."""
    payload = build_json_payload(outcome, include_empty=pretty)
    if pretty:
        return json.dumps(payload, ensure_ascii=False, indent=2)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def outcome_from_error(command: str, error: MyGitError) -> CommandOutcome:
    """Convert a typed MyGitError into a CommandOutcome."""
    hints = [error.hint] if error.hint else []
    return CommandOutcome(
        command=command,
        exit_code=error.code,
        data=error.details,
        errors=[redact_secrets(error.message)],
        hints=hints,
    )


def apply_quiet_ok(
    outcome: CommandOutcome, summary_data: dict[str, Any], summary_line: str
) -> CommandOutcome:
    """Pass-Quiet / Fail-Verbose filter: keep minimal summary on OK (REQ-019)."""
    if not outcome.ok:
        return outcome
    return CommandOutcome(
        command=outcome.command,
        exit_code=ExitCode.OK,
        data=summary_data,
        human_lines=[summary_line],
    )


def _write_human(outcome: CommandOutcome, out: TextIO, err_out: TextIO) -> None:
    color_out = use_color(out)
    color_err = use_color(err_out)
    for line in outcome.human_lines:
        out.write(f"{redact_secrets(line)}\n")
    for err in outcome.errors:
        msg = style(f"ERROR: {redact_secrets(err)}", "error", color=color_err)
        err_out.write(f"{msg}\n")
    for hint in outcome.hints:
        msg = style(f"Hint: {redact_secrets(hint)}", "warn", color=color_out)
        out.write(f"{msg}\n")


def emit_outcome(
    outcome: CommandOutcome,
    options: EmitOptions | None = None,
) -> int:
    """Write outcome as JSON or human text and return semantic exit code."""
    opts = options or EmitOptions()
    stdout_stream = opts.out or sys.stdout
    stderr_stream = opts.err_out or sys.stderr
    if opts.as_json:
        stdout_stream.write(f"{format_json_envelope(outcome, pretty=opts.pretty)}\n")
    else:
        _write_human(outcome, stdout_stream, stderr_stream)
    return int(outcome.exit_code)
