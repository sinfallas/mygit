#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Day-1 Brownfield SARIF 2.1.0 baseline evaluator and automatic ratchet (M45)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    DEFAULT_TOKEN_ECON_LIMIT,
    compact_json_dumps,
    redact_secrets,
    reject_duplicate_json_keys,
    truncate_json_list,
)

SCHEMA_VERSION = "1.0"
DEFAULT_BASELINE_REL = ".agents/sarif-baseline.json"
MAX_TTL_DAYS = 90
MAX_TTL_SECONDS = MAX_TTL_DAYS * 86_400
MIN_REASON_LENGTH = 8

FORBIDDEN_RULES: frozenset[str] = frozenset(
    {"SEC-03", "SEC-04", "SEC-06", "SEC-10", "OPS-SEC-001"}
)
FORBIDDEN_SECRET_EXACT_RULES: frozenset[str] = frozenset({"OPS-SEC-001"})
FORBIDDEN_SECRET_PREFIXES: tuple[str, ...] = ("GITLEAKS", "TRUFFLEHOG")
FORBIDDEN_SEVERITIES: frozenset[str] = frozenset({"CRITICAL"})
ALLOWED_SEVERITIES: frozenset[str] = frozenset({"HIGH", "MEDIUM", "LOW"})
BLOCKING_SEVERITIES: frozenset[str] = frozenset({"CRITICAL", "HIGH"})

DIAG_INVALID = "QA-BASELINE-INVALID"
DIAG_FORBIDDEN = "QA-BASELINE-FORBIDDEN"
DIAG_EXPIRED = "QA-BASELINE-EXPIRED"

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_CLI_ERROR = 2
EXIT_SKIPPED = 20

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "fingerprint",
        "rule_id",
        "severity",
        "owner",
        "reason",
        "created_at",
        "expires_at",
    }
)
_ROOT_KEYS: frozenset[str] = frozenset({"schema_version", "entries"})
_LEVEL_MAP: dict[str, str] = {
    "critical": "CRITICAL",
    "error": "HIGH",
    "warning": "MEDIUM",
    "note": "LOW",
    "none": "LOW",
}
_SEV_ALIASES: dict[str, str] = {
    "CRITICAL": "CRITICAL",
    "HIGH": "HIGH",
    "MEDIUM": "MEDIUM",
    "LOW": "LOW",
    "INFO": "LOW",
}


class BaselinePathError(ValueError):
    """Raised when a baseline or SARIF path escapes SEC-PATH-01 containment."""


@dataclass(frozen=True)
class BaselineDiagnostic:
    """Deterministic fail-closed diagnostic emitted during baseline validation."""

    code: str
    message: str
    fingerprint: str = ""


