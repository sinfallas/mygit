"""Round 4 convergence real-world proofs for SSRF IPv6 loopback, GitLab strictness, and timeout propagation."""

from __future__ import annotations

import ipaddress
import json
import socket
from pathlib import Path
from unittest.mock import patch

import pytest
from helpers import init_bare_repo, init_local_repo

from mygit.config import AppConfig, ProviderConfig
from mygit.context import ContextOptions, collect_repo_context
from mygit.daily import UpOptions, run_up_single
from mygit.daily_refresh import run_batch_subdirs
from mygit.errors import AuthNetworkError, ExitCode, MyGitError
from mygit.git_runner import GitResult, GitRunOptions, run_git_checked
from mygit.http_client import HttpResponse, _resolve_pinned_ip
from mygit.mirror import _update_bare_clone
from mygit.providers.gitlab import GitLabProvider
from mygit.release import (
    ReleasePlanOptions,
    ReleaseStartOptions,
    ReleaseTagOptions,
    TagRuntime,
    create_release_tag,
    plan_release,
    start_release,
)
from mygit.release_notes import ReleaseNotesOptions, collect_release_notes
from mygit.remotes import (
    PushOptions,
    RemoteSyncOptions,
    push_repository,
    sync_local_remotes,
)
from mygit.status_views import StatusAllOptions, collect_status_all


def test_r4_http_client_ipv6_loopback_and_dual_stack_localhost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-050: ::1 and dual-stack localhost work with opt-in, stay blocked by default, NAT64 stays blocked."""
    dual_stack_infos = [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 8080, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 8080)),
    ]
    def fake_getaddrinfo(
        host: str, port: int, *_args: object, **_kwargs: object
    ) -> list[tuple[object, ...]]:
        if host == "localhost":
            return dual_stack_infos
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (host, port, 0, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    # Default policy blocks ::1 / localhost
    with pytest.raises(AuthNetworkError, match="Blocked non-public"):
        _resolve_pinned_ip(
            "localhost", 8080, allow_local_loopback=False, allow_private_network=False
        )

    # Explicit loopback or private-network opt-in succeeds for dual-stack localhost and ::1
    assert (
        _resolve_pinned_ip(
            "localhost", 8080, allow_local_loopback=True, allow_private_network=False
        )
        == "::1"
    )
    assert (
        _resolve_pinned_ip(
            "localhost", 8080, allow_local_loopback=False, allow_private_network=True
        )
        == "::1"
    )
    assert (
        _resolve_pinned_ip(
            "::1", 8080, allow_local_loopback=True, allow_private_network=False
        )
        == "::1"
    )
    assert (
        _resolve_pinned_ip(
            "::1", 8080, allow_local_loopback=False, allow_private_network=True
        )
        == "::1"
    )

    # NAT64, RFC2765 IPv4-translated, and unspecified IPv6 remain ALWAYS blocked even with both opt-ins
    for always_blocked in (
        "64:ff9b::127.0.0.1",
        "64:ff9b::169.254.169.254",
        "::ffff:0:127.0.0.1",
        "::",
    ):
        addr = ipaddress.ip_address(always_blocked)
        assert addr.version == 6
        with pytest.raises(AuthNetworkError, match="Blocked"):
            _resolve_pinned_ip(
                always_blocked,
                8080,
                allow_local_loopback=True,
                allow_private_network=True,
            )


def test_r4_gitlab_monotonic_ascii_pagination_and_strict_namespace_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-008/REQ-010: GitLab rejects Unicode/non-monotonic X-Next-Page and malformed/bool namespace IDs."""
    monkeypatch.setenv("MYGIT_GL_R4_TOK", "glpat-r4-token-1234567890")
    cfg = ProviderConfig(
        name="gl-r4",
        provider_type="gitlab",
        git_host="gitlab.com",
        namespace="acme",
        token_env="MYGIT_GL_R4_TOK",
    )
    provider = GitLabProvider(cfg)

    # 1. Unicode digit ('²') in X-Next-Page raises AuthNetworkError (not ValueError)
    monkeypatch.setattr(
        "mygit.providers.gitlab.http_json_request",
        lambda spec: (
            HttpResponse(200, {}, "[]")
            if "per_page=1&" in spec.url
            else HttpResponse(200, {"x-next-page": "\u00b2"}, "[]")
        ),
    )
    with pytest.raises(AuthNetworkError, match="invalid X-Next-Page"):
        provider.list_repos()

    # 2. Non-monotonic X-Next-Page (page=1 -> next=1, or page=2 -> next=2) raises AuthNetworkError
    for bad_next in ("1", "0"):
        monkeypatch.setattr(
            "mygit.providers.gitlab.http_json_request",
            lambda spec, nxt=bad_next: (
                HttpResponse(200, {}, "[]")
                if "per_page=1&" in spec.url
                else HttpResponse(200, {"x-next-page": nxt}, "[]")
            ),
        )
        with pytest.raises(AuthNetworkError, match="invalid X-Next-Page"):
            provider.list_repos()

    # 3. Direct & search namespace ID validation rejects bool, None, non-ASCII digits, and garbage
    for bad_id in (True, False, None, "abc", "\u00b2", ["1"]):
        monkeypatch.setattr(
            "mygit.providers.gitlab.http_json_request",
            lambda _spec, raw_id=bad_id: HttpResponse(
                200, {}, json.dumps({"id": raw_id, "full_path": "acme"})
            ),
        )
        with pytest.raises(AuthNetworkError, match="invalid namespace id"):
            provider.create_repo("demo", private=True)

        monkeypatch.setattr(
            "mygit.providers.gitlab.http_json_request",
            lambda spec, raw_id=bad_id: (
                HttpResponse(404, {}, "{}")
                if "/namespaces/acme" in spec.url
                else HttpResponse(
                    200, {}, json.dumps([{"id": raw_id, "full_path": "acme"}])
                )
            ),
        )
        with pytest.raises(AuthNetworkError, match="invalid namespace id"):
            provider.create_repo("demo", private=True)

    # Valid string ASCII digits namespace id still works
    monkeypatch.setattr(
        "mygit.providers.gitlab.http_json_request",
        lambda spec: (
            HttpResponse(200, {}, json.dumps({"id": "42", "full_path": "acme"}))
            if "/namespaces/acme" in spec.url
            else HttpResponse(
                201,
                {},
                json.dumps(
                    {
                        "name": "demo",
                        "path": "demo",
                        "path_with_namespace": "acme/demo",
                        "ssh_url_to_repo": "git@gitlab.com:acme/demo.git",
                        "visibility": "private",
                    }
                ),
            )
        ),
    )
    created = provider.create_repo("demo", private=True)
    assert created.name == "demo"


