"""Unit tests for post-mirror notifications (REQ-030) and agent-init (REQ-033)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from mygit import notifications
from mygit.agent_init import (
    AGENT_MARKER_END,
    AGENT_MARKER_START,
    VALID_AGENT_FORMATS,
    AgentInitOptions,
    build_agent_snippet,
    run_agent_init,
)
from mygit.config import NotificationsConfig, SafetyConfig
from mygit.errors import AuthNetworkError, ConfigError, ExitCode, GuardrailError
from mygit.notifications import dispatch_mirror_notifications
from mygit.providers.base import HttpRequestSpec, HttpResponse


def _full_notifications_cfg(
    *,
    on_failure_only: bool = False,
    timeout_sec: int = 7,
    allow_insecure_http: bool = True,
) -> NotificationsConfig:
    return NotificationsConfig(
        heartbeat_url="https://hc.example.test/ping",
        failure_url="https://hc.example.test/fail",
        webhook_url="https://hooks.example.test/mirror",
        ntfy_url="https://ntfy.example.test/mygit",
        on_failure_only=on_failure_only,
        timeout_sec=timeout_sec,
        allow_insecure_http=allow_insecure_http,
    )


def _install_http_recorder(
    monkeypatch: pytest.MonkeyPatch,
    responses: list[HttpResponse | Exception] | None = None,
) -> list[tuple[HttpRequestSpec, int]]:
    calls: list[tuple[HttpRequestSpec, int]] = []
    queue: list[HttpResponse | Exception] = list(responses or [])

    def _fake_request(spec: HttpRequestSpec, *, max_attempts: int = 3) -> HttpResponse:
        calls.append((spec, max_attempts))
        if not queue:
            return HttpResponse(status=200, headers={}, body="{}")
        nxt = queue.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    monkeypatch.setattr(notifications, "http_json_request", _fake_request)
    return calls


def test_notifications_dry_run_skips_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-030: dry_run returns empty list and performs zero HTTP requests."""
    calls = _install_http_recorder(monkeypatch)
    cfg = _full_notifications_cfg()
    report: dict[str, Any] = {"exit_code": 0, "summary": {"synced": 1}}

    results = dispatch_mirror_notifications(cfg, report, dry_run=True)

    assert results == []
    assert calls == []


def test_notifications_empty_config_dispatches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-030: empty NotificationsConfig emits zero HTTP requests."""
    calls = _install_http_recorder(monkeypatch)
    cfg = NotificationsConfig()

    ok_results = dispatch_mirror_notifications(cfg, {"exit_code": 0, "summary": {}})
    fail_results = dispatch_mirror_notifications(cfg, {"exit_code": 5, "summary": {}})

    assert ok_results == []
    assert fail_results == []
    assert calls == []


def test_notifications_success_triggers_heartbeat_webhook_ntfy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-030: success triggers heartbeat, webhook, and ntfy while skipping failure."""
    calls = _install_http_recorder(monkeypatch)
    cfg = _full_notifications_cfg(timeout_sec=7, allow_insecure_http=True)
    report: dict[str, Any] = {
        "exit_code": 0,
        "summary": {"synced": 2, "failed": 0},
    }

    results = dispatch_mirror_notifications(cfg, report)

    assert results == [
        {"target": "heartbeat", "status": "ok", "http_status": 200},
        {"target": "webhook", "status": "ok", "http_status": 200},
        {"target": "ntfy", "status": "ok", "http_status": 200},
    ]
    assert len(calls) == 3

    hb_spec, hb_attempts = calls[0]
    assert hb_spec.method == "GET"
    assert hb_spec.url == cfg.heartbeat_url
    assert hb_spec.payload is None
    assert hb_spec.timeout_sec == 7
    assert hb_spec.allow_insecure_http is True
    assert hb_attempts == 1

    wh_spec, wh_attempts = calls[1]
    expected_payload = {
        "event": "mygit.mirror.sync",
        "ok": True,
        "exit_code": 0,
        "summary": {"synced": 2, "failed": 0},
    }
    assert wh_spec.method == "POST"
    assert wh_spec.url == cfg.webhook_url
    assert wh_spec.payload == expected_payload
    assert wh_attempts == 1

    ntfy_spec, ntfy_attempts = calls[2]
    assert ntfy_spec.method == "POST"
    assert ntfy_spec.url == cfg.ntfy_url
    assert ntfy_spec.headers["Title"] == "mygit mirror sync"
    assert ntfy_spec.headers["Priority"] == "default"
    assert ntfy_spec.headers["User-Agent"].startswith("mygit/")
    assert isinstance(ntfy_spec.payload, str)
    assert "mygit mirror sync OK" in ntfy_spec.payload
    assert "synced=2" in ntfy_spec.payload
    assert ntfy_attempts == 1


