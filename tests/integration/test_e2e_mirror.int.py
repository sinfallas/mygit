"""E2E integration test: self-hosted GitLab -> GitHub mirroring with real bare Git + local HTTP."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.cli import run_cli


def _dispatch_integration_get(
    path: str, gl_repos: list[dict[str, Any]], gh_repos: dict[str, dict[str, Any]]
) -> tuple[int, Any]:
    if path.startswith("/gl/api/v4/users/"):
        return 200, gl_repos
    if path == "/gh/user":
        return 200, {"login": "sinfallas"}
    if path == "/gh/repos/sinfallas/demo":
        repo = gh_repos.get("demo")
        return (200, repo) if repo else (404, {})
    return 404, {}


class _E2EServer(http.server.ThreadingHTTPServer):
    gl_repos: list[dict[str, Any]]
    gh_repos: dict[str, dict[str, Any]]
    gh_bare_dir: Path


class _E2EHandler(http.server.BaseHTTPRequestHandler):
    server: _E2EServer

    def log_message(self, format: str, *args: Any) -> None:
        _ = (format, args)

    def _json(self, code: int, body: Any) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        code, body = _dispatch_integration_get(
            self.path, self.server.gl_repos, self.server.gh_repos
        )
        self._json(code, body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if self.path != "/gh/user/repos":
            self._json(404, {})
            return
        target_bare = init_bare_repo(self.server.gh_bare_dir / f"{payload['name']}.git")
        created = {
            "name": payload["name"],
            "full_name": f"sinfallas/{payload['name']}",
            "ssh_url": str(target_bare),
            "private": payload["private"],
            "description": payload.get("description", ""),
            "size": 0,
        }
        self.server.gh_repos[payload["name"]] = created
        self._json(201, created)


def _start_e2e_server(
    gl_repos: list[dict[str, Any]],
    gh_repos: dict[str, dict[str, Any]],
    gh_bare_dir: Path,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    server = _E2EServer(("127.0.0.1", 0), _E2EHandler)
    server.gl_repos = gl_repos
    server.gh_repos = gh_repos
    server.gh_bare_dir = gh_bare_dir
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.mark.integration
def test_e2e_selfhosted_gitlab_to_github_mirror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """REQ-008..REQ-011, REQ-015, REQ-019: Full CLI flow mirror status -> sync --quiet-ok -> status."""
    src_bare = init_bare_repo(tmp_path / "gl-origin-demo.git")
    work = init_local_repo(tmp_path / "work", origin=src_bare)
    git(work, "tag", "v2.0.0")
    git(work, "push", "origin", "--tags")
    head_sha = git(work, "rev-parse", "HEAD")
    git(src_bare, "update-ref", "refs/merge-requests/7/head", head_sha)

    gh_bare_dir = tmp_path / "gh-created"
    gh_repos: dict[str, dict[str, Any]] = {}
    gl_repos = [
        {
            "name": "demo",
            "path": "demo",
            "path_with_namespace": "sinfallas/demo",
            "ssh_url_to_repo": str(src_bare),
            "visibility": "private",
            "description": "Integration test repository",
            "empty_repo": False,
        }
    ]
    server, base = _start_e2e_server(gl_repos, gh_repos, gh_bare_dir)
    try:
        monkeypatch.setenv("E2E_GL_TOKEN", "glpat" + "-" + "e2etoken1234567890")
        monkeypatch.setenv("E2E_GH_TOKEN", "ghp" + "_" + "e2etoken1234567890abcd")
        cfg_file = write_secure_config(
            tmp_path / "e2e.toml",
            f"""
[defaults]
workers = 1

[providers.gl_selfhosted]
type = "gitlab"
base_url = "{base}/gl"
git_host = "git.local"
namespace = "sinfallas"
token_env = "E2E_GL_TOKEN"
allow_insecure_http = true

[providers.gh_cloud]
type = "github"
base_url = "{base}/gh"
git_host = "github.com"
username = "sinfallas"
token_env = "E2E_GH_TOKEN"
allow_insecure_http = true

