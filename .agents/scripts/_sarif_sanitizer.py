#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Shared SARIF 2.1.0 sanitizer and builder (Wave 5 I4 + SEC-06 + SEC-PATH-01)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import redact_secrets, reject_duplicate_json_keys  # noqa: E402

SARIF_VERSION = "2.1.0"
SARIF_SCHEMA = (
    "https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json"
)
FORBIDDEN_SARIF_KEYS: frozenset[str] = frozenset(
    {"snippet", "contextRegion", "contents", "rendered"}
)
DEFAULT_STRIP_PREFIXES: tuple[str, ...] = ("/src/", "/workspace/", "/app/")
_LEVEL_TO_R6: dict[str, tuple[str, str]] = {
    "critical": ("CRITICAL", "error"),
    "error": ("HIGH", "error"),
    "high": ("HIGH", "error"),
    "warning": ("MEDIUM", "warning"),
    "medium": ("MEDIUM", "warning"),
    "note": ("LOW", "note"),
    "low": ("LOW", "note"),
    "info": ("LOW", "note"),
    "none": ("LOW", "note"),
}
_R6_PROP_ALIASES: dict[str, str] = {
    "critical": "CRITICAL",
    "high": "HIGH",
    "medium": "MEDIUM",
    "low": "LOW",
    "info": "LOW",
}
_CVSS_THRESHOLDS: tuple[tuple[float, str], ...] = (
    (9.0, "CRITICAL"),
    (7.0, "HIGH"),
    (4.0, "MEDIUM"),
)
_SEV_TAG_PREFIXES: tuple[str, ...] = ("severity:", "severity/", "severity=")


class SarifSanitizerError(ValueError):
    """Raised when SARIF input/output violates I4, SEC-PATH-01, or JSON safety."""


@dataclass(frozen=True)
class SanitizedFinding:
    """Normalized zero-snippet finding ready for SARIF 2.1.0 emission."""

    rule_id: str
    uri: str
    start_line: int
    message: str
    severity: str
    level: str
    fingerprint: str
    help_text: str = ""


def _assert_no_symlink_chain(root_real: Path, target: Path) -> None:
    if target.is_symlink():
        raise SarifSanitizerError(f"SEC-PATH-01 symlink rejected: {target}")
    for parent in target.parents:
        if parent == root_real:
            break
        if parent.is_symlink():
            raise SarifSanitizerError(f"SEC-PATH-01 parent symlink rejected: {parent}")


def resolve_contained_output(workspace: Path, raw_rel: str) -> Path:
    """Resolve an output path strictly contained within workspace (no symlinks)."""
    cleaned = raw_rel.strip()
    if not cleaned or "\0" in cleaned:
        raise SarifSanitizerError("SEC-PATH-01 empty or NUL path rejected.")
    rel_obj = Path(cleaned)
    if rel_obj.is_absolute() or ".." in rel_obj.parts:
        raise SarifSanitizerError(f"SEC-PATH-01 escaping path rejected: {raw_rel!r}")
    root_real = workspace.resolve()
    candidate = root_real / rel_obj
    _assert_no_symlink_chain(root_real, candidate)
    return candidate.resolve()


def _strip_uri_prefix(text: str, strip_prefixes: Sequence[str]) -> str:
    for prefix in strip_prefixes:
        if text.startswith(prefix):
            return text[len(prefix) :]
    return text


def normalize_rel_posix_uri(
    raw_uri: str,
    workspace: Path,
    strip_prefixes: Sequence[str] = DEFAULT_STRIP_PREFIXES,
) -> str:
    """Normalize an artifact URI into a workspace-relative POSIX path."""
    text = raw_uri.strip().replace("\\", "/").removeprefix("file://")
    root_posix = workspace.resolve().as_posix().rstrip("/") + "/"
    text = text.removeprefix(root_posix)
    text = _strip_uri_prefix(text, strip_prefixes)
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or ".." in Path(text).parts:
        raise SarifSanitizerError(f"SEC-PATH-01 unsafe SARIF URI rejected: {raw_uri!r}")
    return text


def compute_line_fingerprint(rule_id: str, rel_posix_uri: str, start_line: int) -> str:
    """Compute deterministic 64-hex lowercase primaryLocationLineHash."""
    line_num = max(1, int(start_line))
    token = f"{rule_id}|{rel_posix_uri}|{line_num}".encode()
    return hashlib.sha256(token).hexdigest()


def map_severity_to_r6(
    raw_level: str | None,
    rule_id: str,
    *,
    high_rules: frozenset[str] = frozenset(),
    critical_rules: frozenset[str] = frozenset(),
) -> tuple[str, str]:
    """Map scanner level + rule ID to frozen 4-level R6 (severity, sarif_level)."""
    if rule_id in critical_rules:
        return ("CRITICAL", "error")
    if rule_id in high_rules:
        return ("HIGH", "error")
    key = (raw_level or "warning").strip().lower()
    return _LEVEL_TO_R6.get(key, ("MEDIUM", "warning"))


