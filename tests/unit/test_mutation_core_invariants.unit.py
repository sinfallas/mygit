# SPDX-License-Identifier: GPL-2.0-only
"""Fast direct unit invariant tests across all 9 mutmut-covered core modules."""

from __future__ import annotations

import errno
import http.client
import ipaddress
import os
import signal
import ssl
import stat
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import pytest

from mygit import (
    config_validation,
    errors,
    fs_safety,
    git_runner,
    http_client,
    safety,
    safety_staged,
    tokens,
    worktree_ops,
)
from mygit.config import ProviderConfig, SafetyConfig


# ---------------------------------------------------------------------------
# 1. errors.py
# ---------------------------------------------------------------------------
def test_errors_codes_exceptions_and_redaction_invariants() -> None:
    """Assert exact ExitCode values, descriptions, error metadata, and all secret patterns."""
    assert errors.ExitCode.OK == 0
    assert errors.ExitCode.GENERIC_ERROR == 1
    assert errors.ExitCode.USAGE_OR_CONFIG == 2
    assert errors.ExitCode.AUTH_OR_NETWORK == 4
    assert errors.ExitCode.PARTIAL_FAILURE == 5
    assert errors.ExitCode.GUARDRAIL_BLOCKED == 6
    assert errors.EXIT_CODE_DESCRIPTIONS == {
        0: "Success",
        1: "Generic or unexpected error",
        2: "Invalid usage or configuration error",
        4: "Authentication, SSH, network, or API error",
        5: "Partial failure in batch operation",
        6: "Blocked by safety guardrail or missing confirmation",
    }

    base = errors.MyGitError("boom", code=errors.ExitCode.PARTIAL_FAILURE, hint="h")
    assert str(base) == "boom"
    assert base.code == errors.ExitCode.PARTIAL_FAILURE
    assert base.hint == "h"
    assert base.details == {}

    cfg_err = errors.ConfigError("bad cfg", hint="fix")
    assert cfg_err.code == errors.ExitCode.USAGE_OR_CONFIG
    assert cfg_err.hint == "fix"

    auth_err = errors.AuthNetworkError("no net", hint="retry")
    assert auth_err.code == errors.ExitCode.AUTH_OR_NETWORK
    assert auth_err.hint == "retry"

    guard_err = errors.GuardrailError("stop", hint="flag", details={"k": 1})
    assert guard_err.code == errors.ExitCode.GUARDRAIL_BLOCKED
    assert guard_err.hint == "flag"
    assert guard_err.details == {"k": 1}
    assert errors.GuardrailError("stop").details == {}

    samples = [
        ("ghp_" + "a" * 20, "***REDACTED***"),
        ("github_pat_" + "b" * 22, "***REDACTED***"),
        ("glpat-" + "c" * 18, "***REDACTED***"),
        ("pypi-" + "d" * 18, "***REDACTED***"),
        ("npm_" + "e" * 22, "***REDACTED***"),
        ("AKIA" + "1" * 16, "***REDACTED***"),
        ("xoxb-" + "f" * 12, "***REDACTED***"),
        ("AIza" + "g" * 32, "***REDACTED***"),
        ("sk-" + "h" * 22, "***REDACTED***"),
        (
            "-----BEGIN "
            + "RSA PRIVATE KEY-----\nabc\n-----END "
            + "RSA PRIVATE KEY-----",
            "***REDACTED***",
        ),
        ("-----BEGIN " + "EC PRIVATE KEY-----", "***REDACTED***"),
        ("Authorization: Bearer s3cr3tVal", "Authorization: Bearer ***REDACTED***"),
        ("Private-Token: tok999", "Private-Token: ***REDACTED***"),
        (
            "https://alice:pass123@git.example/repo.git",
            "https://alice:***REDACTED***@git.example/repo.git",
        ),
    ]
    for raw, expected in samples:
        assert errors.redact_secrets(raw) == expected

    # Extra secrets require len >= 4
    assert errors.redact_secrets("abc xyz1", ("abc", "xyz1")) == "abc ***REDACTED***"
    assert errors.redact_secrets("abcd", ("abcd",)) == "***REDACTED***"

    nested = {
        "Authorization: Bearer tok123": ["glpat-" + "z" * 16, ("sk-" + "y" * 22, 42)],
        99: "plain",
    }
    redacted = errors.redact_value(nested, extra_secrets=("plain",))
    assert redacted == {
        "Authorization: Bearer ***REDACTED***": [
            "***REDACTED***",
            ("***REDACTED***", 42),
        ],
        99: "***REDACTED***",
    }
    assert isinstance(redacted["Authorization: Bearer ***REDACTED***"][1], tuple)


# ---------------------------------------------------------------------------
# 2. config_validation.py
# ---------------------------------------------------------------------------
def test_config_validation_all_guards_and_messages(tmp_path: Path) -> None:
    """Assert strict type helpers, allowed keys, slug/path/id checks, and SSH URL builder."""
    assert config_validation.as_strict_bool("flag", None, False) is False
    assert config_validation.as_strict_bool("flag", True, False) is True
    with pytest.raises(errors.ConfigError) as b_exc:
        config_validation.as_strict_bool("flag", 1, False)
    assert str(b_exc.value) == "flag must be a boolean (true/false)."

    assert config_validation.as_strict_int("num", None, 9) == 9
    assert config_validation.as_strict_int("num", 0, 9) == 0
    with pytest.raises(errors.ConfigError) as i_exc:
        config_validation.as_strict_int("num", False, 9)
    assert str(i_exc.value) == "num must be an integer."
    with pytest.raises(errors.ConfigError):
        config_validation.as_strict_int("num", "3", 9)

    assert config_validation.as_strict_str("name", None, "x") == "x"
    assert config_validation.as_strict_str("name", " val ") == "val"
    with pytest.raises(errors.ConfigError) as s_exc:
        config_validation.as_strict_str("name", 5)
    assert str(s_exc.value) == "name must be a string."

    config_validation.validate_allowed_keys("[s]", {"a": 1}, frozenset({"a", "b"}))
    with pytest.raises(errors.ConfigError) as k_exc:
        config_validation.validate_allowed_keys(
            "[s]", {"z": 1, "m": 2, "a": 3}, frozenset({"a"})
        )
    assert str(k_exc.value) == "Unknown configuration key(s) in [s]: m, z."
    assert k_exc.value.hint == "Remove or fix misspelled keys in config.toml."

    for bad_slug in ("", ".", "..", ".git", "-opt", "a/b", "a\\b", "a..b", "a\nb"):
        with pytest.raises(errors.ConfigError) as sl_exc:
            config_validation.validate_repo_slug(bad_slug, label="slug")
        assert str(sl_exc.value) == f"Invalid slug: '{bad_slug}'."
    assert config_validation.validate_repo_slug("my-app_1.2") == "my-app_1.2"

    for bad_path in ("", "a\\b", "a\x00b", "a/../b", "a//b", "-x/y"):
        with pytest.raises(errors.ConfigError) as rp_exc:
            config_validation.validate_repo_path(bad_path, label="path")
        assert "Invalid path:" in str(rp_exc.value)
    assert config_validation.validate_repo_path("grp/sub/repo") == "grp/sub/repo"

    config_validation.validate_safe_identifier("host:80", "host", forbid_colon=False)
    for bad_id in ("-h", "a b", "u@h", "a\tb"):
        with pytest.raises(errors.ConfigError) as id_exc:
            config_validation.validate_safe_identifier(bad_id, "host")
        assert str(id_exc.value) == f"Invalid host: '{bad_id}'."
    with pytest.raises(errors.ConfigError) as col_exc:
        config_validation.validate_safe_identifier("u:p", "user", forbid_colon=True)
    assert str(col_exc.value) == "Invalid user: 'u:p'."

    safe_child = config_validation.safe_repo_child_path(
        tmp_path, "demo", suffix=".git", label="repo"
    )
    assert safe_child == (tmp_path / "demo.git").resolve()

    local_p = ProviderConfig("loc", "local", "local", "", local_path=tmp_path)
    assert config_validation.build_ssh_url(local_p, "/demo.git/") == str(
        tmp_path / "demo.git"
    )
    gh_std = ProviderConfig("gh", "github", "github.com", "org", ssh_user="git")
    assert (
        config_validation.build_ssh_url(gh_std, "app.git")
        == "git@github.com:org/app.git"
    )
    assert (
        config_validation.build_ssh_url(gh_std, "grp/sub/app")
        == "git@github.com:grp/sub/app.git"
    )
    gh_port = ProviderConfig(
        "gh", "github", "git.example", "/org/", ssh_user="u", ssh_port=2222
    )
    assert (
        config_validation.build_ssh_url(gh_port, "app")
        == "ssh://u@git.example:2222/org/app.git"
    )


