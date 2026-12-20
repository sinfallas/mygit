#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""PostgreSQL 17 zero-downtime migration guard via Squawk & Alembic AST (M47)."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import sarif_baseline  # noqa: E402
from _budgets import CANONICAL_IGNORED_DIRS  # noqa: E402
from _common import (  # noqa: E402
    DEFAULT_TOKEN_ECON_LIMIT,
    build_git_command,
    compact_json_dumps,
    redact_secrets,
    reject_duplicate_json_keys,
    truncate_json_list,
)
from _sarif_sanitizer import (  # noqa: E402
    SanitizedFinding,
    SarifSanitizerError,
    build_sarif_document,
    make_finding,
    resolve_contained_output,
    write_sanitized_sarif,
)

EXIT_PASS = 0
EXIT_BLOCKED = 1
EXIT_CLI_ERROR = 2
EXIT_SKIPPED = 20

DEFAULT_SARIF_OUT = ".agents/.cache/sarif/squawk-migrations.sarif"
DEFAULT_PG_VERSION = "17"
SQUAWK_TOOL_NAME = "squawk-pg17"

HIGH_LOCK_RULES: frozenset[str] = frozenset(
    {
        "require-concurrent-index-creation",
        "require-concurrent-index-deletion",
        "adding-not-nullable-field",
        "adding-field-with-default",
        "adding-foreign-key-constraint",
        "changing-column-type",
        "ban-drop-column",
        "ban-drop-table",
        "ban-drop-not-null",
        "adding-serial-primary-key-field",
        "constraint-missing-not-valid",
        "renaming-column",
        "renaming-table",
        "disallowed-unique-constraint",
    }
)

_SQL_MIGRATION_RE = re.compile(
    r"(?:^|/)(?:migrations|sql|initdb|alembic|db/migrations)/.*\.sql$",
    re.IGNORECASE,
)
_ALEMBIC_PY_RE = re.compile(
    r"(?:^|/)(?:migrations|alembic)/versions/[^/]+\.py$",
    re.IGNORECASE,
)
_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/~^-]+$")


class MigrationGuardError(ValueError):
    """Raised on missing squawk binary, SEC-PATH-01 violation, or invalid config."""