def strip_forbidden_sarif_keys(node: Any) -> Any:
    """Recursively remove snippet/contextRegion/contents/rendered from JSON."""
    if isinstance(node, dict):
        return {
            key: strip_forbidden_sarif_keys(val)
            for key, val in node.items()
            if key not in FORBIDDEN_SARIF_KEYS
        }
    if isinstance(node, list):
        return [strip_forbidden_sarif_keys(item) for item in node]
    return node


def _check_dict_forbidden_keys(node: Mapping[str, Any], path: str) -> None:
    for key, val in node.items():
        if key in FORBIDDEN_SARIF_KEYS:
            raise SarifSanitizerError(f"I4 forbidden key {key!r} at {path}")
        assert_zero_forbidden_keys(val, f"{path}.{key}")


def assert_zero_forbidden_keys(node: Any, path: str = "$") -> None:
    """Fail closed if any I4 forbidden source-leakage key remains."""
    if isinstance(node, Mapping):
        _check_dict_forbidden_keys(node, path)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            assert_zero_forbidden_keys(item, f"{path}[{idx}]")


def _cvss_to_r6_label(raw_score: Any) -> str | None:
    if isinstance(raw_score, bool) or raw_score is None:
        return None
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(score):
        return None
    return next((lvl for floor, lvl in _CVSS_THRESHOLDS if score >= floor), "LOW")


def _severity_from_label(raw_val: Any) -> str | None:
    if not isinstance(raw_val, str):
        return None
    return _R6_PROP_ALIASES.get(raw_val.strip().lower())


def _severity_from_tag(tag: Any) -> str | None:
    if not isinstance(tag, str):
        return None
    norm = tag.strip().lower()
    if norm == "critical":
        return "CRITICAL"
    stripped = next(
        (norm[len(p) :] for p in _SEV_TAG_PREFIXES if norm.startswith(p)),
        None,
    )
    return _severity_from_label(stripped)


def _severity_from_tags(raw_tags: Any) -> str | None:
    if not isinstance(raw_tags, list):
        return None
    for tag in raw_tags:
        found = _severity_from_tag(tag)
        if found is not None:
            return found
    return None


def _severity_from_props(props: Any) -> str | None:
    if not isinstance(props, Mapping):
        return None
    raw_meta = props.get("metadata")
    meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
    candidates = (
        _severity_from_label(props.get("severity")),
        _cvss_to_r6_label(props.get("security-severity")),
        _severity_from_label(meta.get("severity")),
        _cvss_to_r6_label(meta.get("security-severity")),
        _severity_from_tags(props.get("tags")),
    )
    return next((sev for sev in candidates if sev is not None), None)


def _get_driver_rules(run: Mapping[str, Any]) -> list[Any]:
    tool = run.get("tool")
    if not isinstance(tool, Mapping):
        return []
    driver = tool.get("driver")
    if not isinstance(driver, Mapping):
        return []
    rules = driver.get("rules")
    return rules if isinstance(rules, list) else []


