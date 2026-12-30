"""Phase 1 ALTA security regression tests (ARQ-04, SEG-01..04, SEG-08)."""

from __future__ import annotations

import json
import os
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from mygit.config import (
    AppConfig,
    MirrorPipelineConfig,
    ProviderConfig,
    build_ssh_url,
    load_config,
    validate_repo_path,
    validate_repo_slug,
)
from mygit.errors import AuthNetworkError, ConfigError, ExitCode, GuardrailError
from mygit.git_runner import (
    GitResult,
    GitRunOptions,
    build_git_env,
    ls_remote_refs,
    validate_git_url,
)
from mygit.http_client import (
    MAX_PAGINATION_PAGES,
    HttpRequestSpec,
    HttpResponse,
    _read_http_response,
    _validate_request_url,
    redact_url,
    validate_same_origin,
)
from mygit.mirror import MirrorSyncOptions, mirror_sync
from mygit.providers.base import ProviderClient, RepoInfo
from mygit.providers.bitbucket import BitbucketProvider
from mygit.providers.forgejo import ForgejoProvider
from mygit.providers.github import GitHubProvider
from mygit.providers.gitlab import GitLabProvider
from mygit.workspace import WorkspaceCloneOptions, clone_provider_workspace


def _write_cfg(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)
    return path


class _FakeClient(ProviderClient):
    def __init__(
        self,
        config: ProviderConfig,
        repos: list[RepoInfo],
        existing: dict[str, RepoInfo] | None = None,
    ) -> None:
        super().__init__(config, 10)
        self._repos = repos
        self._existing = existing or {}

    def check_auth(self) -> dict[str, Any]:
        return {"login": "tester"}

    def list_repos(self) -> list[RepoInfo]:
        return list(self._repos)

    def get_repo(self, name: str) -> RepoInfo | None:
        return self._existing.get(name)

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        return RepoInfo(
            name=name,
            full_path=f"ns/{name}",
            ssh_url=f"git@example.test:ns/{name}.git",
            private=private,
            description=description,
        )


@pytest.mark.parametrize(
    "snippet",
    [
        '[defaults]\nworkers = "4"\n',
        "[defaults]\ngit_timeout_sec = true\n",
        '[defaults]\nhttp_timeout_sec = "30"\n',
        '[safety]\nread_only = "false"\n',
        '[safety]\nblock_secret_files = "false"\n',
        "[safety]\nmax_file_size_mb = false\n",
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\nallow_insecure_http = "false"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\nverify_tls = "true"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\nssh_port = "22"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "-oProxyCommand=id"\nnamespace = "alice"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "-bad"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\nssh_user = "-oBad"\n',
        '[providers.gh]\ntype = "github"\ngit_host = "github.com"\nnamespace = "alice"\nssh_user = "git:bad"\n',
        '[notifications]\nheartbeat_url = "https://hc.example.test/p"\nallow_insecure_http = "false"\n',
        '[notifications]\nheartbeat_url = "https://hc.example.test/p"\ntimeout_sec = true\n',
        '[providers.a]\ntype = "github"\ngit_host = "github.com"\nnamespace = "a"\n'
        '[providers.b]\ntype = "gitlab"\ngit_host = "gitlab.com"\nnamespace = "b"\n'
        '[[mirrors]]\nname = "m"\nsource = "a"\ntargets = ["b"]\nforce_push = "false"\n',
        '[providers.a]\ntype = "github"\ngit_host = "github.com"\nnamespace = "a"\n'
        '[providers.b]\ntype = "gitlab"\ngit_host = "gitlab.com"\nnamespace = "b"\n'
        '[[mirrors]]\nname = "m"\nsource = "a"\ntargets = ["b"]\nprune = "false"\n',
    ],
)
def test_arq_04_strict_toml_types_and_safe_identifiers(
    tmp_path: Path, snippet: str
) -> None:
    """ARQ-04: reject string booleans, non-int/bool ints, and unsafe identifiers."""
    cfg_path = _write_cfg(tmp_path / "config.toml", snippet)
    with pytest.raises(ConfigError):
        load_config(cfg_path)


