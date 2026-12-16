"""Pruebas unitarias de conectores GitHub/GitLab, motor mirror y CLI."""

from __future__ import annotations

import http.server
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.cli import run_cli
from mygit.config import AppConfig, MirrorPipelineConfig, ProviderConfig, load_config
from mygit.errors import AuthNetworkError, ConfigError, ExitCode, GuardrailError
from mygit.mirror import (
    MirrorStatusOptions,
    MirrorSyncOptions,
    mirror_status,
    mirror_sync,
)
from mygit.providers import (
    GenericSSHProvider,
    GitHubProvider,
    GitLabProvider,
    RepoInfo,
    create_provider_client,
    filter_repos,
)


class _MockForgeState:
    def __init__(self) -> None:
        self.gh_repos: list[dict[str, Any]] = []
        self.gl_repos: list[dict[str, Any]] = []
        self.gl_group_mode: bool = False
        self.created_gh: list[dict[str, Any]] = []
        self.created_gl: list[dict[str, Any]] = []
        self.fail_auth: bool = False


def _route_gh_get(
    state: _MockForgeState, path: str, port: int
) -> tuple[int, Any, dict[str, str]]:
    if path == "/gh/user":
        return 200, {"login": "sinfallas"}, {}
    if path.startswith("/gh/user/repos"):
        if "page=2" in path:
            return 200, state.gh_repos[1:], {}
        hdr = (
            {"Link": f'<http://127.0.0.1:{port}/gh/user/repos?page=2>; rel="next"'}
            if len(state.gh_repos) > 1
            else {}
        )
        return 200, state.gh_repos[:1], hdr
    name = path.rsplit("/", 1)[-1]
    match = next((r for r in state.gh_repos if r["name"] == name), None)
    return (200, match, {}) if match else (404, {}, {})


def _route_gl_users(
    state: _MockForgeState, path: str
) -> tuple[int, Any, dict[str, str]]:
    if "page=2" in path:
        return 200, state.gl_repos[1:], {}
    hdr = {"X-Next-Page": "2"} if len(state.gl_repos) > 1 else {}
    return 200, state.gl_repos[:1], hdr


def _route_gl_project(
    state: _MockForgeState, path: str
) -> tuple[int, Any, dict[str, str]]:
    if path.startswith("/gl/api/v4/namespaces"):
        return 200, [{"id": 42, "full_path": "sinfallas"}], {}
    slug = path.rsplit("%2F", 1)[-1]
    match = next((r for r in state.gl_repos if r["path"] == slug), None)
    return (200, match, {}) if match else (404, {}, {})


def _route_gl_get(state: _MockForgeState, path: str) -> tuple[int, Any, dict[str, str]]:
    if path == "/gl/api/v4/user":
        return 200, {"username": "sinfallas", "id": 7}, {}
    if path.startswith("/gl/api/v4/groups/"):
        return (200, state.gl_repos, {}) if state.gl_group_mode else (404, {}, {})
    if path.startswith("/gl/api/v4/users/"):
        return _route_gl_users(state, path)
    return _route_gl_project(state, path)


def _route_post(
    state: _MockForgeState, path: str, payload: dict[str, Any]
) -> tuple[int, Any]:
    if path in {"/gh/user/repos", "/gh/orgs/myorg/repos"}:
        repo_obj = {
            "name": payload["name"],
            "full_name": f"sinfallas/{payload['name']}",
            "ssh_url": f"git@github.com:sinfallas/{payload['name']}.git",
            "private": payload["private"],
            "description": payload.get("description", ""),
            "size": 0,
        }
        state.created_gh.append(payload)
        state.gh_repos.append(repo_obj)
        return 201, repo_obj
    if path == "/gl/api/v4/projects":
        proj_obj = {
            "name": payload["name"],
            "path": payload["path"],
            "path_with_namespace": f"sinfallas/{payload['path']}",
            "ssh_url_to_repo": f"git@gitlab.com:sinfallas/{payload['path']}.git",
            "visibility": payload["visibility"],
            "description": payload.get("description", ""),
            "empty_repo": True,
        }
        state.created_gl.append(payload)
        state.gl_repos.append(proj_obj)
        return 201, proj_obj
    return 404, {}


class _ForgeMockServer(http.server.ThreadingHTTPServer):
    state: _MockForgeState


