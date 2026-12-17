"""Non-fatal post-mirror webhook, heartbeat, and ntfy notifications (REQ-030)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from mygit.config import NotificationsConfig
from mygit.errors import MyGitError, redact_secrets
from mygit.providers.base import HttpRequestSpec, http_json_request


@dataclass(frozen=True)
class _NotificationJob:
    """Single post-mirror HTTP notification target."""

    target: str
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    payload: Mapping[str, Any] | None = None


def _build_payload(report: Mapping[str, Any], *, failed: bool) -> dict[str, Any]:
    return {
        "event": "mygit.mirror.sync",
        "ok": not failed,
        "exit_code": int(report.get("exit_code", 0)),
        "summary": report.get("summary", {}),
    }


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
    cfg: NotificationsConfig, payload: Mapping[str, Any], *, failed: bool
) -> list[_NotificationJob]:
    jobs: list[_NotificationJob] = []
    webhook_url = cfg.webhook_url.strip()
    if _should_send_general(webhook_url, cfg, failed):
        jobs.append(_NotificationJob("webhook", "POST", webhook_url, payload=payload))
    ntfy_url = cfg.ntfy_url.strip()
    if _should_send_general(ntfy_url, cfg, failed):
        priority = "high" if failed else "default"
        headers = {"Title": "mygit mirror sync", "Priority": priority}
        jobs.append(
            _NotificationJob("ntfy", "POST", ntfy_url, headers=headers, payload=payload)
        )
    return jobs


def _collect_jobs(
    cfg: NotificationsConfig, report: Mapping[str, Any], *, failed: bool
) -> list[_NotificationJob]:
    payload = _build_payload(report, failed=failed)
    primary = _heartbeat_or_failure_job(cfg, payload, failed=failed)
    jobs = [primary] if primary is not None else []
    jobs.extend(_broadcast_jobs(cfg, payload, failed=failed))
    return jobs


def _send_target(job: _NotificationJob, cfg: NotificationsConfig) -> dict[str, Any]:
    spec = HttpRequestSpec(
        method=job.method,
        url=job.url,
        headers=job.headers,
        payload=job.payload,
        timeout_sec=cfg.timeout_sec,
        allow_insecure_http=cfg.allow_insecure_http,
    )
    try:
        resp = http_json_request(spec, max_attempts=1)
    except MyGitError as exc:
        return {
            "target": job.target,
            "status": "failed",
            "detail": redact_secrets(str(exc)),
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
