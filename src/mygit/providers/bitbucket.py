"""Bitbucket Cloud REST 2.0 connector (REQ-032)."""

from __future__ import annotations

import base64
import re
from typing import Any, TypeGuard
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

__all__ = ["BitbucketProvider", "normalize_bitbucket_slug"]

_DEFAULT_BB_API = "https://api.bitbucket.org/2.0"
_BB_SLUG_BAD_RE = re.compile(r"[^a-z0-9._-]+")


def normalize_bitbucket_slug(name: str) -> str:
    """Normalize repository name to a valid Bitbucket Cloud slug (REQ-032)."""
    cleaned = _BB_SLUG_BAD_RE.sub("-", name.strip().lower()).strip("-.")
    return cleaned if cleaned else "repo"


def _str_field(raw: dict[str, Any], key: str, fallback: str = "") -> str:
    val = raw.get(key)
    return str(val) if val else fallback


def _extract_bb_login(data: dict[str, Any]) -> str:
    username = data.get("username")
    if username:
        return str(username)
    return _str_field(data, "nickname")


def _clone_entries(raw: dict[str, Any]) -> list[Any]:
    links = raw.get("links")
    if not isinstance(links, dict):
        return []
    clones = links.get("clone")
    return clones if isinstance(clones, list) else []


def _is_ssh_clone_entry(entry: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(entry, dict) and entry.get("name") == "ssh"


def _extract_ssh_clone_url(raw: dict[str, Any]) -> str:
    for entry in _clone_entries(raw):
        if _is_ssh_clone_entry(entry):
            return _str_field(entry, "href")
    return ""


def _extract_main_branch(raw: dict[str, Any]) -> str:
    branch = raw.get("mainbranch")
    if not isinstance(branch, dict):
        return ""
    return _str_field(branch, "name")


class BitbucketProvider(ProviderClient):
    """Bitbucket Cloud REST 2.0 API client (REQ-032)."""

    def __init__(self, config: ProviderConfig, timeout_sec: int = 30) -> None:
        super().__init__(config, timeout_sec)
        self._api_base = (config.base_url or _DEFAULT_BB_API).rstrip("/")

    def _build_auth(self, token: str) -> tuple[dict[str, str], tuple[str, ...]]:
        base_headers = {
            "Accept": "application/json",
            "User-Agent": f"mygit/{__version__}",
        }
        if self.config.auth_username:
            raw_creds = f"{self.config.auth_username}:{token}".encode()
            encoded = base64.b64encode(raw_creds).decode("ascii")
            headers = {**base_headers, "Authorization": f"Basic {encoded}"}
            return headers, (token, encoded)
        headers = {**base_headers, "Authorization": f"Bearer {token}"}
        return headers, (token,)

    def _raw_request(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[HttpResponse, tuple[str, ...]]:
        token = resolve_token(self.config)
        headers, secrets = self._build_auth(token)
        resp = http_json_request(
            HttpRequestSpec(
                method=method,
                url=url,
                headers=headers,
                payload=payload,
                timeout_sec=self.timeout_sec,
                verify_tls=self.config.verify_tls,
                allow_insecure_http=self.config.allow_insecure_http,
                allow_private_network=self.config.allow_private_network,
                secrets=secrets,
            )
        )
        return resp, secrets

    def _request_json(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        resp, secrets = self._raw_request(method, url, payload=payload)
        ok_codes = (200, 201) if method == "POST" else (200,)
        return ensure_http_ok(
            resp,
            provider_name=self.config.name,
            secrets=secrets,
            ok_statuses=ok_codes,
        )

    def _to_repo_info(self, raw: dict[str, Any]) -> RepoInfo:
        slug = _str_field(raw, "slug") or require_repo_name(raw, self.config.name)
        default_full = f"{self.config.namespace}/{slug}"
        full_path = _str_field(raw, "full_name", default_full)
        ssh_url = _extract_ssh_clone_url(raw) or build_ssh_url(self.config, slug)
        return RepoInfo(
            name=slug,
            full_path=full_path,
            ssh_url=ssh_url,
            private=parse_api_bool(raw, "is_private", default=True),
            fork=raw.get("parent") is not None,
            archived=False,
            description=_str_field(raw, "description"),
            default_branch=_extract_main_branch(raw),
            empty=False,
        )

    def check_auth(self) -> dict[str, Any]:
        """Verify credentials by querying GET /2.0/user."""
        data = require_api_dict(
            self._request_json("GET", f"{self._api_base}/user"), self.config.name
        )
        return {"login": _extract_bb_login(data), "provider": self.config.name}

    def _next_page_url(self, data: dict[str, Any]) -> str:
        raw_next = _str_field(data, "next")
        if not raw_next:
            return ""
        return validate_same_origin(self._api_base, raw_next, context="Bitbucket")

    def list_repos(self) -> list[RepoInfo]:
        """List paginated repositories for the configured workspace."""
        workspace = quote(self.config.namespace, safe="")
        url = f"{self._api_base}/repositories/{workspace}?pagelen=100"
        repos: list[RepoInfo] = []
        pages = 0
        while url:
            pages += 1
            if pages > MAX_PAGINATION_PAGES:
                raise AuthNetworkError(
                    f"Provider '{self.config.name}' exceeded pagination limit ({MAX_PAGINATION_PAGES})."
                )
            data = require_api_dict(self._request_json("GET", url), self.config.name)
            values = require_api_list(data.get("values", []), self.config.name)
            repos.extend(self._to_repo_info(item) for item in values)
            url = self._next_page_url(data)
        return repos

    def get_repo(self, name: str) -> RepoInfo | None:
        """Fetch repository metadata by slug or return None on HTTP 404."""
        workspace = quote(self.config.namespace, safe="")
        slug = quote(normalize_bitbucket_slug(name), safe="")
        resp, secrets = self._raw_request(
            "GET", f"{self._api_base}/repositories/{workspace}/{slug}"
        )
        if resp.status == 404:
            return None
        data = ensure_http_ok(resp, provider_name=self.config.name, secrets=secrets)
        return self._to_repo_info(require_api_dict(data, self.config.name))

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Create a Git repository under the configured Bitbucket workspace."""
        workspace = quote(self.config.namespace, safe="")
        slug = quote(normalize_bitbucket_slug(name), safe="")
        payload: dict[str, Any] = {
            "scm": "git",
            "is_private": private,
            "description": description,
            "name": name,
        }
        if self.config.project_key:
            payload["project"] = {"key": self.config.project_key}
        data = require_api_dict(
            self._request_json(
                "POST",
                f"{self._api_base}/repositories/{workspace}/{slug}",
                payload=payload,
            ),
            self.config.name,
        )
        return self._to_repo_info(data)
