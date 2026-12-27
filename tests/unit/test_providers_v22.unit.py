"""Unit tests for v2.2 providers (REQ-028, REQ-031, REQ-032)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import pytest

from mygit.config import ProviderConfig
from mygit.errors import AuthNetworkError, ConfigError
from mygit.providers.base import HttpRequestSpec, HttpResponse
from mygit.providers.bitbucket import BitbucketProvider, normalize_bitbucket_slug
from mygit.providers.forgejo import ForgejoProvider
from mygit.providers.local_bare import LocalBareProvider
from mygit.version import __version__

_FORGEJO_ENV = "MYGIT_TEST_FORGEJO_TOK"
_FORGEJO_TOK = "fj-synthetic-secret-4242"
_BB_ENV = "MYGIT_TEST_BITBUCKET_TOK"
_BB_TOK = "bb-synthetic-secret-9876"


class _HttpStub:
    """Deterministic stub for http_json_request recording every request spec."""

    def __init__(self, responses: list[HttpResponse]) -> None:
        self.specs: list[HttpRequestSpec] = []
        self._responses = list(responses)

    def __call__(self, spec: HttpRequestSpec) -> HttpResponse:
        self.specs.append(spec)
        return self._responses.pop(0)


def _json_resp(status: int, body: Any) -> HttpResponse:
    return HttpResponse(
        status=status,
        headers={"content-type": "application/json"},
        body=json.dumps(body),
    )


def _deny_access(_path: object, _mode: int) -> bool:
    return False


def _local_cfg(path: Path | None) -> ProviderConfig:
    return ProviderConfig(
        name="backup",
        provider_type="local",
        git_host="local",
        namespace="",
        local_path=path,
    )


def _forgejo_cfg(
    *,
    namespace: str = "alice",
    base_url: str = "",
    git_host: str = "codeberg.org",
) -> ProviderConfig:
    return ProviderConfig(
        name="codeberg",
        provider_type="forgejo",
        git_host=git_host,
        namespace=namespace,
        base_url=base_url,
        token_env=_FORGEJO_ENV,
    )


def _bb_cfg(
    *,
    namespace: str = "myteam",
    base_url: str = "",
    auth_username: str = "",
) -> ProviderConfig:
    return ProviderConfig(
        name="bitbucket",
        provider_type="bitbucket",
        git_host="bitbucket.org",
        namespace=namespace,
        base_url=base_url,
        token_env=_BB_ENV,
        auth_username=auth_username,
    )


# ---------------------------------------------------------------------------
# REQ-028: LocalBareProvider
# ---------------------------------------------------------------------------


def test_local_bare_missing_path_raises_config_error() -> None:
    """REQ-028: LocalBareProvider rejects missing local_path with ConfigError."""
    with pytest.raises(ConfigError, match="requires local_path"):
        LocalBareProvider(_local_cfg(None))


def test_local_bare_supports_api_and_check_auth(tmp_path: Path) -> None:
    """REQ-028: supports_api is True and check_auth reports existing/missing root."""
    missing_root = tmp_path / "backups"
    provider = LocalBareProvider(_local_cfg(missing_root))
    assert provider.supports_api is True
    before = provider.check_auth()
    assert before == {"path": str(missing_root), "exists": False, "provider": "backup"}

    missing_root.mkdir()
    after = provider.check_auth()
    assert after == {"path": str(missing_root), "exists": True, "provider": "backup"}


def test_local_bare_check_auth_nested_uncreated_parent(tmp_path: Path) -> None:
    """REQ-028: check_auth allows nested root with uncreated parent."""
    nested = tmp_path / "uncreated" / "backups"
    provider = LocalBareProvider(_local_cfg(nested))
    assert provider.check_auth()["exists"] is False


def test_local_bare_check_auth_rejects_file_or_unwritable_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-028: check_auth rejects file paths and unwritable parents."""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")

    with pytest.raises(ConfigError, match="not a directory"):
        LocalBareProvider(_local_cfg(blocker)).check_auth()

    with pytest.raises(ConfigError, match="parent is not a directory"):
        LocalBareProvider(_local_cfg(blocker / "child")).check_auth()

    monkeypatch.setattr(os, "access", _deny_access)
    with pytest.raises(ConfigError, match="parent is not writable"):
        LocalBareProvider(_local_cfg(tmp_path / "new_dir")).check_auth()