def test_r4_status_all_and_batch_isolate_is_git_repo_timeout_and_propagate_timeout(
    tmp_path: Path,
) -> None:
    """REQ-004/REQ-026: Stalled is_git_repo probe is isolated per subdir and uses configured timeout."""
    ok_repo = init_local_repo(tmp_path / "a-healthy")
    bad_repo = init_local_repo(tmp_path / "b-stalled")
    seen_timeouts: list[int] = []

    from mygit.git_runner import is_git_repo as real_is_git_repo

    def flaky_is_git_repo(path: Path, *, timeout_sec: int = 300) -> bool:
        seen_timeouts.append(timeout_sec)
        if path.resolve() == bad_repo.resolve():
            raise MyGitError(
                "git rev-parse timed out after 17s", code=ExitCode.GENERIC_ERROR
            )
        return real_is_git_repo(path, timeout_sec=timeout_sec)

    with patch("mygit.status_views.is_git_repo", side_effect=flaky_is_git_repo):
        status_data = collect_status_all(
            tmp_path, StatusAllOptions(workers=2, timeout_sec=17)
        )
    by_name = {row["repo"]: row for row in status_data["repos"]}
    assert "a-healthy" in by_name
    assert "error" not in by_name["a-healthy"]
    assert "b-stalled" in by_name
    assert "timed out" in by_name["b-stalled"]["error"]
    assert seen_timeouts
    assert all(t == 17 for t in seen_timeouts)

    seen_timeouts.clear()
    with patch("mygit.daily_refresh.is_git_repo", side_effect=flaky_is_git_repo):
        batch = run_batch_subdirs(
            tmp_path,
            lambda r: {"repo": str(r), "status": "ok", "exit_code": 0},
            workers=2,
            timeout_sec=23,
        )
    assert batch["failed"] == 1
    assert batch["exit_code"] == int(ExitCode.PARTIAL_FAILURE)
    statuses = {Path(e["repo"]).name: e["status"] for e in batch["entries"]}
    assert statuses[ok_repo.name] == "ok"
    assert statuses[bad_repo.name] == "failed"
    assert seen_timeouts
    assert all(t == 23 for t in seen_timeouts)