@dataclass(frozen=True)
class BaselineEntry:
    """Validated immutable entry in `.agents/sarif-baseline.json`."""

    fingerprint: str
    rule_id: str
    severity: str
    owner: str
    reason: str
    created_at: str
    expires_at: str
    created_dt: datetime
    expires_dt: datetime

    def to_dict(self) -> dict[str, str]:
        """Serialize entry into canonical JSON object."""
        return {
            "fingerprint": self.fingerprint,
            "rule_id": self.rule_id,
            "severity": self.severity,
            "owner": self.owner,
            "reason": self.reason,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class BaselineLoadResult:
    """Outcome of loading and validating `.agents/sarif-baseline.json`."""

    present: bool
    valid: bool
    path: Path | None
    entries: tuple[BaselineEntry, ...]
    active_by_fingerprint: dict[str, BaselineEntry]
    diagnostics: tuple[BaselineDiagnostic, ...]


@dataclass(frozen=True)
class SarifFindingRecord:
    """Normalized zero-snippet SARIF 2.1.0 finding anchored by line hash."""

    fingerprint: str
    rule_id: str
    severity: str
    artifact_uri: str
    start_line: int
    message: str
    source_file: str


@dataclass(frozen=True)
class BaselineEvaluation:
    """Partitioned SARIF findings, ratchet candidates, and fail-closed verdict."""

    baseline_present: bool
    baseline_valid: bool
    baselined: tuple[SarifFindingRecord, ...]
    new_or_unbaselined: tuple[SarifFindingRecord, ...]
    resolved_entries: tuple[BaselineEntry, ...]
    diagnostics: tuple[BaselineDiagnostic, ...]
    pruned_count: int
    blocking: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize evaluation summary without raw source snippets (SEC-06)."""
        return {
            "schema_version": SCHEMA_VERSION,
            "baseline_present": self.baseline_present,
            "baseline_valid": self.baseline_valid,
            "blocking": self.blocking,
            "baselined_count": len(self.baselined),
            "unbaselined_count": len(self.new_or_unbaselined),
            "resolved_count": len(self.resolved_entries),
            "pruned_count": self.pruned_count,
            "diagnostics": [
                {
                    "code": diag.code,
                    "message": redact_secrets(diag.message),
                    **({"fingerprint": diag.fingerprint} if diag.fingerprint else {}),
                }
                for diag in self.diagnostics
            ],
            "resolved_fingerprints": [
                entry.fingerprint for entry in self.resolved_entries
            ],
        }


def compute_primary_location_line_hash(
    rule_id: str, artifact_uri: str, start_line: int
) -> str:
    """Compute canonical QA-11X SARIF R6 `primaryLocationLineHash`."""
    norm_uri = artifact_uri.replace("\\", "/").lstrip("./")
    safe_line = start_line if start_line >= 1 else 1
    raw = f"{rule_id}|{norm_uri}|{safe_line}".encode()
    return hashlib.sha256(raw).hexdigest()


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _check_segments_no_symlink(root_real: Path, rel_parts: tuple[str, ...]) -> None:
    cursor = root_real
    for part in rel_parts:
        if part in ("", "."):
            continue
        if part == ".." or "\x00" in part:
            raise BaselinePathError(
                f"SEC-PATH-01 traversal segment rejected: {part!r}"
            )
        cursor = cursor / part
        if cursor.is_symlink():
            raise BaselinePathError(f"SEC-PATH-01 symlink segment rejected: {cursor}")


def resolve_contained_path(workspace: Path, raw_path: str) -> Path:
    """Resolve `raw_path` strictly inside `workspace`, rejecting symlinks."""
    if not raw_path or "\x00" in raw_path:
        raise BaselinePathError("SEC-PATH-01 empty or NUL path rejected")
    ws_real = workspace.resolve()
    candidate = Path(raw_path)
    if candidate.is_absolute():
        raise BaselinePathError(f"SEC-PATH-01 absolute path rejected: {raw_path}")
    _check_segments_no_symlink(ws_real, candidate.parts)
    resolved = (ws_real / candidate).resolve()
    if not resolved.is_relative_to(ws_real):
        raise BaselinePathError(f"SEC-PATH-01 path escapes workspace: {raw_path}")
    return resolved


def _load_strict_json_object(target: Path) -> dict[str, Any]:
    raw_text = target.read_text(encoding="utf-8")
    parsed = json.loads(raw_text, object_pairs_hook=reject_duplicate_json_keys)
    if not isinstance(parsed, dict):
        raise ValueError("JSON root must be an object")
    return parsed


def _validate_entry_shape(
    raw: Any, idx: int
) -> tuple[dict[str, Any] | None, list[BaselineDiagnostic]]:
    if not isinstance(raw, dict):
        msg = f"entries[{idx}] must be an object"
        return None, [BaselineDiagnostic(DIAG_INVALID, msg)]
    extras = sorted(set(raw.keys()) - _ENTRY_KEYS)
    missing = sorted(_ENTRY_KEYS - set(raw.keys()))
    diags: list[BaselineDiagnostic] = []
    if extras:
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, f"entries[{idx}] unexpected: {extras}")
        )
    if missing:
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, f"entries[{idx}] missing: {missing}")
        )
    return (None, diags) if diags else (raw, [])


def _validate_entry_strings(item: dict[str, Any], idx: int) -> list[BaselineDiagnostic]:
    diags: list[BaselineDiagnostic] = []
    fp = item["fingerprint"]
    if not isinstance(fp, str) or not _HEX64_RE.match(fp):
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, f"entries[{idx}].fingerprint not 64-hex")
        )
    if not isinstance(item["rule_id"], str) or not item["rule_id"].strip():
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, f"entries[{idx}].rule_id empty")
        )
    if not isinstance(item["owner"], str) or not item["owner"].strip():
        diags.append(BaselineDiagnostic(DIAG_INVALID, f"entries[{idx}].owner empty"))
    reason = item["reason"]
    if not isinstance(reason, str) or len(reason.strip()) < MIN_REASON_LENGTH:
        msg = f"entries[{idx}].reason must be >= {MIN_REASON_LENGTH} chars"
        diags.append(BaselineDiagnostic(DIAG_INVALID, msg))
    return diags


def _validate_entry_fields(
    item: dict[str, Any], idx: int
) -> tuple[tuple[datetime, datetime] | None, list[BaselineDiagnostic]]:
    diags = _validate_entry_strings(item, idx)
    created_dt = _parse_iso_utc(item["created_at"])
    expires_dt = _parse_iso_utc(item["expires_at"])
    if created_dt is None or expires_dt is None:
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, f"entries[{idx}] invalid ISO-8601 UTC")
        )
        return None, diags
    return (created_dt, expires_dt), diags


def _rule_id_tokens(rule_id: str) -> tuple[str, ...]:
    upper = rule_id.strip().upper()
    parts = [part.strip() for part in upper.split(":") if part.strip()]
    return (upper, *parts)


def is_critical_secret_rule(rule_id: str) -> bool:
    """Return True for secret rules always enforced as fail-closed CRITICAL."""
    return any(
        tok in FORBIDDEN_SECRET_EXACT_RULES
        or tok.startswith(FORBIDDEN_SECRET_PREFIXES)
        for tok in _rule_id_tokens(rule_id)
    )


def is_forbidden_rule(rule_id: str) -> bool:
    """Return True if rule_id is permanently non-baselinable (M45 + C-03)."""
    if is_critical_secret_rule(rule_id):
        return True
    return any(tok in FORBIDDEN_RULES for tok in _rule_id_tokens(rule_id))


def _validate_entry_policy(
    item: dict[str, Any], created_dt: datetime, expires_dt: datetime, idx: int
) -> list[BaselineDiagnostic]:
    diags: list[BaselineDiagnostic] = []
    fp = str(item["fingerprint"])
    sev = str(item["severity"]).strip().upper()
    rule_id = str(item["rule_id"]).strip().upper()
    if sev in FORBIDDEN_SEVERITIES or sev not in ALLOWED_SEVERITIES:
        diags.append(
            BaselineDiagnostic(
                DIAG_FORBIDDEN, f"entries[{idx}] forbidden severity '{sev}'", fp
            )
        )
    if is_forbidden_rule(rule_id):
        diags.append(
            BaselineDiagnostic(
                DIAG_FORBIDDEN, f"entries[{idx}] forbidden rule '{rule_id}'", fp
            )
        )
    ttl_seconds = (expires_dt - created_dt).total_seconds()
    if ttl_seconds <= 0 or ttl_seconds > MAX_TTL_SECONDS:
        msg = f"entries[{idx}] TTL must be > 0 and <= {MAX_TTL_DAYS} days"
        diags.append(BaselineDiagnostic(DIAG_FORBIDDEN, msg, fp))
    return diags


def _parse_single_entry(
    raw: Any, idx: int, now: datetime
) -> tuple[BaselineEntry | None, bool, list[BaselineDiagnostic]]:
    shaped, shape_diags = _validate_entry_shape(raw, idx)
    if shaped is None:
        return None, False, shape_diags
    dates, field_diags = _validate_entry_fields(shaped, idx)
    if dates is None or field_diags:
        return None, False, field_diags
    created_dt, expires_dt = dates
    policy_diags = _validate_entry_policy(shaped, created_dt, expires_dt, idx)
    if policy_diags:
        return None, False, policy_diags
    entry = BaselineEntry(
        fingerprint=str(shaped["fingerprint"]),
        rule_id=str(shaped["rule_id"]).strip(),
        severity=str(shaped["severity"]).strip().upper(),
        owner=str(shaped["owner"]).strip(),
        reason=str(shaped["reason"]).strip(),
        created_at=str(shaped["created_at"]).strip(),
        expires_at=str(shaped["expires_at"]).strip(),
        created_dt=created_dt,
        expires_dt=expires_dt,
    )
    if now > expires_dt:
        msg = (
            f"Baseline entry {entry.rule_id} ({entry.fingerprint[:12]}) "
            f"expired at {entry.expires_at}"
        )
        return entry, False, [BaselineDiagnostic(DIAG_EXPIRED, msg, entry.fingerprint)]
    return entry, True, []


def _validate_root_object(doc: dict[str, Any]) -> list[BaselineDiagnostic]:
    diags: list[BaselineDiagnostic] = []
    extras = sorted(set(doc.keys()) - _ROOT_KEYS)
    if extras:
        diags.append(BaselineDiagnostic(DIAG_INVALID, f"Unexpected keys: {extras}"))
    if doc.get("schema_version") != SCHEMA_VERSION:
        ver = doc.get("schema_version")
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, f"Unsupported schema_version: {ver!r}")
        )
    if not isinstance(doc.get("entries"), list):
        diags.append(
            BaselineDiagnostic(DIAG_INVALID, "Root 'entries' must be an array")
        )
    return diags


def _parse_entries_list(
    raw_entries: list[Any], now: datetime
) -> tuple[list[BaselineEntry], dict[str, BaselineEntry], list[BaselineDiagnostic]]:
    entries: list[BaselineEntry] = []
    active: dict[str, BaselineEntry] = {}
    diags: list[BaselineDiagnostic] = []
    seen_fps: set[str] = set()
    for idx, raw in enumerate(raw_entries):
        entry, is_active, item_diags = _parse_single_entry(raw, idx, now)
        diags.extend(item_diags)
        if entry is None:
            continue
        if entry.fingerprint in seen_fps:
            msg = f"Duplicate fingerprint: {entry.fingerprint}"
            diags.append(BaselineDiagnostic(DIAG_INVALID, msg, entry.fingerprint))
            continue
        seen_fps.add(entry.fingerprint)
        entries.append(entry)
        if is_active:
            active[entry.fingerprint] = entry
    return entries, active, diags


def load_and_validate_baseline(
    workspace: Path,
    baseline_rel: str = DEFAULT_BASELINE_REL,
    now_utc: datetime | None = None,
) -> BaselineLoadResult:
    """Load and validate `.agents/sarif-baseline.json` under fail-closed rules."""
    try:
        target = resolve_contained_path(workspace, baseline_rel)
    except BaselinePathError as exc:
        diag = BaselineDiagnostic(DIAG_INVALID, str(exc))
        return BaselineLoadResult(True, False, None, (), {}, (diag,))
    if not target.exists():
        return BaselineLoadResult(False, True, target, (), {}, ())
    try:
        doc = _load_strict_json_object(target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        diag = BaselineDiagnostic(DIAG_INVALID, f"Malformed baseline: {exc}")
        return BaselineLoadResult(True, False, target, (), {}, (diag,))
    root_diags = _validate_root_object(doc)
    if root_diags:
        return BaselineLoadResult(True, False, target, (), {}, tuple(root_diags))
    now = now_utc.astimezone(UTC) if now_utc is not None else datetime.now(UTC)
    entries, active, item_diags = _parse_entries_list(doc["entries"], now)
    return BaselineLoadResult(
        present=True,
        valid=len(item_diags) == 0,
        path=target,
        entries=tuple(entries),
        active_by_fingerprint=active,
        diagnostics=tuple(item_diags),
    )


_CVSS_THRESHOLDS: tuple[tuple[float, str], ...] = (
    (9.0, "CRITICAL"),
    (7.0, "HIGH"),
    (4.0, "MEDIUM"),
)


def _cvss_to_severity(raw_score: Any) -> str | None:
    if isinstance(raw_score, bool) or raw_score is None:
        return None
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(score):
        return None
    return next((lvl for floor, lvl in _CVSS_THRESHOLDS if score >= floor), "LOW")


def _severity_from_props(props: Any) -> str | None:
    if not isinstance(props, dict):
        return None
    raw_sev = props.get("severity")
    if isinstance(raw_sev, str):
        mapped = _SEV_ALIASES.get(raw_sev.strip().upper())
        if mapped:
            return mapped
    return _cvss_to_severity(props.get("security-severity"))


def _level_to_severity(raw_level: Any) -> str | None:
    if isinstance(raw_level, str):
        return _LEVEL_MAP.get(raw_level.lower())
    return None


def _resolve_sarif_severity(result: dict[str, Any], rule: dict[str, Any]) -> str:
    default_cfg = rule.get("defaultConfiguration")
    rule_level = default_cfg.get("level") if isinstance(default_cfg, dict) else None
    candidates = (
        _severity_from_props(result.get("properties")),
        _severity_from_props(rule.get("properties")),
        _level_to_severity(result.get("level")),
        _level_to_severity(rule_level),
    )
    for sev in candidates:
        if sev:
            return sev
    return "MEDIUM"


def _is_sarif_suppressed(result: dict[str, Any]) -> bool:
    suppressions = result.get("suppressions")
    if not isinstance(suppressions, list):
        return False
    return any(
        isinstance(item, dict) and str(item.get("status", "")).lower() != "rejected"
        for item in suppressions
    )


def _extract_location(result: dict[str, Any]) -> tuple[str, int]:
    locations = result.get("locations")
    if not isinstance(locations, list) or not locations:
        return "unknown", 1
    first = locations[0]
    phys = first.get("physicalLocation") if isinstance(first, dict) else None
    if not isinstance(phys, dict):
        return "unknown", 1
    art = phys.get("artifactLocation")
    uri = str(art.get("uri") or "unknown") if isinstance(art, dict) else "unknown"
    reg = phys.get("region")
    raw_line = reg.get("startLine", 1) if isinstance(reg, dict) else 1
    line = int(raw_line) if isinstance(raw_line, int) and raw_line >= 1 else 1
    return uri.replace("\\", "/").lstrip("./") or "unknown", line


def _extract_fingerprint(
    result: dict[str, Any], rule_id: str, uri: str, line: int
) -> str:
    pf = result.get("partialFingerprints")
    if isinstance(pf, dict):
        candidate = pf.get("primaryLocationLineHash")
        if isinstance(candidate, str) and _HEX64_RE.match(candidate):
            return candidate
    return compute_primary_location_line_hash(rule_id, uri, line)


def _index_rules(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tool = run.get("tool")
    driver = tool.get("driver") if isinstance(tool, dict) else None
    rules = driver.get("rules") if isinstance(driver, dict) else None
    if not isinstance(rules, list):
        return {}
    return {
        str(item["id"]): item
        for item in rules
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def _extract_tool_name(run: dict[str, Any]) -> str:
    tool = run.get("tool")
    driver = tool.get("driver") if isinstance(tool, dict) else None
    name = driver.get("name") if isinstance(driver, dict) else None
    return name.strip() if isinstance(name, str) else ""


def _record_from_sarif_result(
    res: dict[str, Any],
    rules_by_id: dict[str, dict[str, Any]],
    source_rel: str,
    tool_name: str = "",
) -> SarifFindingRecord:
    rule_id = str(res.get("ruleId") or "UNKNOWN")
    uri, line = _extract_location(res)
    msg_obj = res.get("message")
    msg_text = str(msg_obj.get("text") or "") if isinstance(msg_obj, dict) else ""
    forced_critical = is_critical_secret_rule(rule_id) or is_critical_secret_rule(
        tool_name
    )
    severity = (
        "CRITICAL"
        if forced_critical
        else _resolve_sarif_severity(res, rules_by_id.get(rule_id, {}))
    )
    return SarifFindingRecord(
        fingerprint=_extract_fingerprint(res, rule_id, uri, line),
        rule_id=rule_id,
        severity=severity,
        artifact_uri=uri,
        start_line=line,
        message=redact_secrets(msg_text),
        source_file=source_rel,
    )


def _parse_sarif_run(run: Any, source_rel: str) -> list[SarifFindingRecord]:
    if not isinstance(run, dict):
        return []
    rules_by_id = _index_rules(run)
    tool_name = _extract_tool_name(run)
    results = run.get("results")
    if not isinstance(results, list):
        return []
    return [
        _record_from_sarif_result(res, rules_by_id, source_rel, tool_name)
        for res in results
        if isinstance(res, dict) and not _is_sarif_suppressed(res)
    ]


def discover_sarif_files(workspace: Path) -> list[str]:
    """Discover SARIF 2.1.0 files under artifacts and cache directories."""
    found: list[str] = []
    for rel_dir in (".agents/artifacts", ".agents/.cache/sarif"):
        folder = workspace / rel_dir
        if not folder.is_dir() or folder.is_symlink():
            continue
        for item in sorted(folder.glob("*.sarif")):
            if item.is_file() and not item.is_symlink():
                found.append(f"{rel_dir}/{item.name}")
    return found


def extract_sarif_findings(
    workspace: Path, sarif_rel_paths: Sequence[str]
) -> tuple[list[SarifFindingRecord], list[BaselineDiagnostic]]:
    """Load and normalize SARIF 2.1.0 findings strictly within `workspace`."""
    findings: list[SarifFindingRecord] = []
    diags: list[BaselineDiagnostic] = []
    for rel in sarif_rel_paths:
        try:
            target = resolve_contained_path(workspace, rel)
            doc = _load_strict_json_object(target)
        except (
            BaselinePathError,
            OSError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            msg = f"Invalid SARIF {rel}: {exc}"
            diags.append(BaselineDiagnostic(DIAG_INVALID, msg))
            continue
        if doc.get("version") != "2.1.0" or not isinstance(doc.get("runs"), list):
            diags.append(
                BaselineDiagnostic(DIAG_INVALID, f"Unsupported SARIF in '{rel}'")
            )
            continue
        for run in doc["runs"]:
            findings.extend(_parse_sarif_run(run, rel))
    return findings, diags


def _atomic_write_baseline(
    workspace: Path, baseline_rel: str, entries: Sequence[BaselineEntry]
) -> None:
    target = resolve_contained_path(workspace, baseline_rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "entries": [entry.to_dict() for entry in entries],
    }
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".sarif-baseline.", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _is_forbidden_finding(item: SarifFindingRecord) -> bool:
    return item.severity in FORBIDDEN_SEVERITIES or is_forbidden_rule(item.rule_id)


def _partition_findings(
    findings: Sequence[SarifFindingRecord],
    active_map: dict[str, BaselineEntry],
) -> tuple[
    list[SarifFindingRecord], list[SarifFindingRecord], list[BaselineDiagnostic]
]:
    baselined: list[SarifFindingRecord] = []
    unbaselined: list[SarifFindingRecord] = []
    diags: list[BaselineDiagnostic] = []
    for item in findings:
        if item.fingerprint not in active_map:
            unbaselined.append(item)
            continue
        if _is_forbidden_finding(item):
            msg = f"Cannot baseline active {item.severity} finding {item.rule_id}"
            diags.append(BaselineDiagnostic(DIAG_FORBIDDEN, msg, item.fingerprint))
            unbaselined.append(item)
            continue
        baselined.append(item)
    return baselined, unbaselined, diags


def evaluate_sarif_baseline(
    workspace: Path,
    sarif_rel_paths: Sequence[str] | None = None,
    *,
    baseline_rel: str = DEFAULT_BASELINE_REL,
    now_utc: datetime | None = None,
    prune: bool = False,
) -> BaselineEvaluation:
    """Evaluate SARIF findings against baseline with optional ratchet prune."""
    loaded = load_and_validate_baseline(workspace, baseline_rel, now_utc=now_utc)
    sarif_list = (
        list(sarif_rel_paths)
        if sarif_rel_paths is not None
        else discover_sarif_files(workspace)
    )
    findings, sarif_diags = extract_sarif_findings(workspace, sarif_list)
    baselined, unbaselined, part_diags = _partition_findings(
        findings, loaded.active_by_fingerprint
    )
    all_diags = (*loaded.diagnostics, *sarif_diags, *part_diags)
    baseline_valid = loaded.valid and not sarif_diags and not part_diags

    active_fps = {item.fingerprint for item in findings}
    resolved = tuple(e for e in loaded.entries if e.fingerprint not in active_fps)
    remaining = tuple(e for e in loaded.entries if e.fingerprint in active_fps)

    pruned_count = 0
    if prune and loaded.present and baseline_valid and resolved:
        _atomic_write_baseline(workspace, baseline_rel, remaining)
        pruned_count = len(resolved)

    has_blocker = any(item.severity in BLOCKING_SEVERITIES for item in unbaselined)
    return BaselineEvaluation(
        baseline_present=loaded.present,
        baseline_valid=baseline_valid,
        baselined=tuple(baselined),
        new_or_unbaselined=tuple(unbaselined),
        resolved_entries=resolved,
        diagnostics=all_diags,
        pruned_count=pruned_count,
        blocking=(not baseline_valid) or has_blocker,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Day-1 Brownfield SARIF 2.1.0 baseline evaluator (M45).",
        epilog=(
            "Examples:\n"
            "  python3 .agents/scripts/sarif_baseline.py --workspace . --json\n"
            "  python3 .agents/scripts/sarif_baseline.py --workspace . --prune "
            "--json\n\n"
            "Exit codes: 0=PASS, 1=BLOCKED (unbaselined/expired/forbidden), "
            "2=CLI error, 20=SKIPPED."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--workspace", default=".", help="Workspace root directory.")
    parser.add_argument(
        "--baseline",
        default=DEFAULT_BASELINE_REL,
        help="Workspace-relative path to SARIF baseline JSON.",
    )
    parser.add_argument(
        "--sarif",
        action="append",
        default=None,
        help="Workspace-relative SARIF 2.1.0 path (repeatable).",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Atomically prune resolved fingerprints (automatic ratchet).",
    )
    parser.add_argument(
        "--now",
        default=None,
        help="Fixed ISO-8601 UTC timestamp for deterministic TTL evaluation.",
    )
    parser.add_argument(
        "--skip-if-absent",
        action="store_true",
        help="Return exit 20 when neither baseline nor SARIF reports exist.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_TOKEN_ECON_LIMIT,
        help="Max diagnostics/fingerprints in --json stdout (default: 20).",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Disable --limit truncation in --json stdout.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit compact JSON output."
    )
    return parser


def _parse_now_arg(raw_now: str | None) -> datetime | None:
    if raw_now is None:
        return None
    parsed = _parse_iso_utc(raw_now)
    if parsed is None:
        raise ValueError(f"Invalid --now ISO-8601 UTC timestamp: {raw_now!r}")
    return parsed


def _should_skip_absent(
    workspace: Path, baseline_rel: str, sarif_paths: Sequence[str]
) -> bool:
    if sarif_paths:
        return False
    try:
        return not resolve_contained_path(workspace, baseline_rel).exists()
    except BaselinePathError:
        return False


def _bound_baseline_payload(
    payload: dict[str, Any], *, limit: int, full: bool
) -> dict[str, Any]:
    diags, d_trunc, d_rem = truncate_json_list(
        payload.get("diagnostics", []), limit=limit, full=full
    )
    fps, f_trunc, f_rem = truncate_json_list(
        payload.get("resolved_fingerprints", []), limit=limit, full=full
    )
    out = dict(payload)
    out["diagnostics"] = diags
    out["resolved_fingerprints"] = fps
    if d_trunc or f_trunc:
        out["truncated"] = True
        out["remaining"] = d_rem + f_rem
    return out


def _print_cli_result(
    result: BaselineEvaluation,
    as_json: bool,
    *,
    limit: int = DEFAULT_TOKEN_ECON_LIMIT,
    full: bool = False,
) -> None:
    if as_json:
        bounded = _bound_baseline_payload(result.to_dict(), limit=limit, full=full)
        print(compact_json_dumps(bounded))
        return
    status = "FAIL" if result.blocking else "PASS"
    print(
        f"[{status}] SARIF-BASELINE | present={result.baseline_present} "
        f"valid={result.baseline_valid} baselined={len(result.baselined)} "
        f"unbaselined={len(result.new_or_unbaselined)} "
        f"resolved={len(result.resolved_entries)} pruned={result.pruned_count}"
    )
    for diag in result.diagnostics:
        print(f"  - [{diag.code}] {redact_secrets(diag.message)}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning 0 (pass), 1 (blocked), 2 (CLI), or 20 (skipped)."""
    args = _build_parser().parse_args(argv)
    workspace = Path(args.workspace)
    try:
        now_dt = _parse_now_arg(args.now)
    except ValueError as exc:
        print(f"❌ [sarif-baseline] {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    sarif_paths = (
        args.sarif if args.sarif is not None else discover_sarif_files(workspace)
    )
    if args.skip_if_absent and _should_skip_absent(
        workspace, args.baseline, sarif_paths
    ):
        if args.json:
            print(compact_json_dumps({"status": "SKIPPED", "exit_code": EXIT_SKIPPED}))
        else:
            print("⚠️ [SKIPPED] Sin sarif-baseline.json ni reportes SARIF activos.")
        return EXIT_SKIPPED

    result = evaluate_sarif_baseline(
        workspace,
        sarif_paths,
        baseline_rel=args.baseline,
        now_utc=now_dt,
        prune=bool(args.prune),
    )
    _print_cli_result(
        result, bool(args.json), limit=int(args.limit), full=bool(args.full)
    )
    return EXIT_FAIL if result.blocking else EXIT_PASS


if __name__ == "__main__":  # pragma: no cover  # QA11X-APPROVED-EXCLUSION(CLI)
    raise SystemExit(main())
