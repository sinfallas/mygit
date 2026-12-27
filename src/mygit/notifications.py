"""Non-fatal post-mirror webhook, heartbeat, and ntfy notifications (REQ-030)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from mygit.config import NotificationsConfig
from mygit.errors import MyGitError, redact_secrets
from mygit.http_client import HttpRequestSpec, http_json_request
from mygit.version import __version__


@dataclass(frozen=True)
class _NotificationJob:
    """Single post-mirror HTTP notification target."""

    target: str
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    payload: Mapping[str, Any] | str | None = None


def _build_payload(report: Mapping[str, Any], *, failed: bool) -> dict[str, Any]:
    return {
        "event": "mygit.mirror.sync",
        "ok": not failed,
        "exit_code": int(report.get("exit_code", 0)),
        "summary": report.get("summary", {}),
    }


def _format_ntfy_body(report: Mapping[str, Any], *, failed: bool) -> str:
    state = "FAILED" if failed else "OK"
    exit_code = int(report.get("exit_code", 0))
    raw_summary = report.get("summary", {})
    summary = raw_summary if isinstance(raw_summary, Mapping) else {}
    return (
        f"mygit mirror sync {state} (exit {exit_code}): "
        f"synced={summary.get('synced', 0)} "
        f"created={summary.get('created', 0)} "
        f"skipped={summary.get('skipped', 0)} "
        f"diverged={summary.get('diverged', 0)} "
        f"failed={summary.get('failed', 0)}"
    )


def _should_send_general(url: str, cfg: NotificationsConfig, failed: bool) -> bool:
    if not url:
        return False
    return failed or not cfg.on_failure_only


def _heartbeat_or_failure_job(
    cfg: NotificationsConfig, payload: Mapping[str, Any], *, failed: bool
) -> _NotificationJob | None:
    if failed:
        failure_url = cfg.failure_url.strip()
        return (
            _NotificationJob("failure", "POST", failure_url, payload=payload)
            if failure_url
            else None
        )
    heartbeat_url = cfg.heartbeat_url.strip()
    return (
        _NotificationJob("heartbeat", "GET", heartbeat_url) if heartbeat_url else None
    )


def _broadcast_jobs(
    cfg: NotificationsConfig,
    payload: Mapping[str, Any],
    report: Mapping[str, Any],
    *,
    failed: bool,
) -> list[_NotificationJob]:
    jobs: list[_NotificationJob] = []
    webhook_url = cfg.webhook_url.strip()
    if _should_send_general(webhook_url, cfg, failed):
        jobs.append(_NotificationJob("webhook", "POST", webhook_url, payload=payload))
    ntfy_url = cfg.ntfy_url.strip()
    if _should_send_general(ntfy_url, cfg, failed):
        priority = "high" if failed else "default"
        headers = {"Title": "mygit mirror sync", "Priority": priority}
        body = _format_ntfy_body(report, failed=failed)
        jobs.append(
            _NotificationJob("ntfy", "POST", ntfy_url, headers=headers, payload=body)
        )
    return jobs


def _collect_jobs(
    cfg: NotificationsConfig, report: Mapping[str, Any], *, failed: bool
) -> list[_NotificationJob]:
    payload = _build_payload(report, failed=failed)
    primary = _heartbeat_or_failure_job(cfg, payload, failed=failed)
    jobs = [primary] if primary is not None else []
    jobs.extend(_broadcast_jobs(cfg, payload, report, failed=failed))
    return jobs


def _build_request_headers(
    job: _NotificationJob, cfg: NotificationsConfig
) -> tuple[dict[str, str], tuple[str, ...]]:
    headers = {"User-Agent": f"mygit/{__version__}", **job.headers}
    token = os.environ.get(cfg.token_env, "").strip() if cfg.token_env else ""
    if token:
        headers["Authorization"] = f"Bearer {token}"
        return headers, (token,)
    return headers, ()


def _send_target(job: _NotificationJob, cfg: NotificationsConfig) -> dict[str, Any]:
    headers, secrets = _build_request_headers(job, cfg)
    spec = HttpRequestSpec(
        method=job.method,
        url=job.url,
        headers=headers,
        payload=job.payload,
        timeout_sec=cfg.timeout_sec,
        verify_tls=cfg.verify_tls,
        allow_insecure_http=cfg.allow_insecure_http,
        allow_private_network=cfg.allow_private_network,
        secrets=secrets,
    )
    try:
        resp = http_json_request(spec, max_attempts=1)
    except MyGitError as exc:
        return {
            "target": job.target,
            "status": "failed",
            "detail": redact_secrets(str(exc), secrets),
        }
    status = "ok" if 200 <= resp.status < 300 else "failed"
    return {"target": job.target, "status": status, "http_status": resp.status}


def dispatch_mirror_notifications(
    cfg: NotificationsConfig,
    report: Mapping[str, Any],
    *,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Dispatch configured post-mirror notifications without failing sync (REQ-030)."""
    if dry_run:
        return []
    failed = int(report.get("exit_code", 0)) != 0
    jobs = _collect_jobs(cfg, report, failed=failed)
    return [_send_target(job, cfg) for job in jobs]


__all__ = ["dispatch_mirror_notifications"]