def test_notifications_failure_triggers_failure_webhook_ntfy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-030: failure triggers failure_url, webhook, and high-priority ntfy."""
    calls = _install_http_recorder(monkeypatch)
    cfg = _full_notifications_cfg()
    report: dict[str, Any] = {
        "exit_code": int(ExitCode.PARTIAL_FAILURE),
        "summary": {"synced": 1, "failed": 1},
    }

    results = dispatch_mirror_notifications(cfg, report)

    assert [item["target"] for item in results] == ["failure", "webhook", "ntfy"]
    assert all(item["status"] == "ok" for item in results)
    assert calls[0][0].method == "POST"
    assert calls[0][0].url == cfg.failure_url
    assert calls[0][0].payload == {
        "event": "mygit.mirror.sync",
        "ok": False,
        "exit_code": 5,
        "summary": {"synced": 1, "failed": 1},
    }
    assert calls[2][0].headers["Title"] == "mygit mirror sync"
    assert calls[2][0].headers["Priority"] == "high"
    assert isinstance(calls[2][0].payload, str)
    assert "mygit mirror sync FAILED" in calls[2][0].payload


def test_notifications_on_failure_only_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-030: on_failure_only skips webhook/ntfy on success and sends on failure."""
    calls = _install_http_recorder(monkeypatch)
    cfg = _full_notifications_cfg(on_failure_only=True)

    ok_results = dispatch_mirror_notifications(
        cfg, {"exit_code": 0, "summary": {"synced": 3}}
    )
    assert [item["target"] for item in ok_results] == ["heartbeat"]
    assert len(calls) == 1

    fail_results = dispatch_mirror_notifications(
        cfg, {"exit_code": 5, "summary": {"failed": 1}}
    )
    assert [item["target"] for item in fail_results] == ["failure", "webhook", "ntfy"]
    assert len(calls) == 4


