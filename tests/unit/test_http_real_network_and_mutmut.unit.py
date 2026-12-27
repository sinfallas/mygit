# SPDX-License-Identifier: GPL-2.0-only
"""Real loopback HTTPS TLS SNI, redirect/retry HTTP tests, and mutmut_gates unit tests."""

from __future__ import annotations

import shutil
import socket
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import mutmut_gates
import pytest

from mygit.config import ProviderConfig
from mygit.config_validation import (
    as_strict_bool,
    as_strict_int,
    as_strict_str,
    build_ssh_url,
    safe_repo_child_path,
    validate_allowed_keys,
    validate_repo_path,
    validate_repo_slug,
    validate_safe_identifier,
)
from mygit.errors import AuthNetworkError, ConfigError, ExitCode
from mygit.http_client import (
    HttpRequestSpec,
    http_json_request,
    retry_delay_sec,
)


def _fake_addrinfo(ip: str, port: int = 443) -> list[Any]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]


@pytest.mark.parametrize(
    "private_ip",
    [
        "10.0.0.5",
        "172.16.1.10",
        "192.168.1.50",
        "100.64.0.1",
        "127.0.0.1",
        "fd12:3456::1",
    ],
)
def test_http_client_allow_private_network_permits_rfc1918_and_cgnat(
    private_ip: str,
) -> None:
    """REQ-050: allow_private_network=True permits RFC1918/CGNAT/ULA/loopback."""
    spec = HttpRequestSpec(
        method="GET",
        url="https://git.corp.local/api/v4/user",
        headers={},
        allow_private_network=True,
        timeout_sec=1,
    )
    with (
        patch(
            "mygit.http_client.socket.getaddrinfo",
            return_value=_fake_addrinfo(private_ip, 443),
        ),
        patch(
            "mygit.http_client.http.client.HTTPSConnection.request",
            side_effect=OSError("connect refused"),
        ),
    ):
        with pytest.raises(AuthNetworkError) as exc_info:
            http_json_request(spec, max_attempts=1)
    assert "Blocked non-public" not in str(exc_info.value)


@pytest.mark.parametrize(
    "metadata_ip",
    ["169.254.169.254", "::ffff:169.254.169.254", "100.100.100.200", "fd00:ec2::254"],
)
def test_http_client_always_blocks_cloud_metadata_even_with_allow_private_network(
    metadata_ip: str,
) -> None:
    """REQ-050: Cloud metadata IPs stay blocked even when allow_private_network=True."""
    spec = HttpRequestSpec(
        method="GET",
        url="https://metadata.corp.local/latest/meta-data/",
        headers={},
        allow_private_network=True,
    )
    with patch(
        "mygit.http_client.socket.getaddrinfo",
        return_value=_fake_addrinfo(metadata_ip, 443),
    ):
        with pytest.raises(AuthNetworkError, match="Blocked non-public"):
            http_json_request(spec, max_attempts=1)


_REDIR_ROUTES: dict[str, str] = {
    "/redir-ok": "/final",
    "/redir-cross": "https://evil.example.net/steal",
    "/redir-loop": "/redir-loop",
}


class _LoopbackTestServer(HTTPServer):
    state: dict[str, Any]