def _extract_rule_index(run: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    indexed: dict[str, Mapping[str, Any]] = {}
    for rule in _get_driver_rules(run):
        if not isinstance(rule, Mapping):
            continue
        rid = str(rule.get("id") or "").strip()
        if rid:
            indexed[rid] = rule
    return indexed


def _rule_default_level(rule: Mapping[str, Any]) -> str | None:
    cfg = rule.get("defaultConfiguration")
    if not isinstance(cfg, Mapping):
        return None
    lvl = cfg.get("level")
    return lvl if isinstance(lvl, str) else None


def _resolve_raw_severity(
    result: Mapping[str, Any], rule: Mapping[str, Any]
) -> str | None:
    raw_level = result.get("level")
    res_level = raw_level if isinstance(raw_level, str) else None
    candidates = (
        _severity_from_props(result.get("properties")),
        _severity_from_props(rule.get("properties")),
        res_level,
        _rule_default_level(rule),
    )
    return next((item for item in candidates if item), None)


def _extract_location(
    result: Mapping[str, Any],
    workspace: Path,
    strip_prefixes: Sequence[str],
) -> tuple[str, int]:
    locations = result.get("locations")
    if not isinstance(locations, list) or not locations:
        return ("unknown", 1)
    first = locations[0]
    phys = first.get("physicalLocation") if isinstance(first, Mapping) else None
    if not isinstance(phys, Mapping):
        return ("unknown", 1)
    art = phys.get("artifactLocation")
    raw_uri = (
        str(art.get("uri") or "unknown") if isinstance(art, Mapping) else "unknown"
    )
    uri = (
        "unknown"
        if raw_uri == "unknown"
        else normalize_rel_posix_uri(raw_uri, workspace, strip_prefixes)
    )
    region = phys.get("region")
    raw_line = region.get("startLine") if isinstance(region, Mapping) else 1
    start_line = raw_line if isinstance(raw_line, int) and raw_line >= 1 else 1
    return (uri, start_line)


def _sanitize_result_entry(
    result: Mapping[str, Any],
    workspace: Path,
    rules_by_id: Mapping[str, Mapping[str, Any]],
    *,
    high_rules: frozenset[str],
    critical_rules: frozenset[str],
    strip_prefixes: Sequence[str],
) -> dict[str, Any]:
    rule_id = str(result.get("ruleId") or "QA-SAST-UNKNOWN").strip()
    uri, start_line = _extract_location(result, workspace, strip_prefixes)
    eff_level = _resolve_raw_severity(result, rules_by_id.get(rule_id, {}))
    r6_sev, sarif_level = map_severity_to_r6(
        eff_level, rule_id, high_rules=high_rules, critical_rules=critical_rules
    )
    msg_obj = result.get("message")
    raw_msg = str(msg_obj.get("text") or "") if isinstance(msg_obj, Mapping) else ""
    safe_msg = redact_secrets(raw_msg).strip() or f"Security finding ({rule_id})."
    fp = compute_line_fingerprint(rule_id, uri, start_line)
    return {
        "ruleId": rule_id,
        "level": sarif_level,
        "message": {"text": safe_msg},
        "locations": [
            {
                "physicalLocation": {
                    "artifactLocation": {"uri": uri},
                    "region": {"startLine": start_line},
                }
            }
        ],
        "partialFingerprints": {"primaryLocationLineHash": fp},
        "properties": {"severity": r6_sev},
    }


def _sanitize_single_rule(item: Mapping[str, Any]) -> dict[str, Any] | None:
    rid = str(item.get("id") or "").strip()
    if not rid:
        return None
    short_d = item.get("shortDescription")
    short_txt = (
        redact_secrets(str(short_d.get("text") or rid))
        if isinstance(short_d, Mapping)
        else rid
    )
    lvl = _rule_default_level(item) or "warning"
    entry: dict[str, Any] = {
        "id": rid,
        "shortDescription": {"text": short_txt},
        "defaultConfiguration": {"level": lvl},
    }
    rule_sev = _severity_from_props(item.get("properties"))
    if rule_sev is not None:
        entry["properties"] = {"severity": rule_sev}
    return entry


def _sanitize_rule_descriptors(run: Mapping[str, Any]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in _get_driver_rules(run):
        if not isinstance(item, Mapping):
            continue
        desc = _sanitize_single_rule(item)
        if desc is not None:
            cleaned.append(desc)
    return cleaned


def sanitize_sarif_document(
    raw_doc: Mapping[str, Any],
    workspace: Path,
    *,
    tool_name: str | None = None,
    high_rules: frozenset[str] = frozenset(),
    critical_rules: frozenset[str] = frozenset(),
    strip_prefixes: Sequence[str] = DEFAULT_STRIP_PREFIXES,
) -> dict[str, Any]:
    """Sanitize a raw SARIF 2.1.0 document in full compliance with I4 and SEC-06."""
    raw_runs = raw_doc.get("runs")
    if not isinstance(raw_runs, list) or not raw_runs:
        raise SarifSanitizerError("Invalid SARIF input: missing non-empty 'runs' list.")
    clean_runs: list[dict[str, Any]] = []
    for run in raw_runs:
        if not isinstance(run, Mapping):
            continue
        driver = (
            run.get("tool", {}).get("driver", {})
            if isinstance(run.get("tool"), Mapping)
            else {}
        )
        name = tool_name or str(driver.get("name") or "qa-11x-scanner")
        version = str(driver.get("semanticVersion") or driver.get("version") or "1.0.0")
        rules_by_id = _extract_rule_index(run)
        raw_results = run.get("results")
        res_list = raw_results if isinstance(raw_results, list) else []
        clean_results = [
            _sanitize_result_entry(
                item,
                workspace,
                rules_by_id,
                high_rules=high_rules,
                critical_rules=critical_rules,
                strip_prefixes=strip_prefixes,
            )
            for item in res_list
            if isinstance(item, Mapping)
        ]
        clean_runs.append(
            {
                "tool": {
                    "driver": {
                        "name": name,
                        "semanticVersion": version,
                        "rules": _sanitize_rule_descriptors(run),
                    }
                },
                "results": clean_results,
            }
        )
    raw_out = strip_forbidden_sarif_keys(
        {"$schema": SARIF_SCHEMA, "version": SARIF_VERSION, "runs": clean_runs}
    )
    doc: dict[str, Any] = raw_out if isinstance(raw_out, dict) else {}
    assert_zero_forbidden_keys(doc)
    return doc


def make_finding(
    *,
    rule_id: str,
    raw_uri: str,
    start_line: int,
    message: str,
    workspace: Path,
    raw_level: str | None = None,
    high_rules: frozenset[str] = frozenset(),
    critical_rules: frozenset[str] = frozenset(),
    help_text: str = "",
) -> SanitizedFinding:
    """Create a validated zero-snippet SanitizedFinding."""
    uri = normalize_rel_posix_uri(raw_uri, workspace)
    line_num = max(1, int(start_line))
    sev, lvl = map_severity_to_r6(
        raw_level, rule_id, high_rules=high_rules, critical_rules=critical_rules
    )
    return SanitizedFinding(
        rule_id=rule_id,
        uri=uri,
        start_line=line_num,
        message=redact_secrets(message).strip(),
        severity=sev,
        level=lvl,
        fingerprint=compute_line_fingerprint(rule_id, uri, line_num),
        help_text=redact_secrets(help_text).strip(),
    )


def build_sarif_document(
    tool_name: str,
    tool_version: str,
    findings: Sequence[SanitizedFinding],
) -> dict[str, Any]:
    """Build an I4-compliant SARIF 2.1.0 document from SanitizedFinding items."""
    seen_rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for item in findings:
        if item.rule_id not in seen_rules:
            desc = item.help_text or item.message or item.rule_id
            seen_rules[item.rule_id] = {
                "id": item.rule_id,
                "shortDescription": {"text": desc},
                "defaultConfiguration": {"level": item.level},
            }
        results.append(
            {
                "ruleId": item.rule_id,
                "level": item.level,
                "message": {"text": item.message},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": item.uri},
                            "region": {"startLine": item.start_line},
                        }
                    }
                ],
                "partialFingerprints": {"primaryLocationLineHash": item.fingerprint},
                "properties": {"severity": item.severity},
            }
        )
    doc = {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": tool_name,
                        "semanticVersion": tool_version,
                        "rules": [seen_rules[k] for k in sorted(seen_rules)],
                    }
                },
                "results": results,
            }
        ],
    }
    assert_zero_forbidden_keys(doc)
    return doc