def test_notifications_non_2xx_and_auth_network_error_are_non_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-030: AuthNetworkError and HTTP 500 are recorded without halting dispatch."""
    secret_err = AuthNetworkError(
        "Network error calling https://alice:supersecretpass@hooks.example.test/p"
    )
    _install_http_recorder(
        monkeypatch,
        responses=[
            secret_err,
            HttpResponse(status=500, headers={}, body="boom"),
            HttpResponse(status=204, headers={}, body=""),
        ],
    )
    cfg = _full_notifications_cfg()

    results = dispatch_mirror_notifications(cfg, {"exit_code": 0, "summary": {}})

    assert results[0]["target"] == "heartbeat"
    assert results[0]["status"] == "failed"
    assert "supersecretpass" not in str(results[0]["detail"])
    assert "***REDACTED***" in str(results[0]["detail"])
    assert results[1] == {"target": "webhook", "status": "failed", "http_status": 500}
    assert results[2] == {"target": "ntfy", "status": "ok", "http_status": 204}


@pytest.mark.parametrize(
    ("fmt", "expected_heading"),
    [
        ("agents-md", "AGENTS.md"),
        ("claude", "CLAUDE.md"),
        ("cursor", ".cursorrules"),
    ],
)
def test_agent_snippet_formats_compact_and_complete(
    fmt: str, expected_heading: str
) -> None:
    """REQ-033: all 3 agent-init formats are <= 1400 bytes with required commands."""
    assert fmt in VALID_AGENT_FORMATS
    snippet = build_agent_snippet(fmt)
    raw = snippet.encode("utf-8")

    assert len(raw) <= 1400
    assert len(raw) <= 2048
    assert snippet.startswith(AGENT_MARKER_START)
    assert snippet.endswith(AGENT_MARKER_END)
    assert expected_heading in snippet
    assert "mygit context --recent 5 --with-diff-stat --json" in snippet
    assert "mygit diff-summary --json" in snippet
    assert "mygit log-compact -n 10 --json" in snippet
    assert "mygit status-all --only-dirty --json" in snippet
    assert 'mygit up "<msg>" --staged --quiet-ok --json' in snippet
    assert "MYGIT_READ_ONLY=1" in snippet
    assert "never bypass" in snippet.lower()


def test_agent_init_invalid_format_raises_config_error() -> None:
    """REQ-033: unknown agent-init format raises ConfigError (exit code 2)."""
    with pytest.raises(ConfigError, match="Invalid agent-init format") as exc_info:
        run_agent_init(AgentInitOptions(fmt="invalid"), SafetyConfig())

    assert exc_info.value.code == ExitCode.USAGE_OR_CONFIG


def test_agent_init_preview_stdout_mode() -> None:
    """REQ-033: preview mode returns snippet and byte count even when read_only."""
    res = run_agent_init(AgentInitOptions(fmt="claude"), SafetyConfig(read_only=True))

    assert res["format"] == "claude"
    assert res["exit_code"] == 0
    assert "CLAUDE.md" in res["snippet"]
    assert res["bytes"] == len(res["snippet"].encode("utf-8"))


def test_agent_init_check_missing_path_raises_config_error() -> None:
    """REQ-033: --check without --write PATH raises ConfigError."""
    with pytest.raises(ConfigError, match="Pass --write PATH with --check"):
        run_agent_init(AgentInitOptions(check=True), SafetyConfig())


def test_agent_init_check_absent_and_incomplete_markers(tmp_path: Path) -> None:
    """REQ-033: --check returns exit 5 when file is missing or lacks both markers."""
    missing = tmp_path / "AGENTS.md"
    res_missing = run_agent_init(
        AgentInitOptions(write_path=missing, check=True),
        SafetyConfig(read_only=True),
    )
    assert res_missing == {
        "format": "agents-md",
        "path": str(missing),
        "present": False,
        "exit_code": int(ExitCode.PARTIAL_FAILURE),
    }

    plain = tmp_path / "PLAIN.md"
    plain.write_text("# No markers here\n", encoding="utf-8")
    res_plain = run_agent_init(
        AgentInitOptions(write_path=plain, check=True), SafetyConfig()
    )
    assert res_plain["present"] is False
    assert res_plain["exit_code"] == 5

    partial = tmp_path / "PARTIAL.md"
    partial.write_text(f"{AGENT_MARKER_START}\nincomplete\n", encoding="utf-8")
    res_partial = run_agent_init(
        AgentInitOptions(write_path=partial, check=True), SafetyConfig()
    )
    assert res_partial["present"] is False
    assert res_partial["exit_code"] == 5


def test_agent_init_write_create_update_unchanged_and_check_present(
    tmp_path: Path,
) -> None:
    """REQ-033: --write creates, updates, is idempotent, and --check returns 0."""
    target = tmp_path / "nested" / "AGENTS.md"
    safety = SafetyConfig()

    created = run_agent_init(
        AgentInitOptions(fmt="agents-md", write_path=target), safety
    )
    assert created["status"] == "created"
    assert created["exit_code"] == 0
    assert created["path"] == str(target)
    assert created["bytes"] == len(build_agent_snippet("agents-md").encode("utf-8"))

    checked = run_agent_init(
        AgentInitOptions(fmt="agents-md", write_path=target, check=True), safety
    )
    assert checked == {
        "format": "agents-md",
        "path": str(target),
        "present": True,
        "exit_code": 0,
    }

    unchanged = run_agent_init(
        AgentInitOptions(fmt="agents-md", write_path=target), safety
    )
    assert unchanged["status"] == "unchanged"

    updated = run_agent_init(AgentInitOptions(fmt="claude", write_path=target), safety)
    assert updated["status"] == "updated"
    text = target.read_text(encoding="utf-8")
    assert "CLAUDE.md" in text
    assert "AGENTS.md" not in text

    unchanged_after = run_agent_init(
        AgentInitOptions(fmt="claude", write_path=target), safety
    )
    assert unchanged_after["status"] == "unchanged"


def test_agent_init_write_append_and_preserve_surrounding_text(tmp_path: Path) -> None:
    """REQ-033: --write appends to existing files and preserves surrounding blocks."""
    safety = SafetyConfig()

    existing = tmp_path / ".cursorrules"
    existing.write_text("# Team Rules\n\nWrite clean code.\n", encoding="utf-8")
    cursor_opts = AgentInitOptions(fmt="cursor", write_path=existing)
    appended = run_agent_init(cursor_opts, safety)
    assert appended["status"] == "appended"
    content = existing.read_text(encoding="utf-8")
    assert content.startswith("# Team Rules\n\nWrite clean code.\n\n")
    assert ".cursorrules" in content
    assert run_agent_init(cursor_opts, safety)["status"] == "unchanged"

    wrapped = tmp_path / "WRAPPED.md"
    wrapped.write_text(
        f"# Top\n\n{AGENT_MARKER_START}\nold\n{AGENT_MARKER_END}\n\n# Footer\n",
        encoding="utf-8",
    )
    replaced = run_agent_init(
        AgentInitOptions(fmt="agents-md", write_path=wrapped), safety
    )
    assert replaced["status"] == "updated"
    wrapped_text = wrapped.read_text(encoding="utf-8")
    assert wrapped_text.startswith("# Top\n\n")
    assert wrapped_text.endswith("\n\n# Footer\n")
    assert "old" not in wrapped_text

    empty_file = tmp_path / "EMPTY.md"
    empty_file.write_text("", encoding="utf-8")
    empty_res = run_agent_init(
        AgentInitOptions(fmt="agents-md", write_path=empty_file), safety
    )
    assert empty_res["status"] == "appended"
    assert empty_file.read_text(encoding="utf-8").startswith(AGENT_MARKER_START)


def test_agent_init_write_blocked_by_read_only_safety(tmp_path: Path) -> None:
    """REQ-033: --write fails with GuardrailError (exit code 6) when read_only=True."""
    target = tmp_path / "AGENTS.md"
    with pytest.raises(GuardrailError, match="read-only") as exc_info:
        run_agent_init(
            AgentInitOptions(write_path=target), SafetyConfig(read_only=True)
        )

    assert exc_info.value.code == ExitCode.GUARDRAIL_BLOCKED
    assert not target.exists()