def test_seg_03_slug_path_and_build_ssh_url(tmp_path: Path) -> None:
    """SEG-03: validate repo slugs, subgroup paths, and build_ssh_url."""
    assert validate_repo_slug("my-repo_1.0") == "my-repo_1.0"
    assert validate_repo_path("group/subgroup/repo") == "group/subgroup/repo"
    for bad in ("", ".", "..", ".git", "-flag", "a..b", "a/b", "a\\b", "a\x00b"):
        with pytest.raises(ConfigError):
            validate_repo_slug(bad)
    for bad_path in ("", "group/../evil", "group\\repo", "group/\x07bad"):
        with pytest.raises(ConfigError):
            validate_repo_path(bad_path)

    local_cfg = ProviderConfig(
        name="loc",
        provider_type="local",
        git_host="local",
        namespace="",
        local_path=tmp_path / "bare",
    )
    with pytest.raises(ConfigError):
        build_ssh_url(local_cfg, "../escape")

    gl_cfg = ProviderConfig(
        name="gl",
        provider_type="gitlab",
        git_host="gitlab.com",
        namespace="org",
        ssh_port=22,
    )
    assert build_ssh_url(gl_cfg, "org/sub/app") == "git@gitlab.com:org/sub/app.git"
    bad_ssh = ProviderConfig(
        name="gh",
        provider_type="github",
        git_host="-evil",
        namespace="org",
    )
    with pytest.raises(ConfigError):
        build_ssh_url(bad_ssh, "app")


def test_seg_01_and_seg_08_http_client_guards() -> None:
    """SEG-01/SEG-08: origin check, URL redaction, metadata block, and byte cap."""
    assert (
        redact_url("https://user:pass@api.example.test/v1?token=secret#frag")
        == "https://api.example.test/v1"
    )
    assert redact_url("https://[::1") == "<invalid-url>"
    assert (
        validate_same_origin(
            "https://api.github.com",
            "https://api.github.com:443/user/repos?page=2",
        )
        == "https://api.github.com:443/user/repos?page=2"
    )
    with pytest.raises(AuthNetworkError, match="cross-origin"):
        validate_same_origin(
            "https://api.github.com",
            "https://evil.example.test/collect?secret=1",
        )
    with pytest.raises(AuthNetworkError, match="cross-origin"):
        validate_same_origin(
            "https://api.github.com",
            "http://api.github.com/user/repos?page=2",
        )

    for blocked in (
        "http://169.254.169.254/latest/meta-data/",
        "http://[fd00:ec2::254]/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
    ):
        with pytest.raises(AuthNetworkError, match="metadata"):
            _validate_request_url(
                HttpRequestSpec(
                    method="GET", url=blocked, headers={}, allow_insecure_http=True
                )
            )

    # URL syntax check allows loopback/RFC1918 when allow_insecure_http=True;
    # actual IP/DNS enforcement happens in _resolve_pinned_ip (REQ-050).
    for allowed in ("http://127.0.0.1:8080/api", "http://192.168.1.50:3000/api"):
        parsed = _validate_request_url(
            HttpRequestSpec(
                method="GET", url=allowed, headers={}, allow_insecure_http=True
            )
        )
        assert parsed.hostname is not None

    with pytest.raises(AuthNetworkError, match="Invalid API URL"):
        _validate_request_url(
            HttpRequestSpec(method="GET", url="https://[::1", headers={})
        )

    class _FakeResp:
        status = 200

        def read(self, amt: int | None = -1) -> bytes:
            return BytesIO(b"0123456789ABCDEF").read(amt)

        def getheaders(self) -> list[tuple[str, str]]:
            return []

    with pytest.raises(AuthNetworkError, match="exceeded maximum"):
        _read_http_response(_FakeResp(), max_bytes=8)


