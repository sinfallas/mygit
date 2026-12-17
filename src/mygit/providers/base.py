"""Base provider contract, backoff HTTP(S) JSON client, and slug mapping (REQ-002, REQ-008, REQ-024)."""

from __future__ import annotations

import fnmatch
import http.client
import json
import re
import ssl
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, urlsplit

from mygit.config import MirrorPipelineConfig, ProviderConfig
from mygit.errors import AuthNetworkError, redact_secrets

TRANSIENT_HTTP_STATUSES = frozenset({429, 502, 503, 504})
MAX_HTTP_ATTEMPTS = 3
MAX_RETRY_DELAY_SEC = 10.0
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


@dataclass(frozen=True)
class HttpResponse:
    """Normalized HTTP response."""

    status: int
    headers: dict[str, str]
    body: str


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


@dataclass(frozen=True)
class HttpRequestSpec:
    """HTTP(S) request specification for REST connectors."""

    method: str
    url: str
    headers: Mapping[str, str]
    payload: Mapping[str, Any] | None = None
    timeout_sec: int = 30
    verify_tls: bool = True
    allow_insecure_http: bool = False
    secrets: tuple[str, ...] = ()


def _make_connection(
    parsed: SplitResult, spec: HttpRequestSpec
) -> http.client.HTTPConnection:
    host = parsed.hostname or ""
    if parsed.scheme == "https":
        ctx = (
            ssl.create_default_context()
            if spec.verify_tls
            else ssl._create_unverified_context()  # noqa: S323  # nosec B323
        )
        return http.client.HTTPSConnection(
            host, port=parsed.port, timeout=spec.timeout_sec, context=ctx
        )
    return http.client.HTTPConnection(host, port=parsed.port, timeout=spec.timeout_sec)


def _validate_request_url(spec: HttpRequestSpec) -> SplitResult:
    parsed = urlsplit(spec.url)
    allowed = ("https", "http") if spec.allow_insecure_http else ("https",)
    if parsed.scheme not in allowed or not parsed.hostname:
        raise AuthNetworkError(f"Disallowed or invalid API URL: {spec.url}")
    return parsed


def _encode_body_and_headers(
    spec: HttpRequestSpec,
) -> tuple[bytes | None, dict[str, str]]:
    req_headers = {"Accept": "application/json", **spec.headers}
    if spec.payload is None:
        return None, req_headers
    req_headers.setdefault("Content-Type", "application/json")
    return json.dumps(spec.payload).encode("utf-8"), req_headers


def _read_http_response(resp: http.client.HTTPResponse) -> HttpResponse:
    raw_body = resp.read().decode("utf-8", errors="replace")
    norm_headers = {k.lower(): v for k, v in resp.getheaders()}
    return HttpResponse(status=resp.status, headers=norm_headers, body=raw_body)


def _single_http_call(parsed: SplitResult, spec: HttpRequestSpec) -> HttpResponse:
    base_path = parsed.path if parsed.path else "/"
    path = f"{base_path}?{parsed.query}" if parsed.query else base_path
    body_bytes, req_headers = _encode_body_and_headers(spec)
    conn = _make_connection(parsed, spec)
    try:
        conn.request(spec.method, path, body=body_bytes, headers=req_headers)
        return _read_http_response(conn.getresponse())
    except (OSError, http.client.HTTPException) as exc:
        safe_msg = redact_secrets(str(exc), spec.secrets)
        raise AuthNetworkError(f"Network error calling API: {safe_msg}") from exc
    finally:
        conn.close()


def retry_delay_sec(headers: Mapping[str, str], attempt: int) -> float:
    """Compute bounded backoff honoring numeric Retry-After <= 10s (REQ-024)."""
    raw_retry = headers.get("retry-after", "").strip()
    if raw_retry:
        try:
            return min(max(0.0, float(raw_retry)), MAX_RETRY_DELAY_SEC)
        except ValueError:
            pass
    return float(min(0.5 * (2.0**attempt), MAX_RETRY_DELAY_SEC))


def http_json_request(
    spec: HttpRequestSpec,
    *,
    max_attempts: int = MAX_HTTP_ATTEMPTS,
    sleeper: Callable[[float], None] = time.sleep,
) -> HttpResponse:
    """Execute HTTP(S) request with bounded backoff on 429/502/503/504 (REQ-002, REQ-024)."""
    parsed = _validate_request_url(spec)
    attempts = max(1, max_attempts)
    last_response = _single_http_call(parsed, spec)
    for attempt in range(attempts - 1):
        if last_response.status not in TRANSIENT_HTTP_STATUSES:
            return last_response
        sleeper(retry_delay_sec(last_response.headers, attempt))
        last_response = _single_http_call(parsed, spec)
    return last_response


def ensure_http_ok(
    response: HttpResponse,
    *,
    provider_name: str,
    secrets: Sequence[str] = (),
    ok_statuses: tuple[int, ...] = (200,),
) -> Any:
    """Validate HTTP status code and decode JSON with secret redaction (REQ-008)."""
    if response.status not in ok_statuses:
        snippet = redact_secrets(response.body[:200].strip(), secrets)
        raise AuthNetworkError(
            f"Provider '{provider_name}' returned HTTP {response.status}: {snippet}"
        )
    if not response.body.strip():
        return {}
    try:
        return json.loads(response.body)
    except json.JSONDecodeError as exc:
        raise AuthNetworkError(
            f"Provider '{provider_name}' returned invalid JSON."
        ) from exc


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