[[mirrors]]
name = "gl-to-gh"
source = "gl_selfhosted"
targets = ["gh_cloud"]
create_missing = true
prune = false
""",
        )

        assert (
            run_cli(
                ["mirror", "status", "gl-to-gh", "--config", str(cfg_file), "--json"]
            )
            == 0
        )
        st1 = json.loads(capsys.readouterr().out)
        assert (
            st1["data"]["pipelines"][0]["entries"][0]["status"] == "MISSING_IN_TARGET"
        )

        assert (
            run_cli(
                [
                    "mirror",
                    "sync",
                    "gl-to-gh",
                    "--config",
                    str(cfg_file),
                    "--quiet-ok",
                    "--json",
                ]
            )
            == 0
        )
        sy = json.loads(capsys.readouterr().out)
        assert sy["data"]["summary"]["created"] == 1
        assert sy["data"]["summary"]["synced"] == 1
        assert "results" not in sy["data"]

        dst_refs = git(gh_bare_dir / "demo.git", "show-ref")
        assert "refs/heads/main" in dst_refs
        assert "refs/tags/v2.0.0" in dst_refs
        assert "refs/merge-requests/7/head" not in dst_refs

        assert (
            run_cli(
                ["mirror", "status", "gl-to-gh", "--config", str(cfg_file), "--json"]
            )
            == 0
        )
        st2 = json.loads(capsys.readouterr().out)
        assert st2["data"]["pipelines"][0]["entries"][0]["status"] == "IN_SYNC"
    finally:
        server.shutdown()
        server.server_close()


class _MultiForgeServer(http.server.ThreadingHTTPServer):
    fj_pages: dict[str, tuple[dict[str, str], list[dict[str, Any]]]]
    bb_repos: dict[str, dict[str, Any]]
    bb_bare_dir: Path
    bb_projects: list[Any]
    notif_hits: list[dict[str, Any]]


class _MultiForgeHandler(http.server.BaseHTTPRequestHandler):
    server: _MultiForgeServer

    def log_message(self, format: str, *args: Any) -> None:
        _ = (format, args)

    def _send(
        self, code: int, body: Any, extra_headers: dict[str, str] | None = None
    ) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/fj/api/v1/user":
            self._send(200, {"login": "bot"})
            return
        if self.path in self.server.fj_pages:
            hdrs, items = self.server.fj_pages[self.path]
            self._send(200, items, hdrs)
            return
        if self.path.startswith("/bb/repositories/teamws/"):
            slug = self.path.rsplit("/", 1)[-1]
            repo = self.server.bb_repos.get(slug)
            self._send(200, repo) if repo else self._send(404, {})
            return
        if self.path == "/notif/hb":
            self.server.notif_hits.append(
                {"path": self.path, "auth": self.headers.get("Authorization", "")}
            )
            self._send(200, {"ok": True})
            return
        self._send(404, {})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        if self.path.startswith("/bb/repositories/teamws/"):
            payload = json.loads(raw)
            slug = self.path.rsplit("/", 1)[-1]
            self.server.bb_projects.append(payload.get("project"))
            target_bare = init_bare_repo(self.server.bb_bare_dir / f"{slug}.git")
            created = {
                "slug": slug,
                "full_name": f"teamws/{slug}",
                "is_private": payload["is_private"],
                "links": {"clone": [{"name": "ssh", "href": str(target_bare)}]},
            }
            self.server.bb_repos[slug] = created
            self._send(201, created)
            return
        if self.path == "/notif/ntfy":
            self.server.notif_hits.append(
                {
                    "path": self.path,
                    "content_type": self.headers.get("Content-Type", ""),
                    "auth": self.headers.get("Authorization", ""),
                    "title": self.headers.get("Title", ""),
                    "body": raw,
                }
            )
            self._send(200, {"delivered": True})
            return
        self._send(404, {})


@pytest.mark.integration
def test_e2e_forgejo_org_to_bitbucket_and_local_with_notifications_and_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """REQ-028, REQ-030..032, REQ-050..060: Forgejo org Link pagination -> Bitbucket+local + ntfy + cache."""
    bare1 = init_bare_repo(tmp_path / "fj-alpha.git")
    work1 = init_local_repo(tmp_path / "work1", origin=bare1)
    git(work1, "push", "-u", "origin", "main")

    bare2 = init_bare_repo(tmp_path / "fj-beta.git")
    work2 = init_local_repo(tmp_path / "work2", origin=bare2)
    git(work2, "push", "-u", "origin", "main")

    bb_bare_dir = tmp_path / "bb-created"
    local_backup_dir = tmp_path / "local-backups"
    cache_dir = tmp_path / "mirror-cache"

    server = _MultiForgeServer(("127.0.0.1", 0), _MultiForgeHandler)
    base = f"http://127.0.0.1:{server.server_port}"
    server.fj_pages = {
        "/fj/api/v1/orgs/acme/repos?page=1&limit=50": (
            {"Link": f'<{base}/fj/api/v1/orgs/acme/repos?page=2&limit=50>; rel="next"'},
            [{"name": "alpha", "ssh_url": str(bare1), "private": True, "empty": False}],
        ),
        "/fj/api/v1/orgs/acme/repos?page=2&limit=50": (
            {"Link": ""},
            [{"name": "beta", "ssh_url": str(bare2), "private": False, "empty": False}],
        ),
    }
    server.bb_repos = {}
    server.bb_bare_dir = bb_bare_dir
    server.bb_projects = []
    server.notif_hits = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("E2E_FJ_TOK", "fj-e2e-secret-123456")
        monkeypatch.setenv("E2E_BB_TOK", "bb-e2e-secret-123456")
        monkeypatch.setenv("E2E_NTFY_TOK", "ntfy-e2e-secret-123456")
        cfg_file = write_secure_config(
            tmp_path / "multi.toml",
            f"""
