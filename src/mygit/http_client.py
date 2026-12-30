"""Hardened stdlib HTTP(S) JSON client shared by providers, notifications, and upgrade."""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol
from urllib.parse import SplitResult, urljoin, urlsplit, urlunsplit

from mygit.errors import AuthNetworkError, redact_secrets


class _ReadableHttpResponse(Protocol):
    status: int

    def read(self, amt: int | None = None) -> bytes: ...

    def getheaders(self) -> list[tuple[str, str]]: ...


TRANSIENT_HTTP_STATUSES = frozenset({429, 502, 503, 504})
_REDIRECT_STATUSES = frozenset({301, 302, 307, 308})
MAX_HTTP_ATTEMPTS = 3
MAX_HTTP_REDIRECTS = 3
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
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_IPV4_TRANSLATED = ipaddress.ip_network("::ffff:0:0:0/96")
_PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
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
    payload: Mapping[str, Any] | str | None = None
    timeout_sec: int = 30
    verify_tls: bool = True
    allow_insecure_http: bool = False
    allow_private_network: bool = False
    secrets: tuple[str, ...] = ()
    max_response_bytes: int = MAX_HTTP_RESPONSE_BYTES
    follow_redirects: bool = True


def _format_netloc(parsed: SplitResult, host: str) -> str:
    netloc = f"[{host}]" if ":" in host else host
    try:
        port = parsed.port
    except ValueError:
        return netloc
    return f"{netloc}:{port}" if port is not None else netloc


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


