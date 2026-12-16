"""E2E integration test: self-hosted GitLab -> GitHub mirroring with real bare Git + local HTTP."""

from __future__ import annotations

import http.server
import json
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