[defaults]
workers = 2
cache_dir = "{cache_dir}"

[providers.fj_org]
type = "forgejo"
base_url = "{base}/fj"
git_host = "forgejo.internal"
namespace = "acme"
token_env = "E2E_FJ_TOK"
allow_insecure_http = true
allow_private_network = true

[providers.bb_team]
type = "bitbucket"
base_url = "{base}/bb"
git_host = "bitbucket.org"
namespace = "teamws"
token_env = "E2E_BB_TOK"
project_key = "OPS"
allow_insecure_http = true
allow_private_network = true

[providers.local_bak]
type = "local"
path = "{local_backup_dir}"

[notifications]
heartbeat_url = "{base}/notif/hb"
ntfy_url = "{base}/notif/ntfy"
token_env = "E2E_NTFY_TOK"
allow_insecure_http = true
allow_private_network = true

[[mirrors]]
name = "acme-multi"
source = "fj_org"
targets = ["bb_team", "local_bak"]
create_missing = true
""",
        )

        # First run creates repos in Bitbucket (with project_key) & local bare, populates cache, fires ntfy
        assert (
            run_cli(
                ["mirror", "sync", "acme-multi", "--config", str(cfg_file), "--json"]
            )
            == 0
        )
        res1 = json.loads(capsys.readouterr().out)["data"]
        assert res1["summary"]["created"] == 4
        assert res1["summary"]["synced"] == 4
        assert server.bb_projects == [{"key": "OPS"}, {"key": "OPS"}]
        assert (local_backup_dir / "alpha.git" / "HEAD").is_file()
        assert (local_backup_dir / "beta.git" / "HEAD").is_file()
        assert (cache_dir / "fj_org" / "alpha.git" / "HEAD").is_file()

        ntfy_hit = next(h for h in server.notif_hits if h["path"] == "/notif/ntfy")
        assert ntfy_hit["content_type"] == "text/plain; charset=utf-8"
        assert ntfy_hit["auth"] == "Bearer ntfy-e2e-secret-123456"
        assert "mygit mirror sync OK" in ntfy_hit["body"]

        # Second run reuses persistent bare cache via git fetch --prune
        (work1 / "v2.txt").write_text("update\n", encoding="utf-8")
        git(work1, "add", "v2.txt")
        git(work1, "commit", "-m", "feat: incremental sync")
        git(work1, "push", "origin", "main")
        assert (
            run_cli(
                ["mirror", "sync", "acme-multi", "--config", str(cfg_file), "--json"]
            )
            == 0
        )
        capsys.readouterr()
        assert git(
            local_backup_dir / "alpha.git", "rev-parse", "refs/heads/main"
        ) == git(work1, "rev-parse", "HEAD")
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.integration
def test_e2e_stdlib_production_isolation() -> None:
    """REQ-054: Verify mygit imports and executes with zero third-party packages (python3 -I -S)."""
    repo_root = Path(__file__).resolve().parents[2]
    src_dir = repo_root / "src"
    probe = (
        f"import sys; sys.path.insert(0, {str(src_dir)!r}); "
        "import json, io, contextlib, mygit, mygit.cli; "
        "buf = io.StringIO(); "
        "rc = None\n"
        "with contextlib.redirect_stdout(buf):\n"
        "    rc = mygit.cli.run_cli(['capabilities', '--json'])\n"
        "assert rc == 0\n"
        "data = json.loads(buf.getvalue())\n"
        "assert data['ok'] is True and data['data']['version'] == mygit.__version__\n"
        "print('ISOLATED_OK', mygit.__version__)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "ISOLATED_OK" in completed.stdout