# ---------------------------------------------------------------------------
# 3. tokens.py
# ---------------------------------------------------------------------------
def test_tokens_env_file_and_cmd_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Assert token precedence, 0600 enforcement, stripped env, timeouts, and exact errors."""
    tok_file = tmp_path / "tok"
    tok_file.write_text("  line1-secret  \nsecond\n", encoding="utf-8")
    os.chmod(tok_file, 0o600)

    # Env wins over file and cmd
    monkeypatch.setenv("MYGIT_TEST_TOK", " env-tok ")
    p_all = ProviderConfig(
        "gh",
        "github",
        "github.com",
        "alice",
        token_env="MYGIT_TEST_TOK",
        token_file=tok_file,
        token_cmd=("echo", "cmd-tok"),
    )
    assert tokens.resolve_provider_token(p_all) == "env-tok"

    # File fallback when env absent
    monkeypatch.delenv("MYGIT_TEST_TOK", raising=False)
    assert tokens.resolve_provider_token(p_all) == "line1-secret"

    # Empty file falls through to cmd
    tok_file.write_text("   \n", encoding="utf-8")
    with (
        patch("mygit.tokens.shutil.which", return_value="/usr/bin/echo"),
        patch("mygit.tokens.subprocess.run") as mock_run,
    ):
        mock_run.return_value = subprocess.CompletedProcess(
            ["/usr/bin/echo", "cmd-tok"], 0, stdout="  from-cmd \nnext\n", stderr=""
        )
        assert tokens.resolve_provider_token(p_all) == "from-cmd"
        call_args, call_kwargs = mock_run.call_args
        assert call_args[0] == ["/usr/bin/echo", "cmd-tok"]
        assert call_kwargs["capture_output"] is True
        assert call_kwargs["text"] is True
        assert call_kwargs["timeout"] == tokens.TOKEN_CMD_TIMEOUT_SEC
        assert call_kwargs["check"] is False
        assert "GITHUB_TOKEN" not in call_kwargs["env"]

    # Bad permissions (0644) -> ConfigError with exact hint
    os.chmod(tok_file, 0o644)
    with pytest.raises(errors.ConfigError) as perm_exc:
        tokens.resolve_provider_token(
            ProviderConfig("gh", "github", "github.com", "a", token_file=tok_file)
        )
    assert "0o644" in str(perm_exc.value)
    assert perm_exc.value.hint == f"Run: chmod 600 {tok_file}"

    # Missing file -> AuthNetworkError with exact hint
    missing = tmp_path / "missing-tok"
    with pytest.raises(errors.AuthNetworkError) as miss_exc:
        tokens.resolve_provider_token(
            ProviderConfig("gh", "github", "github.com", "a", token_file=missing)
        )
    assert str(missing) in str(miss_exc.value)
    assert (
        miss_exc.value.hint
        == "Create a regular token file with mode 0600 or update config.toml."
    )


def test_tokens_cmd_errors_and_missing_sources() -> None:
    """Assert token_cmd failure modes (missing bin, timeout, OSError, non-zero rc) and hints."""
    p_cmd = ProviderConfig(
        "gh", "github", "github.com", "a", token_cmd=("secret-tool", "lookup", "k")
    )
    with patch("mygit.tokens.shutil.which", return_value=None):
        with pytest.raises(errors.AuthNetworkError) as nb_exc:
            tokens.resolve_provider_token(p_cmd)
        assert (
            str(nb_exc.value) == "token_cmd executable not found in PATH: secret-tool"
        )
        assert (
            nb_exc.value.hint
            == "Install 'secret-tool' or update token_cmd in config.toml."
        )

    with (
        patch("mygit.tokens.shutil.which", return_value="/bin/secret-tool"),
        patch(
            "mygit.tokens.subprocess.run",
            side_effect=subprocess.TimeoutExpired("secret-tool", 10),
        ),
    ):
        with pytest.raises(errors.AuthNetworkError) as to_exc:
            tokens.resolve_provider_token(p_cmd)
        assert str(to_exc.value) == "token_cmd 'secret-tool' timed out after 10s."

    with (
        patch("mygit.tokens.shutil.which", return_value="/bin/secret-tool"),
        patch("mygit.tokens.subprocess.run", side_effect=OSError("exec denied")),
    ):
        with pytest.raises(errors.AuthNetworkError) as os_exc:
            tokens.resolve_provider_token(p_cmd)
        assert (
            str(os_exc.value)
            == "token_cmd 'secret-tool' failed to execute: exec denied"
        )

    long_err = "E" * 200
    with (
        patch("mygit.tokens.shutil.which", return_value="/bin/secret-tool"),
        patch(
            "mygit.tokens.subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, stdout="", stderr=long_err),
        ),
    ):
        with pytest.raises(errors.AuthNetworkError) as rc1_exc:
            tokens.resolve_provider_token(p_cmd)
        assert str(rc1_exc.value) == f"token_cmd exited with status 1: {'E' * 160}."
        assert (
            rc1_exc.value.hint
            == "Verify your password manager or keyring session is unlocked."
        )

    with (
        patch("mygit.tokens.shutil.which", return_value="/bin/secret-tool"),
        patch(
            "mygit.tokens.subprocess.run",
            return_value=subprocess.CompletedProcess([], 2, stdout="", stderr=""),
        ),
    ):
        with pytest.raises(errors.AuthNetworkError) as rc2_exc:
            tokens.resolve_provider_token(p_cmd)
        assert str(rc2_exc.value) == "token_cmd exited with status 2."

    # Empty stdout + missing sources formatting
    with (
        patch("mygit.tokens.shutil.which", return_value="/bin/secret-tool"),
        patch(
            "mygit.tokens.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout="  ", stderr=""),
        ),
    ):
        with pytest.raises(errors.AuthNetworkError) as empty_exc:
            tokens.resolve_provider_token(
                ProviderConfig(
                    "gh",
                    "github",
                    "github.com",
                    "a",
                    token_env="ABSENT_ENV",
                    token_cmd=("secret-tool",),
                )
            )
        assert (
            str(empty_exc.value)
            == "Missing authentication token for provider 'gh' (env:ABSENT_ENV, cmd:secret-tool)."
        )
        assert (
            empty_exc.value.hint
            == "Export the token env var, populate the 0600 token_file, or check token_cmd."
        )

    with pytest.raises(errors.AuthNetworkError) as none_exc:
        tokens.resolve_provider_token(ProviderConfig("gh", "github", "github.com", "a"))
    assert (
        str(none_exc.value)
        == "Provider 'gh' defines no token_env, token_file, or token_cmd."
    )
    assert (
        none_exc.value.hint
        == "Configure token_env, token_file (0600), or token_cmd in config.toml."
    )


# ---------------------------------------------------------------------------
# 4. fs_safety.py
# ---------------------------------------------------------------------------
def test_fs_safety_invariants(tmp_path: Path) -> None:
    """Assert worker bounds, env stripping, atomic write, O_NOFOLLOW, porcelain, and flock."""
    assert fs_safety.validate_workers(1) == 1
    assert fs_safety.validate_workers(32) == 32
    for bad in (0, -1, 33, True, False):
        with pytest.raises(errors.ConfigError) as w_exc:
            fs_safety.validate_workers(bad, label="jobs")
        assert str(w_exc.value) == "jobs must be between 1 and 32."

    env_in = {
        "PATH": "/usr/bin",
        "GITHUB_TOKEN": "a",
        "GIT_EXTERNAL_DIFF": "evil",
        "MYGIT_CUSTOM_TOKEN": "b",
        "MYGIT_OTHER": "keep",
        "EXTRA_SECRET": "c",
    }
    stripped = fs_safety.strip_sensitive_env(env_in, extra_keys=("EXTRA_SECRET", ""))
    assert stripped == {"PATH": "/usr/bin", "MYGIT_OTHER": "keep"}

    new_dir = tmp_path / "priv"
    fs_safety.ensure_private_dir(new_dir)
    assert stat.S_IMODE(new_dir.stat().st_mode) == 0o700
    os.chmod(new_dir, 0o500)
    fs_safety.ensure_private_dir(new_dir)
    assert stat.S_IMODE(new_dir.stat().st_mode) == 0o500
    os.chmod(new_dir, 0o700)

    target = tmp_path / "nested" / "file.txt"
    assert fs_safety.read_file_mode(target, default=0o640) == 0o640
    fs_safety.atomic_write_text(target, "hello", mode=0o600)
    assert fs_safety.read_file_mode(target) == 0o600
    content, mode = fs_safety.read_regular_nofollow(target)
    assert content == "hello"
    assert mode == 0o600

    # Cleanup temp file on write failure
    with (
        patch("mygit.fs_safety.os.replace", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        fs_safety.atomic_write_text(target, "fail", mode=0o600)
    assert list(target.parent.glob(".file.txt.*")) == []

    # Reject symlink and directory in read_regular_nofollow
    sym = tmp_path / "sym.txt"
    sym.symlink_to(target)
    with pytest.raises(OSError, match="symbolic link"):
        fs_safety.read_regular_nofollow(sym)
    with pytest.raises(OSError, match="Not a regular file"):
        fs_safety.read_regular_nofollow(new_dir)

    assert fs_safety.extract_bracket_metric("ahead 3, behind 2", "ahead ") == 3
    assert fs_safety.extract_bracket_metric("ahead 3, behind 2", "behind ") == 2
    assert fs_safety.extract_bracket_metric("gone", "ahead ") == 0
    assert fs_safety.parse_ahead_behind(
        "## main...origin/main [ahead 4, behind 1]"
    ) == (
        4,
        1,
    )
    assert fs_safety.parse_ahead_behind("## main") == (0, 0)
    assert fs_safety.parse_porcelain_counts(["?? u", "M  s", " M w", "MM b", "x"]) == {
        "staged": 2,
        "unstaged": 2,
        "untracked": 1,
    }

    cache_dir = tmp_path / "cache"
    cache_file = cache_dir / "state.json"
    with fs_safety.locked_cache_path(cache_dir, "state", cache_file) as yielded:
        assert yielded == cache_file
        assert stat.S_IMODE((cache_dir / ".state.lock").stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# 5. http_client.py
# ---------------------------------------------------------------------------
def test_http_client_url_ip_and_connection_invariants() -> None:
    """Assert URL redaction, IP/metadata rules, same-origin, and pinned connection cleanup."""
    assert (
        http_client.redact_url("https://u:p@example.com:8443/v1?tok=1#f")
        == "https://example.com:8443/v1"
    )
    assert (
        http_client.redact_url("https://[::1]:8443/v1?x=1") == "https://[::1]:8443/v1"
    )
    assert http_client.redact_url("/rel/path?k=v#frag") == "/rel/path"
    assert http_client.redact_url("http://[::1") == "<invalid-url>"

    mapped = ipaddress.ip_address("::ffff:169.254.169.254")
    assert http_client._unwrap_ip(mapped) == ipaddress.ip_address("169.254.169.254")
    assert http_client._is_metadata_host("Metadata.Google.Internal.") is True
    assert http_client._is_metadata_host("169.254.169.254") is True
    assert http_client._is_metadata_host("100.100.100.200") is True
    assert http_client._is_metadata_host("fd00:ec2::254") is True
    assert http_client._is_metadata_host("api.github.com") is False

    assert http_client._effective_port(urlsplit("https://a.test/x")) == 443
    assert http_client._effective_port(urlsplit("http://a.test/x")) == 80
    assert http_client._effective_port(urlsplit("https://a.test:9443/x")) == 9443

    assert (
        http_client.validate_same_origin(
            "https://api.test/v1", "https://api.test:443/v2"
        )
        == "https://api.test:443/v2"
    )
    with pytest.raises(errors.AuthNetworkError, match="Refusing cross-origin API"):
        http_client.validate_same_origin("https://api.test/v1", "https://evil.test/v2")
    with pytest.raises(errors.AuthNetworkError, match="Refusing cross-origin API"):
        http_client.validate_same_origin("https://api.test/v1", "/relative-only")

    with patch("mygit.http_client.socket.getaddrinfo", side_effect=OSError("nxdomain")):
        with pytest.raises(errors.AuthNetworkError, match="DNS resolution failed"):
            http_client._lookup_host_infos("bad.test", 443)
    with patch("mygit.http_client.socket.getaddrinfo", return_value=[]):
        with pytest.raises(errors.AuthNetworkError, match="No IP addresses resolved"):
            http_client._lookup_host_infos("empty.test", 443)

    with pytest.raises(errors.AuthNetworkError, match="Blocked link-local metadata"):
        http_client._resolve_pinned_ip("metadata.goog.", 443, allow_local_loopback=True)

    # _PinnedHTTPSConnection MUST close raw_sock when wrap_socket fails (prevents FD leak)
    fake_sock = MagicMock()
    bad_ctx = MagicMock()
    bad_ctx.wrap_socket.side_effect = ssl.SSLError("handshake failed")
    conn_tls = http_client._PinnedHTTPSConnection("forge.test", port=443, timeout=5)
    conn_tls.pinned_ip = "93.184.216.34"
    conn_tls.tls_context = bad_ctx
    with (
        patch(
            "mygit.http_client.socket.create_connection", return_value=fake_sock
        ) as create_conn,
        pytest.raises(ssl.SSLError, match="handshake failed"),
    ):
        conn_tls.connect()
    create_conn.assert_called_once_with(("93.184.216.34", 443), 5)
    bad_ctx.wrap_socket.assert_called_once_with(fake_sock, server_hostname="forge.test")
    fake_sock.close.assert_called_once()

    # _PinnedHTTPConnection pins to pinned_ip
    conn_http = http_client._PinnedHTTPConnection("forge.test", port=80, timeout=3)
    conn_http.pinned_ip = "127.0.0.1"
    with patch(
        "mygit.http_client.socket.create_connection", return_value=fake_sock
    ) as create_http:
        conn_http.connect()
    create_http.assert_called_once_with(("127.0.0.1", 80), 3)
    assert conn_http.sock is fake_sock


def test_http_client_encoding_response_redirects_and_ok_invariants() -> None:
    """Assert payload encoding, response byte limits, redirects, retry, and JSON validation."""
    with pytest.raises(errors.AuthNetworkError, match="Disallowed or invalid API URL"):
        http_client._validate_request_url(
            http_client.HttpRequestSpec("GET", "http://example.com", {})
        )
    with pytest.raises(errors.AuthNetworkError, match="Blocked link-local metadata"):
        http_client._validate_request_url(
            http_client.HttpRequestSpec("GET", "https://169.254.169.254/x", {})
        )

    body_none, hdr_none = http_client._encode_body_and_headers(
        http_client.HttpRequestSpec("GET", "https://a.test", {"X-A": "1"})
    )
    assert body_none is None
    assert hdr_none == {"Accept": "application/json", "X-A": "1"}

    body_str, hdr_str = http_client._encode_body_and_headers(
        http_client.HttpRequestSpec("POST", "https://a.test", {}, payload="hello")
    )
    assert body_str == b"hello"
    assert hdr_str["Content-Type"] == "text/plain; charset=utf-8"

    body_json, hdr_json = http_client._encode_body_and_headers(
        http_client.HttpRequestSpec("POST", "https://a.test", {}, payload={"a": 1})
    )
    assert body_json == b'{"a": 1}'
    assert hdr_json["Content-Type"] == "application/json"

    # Response size limit exact boundary: == max_bytes passes, max_bytes+1 fails
    ok_raw = MagicMock(status=200)
    ok_raw.read.return_value = b"1234"
    ok_raw.getheaders.return_value = [("X-Test", "Val")]
    parsed_ok = http_client._read_http_response(ok_raw, max_bytes=4)
    assert parsed_ok.status == 200
    assert parsed_ok.headers == {"x-test": "Val"}
    assert parsed_ok.body == "1234"

    too_big = MagicMock(status=200)
    too_big.read.return_value = b"12345"
    with pytest.raises(errors.AuthNetworkError, match="exceeded maximum allowed size"):
        http_client._read_http_response(too_big, max_bytes=4)

    # Redirect predicates
    get_spec = http_client.HttpRequestSpec("GET", "https://a.test/1", {})
    post_spec = http_client.HttpRequestSpec("POST", "https://a.test/1", {})
    no_redir = http_client.HttpRequestSpec(
        "GET", "https://a.test/1", {}, follow_redirects=False
    )
    r302 = http_client.HttpResponse(302, {"location": "/2"}, "")
    r307 = http_client.HttpResponse(307, {"location": "/2"}, "")
    r302_empty = http_client.HttpResponse(302, {}, "")
    assert http_client._should_follow_redirect(get_spec, r302) is True
    assert http_client._should_follow_redirect(post_spec, r302) is False
    assert http_client._should_follow_redirect(post_spec, r307) is True
    assert http_client._should_follow_redirect(no_redir, r302) is False
    assert http_client._should_follow_redirect(get_spec, r302_empty) is False

    # retry_delay_sec boundaries
    assert http_client.retry_delay_sec({"retry-after": "-5"}, 0) == 0.0
    assert http_client.retry_delay_sec({"retry-after": "2.5"}, 0) == 2.5
    assert http_client.retry_delay_sec({"retry-after": "50"}, 0) == 10.0
    assert http_client.retry_delay_sec({}, 0) == 0.5
    assert http_client.retry_delay_sec({}, 1) == 1.0
    assert http_client.retry_delay_sec({}, 10) == 10.0

    # _single_http_call closes connection and redacts secrets on error
    fake_conn = MagicMock()
    fake_conn.request.side_effect = http.client.HTTPException("secret-tok-999 boom")
    spec_sec = http_client.HttpRequestSpec(
        "GET", "https://a.test?k=1", {}, secrets=("secret-tok-999",)
    )
    with (
        patch("mygit.http_client._make_connection", return_value=fake_conn),
        pytest.raises(errors.AuthNetworkError) as net_exc,
    ):
        http_client._single_http_call(urlsplit(spec_sec.url), spec_sec)
    assert "secret-tok-999" not in str(net_exc.value)
    assert "***REDACTED***" in str(net_exc.value)
    fake_conn.close.assert_called_once()

    # ensure_http_ok variants
    assert http_client.ensure_http_ok(
        http_client.HttpResponse(201, {}, '{"ok": 1}'),
        provider_name="gh",
        ok_statuses=(200, 201),
    ) == {"ok": 1}
    assert (
        http_client.ensure_http_ok(
            http_client.HttpResponse(200, {}, "   "), provider_name="gh"
        )
        == {}
    )
    with pytest.raises(errors.AuthNetworkError, match="returned invalid JSON"):
        http_client.ensure_http_ok(
            http_client.HttpResponse(200, {}, "{bad"), provider_name="gh"
        )
    with pytest.raises(errors.AuthNetworkError) as bad_st:
        http_client.ensure_http_ok(
            http_client.HttpResponse(500, {}, "tok-xyz " + "A" * 250),
            provider_name="gh",
            secrets=("tok-xyz",),
        )
    assert "tok-xyz" not in str(bad_st.value)
    assert "HTTP 500" in str(bad_st.value)


# ---------------------------------------------------------------------------
# 6. git_runner.py
# ---------------------------------------------------------------------------
def test_git_runner_env_validation_and_parsers_invariants() -> None:
    """Assert Git URL validation, hardened config injection, error classifiers, and parsers."""
    for bad_url in (
        "",
        "   ",
        "-oProxyCommand=x",
        "ext::sh -c id",
        "fd::1",
        "file:///etc/passwd",
        "https://a\nb",
    ):
        with pytest.raises(errors.GuardrailError) as u_exc:
            git_runner.validate_git_url(bad_url)
        assert u_exc.value.hint == (
            "Use https://, ssh://, git://, or SCP-style user@host:repo.git URLs."
        )
    assert (
        git_runner.validate_git_url("file:///tmp/repo.git", allow_file_scheme=True)
        == "file:///tmp/repo.git"
    )
    assert (
        git_runner.validate_git_url("https://github.com/org/repo.git")
        == "https://github.com/org/repo.git"
    )

    with patch("mygit.git_runner.sys.stdin") as fake_stdin:
        fake_stdin.isatty.return_value = True
        assert git_runner.is_interactive() is True
        fake_stdin.isatty.side_effect = ValueError("closed")
        assert git_runner.is_interactive() is False

    env_non_tty: dict[str, str] = {"GIT_SSH_COMMAND": "ssh -i /key"}
    git_runner._apply_non_tty_env(env_non_tty)
    assert env_non_tty["GIT_TERMINAL_PROMPT"] == "0"
    assert env_non_tty["GIT_SSH_COMMAND"] == (
        "ssh -i /key -o BatchMode=yes -o ConnectTimeout=15"
    )
    # Does not duplicate BatchMode=yes if already present
    git_runner._apply_non_tty_env(env_non_tty)
    assert env_non_tty["GIT_SSH_COMMAND"].count("BatchMode=yes") == 1

    env_bad_cnt = {"GIT_CONFIG_COUNT": "not-an-int"}
    git_runner._inject_hardened_git_config(env_bad_cnt, allow_repo_hooks=False)
    assert env_bad_cnt["GIT_CONFIG_COUNT"] == "4"
    assert env_bad_cnt["GIT_CONFIG_KEY_0"] == "protocol.ext.allow"
    assert env_bad_cnt["GIT_CONFIG_VALUE_0"] == "never"
    assert env_bad_cnt["GIT_CONFIG_KEY_1"] == "core.fsmonitor"
    assert env_bad_cnt["GIT_CONFIG_VALUE_1"] == "false"
    assert env_bad_cnt["GIT_CONFIG_KEY_2"] == "core.hooksPath"
    assert env_bad_cnt["GIT_CONFIG_VALUE_2"] == "/dev/null"
    assert env_bad_cnt["GIT_CONFIG_KEY_3"] == "core.sshCommand"
    assert env_bad_cnt["GIT_CONFIG_VALUE_3"] == "ssh"

    env_hooks = git_runner.build_git_env(
        git_runner.GitRunOptions(
            non_interactive=True,
            allow_repo_hooks=True,
            env_extra={"CUSTOM_X": "1"},
            extra_strip_env=("MY_STRIP",),
        )
    )
    assert env_hooks["LC_ALL"] == "C"
    assert env_hooks["CUSTOM_X"] == "1"
    keys = {
        env_hooks[f"GIT_CONFIG_KEY_{i}"]
        for i in range(int(env_hooks["GIT_CONFIG_COUNT"]))
    }
    assert "core.hooksPath" not in keys
    assert "core.sshCommand" in keys

    for token in (
        "non-fast-forward",
        "fetch first",
        "updates were rejected",
        "already exists",
    ):
        assert git_runner.is_non_fast_forward_error(f"ERR: {token.upper()}") is True
    assert git_runner.is_non_fast_forward_error("clean") is False

    for token in (
        "permission denied",
        "could not read from remote",
        "authentication failed",
        "host key verification failed",
        "could not resolve hostname",
        "connection timed out",
        "connection refused",
    ):
        assert (
            git_runner.classify_git_error(token.upper())
            == errors.ExitCode.AUTH_OR_NETWORK
        )
    assert git_runner.classify_git_error("other error") == errors.ExitCode.GENERIC_ERROR

    refs = git_runner.parse_ls_remote_refs(
        "badline\n"
        "aaa111\trefs/heads/main\n"
        "bbb222\trefs/tags/v1.0.0\n"
        "ccc333\trefs/tags/v1.0.0^{}\n"
        "ddd444\trefs/pull/1/head\n"
    )
    assert refs == {"refs/heads/main": "aaa111", "refs/tags/v1.0.0": "bbb222"}


def test_git_runner_subprocess_wrappers_and_resolvers(tmp_path: Path) -> None:
    """Assert run_git, run_git_bytes, killpg fallback, checked errors, and path resolvers."""
    with patch("mygit.git_runner.shutil.which", return_value=None):
        with pytest.raises(errors.MyGitError) as bin_exc:
            git_runner._resolve_binary("git")
        assert bin_exc.value.code == errors.ExitCode.GENERIC_ERROR
        assert bin_exc.value.hint == "Install 'git' and ensure it is available in PATH."

    proc_mock = MagicMock(pid=9999)
    with patch("mygit.git_runner.os.killpg", side_effect=OSError("no pg")):
        git_runner._terminate_process_group(proc_mock)
    proc_mock.kill.assert_called_once()
    proc_mock.communicate.assert_called_once()

    proc_ok = MagicMock(pid=1234)
    with patch("mygit.git_runner.os.killpg") as killpg_mock:
        git_runner._terminate_process_group(proc_ok)
    killpg_mock.assert_called_once_with(1234, signal.SIGKILL)
    proc_ok.communicate.assert_called_once()

    # run_git_bytes success & timeout
    cm_bytes = MagicMock()
    cm_bytes.__enter__.return_value = cm_bytes
    cm_bytes.returncode = 0
    cm_bytes.communicate.return_value = (b"\x00bin", b"secret-val err")
    with (
        patch("mygit.git_runner._resolve_binary", return_value="/usr/bin/git"),
        patch("mygit.git_runner.subprocess.Popen", return_value=cm_bytes) as popen_b,
    ):
        rc, out_b, err_s = git_runner.run_git_bytes(
            ["cat-file", "blob", ":a"],
            git_runner.GitRunOptions(
                cwd=tmp_path, timeout_sec=12, secrets_to_redact=("secret-val",)
            ),
        )
    assert rc == 0
    assert out_b == b"\x00bin"
    assert err_s == "***REDACTED*** err"
    assert popen_b.call_args.kwargs["start_new_session"] is True
    assert popen_b.call_args.kwargs["cwd"] == str(tmp_path)
    cm_bytes.communicate.assert_called_once_with(timeout=12)

    cm_to = MagicMock()
    cm_to.__enter__.return_value = cm_to
    cm_to.communicate.side_effect = subprocess.TimeoutExpired("git", 5)
    with (
        patch("mygit.git_runner._resolve_binary", return_value="/usr/bin/git"),
        patch("mygit.git_runner.subprocess.Popen", return_value=cm_to),
        patch("mygit.git_runner._terminate_process_group") as term_m,
        pytest.raises(errors.AuthNetworkError) as to_b_exc,
    ):
        git_runner.run_git_bytes(["fetch"], git_runner.GitRunOptions(timeout_sec=5))
    assert str(to_b_exc.value) == "Timed out (5s) running git fetch."
    assert (
        to_b_exc.value.hint
        == "Check network connectivity or increase defaults.git_timeout_sec."
    )
    term_m.assert_called_once_with(cm_to)

    # run_git_checked error fallback + auth classification
    with patch(
        "mygit.git_runner.run_git",
        return_value=git_runner.GitResult(128, "", "Permission denied", 2),
    ):
        with pytest.raises(errors.MyGitError) as chk_exc:
            git_runner.run_git_checked(["fetch", "origin"])
        assert chk_exc.value.code == errors.ExitCode.AUTH_OR_NETWORK
        assert "git fetch origin failed: Permission denied" in str(chk_exc.value)

    with patch(
        "mygit.git_runner.run_git",
        return_value=git_runner.GitResult(1, "", "", 1),
    ):
        with pytest.raises(errors.MyGitError, match="unknown error"):
            git_runner.run_git_checked(["status"])

    # Path helpers
    missing = tmp_path / "nope"
    assert git_runner.is_git_repo(missing) is False
    assert git_runner.resolve_git_toplevel(missing) is None
    assert git_runner.resolve_git_dir(missing) is None
    with pytest.raises(errors.ConfigError) as req_exc:
        git_runner.require_git_repo_root(missing)
    assert req_exc.value.hint == "Run this command inside a Git repository."

    fake_repo = tmp_path / "r"
    fake_repo.mkdir()
    assert git_runner.is_git_repo(fake_repo) is False
    (fake_repo / ".git").mkdir()
    with patch(
        "mygit.git_runner.run_git",
        return_value=git_runner.GitResult(0, "true\n", "", 1),
    ):
        assert git_runner.is_git_repo(fake_repo) is True
    with patch(
        "mygit.git_runner.run_git",
        return_value=git_runner.GitResult(0, ".git\n", "", 1),
    ):
        assert git_runner.resolve_git_dir(fake_repo) == (fake_repo / ".git").resolve()
    with patch(
        "mygit.git_runner.run_git_checked",
        return_value=git_runner.GitResult(
            0,
            "origin\thttps://a/b.git (fetch)\norigin\thttps://a/b.git (push)\n",
            "",
            1,
        ),
    ):
        assert git_runner.list_remotes(fake_repo) == {"origin": "https://a/b.git"}


# ---------------------------------------------------------------------------
# 7. safety.py & 8. safety_staged.py
# ---------------------------------------------------------------------------
def test_safety_guardrails_and_content_scanners(tmp_path: Path) -> None:
    """Assert read_only, confirm, protected branches, glob/UTF-16/secret patterns, and NUL parsing."""
    with pytest.raises(errors.GuardrailError) as ro_exc:
        safety.ensure_writable(SafetyConfig(read_only=True), "push")
    assert ro_exc.value.details == {"operation": "push", "read_only": True}
    assert (
        ro_exc.value.hint
        == "Unset MYGIT_READ_ONLY or set safety.read_only = false in config.toml."
    )
    safety.ensure_writable(SafetyConfig(read_only=False), "push")

    safety.ensure_confirmed("ok?", yes=True, interactive=False)
    with pytest.raises(errors.GuardrailError) as c_nt:
        safety.ensure_confirmed("ok?", yes=False, interactive=False)
    assert c_nt.value.hint == "Re-run with --yes to confirm explicitly."
    with patch("builtins.input", return_value="YES"):
        safety.ensure_confirmed("ok?", yes=False, interactive=True)
    with (
        patch("builtins.input", return_value="no"),
        pytest.raises(errors.GuardrailError, match=r"Operation cancelled by user\."),
    ):
        safety.ensure_confirmed("ok?", yes=False, interactive=True)

    with pytest.raises(errors.GuardrailError) as br_exc:
        safety.ensure_branch_not_protected(
            "refs/heads/main", SafetyConfig(), allow_protected=False
        )
    assert br_exc.value.details == {"branch": "main"}
    assert (
        br_exc.value.hint
        == "Pass --allow-protected to explicitly allow modifying this branch."
    )
    safety.ensure_branch_not_protected(
        "refs/heads/main", SafetyConfig(), allow_protected=True
    )

    assert safety.matches_secret_glob("sub/.env", ("*.env", ".env")) is True
    assert safety.matches_secret_glob("sub/app.py", ("*.env", ".env")) is False

    # UTF-16 LE/BE, binary NUL, UTF-8
    utf16_tok = ("ghp_" + "A" * 24).encode("utf-16")
    assert safety._scan_bytes_secret(utf16_tok) == "github_token"
    assert safety._decode_scannable_text(b"\x00\x01\x02") is None
    for label, sample in (
        ("github_token", "ghp_" + "A" * 24),
        ("github_pat", "github_pat_" + "B" * 24),
        ("gitlab_token", "glpat-" + "C" * 20),
        ("pypi_token", "pypi-" + "D" * 20),
        ("slack_token", "xoxb-" + "E" * 14),
        ("google_api_key", "AIza" + "F" * 34),
        ("openai_or_api_key", "sk-" + "G" * 24),
        ("pem_private_key", "-----BEGIN " + "RSA PRIVATE KEY-----"),
        ("aws_access_key", "AKIA" + "9" * 16),
        ("npm_token", "npm_" + "H" * 24),
    ):
        assert safety._match_content_secret(sample) == label
    assert safety._match_content_secret("clean code") is None

    # O_NOFOLLOW ELOOP vs ENOENT vs directory
    real_f = tmp_path / "f.txt"
    real_f.write_text("clean", encoding="utf-8")
    sym_f = tmp_path / "sym.txt"
    sym_f.symlink_to(real_f)
    assert safety.scan_file_content(sym_f) == "symlink_forbidden"
    assert safety.scan_file_content(tmp_path / "absent.txt") == "unreadable_file"
    assert safety.scan_file_content(tmp_path) == "non_regular_file"
    assert safety.scan_file_content(real_f) is None

    # _changed_paths handles rename, copy, delete, untracked
    porcelain_z = "R  new.txt\0old.txt\0D  gone.txt\0?? fresh.txt\0"
    with patch(
        "mygit.safety.run_git_checked",
        return_value=git_runner.GitResult(0, porcelain_z, "", 1),
    ):
        assert safety._changed_paths(tmp_path) == ["new.txt", "fresh.txt"]


def test_safety_staged_and_enforce_pre_commit_invariants(tmp_path: Path) -> None:
    """Assert size boundary, symlink policy, staged cat-file inspection, and guardrail details."""
    cfg = SafetyConfig(max_file_size_mb=1)
    one_mb = 1024 * 1024
    assert safety_staged.size_finding("a.bin", one_mb, cfg) == []
    big_hits = safety_staged.size_finding("a.bin", one_mb + 1, cfg)
    assert big_hits == [
        safety_staged.SafetyFinding("a.bin", "exceeds_max_file_size_mb(1)")
    ]

    hooks = safety._SCAN_HOOKS
    assert (
        safety_staged._glob_findings(
            ".env", ".env", SafetyConfig(block_secret_files=False), hooks
        )
        == []
    )
    assert (
        safety_staged._scan_staged_content(
            "a.py", b"ghp_" + b"A" * 24, SafetyConfig(block_secret_files=False), hooks
        )
        == []
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "clean.txt").write_text("ok", encoding="utf-8")
    (repo / ".env").write_text("K=1", encoding="utf-8")
    assert safety_staged._resolve_in_repo_symlink(repo, "a", "/etc/passwd") is None
    assert safety_staged._resolve_in_repo_symlink(repo, "a", "../../outside") is None
    assert (
        safety_staged._resolve_in_repo_symlink(repo, "a", "clean.txt")
        == (repo / "clean.txt").resolve()
    )

    # inspect_working_path: symlink escape, symlink to secret, readlink OSError, dir, regular
    (repo / "esc").symlink_to("/etc/hosts")
    esc_hits = safety_staged.inspect_working_path(repo, "esc", cfg, hooks)
    assert any(h.reason == "symlink_escape" for h in esc_hits)

    (repo / "link_env").symlink_to(".env")
    env_hits = safety_staged.inspect_working_path(repo, "link_env", cfg, hooks)
    assert any(h.reason == "secret_path_glob" for h in env_hits)

    with patch(
        "mygit.safety_staged.os.readlink", side_effect=OSError(errno.EACCES, "x")
    ):
        err_hits = safety_staged.inspect_working_path(repo, "esc", cfg, hooks)
    assert err_hits == [
        safety_staged.SafetyFinding("esc", "secret_pattern:unreadable_file")
    ]

    (repo / "subdir").mkdir()
    assert safety_staged.inspect_working_path(repo, "subdir", cfg, hooks) == []

    # inspect_staged_path: rc!=0, symlink mode 120000, regular blob with secret & oversized
    with (
        patch("mygit.safety_staged._staged_entry_mode", return_value="100644"),
        patch("mygit.safety_staged.run_git_bytes", return_value=(1, b"", "err")),
    ):
        assert safety_staged.inspect_staged_path(repo, "x.py", cfg, hooks) == [
            safety_staged.SafetyFinding("x.py", "secret_pattern:unreadable_file")
        ]

    with (
        patch("mygit.safety_staged._staged_entry_mode", return_value="120000"),
        patch(
            "mygit.safety_staged.run_git_bytes",
            return_value=(0, b"/etc/passwd\n", ""),
        ),
    ):
        sym_st = safety_staged.inspect_staged_path(repo, "s.lnk", cfg, hooks)
        assert any(h.reason == "symlink_escape" for h in sym_st)

    with (
        patch("mygit.safety_staged._staged_entry_mode", return_value="100644"),
        patch(
            "mygit.safety_staged.run_git_bytes",
            return_value=(0, ("glpat-" + "Z" * 20).encode(), ""),
        ),
        patch(
            "mygit.safety_staged.run_git",
            return_value=git_runner.GitResult(0, str(one_mb + 5), "", 1),
        ),
    ):
        st_hits = safety_staged.inspect_staged_path(repo, "app.py", cfg, hooks)
        reasons = {h.reason for h in st_hits}
        assert "secret_pattern:gitlab_token" in reasons
        assert "exceeds_max_file_size_mb(1)" in reasons

    # _staged_blob_size fallbacks
    with patch(
        "mygit.safety_staged.run_git",
        return_value=git_runner.GitResult(1, "", "err", 1),
    ):
        assert safety_staged._staged_blob_size(repo, "a", 42) == 42
    with patch(
        "mygit.safety_staged.run_git",
        return_value=git_runner.GitResult(0, "nan", "", 1),
    ):
        assert safety_staged._staged_blob_size(repo, "a", 42) == 42

    # enforce_pre_commit_safety details + hint + allow_risky bypass
    safety.enforce_pre_commit_safety(repo, cfg, allow_risky=True)
    with (
        patch(
            "mygit.safety.scan_working_tree",
            return_value=[safety_staged.SafetyFinding(".env", "secret_path_glob")],
        ),
        pytest.raises(errors.GuardrailError) as enf_exc,
    ):
        safety.enforce_pre_commit_safety(repo, cfg, allow_risky=False)
    assert enf_exc.value.details == {
        "findings": [{"path": ".env", "reason": "secret_path_glob"}]
    }
    assert (
        enf_exc.value.hint
        == "Remove or ignore these files, or re-run with --allow-risky."
    )


# ---------------------------------------------------------------------------
# 9. worktree_ops.py
# ---------------------------------------------------------------------------
def test_worktree_ops_enrich_and_seed_invariants(tmp_path: Path) -> None:
    """Assert worktree enrichment, deduplication, symlink rejection, safety, and atomic writes."""
    missing_enr = worktree_ops.enrich_worktree_entry({"path": str(tmp_path / "gone")})
    assert missing_enr["missing"] is True
    assert missing_enr["dirty"] is False
    assert missing_enr["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0}
    assert worktree_ops._resolve_existing_dir("   ") is None

    wt = tmp_path / "wt"
    wt.mkdir()
    with patch(
        "mygit.worktree_ops.run_git",
        return_value=git_runner.GitResult(
            0, "## feat...origin/feat [ahead 2, behind 1]\n M a.py\n?? b.py\n", "", 1
        ),
    ):
        enr = worktree_ops.enrich_worktree_entry({"path": str(wt)}, timeout_sec=15)
    assert enr["missing"] is False
    assert enr["dirty"] is True
    assert enr["ahead"] == 2
    assert enr["behind"] == 1
    assert enr["counts"] == {"staged": 0, "unstaged": 1, "untracked": 1}

    with patch(
        "mygit.worktree_ops.run_git",
        return_value=git_runner.GitResult(1, "", "fatal: broken", 1),
    ):
        with pytest.raises(errors.MyGitError, match="Failed to inspect worktree"):
            worktree_ops.enrich_worktree_entry({"path": str(wt)})

    assert worktree_ops._dedupe_copy_files((" a.txt ", "", "a.txt", "b.txt")) == [
        "a.txt",
        "b.txt",
    ]

    src_repo = tmp_path / "src"
    dst_wt = tmp_path / "dst"
    src_repo.mkdir()
    dst_wt.mkdir()
    (src_repo / "cfg").mkdir()
    ok_file = src_repo / "cfg" / "local.json"
    ok_file.write_text('{"ok":1}', encoding="utf-8")
    os.chmod(ok_file, 0o640)

    res = worktree_ops.seed_worktree_files(
        src_repo,
        dst_wt,
        SafetyConfig(),
        worktree_ops.WorktreeSeedOptions(
            copy_files=("cfg/local.json", "cfg/missing.json", "cfg/local.json")
        ),
    )
    assert res == {
        "copied": ["cfg/local.json"],
        "skipped_missing": ["cfg/missing.json"],
    }
    dst_file = dst_wt / "cfg" / "local.json"
    assert dst_file.read_text(encoding="utf-8") == '{"ok":1}'
    assert stat.S_IMODE(dst_file.stat().st_mode) == 0o640

    # Absolute or .. paths rejected with hint
    for bad in ("/etc/passwd", "../escape"):
        with pytest.raises(errors.ConfigError) as rel_exc:
            worktree_ops.seed_worktree_files(
                src_repo,
                dst_wt,
                SafetyConfig(),
                worktree_ops.WorktreeSeedOptions(copy_files=(bad,)),
            )
        assert (
            rel_exc.value.hint
            == "Use repository-relative paths such as '.config/local.json'."
        )

    # Secret glob blocked with exact hint & details
    (src_repo / ".env").write_text("A=1", encoding="utf-8")
    with pytest.raises(errors.GuardrailError) as glob_exc:
        worktree_ops.seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            worktree_ops.WorktreeSeedOptions(copy_files=(".env",)),
        )
    assert glob_exc.value.details == {"path": ".env", "reason": "secret_path_glob"}
    assert (
        glob_exc.value.hint
        == "Remove the secret path from copy_files or pass --allow-risky."
    )

    # Secret content blocked with exact hint & details
    (src_repo / "notes.txt").write_text("ghp_" + "K" * 24, encoding="utf-8")
    with pytest.raises(errors.GuardrailError) as sec_exc:
        worktree_ops.seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            worktree_ops.WorktreeSeedOptions(copy_files=("notes.txt",)),
        )
    assert sec_exc.value.details == {"path": "notes.txt", "reason": "github_token"}
    assert sec_exc.value.hint == "Remove the secret or pass --allow-risky explicitly."

    # Directory and symlink in source or destination rejected
    with pytest.raises(errors.ConfigError) as dir_exc:
        worktree_ops.seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            worktree_ops.WorktreeSeedOptions(copy_files=("cfg",)),
        )
    assert (
        dir_exc.value.hint
        == "List individual regular files instead of directories or symlinks."
    )

    (src_repo / "link.json").symlink_to("cfg/local.json")
    with pytest.raises(errors.ConfigError, match="regular non-symlink"):
        worktree_ops.seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            worktree_ops.WorktreeSeedOptions(copy_files=("link.json",)),
        )

    (dst_wt / "symdir").symlink_to(tmp_path)
    (src_repo / "symdir").mkdir()
    (src_repo / "symdir" / "x.txt").write_text("hi", encoding="utf-8")
    with pytest.raises(errors.GuardrailError, match="through symlink"):
        worktree_ops.seed_worktree_files(
            src_repo,
            dst_wt,
            SafetyConfig(),
            worktree_ops.WorktreeSeedOptions(copy_files=("symdir/x.txt",)),
        )


def test_git_runner_direct_run_git_and_resolvers(tmp_path: Path) -> None:
    """Cover run_git directly, ls_remote_refs, resolve_git_toplevel, and resolve_git_dir."""
    cm_ok = MagicMock()
    cm_ok.__enter__.return_value = cm_ok
    cm_ok.returncode = 0
    cm_ok.communicate.return_value = ("out secret-aa", "err secret-aa")
    with (
        patch("mygit.git_runner._resolve_binary", return_value="/usr/bin/git"),
        patch("mygit.git_runner.subprocess.Popen", return_value=cm_ok) as popen_ok,
    ):
        res = git_runner.run_git(
            ["status"],
            git_runner.GitRunOptions(
                cwd=tmp_path, timeout_sec=7, secrets_to_redact=("secret-aa",)
            ),
        )
    assert res.returncode == 0
    assert res.stdout == "out ***REDACTED***"
    assert res.stderr == "err ***REDACTED***"
    assert res.duration_ms >= 0
    assert popen_ok.call_args.kwargs["text"] is True
    assert popen_ok.call_args.kwargs["start_new_session"] is True
    assert popen_ok.call_args.kwargs["cwd"] == str(tmp_path)
    cm_ok.communicate.assert_called_once_with(timeout=7)

    cm_to = MagicMock()
    cm_to.__enter__.return_value = cm_to
    cm_to.communicate.side_effect = subprocess.TimeoutExpired("git", 4)
    with (
        patch("mygit.git_runner._resolve_binary", return_value="/usr/bin/git"),
        patch("mygit.git_runner.subprocess.Popen", return_value=cm_to),
        patch("mygit.git_runner._terminate_process_group") as term_m,
        pytest.raises(errors.AuthNetworkError) as to_exc,
    ):
        git_runner.run_git(["push"], git_runner.GitRunOptions(timeout_sec=4))
    assert str(to_exc.value) == "Timed out (4s) running git push."
    assert (
        to_exc.value.hint
        == "Check network connectivity or increase defaults.git_timeout_sec."
    )
    term_m.assert_called_once_with(cm_to)

    with patch(
        "mygit.git_runner.run_git",
        return_value=git_runner.GitResult(0, f"{tmp_path}\n", "", 1),
    ):
        assert git_runner.resolve_git_toplevel(tmp_path) == tmp_path.resolve()
        assert git_runner.require_git_repo_root(tmp_path) == tmp_path.resolve()
        assert git_runner.resolve_git_dir(tmp_path) == tmp_path.resolve()

    with patch(
        "mygit.git_runner.run_git",
        return_value=git_runner.GitResult(1, "", "not a repo", 1),
    ):
        assert git_runner.resolve_git_toplevel(tmp_path) is None
        assert git_runner.resolve_git_dir(tmp_path) is None

    with patch(
        "mygit.git_runner.run_git_checked",
        return_value=git_runner.GitResult(0, "abc123\trefs/heads/main\n", "", 1),
    ) as checked_m:
        assert git_runner.ls_remote_refs(
            "https://example.com/a.git", timeout_sec=11
        ) == {"refs/heads/main": "abc123"}
    assert checked_m.call_args[0][0] == [
        "ls-remote",
        "--heads",
        "--tags",
        "--",
        "https://example.com/a.git",
    ]
    assert checked_m.call_args[0][1].timeout_sec == 11


def test_safety_and_staged_extra_branches(tmp_path: Path) -> None:
    """Cover scan_working_tree, _scan_file_content, UTF-16 BE, copy status, and staged_paths."""
    f_ok = tmp_path / "ok.txt"
    f_ok.write_text("clean\n", encoding="utf-8")
    assert safety._scan_file_content(f_ok) is None
    assert safety._decode_scannable_text("hi".encode("utf-16-be")) is None
    assert safety._decode_scannable_text(b"\xfe\xff" + "ok".encode("utf-16-be")) == "ok"

    with patch("mygit.safety.os.fstat", side_effect=OSError("stat fail")):
        assert safety.scan_file_content(f_ok) == "unreadable_file"

    with patch(
        "mygit.safety.run_git_checked",
        return_value=git_runner.GitResult(
            0, "C  copied.txt\0orig.txt\0M  mod.txt\0", "", 1
        ),
    ):
        assert safety._changed_paths(tmp_path) == ["copied.txt", "mod.txt"]

    with patch(
        "mygit.safety_staged.run_git_checked",
        return_value=git_runner.GitResult(0, "a.py\0b.py\0", "", 1),
    ) as st_m:
        assert safety_staged.staged_paths(tmp_path) == ["a.py", "b.py"]
    assert st_m.call_args[0][0] == [
        "diff",
        "--cached",
        "--name-only",
        "--diff-filter=ACMR",
        "-z",
    ]

    with (
        patch("mygit.safety.staged_paths", return_value=["a.py"]),
        patch(
            "mygit.safety.inspect_staged_path",
            return_value=[safety_staged.SafetyFinding("a.py", "secret_path_glob")],
        ),
    ):
        assert (
            len(safety.scan_working_tree(tmp_path, SafetyConfig(), staged_only=True))
            == 1
        )

    with (
        patch("mygit.safety._changed_paths", return_value=["a.py"]),
        patch(
            "mygit.safety.inspect_working_path",
            return_value=[safety_staged.SafetyFinding("a.py", "secret_path_glob")],
        ),
    ):
        assert (
            len(safety.scan_working_tree(tmp_path, SafetyConfig(), staged_only=False))
            == 1
        )

    with patch("mygit.safety.scan_working_tree", return_value=[]):
        safety.enforce_pre_commit_safety(tmp_path, SafetyConfig(), allow_risky=False)

    with (
        patch("mygit.safety.is_interactive", return_value=True),
        patch("builtins.input", return_value="  y  "),
    ):
        safety.ensure_confirmed("confirm?", yes=False)

    # _staged_entry_mode + _inspect_resolved_symlink dir/missing + regular target
    with patch(
        "mygit.safety_staged.run_git",
        return_value=git_runner.GitResult(0, "100644 deadbeef 0\ta.py\n", "", 1),
    ):
        assert safety_staged._staged_entry_mode(tmp_path, "a.py") == "100644"
    with patch(
        "mygit.safety_staged.run_git",
        return_value=git_runner.GitResult(1, "", "err", 1),
    ):
        assert safety_staged._staged_entry_mode(tmp_path, "a.py") == ""

    sub = tmp_path / "dir_target"
    sub.mkdir()
    assert (
        safety_staged._inspect_resolved_symlink(
            sub, "lnk", SafetyConfig(), safety._SCAN_HOOKS
        )
        == []
    )
    assert (
        safety_staged._inspect_resolved_symlink(
            tmp_path / "missing_target", "lnk", SafetyConfig(), safety._SCAN_HOOKS
        )
        == []
    )

    sec_f = tmp_path / "sec.txt"
    sec_f.write_text("ghp_" + "M" * 24, encoding="utf-8")
    hits = safety_staged.inspect_working_path(
        tmp_path, "sec.txt", SafetyConfig(), safety._SCAN_HOOKS
    )
    assert hits == [
        safety_staged.SafetyFinding("sec.txt", "secret_pattern:github_token")
    ]
    assert (
        safety_staged.inspect_working_path(
            tmp_path,
            "sec.txt",
            SafetyConfig(block_secret_files=False),
            safety._SCAN_HOOKS,
        )
        == []
    )


def test_fs_safety_and_worktree_extra_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cover remaining fs_safety env keys/locks and worktree_ops edge branches."""
    monkeypatch.setenv("UV_PUBLISH_TOKEN", "u")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "c")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "a")
    monkeypatch.setenv("OPENAI_API_KEY", "o")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "n")
    monkeypatch.setenv("MYGIT_Z_TOKEN", "z")
    cleaned = fs_safety.strip_sensitive_env()
    for key in (
        "UV_PUBLISH_TOKEN",
        "CLOUDFLARE_API_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "MYGIT_Z_TOKEN",
    ):
        assert key not in cleaned

    assert fs_safety.parse_ahead_behind("## main [ahead 2]") == (2, 0)
    assert fs_safety.parse_ahead_behind("## main [behind 3]") == (0, 3)
    assert fs_safety.parse_ahead_behind("## main [gone]") == (0, 0)
    assert fs_safety.parse_porcelain_counts(["  clean", ""]) == {
        "staged": 0,
        "unstaged": 0,
        "untracked": 0,
    }

    # locked_cache_path releases lock on exception
    lock_dir = tmp_path / "lck"
    with (
        patch("mygit.fs_safety.fcntl.flock") as flock_m,
        pytest.raises(RuntimeError, match="boom"),
    ):
        with fs_safety.locked_cache_path(lock_dir, "k", lock_dir / "t.json"):
            raise RuntimeError("boom")
    assert flock_m.call_count == 2

    # worktree_ops: empty status output, stdout error fallback, generic fallback, allow_risky copy
    wt = tmp_path / "wt2"
    wt.mkdir()
    with patch(
        "mygit.worktree_ops.run_git",
        return_value=git_runner.GitResult(0, "", "", 1),
    ) as rg_m:
        empty_enr = worktree_ops.enrich_worktree_entry(
            {"path": str(wt)}, timeout_sec=19
        )
    assert empty_enr["dirty"] is False
    assert empty_enr["ahead"] == 0
    assert empty_enr["behind"] == 0
    assert rg_m.call_args[0][1].timeout_sec == 19

    with patch(
        "mygit.worktree_ops.run_git",
        return_value=git_runner.GitResult(1, "stdout err", "", 1),
    ):
        with pytest.raises(errors.MyGitError, match="stdout err"):
            worktree_ops.enrich_worktree_entry({"path": str(wt)})

    with patch(
        "mygit.worktree_ops.run_git",
        return_value=git_runner.GitResult(1, "", "", 1),
    ):
        with pytest.raises(errors.MyGitError, match="git status failed"):
            worktree_ops.enrich_worktree_entry({"path": str(wt)})

    src = tmp_path / "src2"
    dst = tmp_path / "dst2"
    src.mkdir()
    dst.mkdir()
    (src / ".env").write_text("ghp_" + "P" * 24, encoding="utf-8")
    copied_risky = worktree_ops.seed_worktree_files(
        src,
        dst,
        SafetyConfig(),
        worktree_ops.WorktreeSeedOptions(copy_files=(".env",), allow_risky=True),
    )
    assert copied_risky == {"copied": [".env"], "skipped_missing": []}
    assert (dst / ".env").read_text(encoding="utf-8").startswith("ghp_")

    # _atomic_write_bytes cleanup on error
    with (
        patch("mygit.worktree_ops.os.replace", side_effect=OSError("io fail")),
        pytest.raises(OSError, match="io fail"),
    ):
        worktree_ops._atomic_write_bytes(dst / "x.bin", b"abc", 0o600)
    assert list(dst.glob(".x.bin.*")) == []

    # _read_seed_bytes_nofollow non-regular & OSError
    with pytest.raises(errors.ConfigError, match="regular non-symlink"):
        worktree_ops._read_seed_bytes_nofollow(src / "missing", "missing")
    with pytest.raises(errors.ConfigError, match="regular non-symlink"):
        worktree_ops._read_seed_bytes_nofollow(src, "src")


