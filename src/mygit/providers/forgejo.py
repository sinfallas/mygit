"""Forgejo, Codeberg, and self-hosted Gitea REST v1 connector (REQ-031)."""

from __future__ import annotations

import re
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
    validate_same_origin,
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

__all__ = ["ForgejoProvider"]

_PAGE_LIMIT = 50
_NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


def _normalize_forgejo_api(config: ProviderConfig) -> str:
    raw = config.base_url or f"https://{config.git_host}"
    clean = raw.rstrip("/")
    return clean if clean.endswith("/api/v1") else f"{clean}/api/v1"


def _str_field(raw: dict[str, Any], key: str, fallback: str = "") -> str:
    val = raw.get(key)
    return str(val) if val else fallback


def _extract_login(data: dict[str, Any]) -> str:
    login = data.get("login")
    if login:
        return str(login)
    return _str_field(data, "username")


class ForgejoProvider(ProviderClient):
    """REST v1 client for Codeberg, Forgejo, and self-hosted Gitea (REQ-031)."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        super().__init__(config, timeout_sec)
        self._api_base = _normalize_forgejo_api(config)

    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"token {token}",
            "Accept": "application/json",
            "User-Agent": f"mygit/{__version__}",
        }

    def _raw_request(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[HttpResponse, str]:
        token = resolve_token(self.config)
        resp = http_json_request(
            HttpRequestSpec(
                method=method,
                url=url,
                headers=self._headers(token),
                payload=payload,
                timeout_sec=self.timeout_sec,
                verify_tls=self.config.verify_tls,
                allow_insecure_http=self.config.allow_insecure_http,
                allow_private_network=self.config.allow_private_network,
                secrets=(token,),
            )
        )
        return resp, token

    def _request_json_with_headers(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any, dict[str, str]]:
        resp, token = self._raw_request(method, url, payload=payload)
        ok_codes = (200, 201) if method == "POST" else (200,)
        data = ensure_http_ok(
            resp,
            provider_name=self.config.name,
            secrets=(token,),
            ok_statuses=ok_codes,
        )
        return data, resp.headers

    def _request_json(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        data, _ = self._request_json_with_headers(method, url, payload=payload)
        return data

    def _to_repo_info(self, raw: dict[str, Any]) -> RepoInfo:
        name = require_repo_name(raw, self.config.name)
        default_full = f"{self.config.namespace}/{name}"
        full_name = _str_field(raw, "full_name", default_full)
        ssh_url = _str_field(raw, "ssh_url") or build_ssh_url(self.config, name)
        return RepoInfo(
            name=name,
            full_path=full_name,
            ssh_url=ssh_url,
            private=parse_api_bool(raw, "private", default=True),
            fork=parse_api_bool(raw, "fork", default=False),
            archived=parse_api_bool(raw, "archived", default=False),
            description=_str_field(raw, "description"),
            default_branch=_str_field(raw, "default_branch"),
            empty=parse_api_bool(raw, "empty", default=False),
        )

    def _matches_namespace(self, item: dict[str, Any]) -> bool:
        owner = item.get("owner")
        if not isinstance(owner, dict):
            return False
        return _extract_login(owner).lower() == self.config.namespace.lower()

    def _filter_page(self, items: list[dict[str, Any]]) -> list[RepoInfo]:
        return [
            self._to_repo_info(item) for item in items if self._matches_namespace(item)
        ]

    def check_auth(self) -> dict[str, Any]:
        """Verify token by querying GET /api/v1/user."""
        data = require_api_dict(
            self._request_json("GET", f"{self._api_base}/user"), self.config.name
        )
        return {"login": _extract_login(data), "provider": self.config.name}

    def _list_base_endpoint(self) -> tuple[str, bool]:
        auth = self.check_auth()
        if str(auth["login"]).lower() == self.config.namespace.lower():
            return f"{self._api_base}/user/repos", True
        owner = quote(self.config.namespace, safe="")
        return f"{self._api_base}/orgs/{owner}/repos", False

    def _next_from_total_header(
        self, base_endpoint: str, page: int, total_raw: str, seen_total: int
    ) -> str | None:
        try:
            total = int(total_raw)
        except ValueError:
            return None
        if seen_total < total:
            return f"{base_endpoint}?page={page + 1}&limit={_PAGE_LIMIT}"
        return None

    def _next_page_url(
        self,
        base_endpoint: str,
        headers: dict[str, str],
        counts: tuple[int, int, int],
    ) -> str | None:
        page, page_count, seen_total = counts
        if "link" in headers:
            match = _NEXT_LINK_RE.search(headers["link"])
            return (
                validate_same_origin(self._api_base, match.group(1), context="Forgejo")
                if match
                else None
            )
        total_raw = headers.get("x-total-count", "").strip()
        if total_raw:
            return self._next_from_total_header(
                base_endpoint, page, total_raw, seen_total
            )
        if page_count >= _PAGE_LIMIT:
            return f"{base_endpoint}?page={page + 1}&limit={_PAGE_LIMIT}"
        return None

    def _extract_page_items(
        self, data: list[dict[str, Any]], *, filter_owner: bool
    ) -> list[RepoInfo]:
        if filter_owner:
            return self._filter_page(data)
        return [self._to_repo_info(item) for item in data]

    def list_repos(self) -> list[RepoInfo]:
        """List paginated repositories for the configured user or org."""
        base_endpoint, filter_owner = self._list_base_endpoint()
        repos: list[RepoInfo] = []
        url: str | None = f"{base_endpoint}?page=1&limit={_PAGE_LIMIT}"
        page = 1
        seen_total = 0
        while url:
            if page > MAX_PAGINATION_PAGES:
                raise AuthNetworkError(
                    f"Provider '{self.config.name}' exceeded pagination limit ({MAX_PAGINATION_PAGES})."
                )
            data, headers = self._request_json_with_headers("GET", url)
            items = require_api_list(data, self.config.name)
            if not items:
                break
            seen_total += len(items)
            repos.extend(self._extract_page_items(items, filter_owner=filter_owner))
            url = self._next_page_url(
                base_endpoint, headers, (page, len(items), seen_total)
            )
            page += 1
        return repos

    def get_repo(self, name: str) -> RepoInfo | None:
        """Fetch repository metadata or return None on HTTP 404."""
        owner = quote(self.config.namespace, safe="")
        repo_q = quote(name, safe="")
        resp, token = self._raw_request(
            "GET", f"{self._api_base}/repos/{owner}/{repo_q}"
        )
        if resp.status == 404:
            return None
        data = ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,))
        return self._to_repo_info(require_api_dict(data, self.config.name))

    def _create_org_repo(self, payload: dict[str, Any]) -> RepoInfo:
        owner = quote(self.config.namespace, safe="")
        resp, token = self._raw_request(
            "POST", f"{self._api_base}/orgs/{owner}/repos", payload=payload
        )
        if resp.status == 404:
            raise AuthNetworkError(
                f"Provider '{self.config.name}': organization '{self.config.namespace}' "
                "not found; refusing fallback to personal /user/repos."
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

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Create repository under configured org or authenticated user (fail-closed)."""
        payload: dict[str, Any] = {
            "name": name,
            "private": private,
            "description": description,
        }
        auth = self.check_auth()
        if str(auth["login"]).lower() != self.config.namespace.lower():
            return self._create_org_repo(payload)
        data = require_api_dict(
            self._request_json("POST", f"{self._api_base}/user/repos", payload),
            self.config.name,
        )
        return self._to_repo_info(data)
