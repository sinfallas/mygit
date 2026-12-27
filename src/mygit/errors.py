"""Semantic exit codes, structured exceptions, and secret redaction."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gh[pousr]_[A-Za-z0-9_]{16,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"glpat-[A-Za-z0-9_-]{16,}"),
    re.compile(r"pypi-[A-Za-z0-9_-]{16,}"),
    re.compile(r"npm_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
    ),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(authorization:\s*(?:bearer|token|basic)\s+)\S+"),
    re.compile(r"(?i)(private-token:\s*)\S+"),
    re.compile(r"(https?://[^/\s:@]+:)[^/\s@]+(@)"),
)


class ExitCode(IntEnum):
    """Semantic exit codes for humans and AI agents (REQ-015)."""

    OK = 0
    GENERIC_ERROR = 1
    USAGE_OR_CONFIG = 2
    AUTH_OR_NETWORK = 4
    PARTIAL_FAILURE = 5
    GUARDRAIL_BLOCKED = 6


EXIT_CODE_DESCRIPTIONS: dict[int, str] = {
    int(ExitCode.OK): "Success",
    int(ExitCode.GENERIC_ERROR): "Generic or unexpected error",
    int(ExitCode.USAGE_OR_CONFIG): "Invalid usage or configuration error",
    int(ExitCode.AUTH_OR_NETWORK): "Authentication, SSH, network, or API error",
    int(ExitCode.PARTIAL_FAILURE): "Partial failure in batch operation",
    int(
        ExitCode.GUARDRAIL_BLOCKED
    ): "Blocked by safety guardrail or missing confirmation",
}


@dataclass(eq=False)
class MyGitError(Exception):
    """Structured base error carrying a semantic exit code."""

    message: str
    code: ExitCode = ExitCode.GENERIC_ERROR
    hint: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message


class ConfigError(MyGitError):
    """Invalid configuration or CLI arguments error."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message=message, code=ExitCode.USAGE_OR_CONFIG, hint=hint)


class AuthNetworkError(MyGitError):
    """Credentials, network, SSH, or API response error."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message=message, code=ExitCode.AUTH_OR_NETWORK, hint=hint)


class GuardrailError(MyGitError):
    """Safety guardrail or missing non-interactive confirmation error."""

    def __init__(
        self,
        message: str,
        hint: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            code=ExitCode.GUARDRAIL_BLOCKED,
            hint=hint,
            details=details or {},
        )


def _replace_match(match: re.Match[str]) -> str:
    if match.lastindex == 2:
        return f"{match.group(1)}***REDACTED***{match.group(2)}"
    if match.lastindex == 1:
        return f"{match.group(1)}***REDACTED***"
    return "***REDACTED***"


def redact_secrets(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Redact known token patterns and explicit secrets from text (REQ-002)."""
    sanitized = text
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            sanitized = sanitized.replace(secret, "***REDACTED***")
    for pattern in _SECRET_PATTERNS:
        sanitized = pattern.sub(_replace_match, sanitized)
    return sanitized


def _redact_mapping(
    mapping: dict[Any, Any], extra_secrets: Sequence[str]
) -> dict[Any, Any]:
    return {
        (redact_secrets(k, extra_secrets) if isinstance(k, str) else k): redact_value(
            v, extra_secrets
        )
        for k, v in mapping.items()
    }


def _redact_sequence(
    value: list[Any] | tuple[Any, ...], extra_secrets: Sequence[str]
) -> list[Any] | tuple[Any, ...]:
    items = [redact_value(item, extra_secrets) for item in value]
    return tuple(items) if isinstance(value, tuple) else items


def redact_value(value: Any, extra_secrets: Sequence[str] = ()) -> Any:
    """Recursively redact secrets inside strings, lists, tuples, and dicts."""
    if isinstance(value, str):
        return redact_secrets(value, extra_secrets)
    if isinstance(value, dict):
        return _redact_mapping(value, extra_secrets)
    if isinstance(value, (list, tuple)):
        return _redact_sequence(value, extra_secrets)
    return value