def test_r4_timeout_propagation_across_git_workflows(tmp_path: Path) -> None:
    """REQ-056: Custom timeout_sec propagates to list_remotes, release helpers, context, and mirror show-ref."""
    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "work")
    run_git_checked(["remote", "add", "origin", str(bare)], GitRunOptions(cwd=repo))
    run_git_checked(["push", "-u", "origin", "HEAD"], GitRunOptions(cwd=repo))
    run_git_checked(["tag", "-a", "v0.1.0", "-m", "v0.1.0"], GitRunOptions(cwd=repo))
    (repo / "feat.txt").write_text("hello\n", encoding="utf-8")
    run_git_checked(["add", "feat.txt"], GitRunOptions(cwd=repo))
    run_git_checked(["commit", "-m", "feat: add item"], GitRunOptions(cwd=repo))

    recorded: list[tuple[list[str], int]] = []
    from mygit import git_runner as gr

    real_run_git = gr.run_git

    def spy_run_git(
        args: list[str], options: GitRunOptions | None = None
    ) -> GitResult:
        opts = options or GitRunOptions()
        recorded.append((list(args), opts.timeout_sec))
        return real_run_git(args, opts)

    custom_timeout = 47
    cfg = AppConfig(
        config_path=tmp_path / "config.toml",
        providers={
            "gh": ProviderConfig(
                name="gh",
                provider_type="github",
                git_host="github.com",
                namespace="acme",
            )
        }
    )

    with (
        patch("mygit.git_runner.run_git", side_effect=spy_run_git),
        patch("mygit.release.run_git", side_effect=spy_run_git),
        patch("mygit.release_notes.run_git", side_effect=spy_run_git),
        patch("mygit.mirror.run_git", side_effect=spy_run_git),
    ):
        collect_repo_context(repo, ContextOptions(timeout_sec=custom_timeout))
        run_up_single(
            repo,
            cfg.safety,
            UpOptions(dry_run=True, timeout_sec=custom_timeout),
        )
        push_repository(repo, PushOptions(dry_run=True, timeout_sec=custom_timeout))
        sync_local_remotes(
            repo, cfg, RemoteSyncOptions(dry_run=True, timeout_sec=custom_timeout)
        )
        plan_release(
            repo,
            ReleasePlanOptions(
                release_type="feat", no_fetch=True, timeout_sec=custom_timeout
            ),
        )
        collect_release_notes(repo, ReleaseNotesOptions(timeout_sec=custom_timeout))
        start_release(
            repo,
            ReleaseStartOptions(
                release_type="feat", no_fetch=True, timeout_sec=custom_timeout
            ),
            cfg.safety,
        )
        create_release_tag(
            repo,
            ReleaseTagOptions(
                dry_run=True, no_fetch=True, no_edit=True, timeout_sec=custom_timeout
            ),
            cfg.safety,
            runtime=TagRuntime(interactive=False),
        )
        _update_bare_clone(tmp_path / "mirror.git", str(bare), custom_timeout)

    assert recorded
    mismatched: list[tuple[list[str], int]] = [
        (args, t) for args, t in recorded if t != custom_timeout
    ]
    assert not mismatched, (
        f"Calls did not receive timeout_sec={custom_timeout}: {mismatched}"
    )