def write_sanitized_sarif(
    doc: Mapping[str, Any], out_rel: str, workspace: Path
) -> Path:
    """Atomically write an I4-verified SARIF file (0o600) strictly inside workspace."""
    assert_zero_forbidden_keys(doc)
    out_path = resolve_contained_output(workspace, out_rel)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    json.loads(payload, object_pairs_hook=reject_duplicate_json_keys)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".sarif-", suffix=".tmp", dir=out_path.parent
    )
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, out_path)
        os.chmod(out_path, 0o600)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return out_path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sanitize raw SARIF 2.1.0 output per QA-11X I4 & SEC-06.",
        epilog=(
            "Examples:\n"
            "  python3 .agents/scripts/_sarif_sanitizer.py "
            "--input /tmp/raw.sarif --output .agents/.cache/sarif/opengrep.sarif "
            "--workspace . --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--input", required=True, help="Path to raw SARIF JSON file.")
    parser.add_argument(
        "--output", required=True, help="Workspace-relative path for sanitized SARIF."
    )
    parser.add_argument("--workspace", default=".", help="Workspace root directory.")
    parser.add_argument("--tool-name", default=None, help="Optional tool driver name.")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning 0 (sanitized) or 2 (validation/path error)."""
    args = _build_parser().parse_args(argv)
    workspace = Path(args.workspace)
    try:
        raw_text = Path(args.input).read_text(encoding="utf-8")
        raw_doc = json.loads(raw_text, object_pairs_hook=reject_duplicate_json_keys)
        if not isinstance(raw_doc, Mapping):
            raise SarifSanitizerError("SARIF root must be a JSON object.")
        sanitized = sanitize_sarif_document(
            raw_doc, workspace, tool_name=args.tool_name
        )
        out_path = write_sanitized_sarif(sanitized, args.output, workspace)
        total = sum(len(run.get("results", [])) for run in sanitized["runs"])
    except (OSError, ValueError, SarifSanitizerError) as exc:
        if args.json:
            print(json.dumps({"status": "ERROR", "error": redact_secrets(str(exc))}))
        else:
            print(f"❌ [sarif-sanitizer] {redact_secrets(str(exc))}", file=sys.stderr)
        return 2
    if args.json:
        print(
            json.dumps(
                {
                    "status": "OK",
                    "output": out_path.relative_to(workspace.resolve()).as_posix(),
                    "results_count": total,
                }
            )
        )
    else:
        print(f"✔ [sarif-sanitizer] {out_path} ({total} findings sanitized).")
    return 0


if __name__ == "__main__":  # pragma: no cover  # QA11X-APPROVED-EXCLUSION(CLI)
    raise SystemExit(main())