def test_http_client_extra_ip_connection_and_retry_branches() -> None:
    """Cover _is_disallowed_ip matrix, _make_connection, redirects, and transient retries."""
    pub = ipaddress.ip_address("93.184.216.34")
    priv = ipaddress.ip_address("10.1.2.3")
    loop = ipaddress.ip_address("127.0.0.1")
    ll_non_meta = ipaddress.ip_address("fe80::1")

    assert http_client._is_disallowed_ip(pub, allow_local_loopback=False) is False
    assert (
        http_client._is_disallowed_ip(
            priv, allow_local_loopback=False, allow_private_network=False
        )
        is True
    )
    assert (
        http_client._is_disallowed_ip(
            priv, allow_local_loopback=False, allow_private_network=True
        )
        is False
    )
    assert (
        http_client._is_disallowed_ip(
            loop, allow_local_loopback=False, allow_private_network=False
        )
        is True
    )
    assert (
        http_client._is_disallowed_ip(
            loop, allow_local_loopback=True, allow_private_network=False
        )
        is False
    )
    assert (
        http_client._is_disallowed_ip(
            ll_non_meta, allow_local_loopback=True, allow_private_network=True
        )
        is True
    )

    with patch("mygit.http_client._resolve_pinned_ip", return_value="93.184.216.34"):
        c_tls_ver = http_client._make_connection(
            urlsplit("https://api.example:8443/v1"),
            http_client.HttpRequestSpec(
                "GET", "https://api.example:8443/v1", {}, timeout_sec=9
            ),
        )
        assert isinstance(c_tls_ver, http_client._PinnedHTTPSConnection)
        assert c_tls_ver.pinned_ip == "93.184.216.34"
        assert c_tls_ver.tls_context is not None
        assert c_tls_ver.tls_context.check_hostname is True
        assert c_tls_ver.timeout == 9

        c_tls_unver = http_client._make_connection(
            urlsplit("https://api.example/v1"),
            http_client.HttpRequestSpec(
                "GET", "https://api.example/v1", {}, verify_tls=False
            ),
        )
        assert isinstance(c_tls_unver, http_client._PinnedHTTPSConnection)
        assert c_tls_unver.tls_context is not None
        assert c_tls_unver.tls_context.check_hostname is False

        c_http = http_client._make_connection(
            urlsplit("http://127.0.0.1:8080/v1"),
            http_client.HttpRequestSpec(
                "GET",
                "http://127.0.0.1:8080/v1",
                {},
                allow_insecure_http=True,
                timeout_sec=6,
            ),
        )
        assert isinstance(c_http, http_client._PinnedHTTPConnection)
        assert c_http.pinned_ip == "93.184.216.34"
        assert c_http.timeout == 6

    # Redirect matrix: 301/302/307/308 x GET/HEAD/POST
    head_spec = http_client.HttpRequestSpec("HEAD", "https://a.test/1", {})
    post_spec = http_client.HttpRequestSpec("POST", "https://a.test/1", {})
    assert (
        http_client._should_follow_redirect(
            head_spec, http_client.HttpResponse(301, {"location": "/2"}, "")
        )
        is True
    )
    assert (
        http_client._should_follow_redirect(
            post_spec, http_client.HttpResponse(308, {"location": "/2"}, "")
        )
        is True
    )
    assert (
        http_client._should_follow_redirect(
            head_spec, http_client.HttpResponse(200, {"location": "/2"}, "")
        )
        is False
    )

    # http_json_request retries 502->503->200 with exponential delays and clamps max_attempts=0
    sleeps: list[float] = []
    seq = [
        http_client.HttpResponse(502, {}, "bad gw"),
        http_client.HttpResponse(503, {}, "unavail"),
        http_client.HttpResponse(200, {}, '{"ok":true}'),
    ]
    with patch("mygit.http_client._call_with_redirects", side_effect=seq):
        final = http_client.http_json_request(
            http_client.HttpRequestSpec("GET", "https://a.test/v1", {}),
            max_attempts=3,
            sleeper=sleeps.append,
        )
    assert final.status == 200
    assert sleeps == [0.5, 1.0]

    with patch(
        "mygit.http_client._call_with_redirects",
        return_value=http_client.HttpResponse(404, {}, "nope"),
    ) as call_m:
        r404 = http_client.http_json_request(
            http_client.HttpRequestSpec("GET", "https://a.test/v1", {}),
            max_attempts=0,
            sleeper=sleeps.append,
        )
    assert r404.status == 404
    assert call_m.call_count == 1