@dataclass(frozen=True)
class MigrationGuardResult:
    """Structured evaluation outcome for verify_pg_migration_safety."""

    status: str
    exit_code: int
    files_scanned: tuple[str, ...]
    sarif_path: str | None
    total_findings: int
    active_high_count: int
    active_medium_count: int
    baselined_count: int
    diagnostics: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize outcome into deterministic JSON dict."""
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "files_scanned": list(self.files_scanned),
            "sarif_path": self.sarif_path,
            "total_findings": self.total_findings,
            "active_high_count": self.active_high_count,
            "active_medium_count": self.active_medium_count,
            "baselined_count": self.baselined_count,
            "diagnostics": list(self.diagnostics),
        }


def is_migration_file(rel_posix: str) -> bool:
    """Return True if workspace-relative POSIX path is a SQL or Alembic migration."""
    if rel_posix.endswith("/__init__.py") or rel_posix == "__init__.py":
        return False
    return bool(_SQL_MIGRATION_RE.search(rel_posix) or _ALEMBIC_PY_RE.search(rel_posix))


def _contains_ignored_dir(rel_posix: str) -> bool:
    return any(part in CANONICAL_IGNORED_DIRS for part in Path(rel_posix).parts)


def _validate_migration_path(workspace: Path, rel_posix: str) -> Path:
    try:
        resolved = resolve_contained_output(workspace, rel_posix)
    except SarifSanitizerError as exc:
        raise MigrationGuardError(str(exc)) from exc
    if not resolved.is_file():
        raise MigrationGuardError(f"Migration file not found: {rel_posix}")
    return resolved


def _discover_all_migrations(workspace: Path) -> list[str]:
    root = workspace.resolve()
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in CANONICAL_IGNORED_DIRS)
        base = Path(dirpath)
        for name in sorted(filenames):
            full = base / name
            rel = full.relative_to(root).as_posix()
            if is_migration_file(rel):
                _validate_migration_path(root, rel)
                found.append(rel)
    return sorted(found)


def _git_lines(workspace: Path, args: Sequence[str]) -> list[str]:
    cmd = build_git_command(workspace, *args)
    proc = subprocess.run(  # nosec B603
        cmd,
        cwd=str(workspace),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _parse_porcelain_paths(lines: Sequence[str]) -> list[str]:
    out: list[str] = []
    for raw in lines:
        if len(raw) < 4:
            continue
        item = raw[3:].strip().strip('"')
        if " -> " in item:
            item = item.split(" -> ", 1)[1].strip().strip('"')
        if item:
            out.append(item.replace("\\", "/"))
    return out


def _collect_git_diff_candidates(workspace: Path, base_ref: str | None) -> set[str]:
    candidates: set[str] = set()
    if base_ref:
        if not _SAFE_GIT_REF_RE.match(base_ref):
            raise MigrationGuardError(f"Invalid --base-ref: {base_ref!r}")
        diff_args = ["diff", "--name-only", f"{base_ref}...HEAD"]
        candidates.update(_git_lines(workspace, diff_args))
    candidates.update(_git_lines(workspace, ["diff", "--name-only", "HEAD"]))
    candidates.update(_git_lines(workspace, ["diff", "--name-only", "--cached"]))
    candidates.update(
        _parse_porcelain_paths(
            _git_lines(workspace, ["status", "--porcelain", "-uall"])
        )
    )
    return candidates


def _discover_diff_migrations(workspace: Path, base_ref: str | None) -> list[str]:
    candidates = _collect_git_diff_candidates(workspace, base_ref)
    root = workspace.resolve()
    selected: list[str] = []
    for rel in sorted(candidates):
        if _contains_ignored_dir(rel) or not is_migration_file(rel):
            continue
        full = root / rel
        if full.exists() or full.is_symlink():
            _validate_migration_path(workspace, rel)
            selected.append(rel)
    return selected


def discover_migrations(
    workspace: Path, *, scan_all: bool = False, base_ref: str | None = None
) -> list[str]:
    """Discover in-scope SQL and Alembic migration files under SEC-PATH-01."""
    if scan_all:
        return _discover_all_migrations(workspace)
    return _discover_diff_migrations(workspace, base_ref)


def _resolve_squawk_config(workspace: Path) -> Path | None:
    candidate = workspace / ".squawk.toml"
    if not candidate.exists() and not candidate.is_symlink():
        return None
    try:
        return resolve_contained_output(workspace, ".squawk.toml")
    except SarifSanitizerError as exc:
        raise MigrationGuardError(f"Invalid .squawk.toml: {exc}") from exc


def _resolve_squawk_binary(explicit: str | None = None) -> str:
    candidate = explicit or os.environ.get("QA11X_SQUAWK_BIN") or "squawk"
    resolved = shutil.which(candidate)
    if not resolved:
        raise MigrationGuardError(
            "QA-PG-MIG-NO-BIN: 'squawk' binary not found on PATH. "
            "Run inside pinned sinfallas/base-python-uv:3.15 container."
        )
    return resolved


def _squawk_item_to_finding(
    item: dict[str, Any], fallback_rel: str, workspace: Path
) -> SanitizedFinding:
    rule_id = str(item.get("rule_name") or "squawk-rule").strip()
    raw_line = item.get("line")
    line_num = (raw_line + 1) if isinstance(raw_line, int) and raw_line >= 0 else 1
    msg = str(item.get("message") or rule_id).strip()
    help_txt = str(item.get("help") or "").strip()
    full_msg = f"{msg} (Hint: {help_txt})" if help_txt else msg
    return make_finding(
        rule_id=rule_id,
        raw_uri=fallback_rel,
        start_line=line_num,
        message=full_msg,
        workspace=workspace,
        raw_level="warning",
        high_rules=HIGH_LOCK_RULES,
        help_text=help_txt,
    )


def _parse_squawk_json(
    stdout: str, fallback_rel: str, workspace: Path
) -> list[SanitizedFinding]:
    cleaned = stdout.strip()
    if not cleaned:
        return []
    try:
        payload = json.loads(cleaned, object_pairs_hook=reject_duplicate_json_keys)
    except ValueError as exc:
        raise MigrationGuardError(f"Invalid squawk JSON output: {exc}") from exc
    if not isinstance(payload, list):
        raise MigrationGuardError("Expected JSON list from squawk --reporter json.")
    return [
        _squawk_item_to_finding(item, fallback_rel, workspace)
        for item in payload
        if isinstance(item, dict)
    ]


def run_squawk_on_sql(
    sql_text: str,
    rel_posix: str,
    workspace: Path,
    *,
    squawk_bin: str,
    config_path: Path | None,
) -> list[SanitizedFinding]:
    """Run bundled squawk --pg-version 17 --reporter json via stdin offline."""
    if not sql_text.strip():
        return []
    cmd = [squawk_bin, "--pg-version", DEFAULT_PG_VERSION, "--reporter", "json"]
    if config_path is not None:
        cmd.extend(["--config", str(config_path)])
    cmd.extend(["--stdin-filepath", rel_posix])
    proc = subprocess.run(  # nosec B603
        cmd,
        input=sql_text,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode not in (0, 1):
        err = redact_secrets((proc.stderr or proc.stdout).strip())
        raise MigrationGuardError(f"squawk exited {proc.returncode}: {err}")
    return _parse_squawk_json(proc.stdout, rel_posix, workspace)


def _kw_bool_true(call: ast.Call, name: str) -> bool:
    for kw in call.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant):
            return kw.value.value is True
    return False


def _kw_present(call: ast.Call, name: str) -> bool:
    return any(kw.arg == name for kw in call.keywords)


def _kw_is_false(call: ast.Call, name: str) -> bool:
    for kw in call.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant):
            return kw.value.value is False
    return False


def _inspect_add_column(call: ast.Call) -> tuple[str, str] | None:
    if len(call.args) < 2 or not isinstance(call.args[1], ast.Call):
        return None
    col_call = call.args[1]
    if _kw_is_false(col_call, "nullable") and not _kw_present(
        col_call, "server_default"
    ):
        return (
            "adding-not-nullable-field",
            "op.add_column with nullable=False lacks server_default (locks table).",
        )
    return None


_CONCURRENT_INDEX_RULES: dict[str, tuple[str, str]] = {
    "create_index": (
        "require-concurrent-index-creation",
        "op.create_index missing postgresql_concurrently=True (blocks table writes).",
    ),
    "drop_index": (
        "require-concurrent-index-deletion",
        "op.drop_index missing postgresql_concurrently=True (blocks table writes).",
    ),
}


def _inspect_op_call(call: ast.Call) -> tuple[str, str] | None:
    if not isinstance(call.func, ast.Attribute):
        return None
    if not isinstance(call.func.value, ast.Name) or call.func.value.id != "op":
        return None
    attr = call.func.attr
    if attr in _CONCURRENT_INDEX_RULES:
        return (
            None
            if _kw_bool_true(call, "postgresql_concurrently")
            else _CONCURRENT_INDEX_RULES[attr]
        )
    if attr == "add_column":
        return _inspect_add_column(call)
    return _inspect_op_ddl_call(attr, call)


def _inspect_op_ddl_call(attr: str, call: ast.Call) -> tuple[str, str] | None:
    if attr == "create_foreign_key" and not _kw_bool_true(call, "postgresql_not_valid"):
        return (
            "adding-foreign-key-constraint",
            "op.create_foreign_key missing postgresql_not_valid=True (table lock).",
        )
    if attr == "alter_column" and _kw_present(call, "type_"):
        return (
            "changing-column-type",
            "op.alter_column changing column type_ triggers full table rewrite lock.",
        )
    if attr == "drop_column":
        return (
            "ban-drop-column",
            "op.drop_column breaks zero-downtime rolling deploys.",
        )
    if attr == "drop_table":
        return ("ban-drop-table", "op.drop_table breaks zero-downtime rolling deploys.")
    return None


def _extract_execute_sql(call: ast.Call) -> str | None:
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "execute":
        return None
    if not isinstance(call.func.value, ast.Name) or call.func.value.id != "op":
        return None
    if (
        call.args
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[0].value, str)
    ):
        return call.args[0].value
    return None


def _iter_upgrade_calls(tree: ast.Module) -> list[ast.Call]:
    calls: list[ast.Call] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            calls.extend(n for n in ast.walk(node) if isinstance(n, ast.Call))
    return calls


def _inspect_alembic_ast(
    py_path: Path,
    rel_posix: str,
    workspace: Path,
    *,
    squawk_bin: str,
    config_path: Path | None,
) -> list[SanitizedFinding]:
    source = py_path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=rel_posix)
    except SyntaxError as exc:
        raise MigrationGuardError(f"SyntaxError in {rel_posix}: {exc}") from exc
    findings: list[SanitizedFinding] = []
    for call in _iter_upgrade_calls(tree):
        hit = _inspect_op_call(call)
        if hit is not None:
            findings.append(
                make_finding(
                    rule_id=hit[0],
                    raw_uri=rel_posix,
                    start_line=getattr(call, "lineno", 1),
                    message=hit[1],
                    workspace=workspace,
                    raw_level="error",
                    high_rules=HIGH_LOCK_RULES,
                )
            )
            continue
        raw_sql = _extract_execute_sql(call)
        if raw_sql:
            findings.extend(
                run_squawk_on_sql(
                    raw_sql,
                    rel_posix,
                    workspace,
                    squawk_bin=squawk_bin,
                    config_path=config_path,
                )
            )
    return findings


def _evaluate_findings_and_baseline(
    workspace: Path,
    files: Sequence[str],
    findings: Sequence[SanitizedFinding],
    *,
    sarif_out: str,
    baseline_rel: str,
    strict_style: bool,
    now_iso: str | None,
) -> MigrationGuardResult:
    doc = build_sarif_document(SQUAWK_TOOL_NAME, "2.75.0", findings)
    out_path = write_sanitized_sarif(doc, sarif_out, workspace)
    rel_sarif = out_path.relative_to(workspace.resolve()).as_posix()
    now_dt = sarif_baseline._parse_now_arg(now_iso)
    base_eval = sarif_baseline.evaluate_sarif_baseline(
        workspace, [rel_sarif], baseline_rel=baseline_rel, now_utc=now_dt
    )
    active = base_eval.new_or_unbaselined
    active_high = sum(1 for f in active if f.severity in ("CRITICAL", "HIGH"))
    active_med = sum(1 for f in active if f.severity == "MEDIUM")
    diags = tuple(f"[{d.code}] {d.message}" for d in base_eval.diagnostics)
    blocked = (
        (not base_eval.baseline_valid)
        or active_high > 0
        or (strict_style and active_med > 0)
    )
    return MigrationGuardResult(
        status="BLOCKED" if blocked else "PASSED",
        exit_code=EXIT_BLOCKED if blocked else EXIT_PASS,
        files_scanned=tuple(files),
        sarif_path=rel_sarif,
        total_findings=len(findings),
        active_high_count=active_high,
        active_medium_count=active_med,
        baselined_count=len(base_eval.baselined),
        diagnostics=diags,
    )


def run_migration_guard(
    workspace: Path,
    *,
    scan_all: bool = False,
    base_ref: str | None = None,
    strict_style: bool = False,
    sarif_out: str = DEFAULT_SARIF_OUT,
    baseline_rel: str = sarif_baseline.DEFAULT_BASELINE_REL,
    now_iso: str | None = None,
    squawk_bin: str | None = None,
    exit_skipped_code: int = EXIT_SKIPPED,
) -> MigrationGuardResult:
    """Execute PG17 migration safety audit and emit I4-sanitized SARIF."""
    files = discover_migrations(workspace, scan_all=scan_all, base_ref=base_ref)
    if not files:
        return MigrationGuardResult(
            status="SKIPPED",
            exit_code=exit_skipped_code,
            files_scanned=(),
            sarif_path=None,
            total_findings=0,
            active_high_count=0,
            active_medium_count=0,
            baselined_count=0,
            diagnostics=(),
        )
    resolved_bin = _resolve_squawk_binary(squawk_bin)
    config_path = _resolve_squawk_config(workspace)
    findings: list[SanitizedFinding] = []
    for rel in files:
        full = _validate_migration_path(workspace, rel)
        if rel.lower().endswith(".sql"):
            findings.extend(
                run_squawk_on_sql(
                    full.read_text(encoding="utf-8"),
                    rel,
                    workspace,
                    squawk_bin=resolved_bin,
                    config_path=config_path,
                )
            )
        else:
            findings.extend(
                _inspect_alembic_ast(
                    full,
                    rel,
                    workspace,
                    squawk_bin=resolved_bin,
                    config_path=config_path,
                )
            )
    return _evaluate_findings_and_baseline(
        workspace,
        files,
        findings,
        sarif_out=sarif_out,
        baseline_rel=baseline_rel,
        strict_style=strict_style,
        now_iso=now_iso,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PG17 zero-downtime migration guard (Squawk + Alembic AST, M47).",
        epilog=(
            "Examples:\n"
            "  python3 .agents/scripts/verify_pg_migration_safety.py "
            "--workspace . --json\n"
            "  python3 .agents/scripts/verify_pg_migration_safety.py "
            "--workspace . --all --strict-style\n\n"
            "Exit codes: 0=PASS, 1=BLOCKED, 2=CLI/BIN/SEC-PATH-01, 20=SKIPPED."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--workspace", default=".", help="Workspace root directory.")
    parser.add_argument(
        "--base-ref", default=None, help="Optional git base ref for diff mode."
    )
    parser.add_argument(
        "--all", dest="scan_all", action="store_true", help="Audit all migrations."
    )
    parser.add_argument(
        "--strict-style",
        action="store_true",
        help="Also block on MEDIUM stylistic Squawk rules.",
    )
    parser.add_argument(
        "--sarif-out",
        default=DEFAULT_SARIF_OUT,
        help="Workspace-relative SARIF output path.",
    )
    parser.add_argument(
        "--baseline",
        default=sarif_baseline.DEFAULT_BASELINE_REL,
        help="Workspace-relative SARIF baseline JSON path.",
    )
    parser.add_argument(
        "--now", default=None, help="Fixed ISO-8601 UTC timestamp for TTL checks."
    )
    parser.add_argument(
        "--exit-skipped-code",
        type=int,
        default=EXIT_SKIPPED,
        help="Exit code when 0 migration files are in scope (default: 20).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_TOKEN_ECON_LIMIT,
        help="Max diagnostics/files in --json stdout (default: 20).",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Disable --limit truncation in --json stdout.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit compact deterministic JSON report."
    )
    return parser


def _bound_migration_payload(
    payload: dict[str, Any], *, limit: int, full: bool
) -> dict[str, Any]:
    diags, d_trunc, d_rem = truncate_json_list(
        payload.get("diagnostics", []), limit=limit, full=full
    )
    files, f_trunc, f_rem = truncate_json_list(
        payload.get("files_scanned", []), limit=limit, full=full
    )
    out = dict(payload)
    out["diagnostics"] = diags
    out["files_scanned"] = files
    if d_trunc or f_trunc:
        out["truncated"] = True
        out["remaining"] = d_rem + f_rem
        if out.get("sarif_path"):
            out["report_path"] = out["sarif_path"]
    return out


def _print_result(
    result: MigrationGuardResult,
    as_json: bool,
    *,
    limit: int = DEFAULT_TOKEN_ECON_LIMIT,
    full: bool = False,
) -> None:
    if as_json:
        bounded = _bound_migration_payload(result.to_dict(), limit=limit, full=full)
        print(compact_json_dumps(bounded))
        return
    if result.status == "SKIPPED":
        print(
            "⚠️ [SKIPPED] Sin migraciones SQL/Alembic modificadas en alcance (exit 20)."
        )
        return
    tag = "❌ [BLOCKED]" if result.status == "BLOCKED" else "✔ [PASS]"
    print(
        f"{tag} PG17-MIGRATIONS | files={len(result.files_scanned)} "
        f"high={result.active_high_count} medium={result.active_medium_count} "
        f"baselined={result.baselined_count} sarif={result.sarif_path}"
    )
    for diag in result.diagnostics:
        print(f"  - {redact_secrets(diag)}", file=sys.stderr)
    if result.status == "BLOCKED":
        print(
            "  💡 Remediación: usa CONCURRENTLY / NOT VALID / server_default o "
            "registra excepción <=90d en .agents/sarif-baseline.json.",
            file=sys.stderr,
        )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning 0 (pass), 1 (blocked), 2 (error), or 20 (skipped)."""
    args = _build_parser().parse_args(argv)
    try:
        result = run_migration_guard(
            Path(args.workspace),
            scan_all=bool(args.scan_all),
            base_ref=args.base_ref,
            strict_style=bool(args.strict_style),
            sarif_out=args.sarif_out,
            baseline_rel=args.baseline,
            now_iso=args.now,
            exit_skipped_code=int(args.exit_skipped_code),
        )
    except (MigrationGuardError, SarifSanitizerError, ValueError) as exc:
        msg = redact_secrets(str(exc))
        if args.json:
            print(
                compact_json_dumps(
                    {"status": "ERROR", "exit_code": EXIT_CLI_ERROR, "error": msg}
                )
            )
        else:
            print(f"❌ [pg-migration-safety] {msg}", file=sys.stderr)
        return EXIT_CLI_ERROR
    _print_result(result, bool(args.json), limit=int(args.limit), full=bool(args.full))
    return result.exit_code


if __name__ == "__main__":  # pragma: no cover  # QA11X-APPROVED-EXCLUSION(CLI)
    raise SystemExit(main())