class _LoopbackRedirectHandler(BaseHTTPRequestHandler):
    server: _LoopbackTestServer

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def _send_body(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_flaky(self) -> None:
        self.server.state["flaky_hits"] += 1
        if self.server.state["flaky_hits"] == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.end_headers()
            return
        self._send_body(200, b'{"ok":true}')

    def do_GET(self) -> None:
        if self.path in _REDIR_ROUTES:
            self.send_response(302)
            self.send_header("Location", _REDIR_ROUTES[self.path])
            self.end_headers()
            return
        if self.path == "/flaky":
            self._handle_flaky()
            return
        self._send_body(200, b'{"landed":true}')

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        self.server.state["last_ct"] = self.headers.get("Content-Type", "")
        self.server.state["last_body"] = raw
        if self.path == "/post-307":
            self.send_response(307)
            self.send_header("Location", "/ntfy")
            self.end_headers()
            return
        self._send_body(200, b'{"sent":true}')


def test_real_loopback_http_redirects_retries_and_text_plain() -> None:
    """REQ-050: Real loopback tests for same-origin redirects, cross-origin block, 429 retry, text/plain."""
    server = _LoopbackTestServer(("127.0.0.1", 0), _LoopbackRedirectHandler)
    server.state = {"flaky_hits": 0, "last_ct": "", "last_body": ""}
    state = server.state
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        r_ok = http_json_request(
            HttpRequestSpec(
                "GET", f"{base}/redir-ok", {}, allow_insecure_http=True, timeout_sec=5
            )
        )
        assert r_ok.status == 200
        assert '"landed":true' in r_ok.body

        with pytest.raises(AuthNetworkError, match="cross-origin HTTP redirect"):
            http_json_request(
                HttpRequestSpec(
                    "GET",
                    f"{base}/redir-cross",
                    {},
                    allow_insecure_http=True,
                    timeout_sec=5,
                )
            )

        with pytest.raises(
            AuthNetworkError, match="Exceeded maximum same-origin HTTP redirects"
        ):
            http_json_request(
                HttpRequestSpec(
                    "GET",
                    f"{base}/redir-loop",
                    {},
                    allow_insecure_http=True,
                    timeout_sec=5,
                )
            )

        sleeps: list[float] = []
        r_retry = http_json_request(
            HttpRequestSpec(
                "GET", f"{base}/flaky", {}, allow_insecure_http=True, timeout_sec=5
            ),
            max_attempts=3,
            sleeper=sleeps.append,
        )
        assert r_retry.status == 200
        assert state["flaky_hits"] == 2
        assert sleeps == [0.0]

        r_post = http_json_request(
            HttpRequestSpec(
                "POST",
                f"{base}/post-307",
                {"Title": "sync"},
                payload="mygit mirror sync OK",
                allow_insecure_http=True,
                timeout_sec=5,
            )
        )
        assert r_post.status == 200
        assert state["last_ct"] == "text/plain; charset=utf-8"
        assert state["last_body"] == "mygit mirror sync OK"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def loopback_tls_cert(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Generate a fast ECDSA self-signed certificate once per test module."""
    openssl = shutil.which("openssl")
    assert openssl is not None, "openssl required for real TLS SNI test"
    cert_dir = tmp_path_factory.mktemp("loopback-tls")
    cert_file = cert_dir / "cert.pem"
    key_file = cert_dir / "key.pem"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-keyout",
            str(key_file),
            "-out",
            str(cert_file),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=forge.internal",
        ],
        check=True,
        capture_output=True,
    )
    return cert_file, key_file


def test_real_loopback_https_pinned_ip_preserves_tls_sni(
    loopback_tls_cert: tuple[Path, Path],
) -> None:
    """REQ-050: Real TLS handshake over loopback verifies server receives exact SNI hostname."""
    cert_file, key_file = loopback_tls_cert

    observed_sni: list[str | None] = []

    class _TlsHandler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_GET(self) -> None:
            body = b'{"sni":"verified"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), _TlsHandler)
    port = server.server_address[1]
    srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv_ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    srv_ctx.sni_callback = lambda _sock, server_name, _ctx: (
        observed_sni.append(server_name) or None
    )
    server.socket = srv_ctx.wrap_socket(server.socket, server_side=True)
    server.socket.settimeout(1.0)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        with patch(
            "mygit.http_client.socket.getaddrinfo",
            return_value=_fake_addrinfo("127.0.0.1", port),
        ):
            resp = http_json_request(
                HttpRequestSpec(
                    method="GET",
                    url=f"https://forge.internal:{port}/api/v4/user",
                    headers={},
                    verify_tls=False,
                    allow_private_network=True,
                    timeout_sec=5,
                ),
                max_attempts=1,
            )
        assert resp.status == 200
        assert '"sni":"verified"' in resp.body
        assert observed_sni == ["forge.internal"]
    finally:
        server.shutdown()
        server.server_close()


def test_mutmut_gates_parsing_evaluation_and_runner() -> None:
    """REQ-054: Unit tests for mutmut_gates.py status classification, thresholds, and exit codes."""
    sample = (
        "mygit.safety.x_1: killed\n"
        "mygit.safety.x_2: killed\n"
        "mygit.safety.x_3: killed\n"
        "mygit.safety.x_4: killed\n"
        "mygit.safety.x_5: survived\n"
        "mygit.safety.x_6: skipped\n"
        "mygit.safety.x_7: typecheck failed\n"
    )
    counts = mutmut_gates.parse_mutmut_results(sample)
    assert counts["killed"] == 4
    assert counts["survived"] == 1
    assert counts["skipped"] == 1
    assert counts["typecheck_failed"] == 1

    passed, msi, summary = mutmut_gates.evaluate_gate(counts, min_msi=80.0)
    assert passed is True
    assert msi == 80.0
    assert "MSI=80.00%" in summary

    # Zero mutants fails closed; no_tests counts against MSI
    ok0, msi0, msg0 = mutmut_gates.evaluate_gate({"killed": 0}, min_msi=80.0)
    assert ok0 is False
    assert msi0 == 0.0
    assert "0 scored mutants" in msg0
    ok_nt, msi_nt, _ = mutmut_gates.evaluate_gate(
        {"killed": 3, "no_tests": 2}, min_msi=80.0
    )
    assert ok_nt is False
    assert msi_nt == 60.0

    # Timeout/segfault/interrupted/suspicious fail gate even at >=80% killed
    for bad_key in ("timeout", "segfault", "interrupted"):
        ok_b, _, _ = mutmut_gates.evaluate_gate(
            {"killed": 99, bad_key: 1}, min_msi=80.0
        )
        assert ok_b is False

    # run_gate handles pass, results error, and threshold failure
    ok_res = subprocess.CompletedProcess([], 0, stdout=sample, stderr="")
    with patch("mutmut_gates._run_mutmut_cmd", side_effect=[ok_res, ok_res]):
        assert mutmut_gates.run_gate("mutmut", min_msi=80.0) == 0

    bad_res = subprocess.CompletedProcess([], 2, stdout="", stderr="db corrupt")
    with patch("mutmut_gates._run_mutmut_cmd", side_effect=[ok_res, bad_res]):
        assert mutmut_gates.run_gate("mutmut") == 1

    low_res = subprocess.CompletedProcess(
        [], 0, stdout="a: killed\nb: survived\n", stderr=""
    )
    with patch("mutmut_gates._run_mutmut_cmd", side_effect=[ok_res, low_res]):
        assert mutmut_gates.run_gate("mutmut", min_msi=80.0) == 1


def test_config_validation_and_retry_delay_boundary_invariants(tmp_path: Path) -> None:
    """REQ-054: Kill boundary mutants in config_validation and http_client helpers."""
    assert as_strict_bool("f", None, True) is True
    assert as_strict_bool("f", False, True) is False
    with pytest.raises(ConfigError, match="must be a boolean"):
        as_strict_bool("f", "true", False)

    assert as_strict_int("n", None, 7) == 7
    assert as_strict_int("n", 42, 7) == 42
    with pytest.raises(ConfigError, match="must be an integer"):
        as_strict_int("n", True, 7)

    assert as_strict_str("s", None, "def") == "def"
    assert as_strict_str("s", "  hi  ") == "hi"
    with pytest.raises(ConfigError, match="must be a string"):
        as_strict_str("s", 123)

    validate_allowed_keys("[sec]", {"a": 1}, frozenset({"a", "b"}))
    with pytest.raises(ConfigError, match="Unknown configuration key"):
        validate_allowed_keys("[sec]", {"z": 1}, frozenset({"a"}))

    validate_safe_identifier("git.host", "host")
    with pytest.raises(ConfigError):
        validate_safe_identifier("-bad", "host")
    with pytest.raises(ConfigError):
        validate_safe_identifier("a:b", "user", forbid_colon=True)

    assert validate_repo_slug("app-1.0") == "app-1.0"
    with pytest.raises(ConfigError):
        validate_repo_slug("../x")
    assert validate_repo_path("org/sub/repo") == "org/sub/repo"
    with pytest.raises(ConfigError):
        validate_repo_path("org/../repo")

    child = safe_repo_child_path(tmp_path, "demo", suffix=".git")
    assert child == (tmp_path / "demo.git").resolve()

    prov22 = ProviderConfig("gh", "github", "github.com", "alice", ssh_port=22)
    assert build_ssh_url(prov22, "demo") == "git@github.com:alice/demo.git"
    prov2222 = ProviderConfig("gh", "github", "github.com", "alice", ssh_port=2222)
    assert build_ssh_url(prov2222, "demo") == "ssh://git@github.com:2222/alice/demo.git"
    loc = ProviderConfig("loc", "local", "local", "", local_path=tmp_path)
    assert build_ssh_url(loc, "demo") == str(tmp_path / "demo.git")

    assert retry_delay_sec({"retry-after": "3.5"}, 1) == 3.5
    assert retry_delay_sec({"retry-after": "999"}, 1) == 10.0
    assert retry_delay_sec({"retry-after": "invalid"}, 2) == 2.0
    assert ExitCode.OK == 0