@pytest.mark.parametrize(
    "bad_name",
    ["../escape", "sub/repo", "bad\\name", ".", "", ".git", "a..b"],
)
def test_local_bare_rejects_path_traversal_and_invalid_names(
    tmp_path: Path, bad_name: str
) -> None:
    """REQ-028: _repo_dir/get_repo reject traversal and invalid names."""
    provider = LocalBareProvider(_local_cfg(tmp_path / "backups"))
    with pytest.raises(ConfigError, match="Invalid local repository name"):
        provider.get_repo(bad_name)


def test_local_bare_create_get_and_list_repos(tmp_path: Path) -> None:
    """REQ-028: create_repo initializes bare repos discovered by list/get."""
    root = tmp_path / "bare-store"
    provider = LocalBareProvider(_local_cfg(root))
    assert provider.list_repos() == []
    assert provider.get_repo("alpha") is None

    created_z = provider.create_repo("zeta", private=True, description="Z repo")
    created_a = provider.create_repo("/alpha.git/", private=False, description="A repo")
    assert created_z.name == "zeta"
    assert created_z.empty is True
    assert created_z.private is True
    assert created_z.description == "Z repo"
    assert (root / "zeta.git" / "HEAD").is_file()
    assert created_a.name == "alpha"
    assert created_a.full_path == "alpha"
    assert created_a.ssh_url == str(root / "alpha.git")

    # Non-bare directories and plain *.git files must be ignored.
    (root / "incomplete.git").mkdir()
    (root / "plain.git").write_text("not-a-dir", encoding="utf-8")
    (root / "ignored-dir").mkdir()

    listed = provider.list_repos()
    assert [r.name for r in listed] == ["alpha", "zeta"]
    assert listed[0].ssh_url == str(root / "alpha.git")
    assert listed[0].private is True

    found = provider.get_repo("alpha.git")
    assert found is not None
    assert found.name == "alpha"
    assert provider.get_repo("incomplete") is None
    assert provider.get_repo("missing") is None


