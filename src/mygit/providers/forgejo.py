"""Forgejo, Codeberg, and self-hosted Gitea REST v1 connector (REQ-031)."""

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
from mygit.providers.base import ProviderClient, RepoInfo

__all__ = ["ForgejoProvider"]

_PAGE_LIMIT = 50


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
            "User-Agent": "mygit/2.2",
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
                secrets=(token,),
            )
        )
        return resp, token

    def _request_json(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        resp, token = self._raw_request(method, url, payload=payload)
        ok_codes = (200, 201) if method == "POST" else (200,)
        return ensure_http_ok(
            resp,
            provider_name=self.config.name,
            secrets=(token,),
            ok_statuses=ok_codes,
        )

    def _to_repo_info(self, raw: dict[str, Any]) -> RepoInfo:
        name = str(raw["name"])
        default_full = f"{self.config.namespace}/{name}"
        full_name = _str_field(raw, "full_name", default_full)
        ssh_url = _str_field(raw, "ssh_url", build_ssh_url(self.config, name))
        return RepoInfo(
            name=name,
            full_path=full_name,
            ssh_url=ssh_url,
            private=bool(raw.get("private", False)),
            fork=bool(raw.get("fork", False)),
            archived=bool(raw.get("archived", False)),
            description=_str_field(raw, "description"),
            default_branch=_str_field(raw, "default_branch"),
            empty=bool(raw.get("empty", False)),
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
        data = self._request_json("GET", f"{self._api_base}/user")
        return {"login": _extract_login(data), "provider": self.config.name}

    def list_repos(self) -> list[RepoInfo]:
        """List paginated repositories matching the configured namespace."""
        repos: list[RepoInfo] = []
        page = 1
        while True:
            if page > MAX_PAGINATION_PAGES:
                raise AuthNetworkError(
                    f"Provider '{self.config.name}' exceeded pagination limit ({MAX_PAGINATION_PAGES})."
                )
            url = f"{self._api_base}/user/repos?page={page}&limit={_PAGE_LIMIT}"
            data = self._request_json("GET", url)
            if not data:
                break
            repos.extend(self._filter_page(data))
            if len(data) < _PAGE_LIMIT:
                break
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
        return self._to_repo_info(data)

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
        data = ensure_http_ok(
            resp,
            provider_name=self.config.name,
            secrets=(token,),
            ok_statuses=(200, 201),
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
        data = self._request_json("POST", f"{self._api_base}/user/repos", payload)
        return self._to_repo_info(data)
