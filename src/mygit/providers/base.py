"""Interfaz base de proveedores y cliente HTTP seguro stdlib (REQ-002, REQ-008)."""

from __future__ import annotations

import fnmatch
import http.client
import json
import ssl
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, urlsplit

from mygit.config import MirrorPipelineConfig, ProviderConfig
from mygit.errors import AuthNetworkError, redact_secrets


@dataclass(frozen=True)
class RepoInfo:
    """Metadatos normalizados de un repositorio remoto."""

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
    """Respuesta HTTP normalizada."""

    status: int
    headers: dict[str, str]
    body: str


class ProviderClient(ABC):
    """Contrato común para conectores de proveedores Git."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        self.config = config
        self.timeout_sec = timeout_sec

    @property
    def supports_api(self) -> bool:
        """Indica si el proveedor soporta operaciones REST API."""
        return True

    @abstractmethod
    def check_auth(self) -> dict[str, Any]:
        """Verifica conectividad y autenticación API."""

    @abstractmethod
    def list_repos(self) -> list[RepoInfo]:
        """Lista repositorios accesibles en el namespace del proveedor."""

    @abstractmethod
    def get_repo(self, name: str) -> RepoInfo | None:
        """Obtiene un repositorio por nombre o None si no existe."""

    @abstractmethod
    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Crea un repositorio en el destino respetando visibilidad."""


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


@dataclass(frozen=True)
class HttpRequestSpec:
    """Especificación de petición HTTP(S) para conectores REST."""

    method: str
    url: str
    headers: Mapping[str, str]
    payload: Mapping[str, Any] | None = None
    timeout_sec: int = 30
    verify_tls: bool = True
    allow_insecure_http: bool = False
    secrets: tuple[str, ...] = ()


def _validate_request_url(spec: HttpRequestSpec) -> SplitResult:
    parsed = urlsplit(spec.url)
    allowed = ("https", "http") if spec.allow_insecure_http else ("https",)
    if parsed.scheme not in allowed or not parsed.hostname:
        raise AuthNetworkError(f"URL de API no permitida o inválida: {spec.url}")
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


def http_json_request(spec: HttpRequestSpec) -> HttpResponse:
    """Ejecuta una petición HTTP/HTTPS con http.client (sin file://, REQ-002, REQ-008)."""
    parsed = _validate_request_url(spec)
    base_path = parsed.path if parsed.path else "/"
    path = f"{base_path}?{parsed.query}" if parsed.query else base_path
    body_bytes, req_headers = _encode_body_and_headers(spec)
    conn = _make_connection(parsed, spec)
    try:
        conn.request(spec.method, path, body=body_bytes, headers=req_headers)
        return _read_http_response(conn.getresponse())
    except (OSError, http.client.HTTPException) as exc:
        safe_msg = redact_secrets(str(exc), spec.secrets)
        raise AuthNetworkError(f"Error de red consultando API: {safe_msg}") from exc
    finally:
        conn.close()


def ensure_http_ok(
    response: HttpResponse,
    *,
    provider_name: str,
    secrets: Sequence[str] = (),
    ok_statuses: tuple[int, ...] = (200,),
) -> Any:
    """Valida código HTTP y parsea JSON redactando secretos (REQ-008)."""
    if response.status not in ok_statuses:
        snippet = redact_secrets(response.body[:200].strip(), secrets)
        raise AuthNetworkError(
            f"API '{provider_name}' respondió HTTP {response.status}: {snippet}"
        )
    if not response.body.strip():
        return {}
    try:
        return json.loads(response.body)
    except json.JSONDecodeError as exc:
        raise AuthNetworkError(
            f"API '{provider_name}' devolvió JSON inválido."
        ) from exc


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
    """Aplica filtros declarativos de un pipeline sobre el catálogo (REQ-008)."""
    return [
        repo
        for repo in repos
        if _repo_allowed_by_flags(repo, pipeline)
        and _repo_allowed_by_globs(repo, pipeline)
    ]
