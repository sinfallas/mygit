"""Hardened stdlib HTTP(S) JSON client shared by providers, notifications, and upgrade."""

from __future__ import annotations

import http.client
import ipaddress
import json
import ssl
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import SplitResult, urlsplit, urlunsplit

from mygit.errors import AuthNetworkError, redact_secrets


class _ReadableHttpResponse(Protocol):
    status: int

    def read(self, amt: int | None = None) -> bytes: ...

    def getheaders(self) -> list[tuple[str, str]]: ...


TRANSIENT_HTTP_STATUSES = frozenset({429, 502, 503, 504})
MAX_HTTP_ATTEMPTS = 3
MAX_RETRY_DELAY_SEC = 10.0
MAX_HTTP_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_PAGINATION_PAGES = 200

_METADATA_HOSTNAMES = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)
_METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)


@dataclass(frozen=True)
class HttpResponse:
    """Normalized HTTP response."""

    status: int
    headers: dict[str, str]
    body: str


@dataclass(frozen=True)
class HttpRequestSpec:
    """HTTP(S) request specification for REST connectors and webhooks."""

    method: str
    url: str
    headers: Mapping[str, str]
    payload: Mapping[str, Any] | None = None
    timeout_sec: int = 30
    verify_tls: bool = True
    allow_insecure_http: bool = False
    secrets: tuple[str, ...] = ()
    max_response_bytes: int = MAX_HTTP_RESPONSE_BYTES


def _format_netloc(parsed: SplitResult, host: str) -> str:
    netloc = f"[{host}]" if ":" in host else host
    return f"{netloc}:{parsed.port}" if parsed.port is not None else netloc


def redact_url(url: str) -> str:
    """Strip userinfo and query/fragment values from a URL before logging or errors."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    host = parsed.hostname or ""
    if not host:
        return url.split("?", 1)[0].split("#", 1)[0]
    return urlunsplit(
        (parsed.scheme, _format_netloc(parsed, host), parsed.path, "", "")
    )


def _is_metadata_host(host: str) -> bool:
    clean = host.strip().lower().rstrip(".")
    if clean in _METADATA_HOSTNAMES:
        return True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    return any(addr in net for net in _METADATA_NETWORKS)


def _effective_port(parsed: SplitResult) -> int:
    if parsed.port is not None:
        return parsed.port
    return 443 if parsed.scheme == "https" else 80


def _origin_tuple(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    return (
        parsed.scheme.lower(),
        (parsed.hostname or "").lower(),
        _effective_port(parsed),
    )


def validate_same_origin(base_url: str, next_url: str, *, context: str = "API") -> str:
    """Ensure pagination URL matches the configured API origin before sending credentials."""
    target = _origin_tuple(next_url)
    if not target[0] or not target[1] or target != _origin_tuple(base_url):
        raise AuthNetworkError(
            f"Refusing cross-origin {context} pagination URL: {redact_url(next_url)}"
        )
    return next_url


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


def _parse_url_or_raise(url: str) -> SplitResult:
    try:
        return urlsplit(url)
    except ValueError as exc:
        raise AuthNetworkError(f"Invalid API URL: {redact_url(url)}") from exc


def _validate_request_url(spec: HttpRequestSpec) -> SplitResult:
    parsed = _parse_url_or_raise(spec.url)
    allowed = ("https", "http") if spec.allow_insecure_http else ("https",)
    if parsed.scheme not in allowed or not parsed.hostname:
        raise AuthNetworkError(f"Disallowed or invalid API URL: {redact_url(spec.url)}")
    if _is_metadata_host(parsed.hostname):
        raise AuthNetworkError(
            f"Blocked link-local metadata endpoint: {redact_url(spec.url)}"
        )
    return parsed


def _encode_body_and_headers(
    spec: HttpRequestSpec,
) -> tuple[bytes | None, dict[str, str]]:
    req_headers = {"Accept": "application/json", **spec.headers}
    if spec.payload is None:
        return None, req_headers
    req_headers.setdefault("Content-Type", "application/json")
    return json.dumps(spec.payload).encode("utf-8"), req_headers


def _read_http_response(
    resp: _ReadableHttpResponse, *, max_bytes: int = MAX_HTTP_RESPONSE_BYTES
) -> HttpResponse:
    limit = max(1, max_bytes)
    raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise AuthNetworkError(
            f"HTTP response exceeded maximum allowed size ({limit} bytes)."
        )
    raw_body = raw.decode("utf-8", errors="replace")
    norm_headers = {k.lower(): v for k, v in resp.getheaders()}
    return HttpResponse(status=resp.status, headers=norm_headers, body=raw_body)


def _single_http_call(parsed: SplitResult, spec: HttpRequestSpec) -> HttpResponse:
    base_path = parsed.path if parsed.path else "/"
    path = f"{base_path}?{parsed.query}" if parsed.query else base_path
    body_bytes, req_headers = _encode_body_and_headers(spec)
    conn = _make_connection(parsed, spec)
    try:
        conn.request(spec.method, path, body=body_bytes, headers=req_headers)
        return _read_http_response(
            conn.getresponse(), max_bytes=spec.max_response_bytes
        )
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


__all__ = [
    "MAX_HTTP_ATTEMPTS",
    "MAX_HTTP_RESPONSE_BYTES",
    "MAX_PAGINATION_PAGES",
    "MAX_RETRY_DELAY_SEC",
    "TRANSIENT_HTTP_STATUSES",
    "HttpRequestSpec",
    "HttpResponse",
    "ensure_http_ok",
    "http_json_request",
    "redact_url",
    "retry_delay_sec",
    "validate_same_origin",
]
