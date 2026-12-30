"""Base provider contract, backoff HTTP(S) JSON client, and slug mapping (REQ-002, REQ-008, REQ-024)."""

from __future__ import annotations

import fnmatch
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from mygit.config import MirrorPipelineConfig, ProviderConfig
from mygit.errors import AuthNetworkError
from mygit.http_client import (
    MAX_HTTP_ATTEMPTS,
    MAX_HTTP_RESPONSE_BYTES,
    MAX_PAGINATION_PAGES,
    MAX_RETRY_DELAY_SEC,
    TRANSIENT_HTTP_STATUSES,
    HttpRequestSpec,
    HttpResponse,
    ensure_http_ok,
    http_json_request,
    retry_delay_sec,
    validate_same_origin,
)

_GITLAB_SLUG_BAD_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class RepoInfo:
    """Normalized remote repository metadata."""

    name: str
    full_path: str
    ssh_url: str
    private: bool
    fork: bool = False
    archived: bool = False
    description: str = ""
    default_branch: str = ""
    empty: bool = False


class ProviderClient(ABC):
    """Common interface for Git forge connectors."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        self.config = config
        self.timeout_sec = timeout_sec

    @property
    def supports_api(self) -> bool:
        """Return True if the provider exposes a REST API."""
        return True

    @abstractmethod
    def check_auth(self) -> dict[str, Any]:
        """Verify API connectivity and authentication."""

    @abstractmethod
    def list_repos(self) -> list[RepoInfo]:
        """List repositories accessible under the configured namespace."""

    @abstractmethod
    def get_repo(self, name: str) -> RepoInfo | None:
        """Return repository metadata or None if not found."""

    @abstractmethod
    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Create a target repository preserving visibility."""


def _strip_gitlab_suffix(slug: str) -> str:
    lower = slug.lower()
    if lower.endswith(".git"):
        return slug[:-4]
    if lower.endswith(".atom"):
        return slug[:-5]
    return slug


def _normalize_gitlab_slug(source_name: str) -> str:
    cleaned = _GITLAB_SLUG_BAD_RE.sub("-", source_name)
    cleaned = _strip_gitlab_suffix(cleaned.strip("-."))
    cleaned = cleaned.strip("-.")
    return cleaned if cleaned else "repo"


def _normalize_bitbucket_target(source_name: str) -> str:
    cleaned = _GITLAB_SLUG_BAD_RE.sub("-", source_name.lower()).strip("-.")
    return cleaned if cleaned else "repo"


def normalize_target_slug(
    source_name: str,
    target_type: str,
    rename_map: Mapping[str, str] | None = None,
) -> str:
    """Resolve target repo slug using rename map and target forge rules (REQ-024, REQ-032)."""
    if rename_map and source_name in rename_map:
        return rename_map[source_name]
    if target_type == "gitlab":
        return _normalize_gitlab_slug(source_name)
    if target_type == "bitbucket":
        return _normalize_bitbucket_target(source_name)
    return source_name


def _matches_any_glob(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in patterns)


def _repo_allowed_by_flags(repo: RepoInfo, pipeline: MirrorPipelineConfig) -> bool:
    checks = (
        pipeline.include_private or not repo.private,
        pipeline.include_forks or not repo.fork,
        pipeline.include_archived or not repo.archived,
    )
    return all(checks)


def _repo_allowed_by_globs(repo: RepoInfo, pipeline: MirrorPipelineConfig) -> bool:
    included = not pipeline.include or _matches_any_glob(repo.name, pipeline.include)
    excluded = bool(pipeline.exclude) and _matches_any_glob(repo.name, pipeline.exclude)
    return included and not excluded


def _parse_bool_str(val: str, key: str) -> bool:
    low = val.strip().lower()
    if low in {"true", "1"}:
        return True
    if low in {"false", "0"}:
        return False
    raise AuthNetworkError(f"Invalid boolean value for '{key}' in API response.")


def parse_api_bool(raw: Mapping[str, Any], key: str, *, default: bool) -> bool:
    """Parse boolean API fields fail-closed without Python bool() coercion (SEC-12)."""
    val = raw.get(key)
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return _parse_bool_str(val, key)
    raise AuthNetworkError(f"Invalid boolean field '{key}' in API response.")


def require_api_dict(data: Any, provider_name: str) -> dict[str, Any]:
    """Validate that a forge API response decoded to a JSON object."""
    if not isinstance(data, dict):
        raise AuthNetworkError(
            f"Provider '{provider_name}' returned unexpected JSON object shape."
        )
    return data


def require_api_list(data: Any, provider_name: str) -> list[dict[str, Any]]:
    """Validate that a forge API list response decoded to a list of objects."""
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise AuthNetworkError(
            f"Provider '{provider_name}' returned unexpected JSON list shape."
        )
    return data


def require_repo_name(
    raw: Mapping[str, Any], provider_name: str, key: str = "name"
) -> str:
    """Validate that a repository JSON payload contains a non-empty string name."""
    val = raw.get(key)
    if not isinstance(val, str) or not val.strip():
        raise AuthNetworkError(
            f"Provider '{provider_name}' returned repository payload missing '{key}'."
        )
    return val


def filter_repos(
    repos: Sequence[RepoInfo], pipeline: MirrorPipelineConfig
) -> list[RepoInfo]:
    """Apply declarative pipeline filters to repository catalog (REQ-008)."""
    return [
        repo
        for repo in repos
        if _repo_allowed_by_flags(repo, pipeline)
        and _repo_allowed_by_globs(repo, pipeline)
    ]


__all__ = [
    "MAX_HTTP_ATTEMPTS",
    "MAX_HTTP_RESPONSE_BYTES",
    "MAX_PAGINATION_PAGES",
    "MAX_RETRY_DELAY_SEC",
    "TRANSIENT_HTTP_STATUSES",
    "HttpRequestSpec",
    "HttpResponse",
    "ProviderClient",
    "RepoInfo",
    "ensure_http_ok",
    "filter_repos",
    "http_json_request",
    "normalize_target_slug",
    "parse_api_bool",
    "require_api_dict",
    "require_api_list",
    "require_repo_name",
    "retry_delay_sec",
    "validate_same_origin",
]
