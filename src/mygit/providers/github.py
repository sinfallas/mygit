"""GitHub and GitHub Enterprise REST v3 connector (REQ-008, REQ-010)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from mygit.config import ProviderConfig, build_ssh_url, resolve_token
from mygit.errors import AuthNetworkError
from mygit.http_client import (
    MAX_PAGINATION_PAGES,
    HttpRequestSpec,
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

_NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_DEFAULT_GH_API = "https://api.github.com"


class GitHubProvider(ProviderClient):
    """GitHub REST v3 API client with configurable base_url."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        super().__init__(config, timeout_sec)
        self._api_base = (config.base_url or _DEFAULT_GH_API).rstrip("/")

    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": f"mygit/{__version__}",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _request(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any, dict[str, str]]:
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
        ok_codes = (200, 201) if method == "POST" else (200,)
        data = ensure_http_ok(
            resp,
            provider_name=self.config.name,
            secrets=(token,),
            ok_statuses=ok_codes,
        )
        return data, resp.headers

    def _to_repo_info(self, raw: dict[str, Any]) -> RepoInfo:
        name = require_repo_name(raw, self.config.name)
        full_name = str(raw.get("full_name") or f"{self.config.namespace}/{name}")
        ssh_url = str(raw.get("ssh_url") or build_ssh_url(self.config, name))
        size = raw.get("size")
        is_empty = isinstance(size, int) and not isinstance(size, bool) and size == 0
        return RepoInfo(
            name=name,
            full_path=full_name,
            ssh_url=ssh_url,
            private=parse_api_bool(raw, "private", default=True),
            fork=parse_api_bool(raw, "fork", default=False),
            archived=parse_api_bool(raw, "archived", default=False),
            description=str(raw.get("description") or ""),
            default_branch=str(raw.get("default_branch") or ""),
            empty=is_empty,
        )

    def check_auth(self) -> dict[str, Any]:
        """Verify token by querying GET /user."""
        data, _ = self._request("GET", f"{self._api_base}/user")
        obj = require_api_dict(data, self.config.name)
        return {"login": str(obj.get("login", "")), "provider": self.config.name}

    def _next_url(self, headers: dict[str, str]) -> str | None:
        link = headers.get("link", "")
        match = _NEXT_LINK_RE.search(link)
        if not match:
            return None
        return validate_same_origin(self._api_base, match.group(1), context="GitHub")

    def _initial_list_url(self) -> tuple[str, bool]:
        auth = self.check_auth()
        if auth["login"].lower() == self.config.namespace.lower():
            return (
                f"{self._api_base}/user/repos"
                "?per_page=100&affiliation=owner,organization_member&sort=full_name",
                True,
            )
        owner = quote(self.config.namespace, safe="")
        return (
            f"{self._api_base}/orgs/{owner}/repos?per_page=100&type=all&sort=full_name",
            False,
        )

    def _matches_owner(self, item: dict[str, Any], target_ns: str) -> bool:
        owner = item.get("owner")
        if not isinstance(owner, dict):
            return False
        return str(owner.get("login") or "").lower() == target_ns

    def _collect_page_repos(
        self, data: list[dict[str, Any]], *, filter_owner: bool
    ) -> list[RepoInfo]:
        target_ns = self.config.namespace.lower()
        return [
            self._to_repo_info(item)
            for item in data
            if not filter_owner or self._matches_owner(item, target_ns)
        ]

    def list_repos(self) -> list[RepoInfo]:
        """List paginated repositories for the configured user or org (REQ-008)."""
        url: str | None
        url, filter_owner = self._initial_list_url()
        repos: list[RepoInfo] = []
        pages = 0
        while url:
            pages += 1
            if pages > MAX_PAGINATION_PAGES:
                raise AuthNetworkError(
                    f"Provider '{self.config.name}' exceeded pagination limit ({MAX_PAGINATION_PAGES})."
                )
            data, headers = self._request("GET", url)
            items = require_api_list(data, self.config.name)
            repos.extend(self._collect_page_repos(items, filter_owner=filter_owner))
            url = self._next_url(headers)
        return repos

    def get_repo(self, name: str) -> RepoInfo | None:
        """Fetch repository metadata or return None on 404."""
        token = resolve_token(self.config)
        owner = quote(self.config.namespace, safe="")
        repo_q = quote(name, safe="")
        resp = http_json_request(
            HttpRequestSpec(
                method="GET",
                url=f"{self._api_base}/repos/{owner}/{repo_q}",
                headers=self._headers(token),
                timeout_sec=self.timeout_sec,
                verify_tls=self.config.verify_tls,
                allow_insecure_http=self.config.allow_insecure_http,
                allow_private_network=self.config.allow_private_network,
                secrets=(token,),
            )
        )
        if resp.status == 404:
            return None
        data = ensure_http_ok(resp, provider_name=self.config.name, secrets=(token,))
        return self._to_repo_info(require_api_dict(data, self.config.name))

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Create a repository under the configured user or organization (REQ-010)."""
        auth = self.check_auth()
        is_personal = auth["login"].lower() == self.config.namespace.lower()
        endpoint = (
            f"{self._api_base}/user/repos"
            if is_personal
            else f"{self._api_base}/orgs/{quote(self.config.namespace, safe='')}/repos"
        )
        payload = {
            "name": name,
            "private": private,
            "description": description,
            "auto_init": False,
        }
        data, _ = self._request("POST", endpoint, payload=payload)
        return self._to_repo_info(require_api_dict(data, self.config.name))