# ---------------------------------------------------------------------------
# REQ-031: ForgejoProvider
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("base_url", "git_host", "expected"),
    [
        ("", "codeberg.org", "https://codeberg.org/api/v1"),
        ("https://codeberg.org/", "codeberg.org", "https://codeberg.org/api/v1"),
        (
            "https://gitea.local/api/v1/",
            "gitea.local",
            "https://gitea.local/api/v1",
        ),
        (
            "https://gitea.local/api/v1",
            "gitea.local",
            "https://gitea.local/api/v1",
        ),
    ],
)
def test_forgejo_base_url_normalization(
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
    git_host: str,
    expected: str,
) -> None:
    """REQ-031: ForgejoProvider normalizes base_url with /api/v1 once."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    stub = _HttpStub([_json_resp(200, {"login": "alice"})])
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)

    provider = ForgejoProvider(_forgejo_cfg(base_url=base_url, git_host=git_host))
    auth = provider.check_auth()
    assert auth == {"login": "alice", "provider": "codeberg"}
    assert stub.specs[0].url == f"{expected}/user"
    assert stub.specs[0].headers["Authorization"] == f"token {_FORGEJO_TOK}"
    assert stub.specs[0].headers["User-Agent"] == f"mygit/{__version__}"
    assert stub.specs[0].secrets == (_FORGEJO_TOK,)


def test_forgejo_check_auth_username_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-031: check_auth falls back to username when login is absent."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    stub = _HttpStub([_json_resp(200, {"username": "carol"})])
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)

    auth = ForgejoProvider(_forgejo_cfg()).check_auth()
    assert auth == {"login": "carol", "provider": "codeberg"}


def test_forgejo_list_repos_multipage_and_namespace_filter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-031: list_repos paginates at limit=50 and filters by owner namespace."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    filler = [{"name": f"other-{i}", "owner": {"login": "other"}} for i in range(47)]
    page1 = [
        {
            "name": "app-one",
            "full_name": "Alice/app-one",
            "ssh_url": "git@codeberg.org:Alice/app-one.git",
            "private": True,
            "fork": True,
            "archived": False,
            "description": "Primary",
            "default_branch": "main",
            "empty": False,
            "owner": {"login": "Alice"},
        },
        {
            "name": "app-two",
            "owner": {"username": "alice"},
            "empty": True,
        },
        {"name": "bad-owner", "owner": "not-a-dict"},
        *filler,
    ]
    page2 = [
        {"name": "app-three", "owner": {"login": "alice"}, "archived": True},
    ]
    stub = _HttpStub(
        [
            _json_resp(200, {"login": "alice"}),
            _json_resp(200, page1),
            _json_resp(200, page2),
        ]
    )
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)

    repos = ForgejoProvider(_forgejo_cfg(namespace="alice")).list_repos()
    assert [r.name for r in repos] == ["app-one", "app-two", "app-three"]
    assert repos[0].private is True
    assert repos[0].fork is True
    assert repos[0].default_branch == "main"
    assert repos[1].ssh_url == "git@codeberg.org:alice/app-two.git"
    assert repos[1].empty is True
    assert repos[2].archived is True
    assert stub.specs[1].url.endswith("/user/repos?page=1&limit=50")
    assert stub.specs[2].url.endswith("/user/repos?page=2&limit=50")


def test_forgejo_list_repos_stops_on_empty_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-031: list_repos stops cleanly when a subsequent page is empty."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    page1 = [{"name": f"r{i}", "owner": {"login": "alice"}} for i in range(50)]
    stub = _HttpStub(
        [
            _json_resp(200, {"login": "alice"}),
            _json_resp(200, page1),
            _json_resp(200, []),
        ]
    )
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)

    repos = ForgejoProvider(_forgejo_cfg(namespace="alice")).list_repos()
    assert len(repos) == 50
    assert len(stub.specs) == 3


def test_forgejo_get_repo_hit_miss_and_redacted_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-031: get_repo handles 200, 404, and secret-redacted errors."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    stub = _HttpStub(
        [
            _json_resp(
                200,
                {
                    "name": "demo",
                    "full_name": "alice/demo",
                    "ssh_url": "git@codeberg.org:alice/demo.git",
                    "private": False,
                },
            ),
            HttpResponse(status=404, headers={}, body='{"message":"not found"}'),
            HttpResponse(
                status=500,
                headers={},
                body=f"boom token={_FORGEJO_TOK}",
            ),
        ]
    )
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)
    provider = ForgejoProvider(_forgejo_cfg(namespace="alice"))

    found = provider.get_repo("demo")
    assert found is not None
    assert found.name == "demo"
    assert provider.get_repo("missing") is None

    with pytest.raises(AuthNetworkError) as exc_info:
        provider.get_repo("broken")
    assert _FORGEJO_TOK not in str(exc_info.value)
    assert "***REDACTED***" in str(exc_info.value)


def test_forgejo_create_repo_personal_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-031: create_repo posts to /user/repos when namespace matches login."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    stub = _HttpStub(
        [
            _json_resp(200, {"login": "Alice"}),
            _json_resp(201, {"name": "fresh", "private": True, "description": "desc"}),
        ]
    )
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)

    repo = ForgejoProvider(_forgejo_cfg(namespace="alice")).create_repo(
        "fresh", private=True, description="desc"
    )
    assert repo.name == "fresh"
    assert repo.private is True
    assert stub.specs[1].url.endswith("/api/v1/user/repos")
    assert stub.specs[1].payload == {
        "name": "fresh",
        "private": True,
        "description": "desc",
    }


def test_forgejo_create_repo_org_success_and_404_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-031 / SEG-04: org 404 fails closed instead of falling back to /user/repos."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    stub = _HttpStub(
        [
            _json_resp(200, {"login": "alice"}),
            _json_resp(201, {"name": "org-repo", "private": True}),
            _json_resp(200, {"login": "alice"}),
            HttpResponse(status=404, headers={}, body='{"message":"no org"}'),
        ]
    )
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)
    provider = ForgejoProvider(_forgejo_cfg(namespace="my-org"))

    created_org = provider.create_repo("org-repo", private=True)
    assert created_org.name == "org-repo"
    assert stub.specs[1].url.endswith("/api/v1/orgs/my-org/repos")

    with pytest.raises(AuthNetworkError, match="refusing fallback"):
        provider.create_repo("fallback-repo", private=False)
    assert len(stub.specs) == 4
    assert stub.specs[3].url.endswith("/api/v1/orgs/my-org/repos")


def test_forgejo_create_repo_org_error_redacts_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-031: non-404 org create failure raises redacted AuthNetworkError."""
    monkeypatch.setenv(_FORGEJO_ENV, _FORGEJO_TOK)
    stub = _HttpStub(
        [
            _json_resp(200, {"login": "alice"}),
            HttpResponse(status=403, headers={}, body=f"denied {_FORGEJO_TOK}"),
        ]
    )
    monkeypatch.setattr("mygit.providers.forgejo.http_json_request", stub)

    with pytest.raises(AuthNetworkError) as exc_info:
        ForgejoProvider(_forgejo_cfg(namespace="my-org")).create_repo(
            "secret-repo", private=True
        )
    assert _FORGEJO_TOK not in str(exc_info.value)
    assert "***REDACTED***" in str(exc_info.value)


