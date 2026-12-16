"""Guardrails de seguridad para humanos y agentes de IA (REQ-015, REQ-017)."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path

from mygit.config import SafetyConfig
from mygit.errors import GuardrailError
from mygit.git_runner import GitRunOptions, is_interactive, run_git_checked

_CONTENT_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("token_github", re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}")),
    ("token_github_pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("token_gitlab", re.compile(r"glpat-[A-Za-z0-9_-]{16,}")),
    (
        "clave_privada_pem",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    ),
    ("clave_aws", re.compile(r"AKIA[0-9A-Z]{16}")),
)
_MAX_TEXT_SCAN_BYTES = 1024 * 1024


@dataclass(frozen=True)
class SafetyFinding:
    """Hallazgo de seguridad en árbol de trabajo (sin exponer valores secretos)."""

    path: str
    reason: str


def ensure_writable(safety: SafetyConfig, operation: str) -> None:
    """Bloquea operaciones mutadoras cuando read_only está activo (REQ-017)."""
    if safety.read_only:
        raise GuardrailError(
            f"Operación '{operation}' bloqueada: modo solo lectura activo.",
            hint="Desactiva MYGIT_READ_ONLY o safety.read_only en config.toml.",
            details={"operation": operation, "read_only": True},
        )


def ensure_confirmed(
    prompt: str, *, yes: bool, interactive: bool | None = None
) -> None:
    """Exige confirmación explícita y falla rápido sin TTY (REQ-015)."""
    if yes:
        return
    tty = interactive if interactive is not None else is_interactive()
    if not tty:
        raise GuardrailError(
            f"Confirmación requerida en modo no interactivo: {prompt}",
            hint="Vuelve a ejecutar pasando --yes para confirmar explícitamente.",
        )
    answer = input(f"{prompt} [s/N]: ").strip().lower()
    if answer not in {"s", "si", "sí", "y", "yes"}:
        raise GuardrailError("Operación cancelada por el usuario.")


def ensure_branch_not_protected(
    branch: str, safety: SafetyConfig, *, allow_protected: bool
) -> None:
    """Impide acciones destructivas sobre ramas protegidas (REQ-017)."""
    clean = branch.removeprefix("refs/heads/")
    if clean in safety.protected_branches and not allow_protected:
        raise GuardrailError(
            f"Rama protegida '{clean}' bloqueada por [safety].",
            hint="Usa --allow-protected si realmente deseas modificar esta rama.",
            details={"branch": clean},
        )


def _step_porcelain_entry(entry: str) -> tuple[str | None, int]:
    status_code = entry[:2]
    rel_path = entry[3:]
    step = 2 if ("R" in status_code or "C" in status_code) else 1
    kept = rel_path if ("D" not in status_code and rel_path) else None
    return kept, step


def _changed_paths(repo: Path) -> list[str]:
    res = run_git_checked(["status", "--porcelain=v1", "-z"], GitRunOptions(cwd=repo))
    entries = [item for item in res.stdout.split("\0") if item]
    paths: list[str] = []
    idx = 0
    while idx < len(entries):
        kept, step = _step_porcelain_entry(entries[idx])
        if kept is not None:
            paths.append(kept)
        idx += step
    return paths


def _matches_secret_glob(rel_path: str, globs: tuple[str, ...]) -> bool:
    name = Path(rel_path).name
    return any(
        fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(name, pat) for pat in globs
    )


def _scan_file_content(file_path: Path) -> str | None:
    try:
        raw = file_path.read_bytes()[:_MAX_TEXT_SCAN_BYTES]
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    text = raw.decode("utf-8", errors="ignore")
    for label, pattern in _CONTENT_SECRET_PATTERNS:
        if pattern.search(text):
            return label
    return None


def _secret_findings_for_file(
    full: Path, rel_path: str, safety: SafetyConfig
) -> list[SafetyFinding]:
    if not safety.block_secret_files:
        return []
    hits: list[SafetyFinding] = []
    if _matches_secret_glob(rel_path, safety.secret_path_globs):
        hits.append(SafetyFinding(path=rel_path, reason="secret_path_glob"))
    secret_hit = _scan_file_content(full)
    if secret_hit:
        hits.append(SafetyFinding(path=rel_path, reason=f"secret_pattern:{secret_hit}"))
    return hits


def _inspect_single_path(
    repo: Path, rel_path: str, safety: SafetyConfig
) -> list[SafetyFinding]:
    full = repo / rel_path
    if not full.is_file():
        return []
    findings = _secret_findings_for_file(full, rel_path, safety)
    max_bytes = safety.max_file_size_mb * 1024 * 1024
    if full.stat().st_size > max_bytes:
        findings.append(
            SafetyFinding(
                path=rel_path,
                reason=f"exceeds_max_file_size_mb({safety.max_file_size_mb})",
            )
        )
    return findings


def scan_working_tree(repo: Path, safety: SafetyConfig) -> list[SafetyFinding]:
    """Escanea archivos modificados o sin rastrear en busca de riesgos (REQ-017)."""
    findings: list[SafetyFinding] = []
    for rel_path in _changed_paths(repo):
        findings.extend(_inspect_single_path(repo, rel_path, safety))
    return findings


def enforce_pre_commit_safety(
    repo: Path, safety: SafetyConfig, *, allow_risky: bool
) -> None:
    """Detiene el commit si hay hallazgos de seguridad y falta --allow-risky."""
    if allow_risky:
        return
    findings = scan_working_tree(repo, safety)
    if findings:
        items = [{"path": f.path, "reason": f.reason} for f in findings]
        listed = ", ".join(f"{f.path} ({f.reason})" for f in findings)
        raise GuardrailError(
            f"Guardrail pre-commit bloqueado por archivos de riesgo: {listed}",
            hint="Elimina/ignora estos archivos o vuelve a ejecutar con --allow-risky.",
            details={"findings": items},
        )