def test_seg_01_and_08_provider_pagination_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEG-01/SEG-04/SEG-08: reject cross-origin pagination, loop caps, and missing GL ns."""
    monkeypatch.setenv("MYGIT_SEC_TOK", "tok-synthetic-0001")
    gh_cfg = ProviderConfig(
        name="gh",
        provider_type="github",
        git_host="github.com",
        namespace="alice",
        token_env="MYGIT_SEC_TOK",
    )
    evil_link = '<https://evil.example.test/steal>; rel="next"'
    monkeypatch.setattr(
        "mygit.providers.github.http_json_request",
        lambda spec: (
            HttpResponse(200, {}, '{"login":"alice"}')
            if spec.url.endswith("/user")
            else HttpResponse(200, {"link": evil_link}, "[]")
        ),
    )
    with pytest.raises(AuthNetworkError, match="cross-origin GitHub"):
        GitHubProvider(gh_cfg).list_repos()

    loop_link = '<https://api.github.com/user/repos?page=2>; rel="next"'
    monkeypatch.setattr(
        "mygit.providers.github.http_json_request",
        lambda spec: (
            HttpResponse(200, {}, '{"login":"alice"}')
            if spec.url.endswith("/user")
            else HttpResponse(200, {"link": loop_link}, "[]")
        ),
    )
    with pytest.raises(AuthNetworkError, match="pagination limit"):
        GitHubProvider(gh_cfg).list_repos()

    bb_cfg = ProviderConfig(
        name="bb",
        provider_type="bitbucket",
        git_host="bitbucket.org",
        namespace="team",
        token_env="MYGIT_SEC_TOK",
    )
    monkeypatch.setattr(
        "mygit.providers.bitbucket.http_json_request",
        lambda _spec: HttpResponse(
            200, {}, json.dumps({"values": [], "next": "https://evil.test/x"})
        ),
    )
    with pytest.raises(AuthNetworkError, match="cross-origin Bitbucket"):
        BitbucketProvider(bb_cfg).list_repos()

    monkeypatch.setattr(
        "mygit.providers.bitbucket.http_json_request",
        lambda _spec: HttpResponse(
            200,
            {},
            json.dumps(
                {
                    "values": [],
                    "next": "https://api.bitbucket.org/2.0/repositories/team?page=2",
                }
            ),
        ),
    )
    with pytest.raises(AuthNetworkError, match="pagination limit"):
        BitbucketProvider(bb_cfg).list_repos()

    gl_cfg = ProviderConfig(
        name="gl",
        provider_type="gitlab",
        git_host="gitlab.com",
        namespace="missing-group",
        token_env="MYGIT_SEC_TOK",
    )
    monkeypatch.setattr(
        "mygit.providers.gitlab.http_json_request",
        lambda spec: (
            HttpResponse(404, {}, "{}")
            if "/namespaces/" in spec.url
            else HttpResponse(200, {}, "[]")
        ),
    )
    with pytest.raises(AuthNetworkError, match="refusing to create"):
        GitLabProvider(gl_cfg).create_repo("secret", private=True)

    def _monotonic_pages(spec: HttpRequestSpec) -> HttpResponse:
        if "page=" not in spec.url:
            return HttpResponse(200, {}, "[]")
        cur = int(spec.url.rsplit("page=", 1)[1].split("&", 1)[0])
        return HttpResponse(200, {"x-next-page": str(cur + 1)}, "[]")

    monkeypatch.setattr(
        "mygit.providers.gitlab.http_json_request",
        _monotonic_pages,
    )
    with pytest.raises(AuthNetworkError, match="pagination limit"):
        GitLabProvider(gl_cfg).list_repos()

    fj_cfg = ProviderConfig(
        name="fj",
        provider_type="forgejo",
        git_host="codeberg.org",
        namespace="alice",
        token_env="MYGIT_SEC_TOK",
    )
    full_page = json.dumps(
        [{"name": f"r{i}", "owner": {"login": "bob"}} for i in range(50)]
    )
    monkeypatch.setattr(
        "mygit.providers.forgejo.http_json_request",
        lambda spec: (
            HttpResponse(200, {}, '{"login":"alice"}')
            if spec.url.endswith("/user")
            else HttpResponse(200, {}, full_page)
        ),
    )
    with pytest.raises(AuthNetworkError, match=str(MAX_PAGINATION_PAGES)):
        ForgejoProvider(fj_cfg).list_repos()


def test_seg_02a_git_url_validation_and_env_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEG-02a: block ext::, remote helpers, file://, leading '-' and harden Git env."""
    for bad in (
        "",
        "   ",
        "--upload-pack=id",
        "-oProxyCommand=id",
        "ext::sh -c id",
        "EXT::echo pwn",
        "fd::3/repo",
        "file:///etc/passwd",
        "git@github.com:org/repo.git\n",
    ):
        with pytest.raises(GuardrailError, match="Blocked unsafe Git"):
            validate_git_url(bad)

    for good in (
        "https://github.com/org/repo.git",
        "ssh://git@github.com:22/org/repo.git",
        "git@github.com:org/repo.git",
        str(tmp_path / "local.git"),
    ):
        assert validate_git_url(good) == good

    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "tester")
    env = build_git_env(GitRunOptions())
    assert env["GIT_CONFIG_COUNT"] == "5"
    assert env["GIT_CONFIG_KEY_1"] == "protocol.ext.allow"
    assert env["GIT_CONFIG_VALUE_1"] == "never"
    assert env["GIT_CONFIG_KEY_2"] == "core.fsmonitor"
    assert env["GIT_CONFIG_VALUE_2"] == "false"
    assert env["GIT_CONFIG_KEY_3"] == "core.hooksPath"
    assert env["GIT_CONFIG_VALUE_3"] == "/dev/null"
    assert env["GIT_CONFIG_KEY_4"] == "core.sshCommand"
    assert "BatchMode=yes" in env["GIT_CONFIG_VALUE_4"]

    recorded: list[list[str]] = []

    def _fake_run(args: list[str], _opts: Any) -> GitResult:
        recorded.append(args)
        return GitResult(0, "", "", 1)

    monkeypatch.setattr("mygit.git_runner.run_git_checked", _fake_run)
    ls_remote_refs("https://github.com/org/repo.git")
    assert recorded == [
        ["ls-remote", "--heads", "--tags", "--", "https://github.com/org/repo.git"]
    ]