# ---------------------------------------------------------------------------
# REQ-032: BitbucketProvider & normalize_bitbucket_slug
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("My Repo!", "my-repo"),
        ("  --Demo_App.2--  ", "demo_app.2"),
        ("UPPER/Case", "upper-case"),
        ("!!!", "repo"),
        ("", "repo"),
    ],
)
def test_normalize_bitbucket_slug(raw: str, expected: str) -> None:
    """REQ-032: normalize_bitbucket_slug sanitizes and falls back to repo."""
    assert normalize_bitbucket_slug(raw) == expected


def test_bitbucket_bearer_auth_and_check_auth_nickname_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-032: Bearer auth and check_auth username/nickname fallback."""
    monkeypatch.setenv(_BB_ENV, _BB_TOK)
    stub = _HttpStub(
        [
            _json_resp(200, {"username": "alice_bb"}),
            _json_resp(200, {"nickname": "nick_bb"}),
        ]
    )
    monkeypatch.setattr("mygit.providers.bitbucket.http_json_request", stub)

    provider = BitbucketProvider(_bb_cfg())
    assert provider.check_auth() == {"login": "alice_bb", "provider": "bitbucket"}
    assert provider.check_auth() == {"login": "nick_bb", "provider": "bitbucket"}
    assert stub.specs[0].url == "https://api.bitbucket.org/2.0/user"
    assert stub.specs[0].headers["Authorization"] == f"Bearer {_BB_TOK}"
    assert stub.specs[0].secrets == (_BB_TOK,)


def test_bitbucket_basic_auth_and_dual_secret_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-032: Basic auth encodes creds and redacts raw and encoded secrets."""
    monkeypatch.setenv(_BB_ENV, _BB_TOK)
    expected_b64 = base64.b64encode(f"alice:{_BB_TOK}".encode()).decode("ascii")
    stub = _HttpStub(
        [
            HttpResponse(
                status=401,
                headers={},
                body=f"bad raw={_BB_TOK} b64={expected_b64}",
            )
        ]
    )
    monkeypatch.setattr("mygit.providers.bitbucket.http_json_request", stub)

    provider = BitbucketProvider(
        _bb_cfg(base_url="https://bb.local/2.0/", auth_username="alice")
    )
    with pytest.raises(AuthNetworkError) as exc_info:
        provider.check_auth()

    assert stub.specs[0].url == "https://bb.local/2.0/user"
    assert stub.specs[0].headers["Authorization"] == f"Basic {expected_b64}"
    assert stub.specs[0].secrets == (_BB_TOK, expected_b64)
    assert _BB_TOK not in str(exc_info.value)
    assert expected_b64 not in str(exc_info.value)


