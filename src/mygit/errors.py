"""Códigos de salida semánticos, excepciones tipadas y redacción de secretos."""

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
    re.compile(r"(?i)(authorization:\s*(?:bearer|token)\s+)\S+"),
    re.compile(r"(?i)(private-token:\s*)\S+"),
    re.compile(r"(https?://[^/\s:@]+:)[^/\s@]+(@)"),
)


class ExitCode(IntEnum):
    """Códigos de salida semánticos (REQ-015)."""

    OK = 0
    GENERIC_ERROR = 1
    USAGE_OR_CONFIG = 2
    LOCKED = 3
    AUTH_OR_NETWORK = 4
    PARTIAL_FAILURE = 5
    GUARDRAIL_BLOCKED = 6


EXIT_CODE_DESCRIPTIONS: dict[int, str] = {
    int(ExitCode.OK): "Éxito completo",
    int(ExitCode.GENERIC_ERROR): "Error genérico o inesperado",
    int(ExitCode.USAGE_OR_CONFIG): "Error de uso o configuración inválida",
    int(ExitCode.LOCKED): "Recurso bloqueado por otra instancia activa",
    int(ExitCode.AUTH_OR_NETWORK): "Error de autenticación, SSH, red o API",
    int(ExitCode.PARTIAL_FAILURE): "Fallo parcial en operación por lote",
    int(ExitCode.GUARDRAIL_BLOCKED): "Bloqueado por guardrail o falta de confirmación",
}


@dataclass(eq=False)
class MyGitError(Exception):
    """Error base estructurado con código de salida semántico."""

    message: str
    code: ExitCode = ExitCode.GENERIC_ERROR
    hint: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message


class ConfigError(MyGitError):
    """Error de configuración o parámetros inválidos."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message=message, code=ExitCode.USAGE_OR_CONFIG, hint=hint)


class LockError(MyGitError):
    """Error al adquirir bloqueo exclusivo de ejecución."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message=message, code=ExitCode.LOCKED, hint=hint)


class AuthNetworkError(MyGitError):
    """Error de credenciales, red, SSH o respuesta de API."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message=message, code=ExitCode.AUTH_OR_NETWORK, hint=hint)


class GuardrailError(MyGitError):
    """Error cuando un guardrail de seguridad bloquea la operación."""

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
    """Elimina tokens y credenciales conocidas de trazas y mensajes (REQ-002)."""
    sanitized = text
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            sanitized = sanitized.replace(secret, "***REDACTED***")
    for pattern in _SECRET_PATTERNS:
        sanitized = pattern.sub(_replace_match, sanitized)
    return sanitized