def _extract_embedded_ipv4(
    addr: ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | None:
    if addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    if addr in _NAT64_WELL_KNOWN or addr in _IPV4_TRANSLATED:
        return ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    return None


def _unwrap_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(addr, ipaddress.IPv6Address):
        embedded = _extract_embedded_ipv4(addr)
        if embedded is not None:
            return embedded
    return addr


def _is_metadata_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    unwrapped = _unwrap_ip(addr)
    return any(unwrapped in net for net in _METADATA_NETWORKS)


def _is_special_blocked_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    return (
        addr.is_multicast
        or (addr.is_reserved and not addr.is_loopback)
        or addr.is_unspecified
    )


def _is_always_blocked_ip(
    raw_addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    unwrapped: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    return (
        _is_metadata_ip(unwrapped)
        or _is_special_blocked_ip(raw_addr)
        or _is_special_blocked_ip(unwrapped)
    )


def _is_private_or_cgnat(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    return any(addr in net for net in _PRIVATE_NETWORKS)


def _is_permitted_non_global(
    unwrapped: ipaddress.IPv4Address | ipaddress.IPv6Address,
    allow_local_loopback: bool,
    allow_private_network: bool,
) -> bool:
    if unwrapped.is_loopback:
        return allow_local_loopback or allow_private_network
    return allow_private_network and _is_private_or_cgnat(unwrapped)


def _is_disallowed_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_local_loopback: bool,
    allow_private_network: bool = False,
) -> bool:
    unwrapped = _unwrap_ip(addr)
    if _is_always_blocked_ip(addr, unwrapped):
        return True
    if unwrapped.is_global:
        return False
    return not _is_permitted_non_global(
        unwrapped, allow_local_loopback, allow_private_network
    )


def _is_metadata_host(host: str) -> bool:
    clean = host.strip().lower().rstrip(".")
    if clean in _METADATA_HOSTNAMES:
        return True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    return _is_metadata_ip(addr)


def _safe_port(parsed: SplitResult) -> int | None:
    try:
        return parsed.port
    except ValueError as exc:
        raise AuthNetworkError(
            f"Invalid port in API URL: {redact_url(parsed.geturl())}"
        ) from exc


def _effective_port(parsed: SplitResult) -> int:
    port = _safe_port(parsed)
    if port is not None:
        return port
    return 443 if parsed.scheme == "https" else 80


def _origin_tuple(url: str) -> tuple[str, str, int]:
    parsed = _parse_url_or_raise(url)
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


def _lookup_host_infos(clean: str, port: int) -> list[Any]:
    try:
        infos = socket.getaddrinfo(clean, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise AuthNetworkError(
            f"DNS resolution failed for host '{clean}': {exc}"
        ) from exc
    if not infos:
        raise AuthNetworkError(f"No IP addresses resolved for host '{clean}'")
    return list(infos)


def _resolve_pinned_ip(
    host: str,
    port: int,
    *,
    allow_local_loopback: bool,
    allow_private_network: bool = False,
) -> str:
    clean = host.strip().lower().rstrip(".")
    if clean in _METADATA_HOSTNAMES:
        raise AuthNetworkError(f"Blocked link-local metadata endpoint: {clean}")
    resolved: list[str] = []
    for info in _lookup_host_infos(clean, port):
        raw_ip = str(info[4][0]).split("%", 1)[0]
        addr = ipaddress.ip_address(raw_ip)
        if _is_disallowed_ip(
            addr,
            allow_local_loopback=allow_local_loopback,
            allow_private_network=allow_private_network,
        ):
            raise AuthNetworkError(
                f"Blocked non-public resolved IP '{raw_ip}' for host '{clean}'"
            )
        resolved.append(raw_ip)
    return resolved[0]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection pinned to a pre-validated IP to prevent DNS rebinding."""

    pinned_ip: str = ""

    def connect(self) -> None:
        target = self.pinned_ip or self.host
        self.sock = socket.create_connection((target, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection pinned to a pre-validated IP while preserving TLS SNI."""

    pinned_ip: str = ""
    tls_context: ssl.SSLContext | None = None

    def connect(self) -> None:
        target = self.pinned_ip or self.host
        raw_sock = socket.create_connection((target, self.port), self.timeout)
        try:
            ctx = self.tls_context or ssl.create_default_context()
            self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)
        except BaseException:
            raw_sock.close()
            raise


def _make_connection(
    parsed: SplitResult, spec: HttpRequestSpec
) -> http.client.HTTPConnection:
    host = parsed.hostname or ""
    port = _effective_port(parsed)
    pinned_ip = _resolve_pinned_ip(
        host,
        port,
        allow_local_loopback=spec.allow_insecure_http,
        allow_private_network=spec.allow_private_network,
    )
    if parsed.scheme == "https":
        ctx = (
            ssl.create_default_context()
            if spec.verify_tls
            else ssl._create_unverified_context()  # noqa: S323  # nosec B323
        )
        conn_tls = _PinnedHTTPSConnection(
            host,
            port=parsed.port,
            timeout=spec.timeout_sec,
            context=ctx,
        )
        conn_tls.pinned_ip = pinned_ip
        conn_tls.tls_context = ctx
        return conn_tls
    conn_http = _PinnedHTTPConnection(
        host,
        port=parsed.port,
        timeout=spec.timeout_sec,
    )
    conn_http.pinned_ip = pinned_ip
    return conn_http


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
    _safe_port(parsed)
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
    if isinstance(spec.payload, str):
        req_headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        return spec.payload.encode("utf-8"), req_headers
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


def _should_follow_redirect(spec: HttpRequestSpec, resp: HttpResponse) -> bool:
    if not spec.follow_redirects or resp.status not in _REDIRECT_STATUSES:
        return False
    if not resp.headers.get("location", "").strip():
        return False
    return resp.status in {307, 308} or spec.method.upper() in {"GET", "HEAD"}


def _next_redirect_spec(
    origin_url: str, current: HttpRequestSpec, location: str
) -> HttpRequestSpec:
    target = urljoin(current.url, location.strip())
    validate_same_origin(origin_url, target, context="HTTP redirect")
    return replace(current, url=target)


def _call_with_redirects(parsed: SplitResult, spec: HttpRequestSpec) -> HttpResponse:
    current_spec = spec
    current_parsed = parsed
    for _ in range(MAX_HTTP_REDIRECTS + 1):
        resp = _single_http_call(current_parsed, current_spec)
        if not _should_follow_redirect(current_spec, resp):
            return resp
        current_spec = _next_redirect_spec(
            spec.url, current_spec, resp.headers["location"]
        )
        current_parsed = _validate_request_url(current_spec)
    raise AuthNetworkError(
        f"Exceeded maximum same-origin HTTP redirects ({MAX_HTTP_REDIRECTS}): "
        f"{redact_url(spec.url)}"
    )


def http_json_request(
    spec: HttpRequestSpec,
    *,
    max_attempts: int = MAX_HTTP_ATTEMPTS,
    sleeper: Callable[[float], None] = time.sleep,
) -> HttpResponse:
    """Execute HTTP(S) request with bounded backoff on 429/502/503/504 (REQ-002, REQ-024)."""
    parsed = _validate_request_url(spec)
    attempts = max(1, max_attempts)
    last_response = _call_with_redirects(parsed, spec)
    for attempt in range(attempts - 1):
        if last_response.status not in TRANSIENT_HTTP_STATUSES:
            return last_response
        sleeper(retry_delay_sec(last_response.headers, attempt))
        last_response = _call_with_redirects(parsed, spec)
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
        snippet = redact_secrets(response.body.strip(), secrets)[:200]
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
    "MAX_HTTP_REDIRECTS",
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