def test_bitbucket_list_repos_pagination_and_metadata_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-032: list_repos paginates next URL and extracts ssh clone links."""
    monkeypatch.setenv(_BB_ENV, _BB_TOK)
    next_url = "https://api.bitbucket.org/2.0/repositories/myteam?pagelen=100&page=2"
    ssh_clone = "git@bitbucket.org:myteam/core-api.git"
    page1 = {
        "values": [
            {
                "slug": "core-api",
                "full_name": "myteam/core-api",
                "is_private": True,
                "description": "Core service",
                "mainbranch": {"name": "main"},
                "parent": {"full_name": "upstream/core-api"},
                "links": {
                    "clone": [
                        "invalid-entry",
                        {"name": "https", "href": "https://bitbucket.org/a.git"},
                        {"name": "ssh", "href": ssh_clone},
                    ]
                },
            },
            {
                "slug": "no-links",
                "is_private": False,
                "mainbranch": None,
                "links": "bad",
            },
        ],
        "next": next_url,
    }
    page2 = {
        "values": [
            {
                "slug": "https-only",
                "links": {
                    "clone": [
                        {"name": "https", "href": "https://bitbucket.org/b.git"},
                    ]
                },
            },
            {
                "slug": "bad-clone-list",
                "links": {"clone": "not-a-list"},
            },
        ]
    }
    stub = _HttpStub([_json_resp(200, page1), _json_resp(200, page2)])
    monkeypatch.setattr("mygit.providers.bitbucket.http_json_request", stub)

    repos = BitbucketProvider(_bb_cfg(namespace="myteam")).list_repos()
    assert [r.name for r in repos] == [
        "core-api",
        "no-links",
        "https-only",
        "bad-clone-list",
    ]
    assert repos[0].ssh_url == "git@bitbucket.org:myteam/core-api.git"
    assert repos[0].private is True
    assert repos[0].fork is True
    assert repos[0].default_branch == "main"
    assert repos[0].description == "Core service"
    assert repos[1].ssh_url == "git@bitbucket.org:myteam/no-links.git"
    assert repos[1].default_branch == ""
    assert repos[1].fork is False
    assert repos[2].ssh_url == "git@bitbucket.org:myteam/https-only.git"
    assert repos[3].ssh_url == "git@bitbucket.org:myteam/bad-clone-list.git"
    assert stub.specs[0].url == (
        "https://api.bitbucket.org/2.0/repositories/myteam?pagelen=100"
    )
    assert stub.specs[1].url == next_url


def test_bitbucket_get_repo_hit_miss_and_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-032: get_repo lowercases slug, returns RepoInfo on 200, None on 404."""
    monkeypatch.setenv(_BB_ENV, _BB_TOK)
    stub = _HttpStub(
        [
            _json_resp(
                200,
                {
                    "slug": "my-service",
                    "full_name": "myteam/my-service",
                    "is_private": True,
                },
            ),
            HttpResponse(status=404, headers={}, body='{"error":"missing"}'),
            HttpResponse(status=500, headers={}, body="server failure"),
        ]
    )
    monkeypatch.setattr("mygit.providers.bitbucket.http_json_request", stub)
    provider = BitbucketProvider(_bb_cfg(namespace="myteam"))

    found = provider.get_repo("My Service!")
    assert found is not None
    assert found.name == "my-service"
    assert stub.specs[0].url.endswith("/repositories/myteam/my-service")
    assert provider.get_repo("Absent") is None
    with pytest.raises(AuthNetworkError, match="HTTP 500"):
        provider.get_repo("Boom")


def test_bitbucket_create_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-032: create_repo posts scm=git payload to normalized workspace/slug URL."""
    monkeypatch.setenv(_BB_ENV, _BB_TOK)
    stub = _HttpStub(
        [
            _json_resp(
                201,
                {
                    "slug": "new-app",
                    "full_name": "myteam/new-app",
                    "is_private": True,
                    "description": "Created via API",
                },
            )
        ]
    )
    monkeypatch.setattr("mygit.providers.bitbucket.http_json_request", stub)

    repo = BitbucketProvider(_bb_cfg(namespace="myteam")).create_repo(
        "New App", private=True, description="Created via API"
    )
    assert repo.name == "new-app"
    assert repo.private is True
    assert repo.description == "Created via API"
    assert stub.specs[0].method == "POST"
    assert stub.specs[0].url == (
        "https://api.bitbucket.org/2.0/repositories/myteam/new-app"
    )
    assert stub.specs[0].payload == {
        "scm": "git",
        "is_private": True,
        "description": "Created via API",
        "name": "New App",
    }