class _ForgeMockHandler(http.server.BaseHTTPRequestHandler):
    server: _ForgeMockServer

    def log_message(self, format: str, *args: Any) -> None:
        _ = (format, args)

    def _send_json(
        self, status: int, body: Any, headers: dict[str, str] | None = None
    ) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        state = self.server.state
        if state.fail_auth:
            self._send_json(401, {"message": "Bad credentials"})
            return
        if self.path.startswith("/gh/"):
            status, body, hdr = _route_gh_get(state, self.path, self.server.server_port)
        elif self.path.startswith("/gl/"):
            status, body, hdr = _route_gl_get(state, self.path)
        else:
            status, body, hdr = 404, {"error": "not found"}, {}
        self._send_json(status, body, hdr)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        status, body = _route_post(self.server.state, self.path, payload)
        self._send_json(status, body)


def _start_mock_server(
    state: _MockForgeState,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    server = _ForgeMockServer(("127.0.0.1", 0), _ForgeMockHandler)
    server.state = state
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture
def mock_forge() -> Iterator[tuple[_MockForgeState, str]]:
    state = _MockForgeState()
    server, url = _start_mock_server(state)
    try:
        yield state, url
    finally:
        server.shutdown()
        server.server_close()


def test_req_008_req_010_github_and_gitlab_providers(
    mock_forge: tuple[_MockForgeState, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-008, REQ-010: Paginación Link/X-Next-Page, filtros, creación y manejo de 401."""
    state, base = mock_forge
    gh_tok = "ghp" + "_" + "mocktoken1234567890abcd"
    gl_tok = "glpat" + "-" + "mocktoken1234567890"
    monkeypatch.setenv("GH_TOK", gh_tok)
    monkeypatch.setenv("GL_TOK", gl_tok)
    state.gh_repos = [
        {
            "name": "repo-a",
            "full_name": "sinfallas/repo-a",
            "ssh_url": "git@github.com:sinfallas/repo-a.git",
            "private": True,
            "fork": False,
            "archived": False,
            "owner": {"login": "sinfallas"},
            "size": 10,
        },
        {
            "name": "repo-b",
            "full_name": "sinfallas/repo-b",
            "ssh_url": "git@github.com:sinfallas/repo-b.git",
            "private": False,
            "fork": True,
            "archived": False,
            "owner": {"login": "sinfallas"},
            "size": 10,
        },
    ]
    gh_cfg = ProviderConfig(
        name="github",
        provider_type="github",
        git_host="github.com",
        namespace="sinfallas",
        base_url=f"{base}/gh",
        token_env="GH_TOK",
        allow_insecure_http=True,
    )
    gh = create_provider_client(gh_cfg)
    assert isinstance(gh, GitHubProvider)
    assert gh.check_auth()["login"] == "sinfallas"
    gh_list = gh.list_repos()
    assert [r.name for r in gh_list] == ["repo-a", "repo-b"]
    assert gh.get_repo("repo-a") is not None
    assert gh.get_repo("missing") is None
    created_gh = gh.create_repo("repo-c", private=True, description="desc")
    assert created_gh.private is True

    # GitLab paginación X-Next-Page + creación con namespace_id
    state.gl_repos = [
        {
            "name": "proj-1",
            "path": "proj-1",
            "path_with_namespace": "sinfallas/proj-1",
            "ssh_url_to_repo": "git@gitlab.com:sinfallas/proj-1.git",
            "visibility": "private",
            "empty_repo": False,
        },
        {
            "name": "proj-2",
            "path": "proj-2",
            "path_with_namespace": "sinfallas/proj-2",
            "ssh_url_to_repo": "git@gitlab.com:sinfallas/proj-2.git",
            "visibility": "public",
            "empty_repo": False,
        },
    ]
    gl_cfg = ProviderConfig(
        name="gitlab",
        provider_type="gitlab",
        git_host="gitlab.com",
        namespace="sinfallas",
        base_url=f"{base}/gl",
        token_env="GL_TOK",
        allow_insecure_http=True,
    )
    gl = create_provider_client(gl_cfg)
    assert isinstance(gl, GitLabProvider)
    assert gl.check_auth()["username"] == "sinfallas"
    assert [r.name for r in gl.list_repos()] == ["proj-1", "proj-2"]
    assert gl.get_repo("proj-1") is not None
    assert gl.get_repo("unknown") is None
    created_gl = gl.create_repo("proj-3", private=False, description="pub")
    assert created_gl.private is False
    assert state.created_gl[0]["namespace_id"] == 42

    # Grupo GitLab
    state.gl_group_mode = True
    assert len(gl.list_repos()) == 3

    # Filtros declarativos
    pipe = MirrorPipelineConfig(
        name="p",
        source="github",
        targets=("gitlab",),
        include_private=True,
        include_forks=False,
        include_archived=False,
        include=("repo-*",),
        exclude=("repo-c",),
    )
    assert [r.name for r in filter_repos(gh_list, pipe)] == ["repo-a"]

    # Error 401 redactado
    state.fail_auth = True
    with pytest.raises(AuthNetworkError) as auth_exc:
        gh.check_auth()
    assert auth_exc.value.code == ExitCode.AUTH_OR_NETWORK
    assert gh_tok not in auth_exc.value.message

    # Generic SSH
    ssh_prov = create_provider_client(
        ProviderConfig(
            name="lp", provider_type="generic-ssh", git_host="lp", namespace="u"
        )
    )
    assert isinstance(ssh_prov, GenericSSHProvider)
    assert ssh_prov.supports_api is False
    assert ssh_prov.check_auth()["status"] == "SKIPPED"
    assert ssh_prov.get_repo("demo") is not None
    with pytest.raises(ConfigError):
        ssh_prov.list_repos()
    with pytest.raises(ConfigError):
        ssh_prov.create_repo("demo", private=True)


class _FakeClient(GenericSSHProvider):
    def __init__(
        self,
        config: ProviderConfig,
        repos: dict[str, RepoInfo],
        *,
        on_create: Any = None,
    ) -> None:
        super().__init__(config)
        self._repos = repos
        self._on_create = on_create

    @property
    def supports_api(self) -> bool:
        return True

    def list_repos(self) -> list[RepoInfo]:
        return list(self._repos.values())

    def get_repo(self, name: str) -> RepoInfo | None:
        return self._repos.get(name)

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        created: RepoInfo = self._on_create(name, private, description)
        self._repos[name] = created
        return created


def _make_mirror_config(tmp_path: Path, *, read_only: bool = False) -> AppConfig:
    cfg_file = write_secure_config(
        tmp_path / "mirror.toml",
        f"""
[defaults]
cache_dir = "{tmp_path / "cache"}"
workers = 1

[safety]
read_only = {"true" if read_only else "false"}
protected_branches = ["main"]

[providers.src]
type = "github"
git_host = "github.com"
namespace = "u"

[providers.dst]
type = "gitlab"
git_host = "gitlab.com"
namespace = "u"

[[mirrors]]
name = "main-mirror"
source = "src"
targets = ["dst"]
create_missing = true
prune = false
""",
    )
    return load_config(cfg_file)


def test_req_009_req_010_req_011_req_012_mirror_status_and_sync(
    tmp_path: Path,
) -> None:
    """REQ-009..REQ-012, REQ-017: Auditoría, creación, refspecs sin refs/pull/*, prune protegido y fallos parciales."""
    src_bare = init_bare_repo(tmp_path / "src-app.git")
    work = init_local_repo(tmp_path / "work", origin=src_bare)
    git(work, "tag", "v1.0.0")
    git(work, "push", "origin", "--tags")
    head_sha = git(work, "rev-parse", "HEAD")
    # Inyectamos ref interno de PR en origen para comprobar que NO se empuja (REQ-011)
    git(src_bare, "update-ref", "refs/pull/42/head", head_sha)

    empty_bare = init_bare_repo(tmp_path / "src-empty.git")
    dst_repos: dict[str, RepoInfo] = {}
    src_repos = {
        "app": RepoInfo("app", "u/app", str(src_bare), private=True, description="d"),
        "empty": RepoInfo(
            "empty", "u/empty", str(empty_bare), private=False, empty=True
        ),
        "broken": RepoInfo(
            "broken", "u/broken", str(tmp_path / "missing.git"), private=False
        ),
    }

    def _create_dst(name: str, private: bool, desc: str) -> RepoInfo:
        bare = init_bare_repo(tmp_path / f"dst-{name}.git")
        return RepoInfo(name, f"u/{name}", str(bare), private=private, description=desc)

    clients = {
        "src": _FakeClient(_make_mirror_config(tmp_path).providers["src"], src_repos),
        "dst": _FakeClient(
            _make_mirror_config(tmp_path).providers["dst"],
            dst_repos,
            on_create=_create_dst,
        ),
    }
    cfg = _make_mirror_config(tmp_path)
    factory = lambda prov, _t: clients[prov.name]  # noqa: E731

    # 1. mirror status antes de sincronizar (REQ-009)
    st1 = mirror_status(
        cfg, MirrorStatusOptions(pipeline_name="main-mirror"), client_factory=factory
    )
    by_repo = {e["repo"]: e["status"] for e in st1["pipelines"][0]["entries"]}
    assert by_repo["app"] == "MISSING_IN_TARGET"
    assert by_repo["empty"] == "EMPTY_SOURCE"
    assert by_repo["broken"] == "ERROR"

    # 2. mirror sync --dry-run reporta WOULD_CREATE sin crear destino (REQ-010)
    dry = mirror_sync(
        cfg,
        MirrorSyncOptions(pipeline_name="main-mirror", repo_filter="app", dry_run=True),
        client_factory=factory,
    )
    assert dry["results"][0]["status"] == "WOULD_CREATE"
    assert "app" not in dst_repos

    # 3. mirror sync real (crea destino, excluye refs/pull/*, aísla fallo de 'broken') (REQ-010..012)
    synced = mirror_sync(
        cfg,
        MirrorSyncOptions(pipeline_name="main-mirror", lock_dir=tmp_path / "locks"),
        client_factory=factory,
    )
    assert synced["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    assert synced["summary"]["synced"] == 1
    assert synced["summary"]["created"] == 1
    assert synced["summary"]["failed"] == 1

    dst_refs = git(Path(dst_repos["app"].ssh_url), "show-ref")
    assert "refs/heads/main" in dst_refs
    assert "refs/tags/v1.0.0" in dst_refs
    assert "refs/pull/42/head" not in dst_refs

    # 4. mirror status ahora marca IN_SYNC
    st2 = mirror_status(
        cfg,
        MirrorStatusOptions(pipeline_name="main-mirror", repo_filter="app"),
        client_factory=factory,
    )
    assert st2["pipelines"][0]["entries"][0]["status"] == "IN_SYNC"

    # 5. --prune sobre rama protegida en destino bloqueado con código 6 (REQ-017)
    git(Path(dst_repos["app"].ssh_url), "branch", "extra")
    # Simulamos que main solo existe en destino y no en origen para probar bloqueo
    git(src_bare, "checkout" if False else "branch", "other", head_sha)
    git(src_bare, "symbolic-ref", "HEAD", "refs/heads/other")
    git(src_bare, "branch", "-D", "main")
    pruned_blocked = mirror_sync(
        cfg,
        MirrorSyncOptions(
            pipeline_name="main-mirror",
            repo_filter="app",
            prune=True,
            allow_protected=False,
            lock_dir=tmp_path / "locks",
        ),
        client_factory=factory,
    )
    assert pruned_blocked["exit_code"] == int(ExitCode.GUARDRAIL_BLOCKED)

    # 6. read_only bloquea mirror sync (REQ-017)
    ro_cfg = _make_mirror_config(tmp_path, read_only=True)
    with pytest.raises(GuardrailError) as ro_exc:
        mirror_sync(ro_cfg, MirrorSyncOptions(), client_factory=factory)
    assert ro_exc.value.code == ExitCode.GUARDRAIL_BLOCKED


def test_req_014_req_015_cli_entrypoints_and_json_envelope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-014, REQ-015, REQ-016: Ayuda rápida <= 2s, --json universal y subcomandos CLI."""
    started = time.monotonic()
    assert run_cli([]) == 0
    assert (time.monotonic() - started) <= 2.0
    assert "usage: mygit" in capsys.readouterr().out

    # Error de uso en modo --json -> código 2
    assert run_cli(["--json", "comando-inexistente"]) == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["ok"] is False
    assert err_payload["exit_code"] == 2

    # capabilities --json
    assert run_cli(["capabilities", "--json"]) == 0
    caps = json.loads(capsys.readouterr().out)
    assert caps["data"]["version"] == "2.0.0"

    # init + doctor + context + wt + unlock + up + push + remotes sync vía CLI
    cfg_path = tmp_path / "cli-config.toml"
    assert run_cli(["init", "--config", str(cfg_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    bare = init_bare_repo(tmp_path / "cli-origin.git")
    repo = init_local_repo(tmp_path / "cli-repo", origin=bare)

    assert run_cli(["context", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["branch"] == "main"

    assert run_cli(["up", "--dry-run", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "skipped_clean"

    assert run_cli(["refresh", "--dry-run", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "would_refresh"

    assert run_cli(["unlock", "--dry-run", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "would_unlock"

    assert run_cli(["push", "--dry-run", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    assert run_cli(["wt", "list", "--json"], cwd=repo) == 0
    assert len(json.loads(capsys.readouterr().out)["data"]["worktrees"]) == 1

    assert run_cli(["wt-list", "--json"], cwd=repo) == 0
    assert len(json.loads(capsys.readouterr().out)["data"]["worktrees"]) == 1

    assert (
        run_cli(
            ["config", "Ada", "Lovelace", "ada@example.com", "--local", "--json"],
            cwd=repo,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["data"]["name"] == "Ada Lovelace"

    assert run_cli(["sconfig", "KEY999", "--local", "--json"], cwd=repo) == 0
    assert json.loads(capsys.readouterr().out)["data"]["signing_key"] == "KEY999"

    assert (
        run_cli(
            ["remotes", "sync", "--config", str(cfg_path), "--dry-run", "--json"],
            cwd=repo,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["ok"] is True

    assert run_cli(["doctor", "--config", str(tmp_path / "no-cfg.toml"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
