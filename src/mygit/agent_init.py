"""Idempotent AI agent integration snippet generator (REQ-033)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import SafetyConfig
from mygit.errors import ConfigError, ExitCode
from mygit.fs_safety import atomic_write_text, read_regular_nofollow
from mygit.safety import ensure_writable

AGENT_MARKER_START = "<!-- MYGIT_AGENT_START -->"
AGENT_MARKER_END = "<!-- MYGIT_AGENT_END -->"
VALID_AGENT_FORMATS = frozenset({"agents-md", "claude", "cursor"})

_FORMAT_HEADINGS: dict[str, str] = {
    "agents-md": "## mygit Agent Workflow (AGENTS.md)",
    "claude": "## mygit Workflow for Claude Code (CLAUDE.md)",
    "cursor": "## mygit Rules for Cursor (.cursorrules)",
}

_SNIPPET_BODY = (
    "Use `mygit` JSON commands to minimize token usage and stay safe:\n"
    "- Repo snapshot: `mygit context --recent 5 --with-diff-stat --json`\n"
    "- Compact diff stats: `mygit diff-summary --json` (or `--stat-only`)\n"
    "- Compact history: `mygit log-compact -n 10 --json`\n"
    "- Multi-repo status: `mygit status-all --only-dirty --json`\n"
    "- Parallel worktrees: `mygit wt create|list|clean --json`\n"
    "- SemVer releases: `mygit release plan|start|notes|tag --quiet-ok --json`\n"
    '- Staged commit & push: `mygit up "<msg>" --staged --quiet-ok --json`\n'
    "- Read-only subagents: export `MYGIT_READ_ONLY=1` to block all mutations.\n"
    "- Guardrails: never bypass safety flags (`--allow-risky`, "
    "`--allow-protected`, `--yes`, `--force`) without explicit user approval.\n"
    "- Docs / LLM index: https://docs-11x.tecnoconsultores.net/llms.txt"
)


@dataclass(frozen=True)
class AgentInitOptions:
    """Options for generating, checking, or writing an AI agent block (REQ-033)."""

    fmt: str = "agents-md"
    write_path: Path | None = None
    check: bool = False


def build_agent_snippet(fmt: str = "agents-md") -> str:
    """Build a compact, marker-wrapped AI agent integration block (REQ-033)."""
    if fmt not in VALID_AGENT_FORMATS:
        valid = ", ".join(sorted(VALID_AGENT_FORMATS))
        raise ConfigError(
            f"Invalid agent-init format '{fmt}'.",
            hint=f"Valid formats: {valid}.",
        )
    heading = _FORMAT_HEADINGS[fmt]
    return f"{AGENT_MARKER_START}\n{heading}\n\n{_SNIPPET_BODY}\n{AGENT_MARKER_END}"


def _marker_span(text: str) -> tuple[int, int] | None:
    start = text.find(AGENT_MARKER_START)
    if start < 0:
        return None
    end = text.find(AGENT_MARKER_END, start + len(AGENT_MARKER_START))
    if end < 0:
        raise ConfigError(
            "Malformed agent-init block: found start marker without matching end marker.",
            hint=f"Restore or remove '{AGENT_MARKER_START}' before running agent-init --write.",
        )
    return start, end + len(AGENT_MARKER_END)


def _check_file(path: Path, fmt: str) -> dict[str, Any]:
    present = False
    try:
        raw, _ = read_regular_nofollow(path)
        present = _marker_span(raw) is not None
    except (OSError, UnicodeDecodeError, ConfigError):
        present = False
    exit_code = int(ExitCode.OK) if present else int(ExitCode.PARTIAL_FAILURE)
    return {
        "format": fmt,
        "path": str(path),
        "present": present,
        "exit_code": exit_code,
    }


def _merge_snippet(existing: str, snippet: str) -> tuple[str, str]:
    span = _marker_span(existing)
    if span is None:
        base = existing.rstrip("\n")
        merged = f"{base}\n\n{snippet}\n" if base else f"{snippet}\n"
        return merged, "appended"
    start, end = span
    updated = existing[:start] + snippet + existing[end:]
    if updated == existing:
        return existing, "unchanged"
    return updated, "updated"


def _write_snippet_file(path: Path, snippet: str) -> str:
    if not path.exists() and not path.is_symlink():
        atomic_write_text(path, f"{snippet}\n", mode=0o644)
        return "created"
    try:
        existing, mode = read_regular_nofollow(path)
    except OSError as exc:
        raise ConfigError(
            f"Refusing to write agent snippet to non-regular or symlink path: {path}"
        ) from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"Refusing to write agent snippet to non-UTF-8 file: {path}"
        ) from exc
    merged, status = _merge_snippet(existing, snippet)
    if status != "unchanged":
        atomic_write_text(path, merged, mode=mode)
    return status


def run_agent_init(options: AgentInitOptions, safety: SafetyConfig) -> dict[str, Any]:
    """Generate, check, or idempotently write an AI agent snippet (REQ-033)."""
    snippet = build_agent_snippet(options.fmt)
    bytes_len = len(snippet.encode("utf-8"))
    target = options.write_path.expanduser() if options.write_path is not None else None
    if options.check:
        if target is None:
            raise ConfigError("Pass --write PATH with --check.")
        return _check_file(target, options.fmt)
    if target is not None:
        ensure_writable(safety, "agent-init --write")
        status = _write_snippet_file(target, snippet)
        return {
            "format": options.fmt,
            "path": str(target),
            "status": status,
            "bytes": bytes_len,
            "exit_code": int(ExitCode.OK),
        }
    return {
        "format": options.fmt,
        "snippet": snippet,
        "bytes": bytes_len,
        "exit_code": int(ExitCode.OK),
    }


__all__ = [
    "AGENT_MARKER_END",
    "AGENT_MARKER_START",
    "VALID_AGENT_FORMATS",
    "AgentInitOptions",
    "build_agent_snippet",
    "run_agent_init",
]
