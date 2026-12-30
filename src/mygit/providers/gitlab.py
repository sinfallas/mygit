"""GitLab.com and self-hosted GitLab REST v4 connector (REQ-008, REQ-010)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from mygit.config import ProviderConfig, build_ssh_url, resolve_token
from mygit.errors import AuthNetworkError
from mygit.http_client import (
    MAX_PAGINATION_PAGES,
    HttpRequestSpec,
    HttpResponse,
    ensure_http_ok,
    http_json_request,
)
from mygit.providers.base import (
    ProviderClient,
    RepoInfo,
    parse_api_bool,
    require_api_dict,
    require_api_list,
    require_repo_name,
)
from mygit.version import __version__

_DEFAULT_GL_BASE = "https://gitlab.com"


def _is_ascii_digits(value: Any) -> bool:
    return isinstance(value, str) and value.isascii() and value.isdigit()


def _parse_namespace_id(raw_id: Any, provider_name: str) -> int:
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        return raw_id
    if _is_ascii_digits(raw_id):
        return int(raw_id)
    raise AuthNetworkError(
        f"Provider '{provider_name}' returned invalid namespace id."
    )


def _normalize_gitlab_api(base_url: str) -> str:
    clean = (base_url or _DEFAULT_GL_BASE).rstrip("/")
    return clean if clean.endswith("/api/v4") else f"{clean}/api/v4"


class GitLabProvider(ProviderClient):
    """GitLab REST v4 client compatible with GitLab.com and self-hosted instances."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        super().__init__(config, timeout_sec)
        self._api_base = _normalize_gitlab_api(config.base_url)

    def _raw_request(
        self, method: str, url: str, payload: dict[str, Any] | None = None
    ) -> tuple[HttpResponse, str]:
        token = resolve_token(self.config)
        resp = http_json_request(
            HttpRequestSpec(
                method=method,
                url=url,
                headers={"PRIVATE-TOKEN": token, "User-Agent": f"mygit/{__version__}"},
                payload=payload,
                timeout_sec=self.timeout_sec,
                verify_tls=self.config.verify_tls,
                allow_insecure_http=self.config.allow_insecure_http,
                allow_private_network=self.config.allow_private_network,
                secrets=(token,),
            )
        )
        return resp, token

    def _str_field(self, raw: dict[str, Any], key: str, fallback: str = "") -> str:
        val = raw.get(key)
        return str(val) if val else fallback

    def _to_repo_info(self, raw: dict[str, Any]) -> RepoInfo:
        path_slug = self._str_field(raw, "path") or require_repo_name(
            raw, self.config.name
        )
        default_full = f"{self.config.namespace}/{path_slug}"
        full_path = self._str_field(raw, "path_with_namespace", default_full)
        ssh_url = self._str_field(raw, "ssh_url_to_repo") or build_ssh_url(
            self.config, full_path
        )
        visibility = str(raw.get("visibility", "private")).lower()
        return RepoInfo(
            name=path_slug,
            full_path=full_path,
            ssh_url=ssh_url,
            private=visibility != "public",
            fork=raw.get("forked_from_project") is not None,
            archived=parse_api_bool(raw, "archived", default=False),
            description=self._str_field(raw, "description"),
            default_branch=self._str_field(raw, "default_branch"),
            empty=parse_api_bool(raw, "empty_repo", default=False),
        )

    def check_auth(self) -> dict[str, Any]:
        """Verify token by querying GET /user."""
        resp, token = self._raw_request("GET", f"{self._api_base}/user")
        data = require_api_dict(
            ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,)),
            self.config.name,
        )
        return {"username": str(data.get("username", "")), "provider": self.config.name}

    def _next_gitlab_page(self, headers: dict[str, str], current_page: int) -> str:
        raw_next = headers.get("x-next-page", "").strip()
        if not raw_next:
            return ""
        if not _is_ascii_digits(raw_next) or int(raw_next) <= current_page:
            raise AuthNetworkError(
                f"Provider '{self.config.name}' returned invalid X-Next-Page header."
            )
        return raw_next

    def _collect_paginated(self, base_endpoint: str) -> list[RepoInfo]:
        repos: list[RepoInfo] = []
        page = "1"
        pages = 0
        while page:
            pages += 1
            if pages > MAX_PAGINATION_PAGES:
                raise AuthNetworkError(
                    f"Provider '{self.config.name}' exceeded pagination limit ({MAX_PAGINATION_PAGES})."
                )
            sep = "&" if "?" in base_endpoint else "?"
            url = f"{base_endpoint}{sep}per_page=100&page={page}"
            resp, token = self._raw_request("GET", url)
            data = require_api_list(
                ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,)),
                self.config.name,
            )
            repos.extend(self._to_repo_info(item) for item in data)
            page = self._next_gitlab_page(resp.headers, int(page))
        return repos

    def list_repos(self) -> list[RepoInfo]:
        """List projects in a group/subgroup or user namespace using X-Next-Page."""
        encoded_ns = quote(self.config.namespace, safe="")
        group_probe = (
            f"{self._api_base}/groups/{encoded_ns}/projects"
            "?per_page=1&include_subgroups=false"
        )
        probe_resp, token = self._raw_request("GET", group_probe)
        if probe_resp.status == 200:
            endpoint = (
                f"{self._api_base}/groups/{encoded_ns}/projects?include_subgroups=false"
            )
            return self._collect_paginated(endpoint)
        if probe_resp.status != 404:
            ensure_http_ok(probe_resp, provider_name=self.config.name, secrets=(token,))
        user_endpoint = f"{self._api_base}/users/{encoded_ns}/projects"
        return self._collect_paginated(user_endpoint)

    def get_repo(self, name: str) -> RepoInfo | None:
        """Query project by path_with_namespace or return None on 404."""
        full = quote(f"{self.config.namespace}/{name}", safe="")
        resp, token = self._raw_request("GET", f"{self._api_base}/projects/{full}")
        if resp.status == 404:
            return None
        data = require_api_dict(
            ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,)),
            self.config.name,
        )
        return self._to_repo_info(data)

    def _lookup_direct_namespace_id(self, encoded_ns: str) -> int | None:
        resp, token = self._raw_request(
            "GET", f"{self._api_base}/namespaces/{encoded_ns}"
        )
        if resp.status == 404:
            return None
        data = ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,))
        if isinstance(data, list):
            return None
        obj = require_api_dict(data, self.config.name)
        return (
            _parse_namespace_id(obj["id"], self.config.name) if "id" in obj else None
        )

    def _resolve_namespace_id(self) -> int | None:
        encoded = quote(self.config.namespace, safe="")
        direct_id = self._lookup_direct_namespace_id(encoded)
        if direct_id is not None:
            return direct_id
        resp, token = self._raw_request(
            "GET", f"{self._api_base}/namespaces?search={encoded}&per_page=100"
        )
        data = require_api_list(
            ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,)),
            self.config.name,
        )
        target = self.config.namespace.lower()
        for entry in data:
            if str(entry.get("full_path", "")).lower() == target and "id" in entry:
                return _parse_namespace_id(entry["id"], self.config.name)
        return None

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Create a GitLab project preserving visibility and namespace (REQ-010)."""
        payload: dict[str, Any] = {
            "name": name,
            "path": name,
            "visibility": "private" if private else "public",
            "description": description,
        }
        ns_id = self._resolve_namespace_id()
        if ns_id is None:
            raise AuthNetworkError(
                f"Provider '{self.config.name}': could not resolve GitLab namespace "
                f"'{self.config.namespace}'; refusing to create project in personal namespace."
            )
        payload["namespace_id"] = ns_id
        resp, token = self._raw_request(
            "POST", f"{self._api_base}/projects", payload=payload
        )
        data = require_api_dict(
            ensure_http_ok(
                resp,
                provider_name=self.config.name,
                secrets=(token,),
                ok_statuses=(200, 201),
            ),
            self.config.name,
        )
        return self._to_repo_info(data)