def test_seg_03a_and_seg_04_mirror_and_workspace_guards(tmp_path: Path) -> None:
    """SEG-03a/SEG-04: block traversal and private->public mirroring (exit 6)."""
    src_cfg = ProviderConfig(
        name="src", provider_type="github", git_host="github.com", namespace="a"
    )
    dst_cfg = ProviderConfig(
        name="dst", provider_type="gitlab", git_host="gitlab.com", namespace="b"
    )
    app_cfg = AppConfig(
        config_path=tmp_path / "c.toml",
        providers={"src": src_cfg, "dst": dst_cfg},
        mirrors=(MirrorPipelineConfig(name="p", source="src", targets=("dst",)),),
    )

    priv_repo = RepoInfo(
        "secret", "a/secret", "git@github.com:a/secret.git", private=True
    )
    pub_target = RepoInfo(
        "secret", "b/secret", "git@gitlab.com:b/secret.git", private=False
    )
    report = mirror_sync(
        app_cfg,
        MirrorSyncOptions(dry_run=True),
        client_factory=lambda cfg, _t: (
            _FakeClient(cfg, [priv_repo])
            if cfg.name == "src"
            else _FakeClient(cfg, [], existing={"secret": pub_target})
        ),
    )
    assert report["exit_code"] == int(ExitCode.GUARDRAIL_BLOCKED)
    assert report["results"][0]["status"] == "FAILED"
    assert "public target" in report["results"][0]["error"]

    evil_repo = RepoInfo(
        "../escape", "a/evil", "git@github.com:a/evil.git", private=False
    )
    ws_report = clone_provider_workspace(
        app_cfg,
        WorkspaceCloneOptions(provider_name="src", target_dir=tmp_path / "ws"),
        client_factory=lambda cfg, _t: _FakeClient(cfg, [evil_repo]),
    )
    assert ws_report["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert ws_report["summary"]["failed"] == 1
    assert "Invalid repository name" in ws_report["results"][0]["detail"]

    mir_report = mirror_sync(
        app_cfg,
        MirrorSyncOptions(cache_dir=tmp_path / "cache"),
        client_factory=lambda cfg, _t: (
            _FakeClient(cfg, [evil_repo]) if cfg.name == "src" else _FakeClient(cfg, [])
        ),
    )
    assert mir_report["summary"]["failed"] == 1
    assert "Invalid repository name" in mir_report["results"][0]["error"]