def test_exact_call_args_and_boundary_kills(tmp_path: Path) -> None:
    """Assert exact CLI/git args, defaults, and messages across fs_safety, safety, and worktree."""
    # fs_safety defaults, nested parents, bracket edge cases, and multi-untracked
    with pytest.raises(errors.ConfigError) as dw_exc:
        fs_safety.validate_workers(0)
    assert str(dw_exc.value) == "workers must be between 1 and 32."

    deep_priv = tmp_path / "l1" / "l2" / "priv"
    fs_safety.ensure_private_dir(deep_priv)
    assert stat.S_IMODE(deep_priv.stat().st_mode) == 0o700
    assert fs_safety.read_file_mode(tmp_path / "no-such-file") == 0o644

    deep_file = tmp_path / "a1" / "a2" / "cfg.toml"
    fs_safety.atomic_write_text(deep_file, "x = 1\n")
    assert stat.S_IMODE(deep_file.stat().st_mode) == 0o600
    real_mkstemp = fs_safety.tempfile.mkstemp
    with patch("mygit.fs_safety.tempfile.mkstemp", side_effect=real_mkstemp) as mk_spy:
        fs_safety.atomic_write_text(deep_file, "x = 2\n")
    mk_spy.assert_called_once_with(prefix=".cfg.toml.", dir=str(deep_file.parent))

    def _vanish_and_fail(src: str, _dst: Path) -> None:
        Path(src).unlink(missing_ok=True)
        raise OSError("gone")

    with (
        patch("mygit.fs_safety.os.replace", side_effect=_vanish_and_fail),
        pytest.raises(OSError, match="gone"),
    ):
        fs_safety.atomic_write_text(deep_file, "x = 3\n")

    assert fs_safety.parse_ahead_behind("## main [ahead 2") == (0, 0)
    assert fs_safety.parse_ahead_behind("## feat [a] [ahead 1]") == (0, 0)
    assert fs_safety.parse_ahead_behind("## feat [ahead 1] [behind 2]") == (1, 0)
    assert fs_safety.parse_porcelain_counts(["?? a", "?? b", "??"]) == {
        "staged": 0,
        "unstaged": 0,
        "untracked": 3,
    }

    # safety exact messages, prompt, and _changed_paths git invocation args
    with pytest.raises(errors.GuardrailError) as ro_e:
        safety.ensure_writable(SafetyConfig(read_only=True), "sync")
    assert str(ro_e.value) == "Operation 'sync' blocked: read-only mode is enabled."

    with pytest.raises(errors.GuardrailError) as nc_e:
        safety.ensure_confirmed("delete?", yes=False, interactive=False)
    assert str(nc_e.value) == "Confirmation required in non-interactive mode: delete?"

    with (
        patch("builtins.input", return_value="n") as inp_m,
        pytest.raises(errors.GuardrailError) as canc_e,
    ):
        safety.ensure_confirmed("proceed?", yes=False, interactive=True)
    inp_m.assert_called_once_with("proceed? [y/N]: ")
    assert str(canc_e.value) == "Operation cancelled by user."

    with pytest.raises(errors.GuardrailError) as pb_e:
        safety.ensure_branch_not_protected(
            "main", SafetyConfig(), allow_protected=False
        )
    assert str(pb_e.value) == "Protected branch 'main' is blocked by [safety] policy."

    with patch(
        "mygit.safety.run_git_checked",
        return_value=git_runner.GitResult(0, "M  a.py\0", "", 1),
    ) as cp_m:
        assert safety._changed_paths(tmp_path) == ["a.py"]
    cp_m.assert_called_once_with(
        ["status", "--porcelain=v1", "-z", "-uall"],
        git_runner.GitRunOptions(cwd=tmp_path),
    )

    with (
        patch(
            "mygit.safety.scan_working_tree",
            return_value=[safety_staged.SafetyFinding(".env", "secret_path_glob")],
        ),
        pytest.raises(errors.GuardrailError) as enf_e,
    ):
        safety.enforce_pre_commit_safety(tmp_path, SafetyConfig(), allow_risky=False)
    assert (
        str(enf_e.value)
        == "Pre-commit safety guardrail blocked risky files: .env (secret_path_glob)"
    )

    # safety_staged exact git invocation args
    with patch(
        "mygit.safety_staged.run_git",
        return_value=git_runner.GitResult(0, "100644 sha 0\tf.py\n", "", 1),
    ) as mode_m:
        assert safety_staged._staged_entry_mode(tmp_path, "f.py") == "100644"
    mode_m.assert_called_once_with(
        ["--literal-pathspecs", "ls-files", "-s", "--", "f.py"],
        git_runner.GitRunOptions(cwd=tmp_path),
    )

    with patch(
        "mygit.safety_staged.run_git",
        return_value=git_runner.GitResult(0, "128\n", "", 1),
    ) as sz_m:
        assert safety_staged._staged_blob_size(tmp_path, "f.py", 9) == 128
    sz_m.assert_called_once_with(
        ["cat-file", "-s", ":f.py"], git_runner.GitRunOptions(cwd=tmp_path)
    )

    with (
        patch("mygit.safety_staged._staged_entry_mode", return_value="100644"),
        patch(
            "mygit.safety_staged.run_git_bytes", return_value=(0, b"hello", "")
        ) as cat_m,
        patch("mygit.safety_staged._staged_blob_size", return_value=5),
    ):
        assert (
            safety_staged.inspect_staged_path(
                tmp_path, "f.py", SafetyConfig(), safety._SCAN_HOOKS
            )
            == []
        )
    cat_m.assert_called_once_with(
        ["cat-file", "blob", ":f.py"], git_runner.GitRunOptions(cwd=tmp_path)
    )

    with patch(
        "mygit.safety_staged.run_git_checked",
        return_value=git_runner.GitResult(0, "x.py\0", "", 1),
    ) as stp_m:
        assert safety_staged.staged_paths(tmp_path) == ["x.py"]
    stp_m.assert_called_once_with(
        ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        git_runner.GitRunOptions(cwd=tmp_path),
    )

    # worktree_ops exact git args and exact error messages
    wt_dir = tmp_path / "wt_exact"
    wt_dir.mkdir()
    with patch(
        "mygit.worktree_ops.run_git",
        return_value=git_runner.GitResult(0, "## main\n", "", 1),
    ) as wt_m:
        assert (
            worktree_ops.enrich_worktree_entry({"path": str(wt_dir)}, timeout_sec=22)[
                "dirty"
            ]
            is False
        )
    wt_m.assert_called_once_with(
        ["status", "-b", "--porcelain=v1"],
        git_runner.GitRunOptions(cwd=wt_dir, timeout_sec=22),
    )
