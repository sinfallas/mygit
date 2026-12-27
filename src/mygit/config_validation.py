"""Strict configuration type validation and safe repository slug/path guards."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mygit.config_models import ProviderConfig
from mygit.errors import ConfigError

_RESERVED_SLUGS = frozenset({".", "..", ".git"})
_CTRL_OR_NUL_RE = re.compile(r"[\x00-\x1f\x7f]")
_BAD_SLUG_RE = re.compile(r"(^-|[/\\]|\.\.|[\x00-\x1f\x7f])")
_BAD_ID_RE = re.compile(r"(^-|[\s@\x00-\x1f\x7f])")


def as_strict_bool(field_name: str, value: Any, default: bool) -> bool:
    """Return boolean config value or reject non-bool types (prevents fail-open strings)."""
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{field_name} must be a boolean (true/false).")
    return value


def as_strict_int(field_name: str, value: Any, default: int) -> int:
    """Return integer config value rejecting strings, floats, and booleans."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field_name} must be an integer.")
    return value


def as_strict_str(field_name: str, value: Any, default: str = "") -> str:
    """Return stripped string config value rejecting non-string TOML types."""
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{field_name} must be a string.")
    return value.strip()


def validate_allowed_keys(
    section: str, raw: Mapping[str, Any], allowed: frozenset[str]
) -> None:
    """Reject unknown configuration keys fail-closed to prevent silent typos."""
    unknown = sorted(str(k) for k in raw if k not in allowed)
    if unknown:
        joined = ", ".join(unknown)
        raise ConfigError(
            f"Unknown configuration key(s) in {section}: {joined}.",
            hint="Remove or fix misspelled keys in config.toml.",
        )


def validate_repo_slug(slug: str, *, label: str = "repository name") -> str:
    """Validate a single repository name/slug against traversal and flag injection."""
    if not slug or slug in _RESERVED_SLUGS or _BAD_SLUG_RE.search(slug):
        raise ConfigError(f"Invalid {label}: '{slug}'.")
    return slug


def validate_repo_path(repo_path: str, *, label: str = "repository path") -> str:
    """Validate a slash-delimited repository path (e.g. GitLab subgroup/repo)."""
    if not repo_path or "\\" in repo_path or _CTRL_OR_NUL_RE.search(repo_path):
        raise ConfigError(f"Invalid {label}: '{repo_path}'.")
    for segment in repo_path.split("/"):
        validate_repo_slug(segment, label=label)
    return repo_path


def validate_safe_identifier(
    value: str, label: str, *, forbid_colon: bool = False
) -> None:
    """Reject leading '-', whitespace, '@', control chars, and optional ':'."""
    if _BAD_ID_RE.search(value) or (forbid_colon and ":" in value):
        raise ConfigError(f"Invalid {label}: '{value}'.")


def safe_repo_child_path(
    root: Path, slug: str, *, suffix: str = "", label: str = "repository name"
) -> Path:
    """Resolve root/<slug><suffix> safely ensuring containment within root."""
    clean = validate_repo_slug(slug, label=label)
    base = root.expanduser().resolve()
    candidate = (base / f"{clean}{suffix}").resolve()
    if not candidate.is_relative_to(base):
        raise ConfigError(f"Invalid {label}: '{slug}'.")
    return candidate


def _build_local_bare_path(local_path: Path, clean_slug: str) -> str:
    safe_repo_child_path(
        local_path, clean_slug, suffix=".git", label="local repository name"
    )
    return str(local_path.expanduser() / f"{clean_slug}.git")


def build_ssh_url(provider: ProviderConfig, repo_slug: str) -> str:
    """Build SSH or local bare repository URL for a provider (REQ-002, REQ-007, REQ-028)."""
    clean_slug = repo_slug.strip("/").removesuffix(".git")
    if provider.provider_type == "local" and provider.local_path is not None:
        return _build_local_bare_path(provider.local_path, clean_slug)
    validate_repo_path(clean_slug, label="repository slug")
    validate_safe_identifier(provider.ssh_user, "ssh_user", forbid_colon=True)
    validate_safe_identifier(provider.git_host, "git_host")
    namespace = provider.namespace.strip("/")
    validate_repo_path(namespace, label="provider namespace")
    full_path = f"{namespace}/{clean_slug}" if "/" not in clean_slug else clean_slug
    if provider.ssh_port != 22:
        return (
            f"ssh://{provider.ssh_user}@{provider.git_host}:{provider.ssh_port}"
            f"/{full_path}.git"
        )
    return f"{provider.ssh_user}@{provider.git_host}:{full_path}.git"


__all__ = [
    "as_strict_bool",
    "as_strict_int",
    "as_strict_str",
    "build_ssh_url",
    "safe_repo_child_path",
    "validate_allowed_keys",
    "validate_repo_path",
    "validate_repo_slug",
    "validate_safe_identifier",
]
