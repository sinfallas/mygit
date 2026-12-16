#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Auditor determinista de cobertura diferencial multi-stack QA 11X (Hito 21)."""

from __future__ import annotations

import argparse
import importlib
import math
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from _bash_lexer import (  # noqa: E402
    BashNonTraceableInfo as _ShNonTraceableInfo,
)
from _bash_lexer import (  # noqa: E402
    scan_sh_non_traceable_info as _scan_sh_non_traceable_info,
)
from _common import git_safe_directory_args  # noqa: E402

EXIT_OK = 0
EXIT_COVERAGE_FAIL = 10
EXIT_EVASION_DETECTED = 11
EXIT_SECURITY_OR_MISSING_REPORT = 12

SAFE_GIT_REF_RE = re.compile(r"^[a-zA-Z0-9._/~^-]+$")
HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
CONDITION_COV_RE = re.compile(r"\((\d+)/(\d+)\)")
APPROVED_EXCLUSION_RE = re.compile(r"QA11X-APPROVED-EXCLUSION\(\s*[^)\s][^)]*\)")
CONTAINER_PREFIX_RE = re.compile(r"^(?:/app|/workspace|/repo|/var/www)(?:/|$)")
_CDATA_RE = re.compile(r"<!\[CDATA\[[\s\S]*?\]\]>")
_SH_BLOCK_END_RE = re.compile(r"^(?:fi|done|esac|else|elif\b|\}|;;|\))(?:[\s;]|$|#)")
_RUST_CFG_CALL_RE = re.compile(r"^cfg\s*\(")
_RUST_ALL_CALL_RE = re.compile(r"^all\s*\(")
_RUST_PAREN_DELTA: dict[str, int] = {"(": 1, ")": -1}
_RUST_RAW_STR_RE = re.compile(r'(?:b|c)?r(#*)"')
_RUST_CHAR_LIT_RE = re.compile(
    r"""b?'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^'\\])'"""
)

EVASION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "pragma no cov" + "er",
        re.compile(r"#\s*pragma:\s*no\s+(?:cov" + r"er|branch)\b", re.IGNORECASE),
    ),
    (
        "v8/c8 ig" + "nore",
        re.compile(r"(?:/\*|//)\s*(?:v8|c8|istanbul)\s+ig" + r"nore\b", re.IGNORECASE),
    ),
    (
        "codeCoverageIg" + "nore",
        re.compile(r"@codeCoverage" + r"Ignore(?:Start|End)?\b"),
    ),
    (
        "ExcludeFromCodeCoverage",
        re.compile(r"\[\s*(?:[\w.]+\.)?ExcludeFromCodeCoverage(?:Attribute)?\b"),
    ),
    (
        "dart coverage ignore",
        re.compile(r"//\s*coverage:ignore-(?:line|file|start|end)\b", re.IGNORECASE),
    ),
    (
        "rust coverage off",
        re.compile(r"#\[\s*(?:cfg_attr\([^)]*,\s*)?coverage\s*\(\s*off\s*\)\s*\)?\]"),
    ),
)

PRODUCTIVE_EXTENSIONS = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".vue",
        ".svelte",
        ".php",
        ".sh",
        ".cs",
        ".java",
        ".go",
        ".dart",
        ".rs",
    }
)
NON_PRODUCTIVE_DIR_SEGMENTS = frozenset(
    {
        "tests",
        "test",
        "__tests__",
        "e2e",
        "cypress",
        "playwright",
        "migrations",
        "example",
        "fixtures",
    }
)
NON_PRODUCTIVE_BASENAME_RE = re.compile(
    r"^(?:test_.*\.py|.*_test\.py|.*\.(?:unit|test|spec|e2e)\.[^.]+|conftest\.py|"
    r".*Test\.php|.*Tests?\.cs|.*(?:Test|Tests|IT)\.java|.*_test\.go|.*_test\.dart|"
    r".*_test\.rs|"
    r"(?:vitest|vite|next|svelte|playwright|eslint)\.config\.[^.]+|wdio\.conf\.[^.]+)$"
)
STANDARD_WORKSPACE_COVERAGE_REPORTS: tuple[str, ...] = (
    "coverage.xml",
    "coverage/lcov.info",
    "coverage/cobertura-coverage.xml",
    "coverage/coverage.out",
    "target/site/jacoco/jacoco.xml",
    "build/reports/jacoco/test/jacocoTestReport.xml",
    "build/logs/cobertura.xml",
    "htmlcov/coverage.xml",
)
GENERIC_REPORT_STEMS = frozenset(
    {
        "python",
        "cobertura",
        "node-cobertura",
        "php",
        "bash",
        "lcov",
        "coverage",
        "jacoco",
        "jacocotestreport",
        "go",
        "dotnet",
        "rust",
        "flutter",
    }
)
VENDORED_QA11X_PATHS = frozenset(
    {
        "instalar-hooks.sh",
        "scripts/actualizar-grafos-graphify.sh",
        "scripts/audit-edge.sh",
        "scripts/auditar-infra.sh",
        "scripts/auditar-pagespeed.sh",
        "scripts/generar-sbom-cyclonedx.sh",
        "scripts/install-skill.sh",
        "scripts/limpieza.sh",
        "scripts/verificar-secretos.sh",
    }
)


class SecurityValidationError(Exception):
    """Error de validación de seguridad (Anti-XXE, Path Traversal o Git Ref)."""


@dataclass(frozen=True)
class DiffCoverageConfig:
    workspace: Path
    base_ref: str | None = None
    min_line_cov: float = 100.0
    min_branch_cov: float = 90.0
    reports_dir: str = ".agents/.cache/coverage"


@dataclass
class FileCoverageData:
    executable_lines: set[int] = field(default_factory=set)
    line_hits: dict[int, int] = field(default_factory=dict)
    branch_counts: dict[int, tuple[int, int]] = field(default_factory=dict)

    def merge_line(self, line_no: int, hits: int) -> None:
        self.executable_lines.add(line_no)
        self.line_hits[line_no] = self.line_hits.get(line_no, 0) + max(0, hits)

    def merge_branch(self, line_no: int, covered: int, total: int) -> None:
        if total <= 0:
            return
        prev_cov, prev_tot = self.branch_counts.get(line_no, (0, 0))
        self.branch_counts[line_no] = (
            max(prev_cov, min(covered, total)),
            max(prev_tot, total),
        )


@dataclass(frozen=True)
class DiffFileChange:
    path: str
    is_new_file: bool
    added_lines: dict[int, str]


@dataclass
class _DiffParseState:
    changes: dict[str, DiffFileChange]
    current_path: str | None = None
    is_new: bool = False
    in_hunk: bool = False
    next_line: int = 0
    lines: dict[int, str] = field(default_factory=dict)

    def flush(self) -> None:
        if self.current_path and self.lines:
            self.changes[self.current_path] = DiffFileChange(
                path=self.current_path,
                is_new_file=self.is_new,
                added_lines=dict(self.lines),
            )
        self.lines = {}


@dataclass(frozen=True)
class FileDeltaMetrics:
    file_path: str
    covered_lines: int
    total_lines: int
    line_pct: float
    covered_branches: int
    total_branches: int
    branch_pct: float
    uncovered_lines: tuple[int, ...]
    missing_from_reports: bool = False


@dataclass(frozen=True)
class DiffCoverageReport:
    exit_code: int
    status: str
    line_coverage_pct: float
    branch_coverage_pct: float
    covered_delta_lines: int
    total_delta_lines: int
    covered_delta_branches: int
    total_delta_branches: int
    file_metrics: tuple[FileDeltaMetrics, ...]
    evasion_findings: tuple[str, ...]
    missing_report_files: tuple[str, ...]
    error_detail: str | None
    summary_line: str
    min_branch_cov: float = 90.0


def _ensure_contained_path(workspace_root: Path, candidate: Path, label: str) -> Path:
    if "\0" in str(candidate):
        raise SecurityValidationError(f"Ruta inválida con byte nulo en {label}.")
    ws_real = workspace_root.resolve()
    ws_lex = Path(os.path.normpath(str(workspace_root)))
    lexical = Path(os.path.normpath(str(candidate)))
    if not (lexical.is_relative_to(ws_lex) or lexical.is_relative_to(ws_real)):
        raise SecurityValidationError(
            f"La ruta '{candidate}' escapa el workspace permitido."
        )
    is_linked_or_exists = candidate.is_symlink() or candidate.exists()
    resolved = (
        candidate.resolve()
        if is_linked_or_exists
        else candidate.parent.resolve() / candidate.name
    )
    if not resolved.is_relative_to(ws_real):
        raise SecurityValidationError(
            f"Enlace simbólico fuera del workspace detectado en '{candidate}'."
        )
    return resolved


def resolve_contained_reports_dir(workspace_root: Path, reports_dir: str) -> Path:
    if "\0" in reports_dir or not reports_dir.strip():
        raise SecurityValidationError("Directorio de reportes inválido.")
    raw = Path(reports_dir)
    candidate = raw if raw.is_absolute() else workspace_root / raw
    return _ensure_contained_path(workspace_root, candidate, "reports_dir")


def _strip_path_prefixes(raw_path: str, workspace_root: Path) -> str:
    norm = raw_path.replace("\\", "/").strip()
    ws_prefix = workspace_root.as_posix().rstrip("/") + "/"
    norm = norm.removeprefix(ws_prefix)
    norm = CONTAINER_PREFIX_RE.sub("", norm)
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _candidate_rel_paths(
    rel: str, sources: tuple[str, ...], workspace_root: Path, report_stem: str
) -> list[str]:
    candidates = [rel]
    for src in sources:
        norm_src = _strip_path_prefixes(src, workspace_root).strip("/")
        if norm_src and norm_src != "." and not rel.startswith(f"{norm_src}/"):
            candidates.append(f"{norm_src}/{rel}")
    if report_stem not in GENERIC_REPORT_STEMS and not rel.startswith(
        f"{report_stem}/"
    ):
        candidates.append(f"{report_stem}/{rel}")
    return candidates


def normalize_reported_path(
    raw_path: str,
    workspace_root: Path,
    sources: tuple[str, ...] = (),
    report_stem: str = "",
) -> str:
    rel = _strip_path_prefixes(raw_path, workspace_root)
    if not rel:
        return ""
    ws_real = workspace_root.resolve()
    for candidate in _candidate_rel_paths(rel, sources, workspace_root, report_stem):
        full = workspace_root / candidate
        if full.is_file() and full.resolve().is_relative_to(ws_real):
            return candidate
    return rel


def _get_or_create_cov(
    cov_map: dict[str, FileCoverageData], rel_path: str
) -> FileCoverageData:
    if rel_path not in cov_map:
        cov_map[rel_path] = FileCoverageData()
    return cov_map[rel_path]


def _extract_cobertura_sources(root: ET.Element) -> tuple[str, ...]:
    sources: list[str] = []
    for node in root.findall("./sources/source"):
        if node.text and node.text.strip():
            sources.append(node.text.strip())
    return tuple(sources)


def _record_cobertura_line(file_cov: FileCoverageData, line_elem: ET.Element) -> None:
    try:
        line_num = int(line_elem.attrib["number"])
        raw_hits = float(line_elem.attrib.get("hits", "0"))
    except (KeyError, ValueError, TypeError) as exc:
        raise SecurityValidationError(
            f"Línea Cobertura XML inválida: {line_elem.attrib!r}"
        ) from exc
    if not math.isfinite(raw_hits):
        raise SecurityValidationError(
            f"Conteo de hits no finito en Cobertura XML: {line_elem.attrib!r}"
        )
    file_cov.merge_line(line_num, int(raw_hits))
    cond_cov = line_elem.attrib.get("condition-coverage", "")
    match = CONDITION_COV_RE.search(cond_cov)
    if match:
        file_cov.merge_branch(line_num, int(match.group(1)), int(match.group(2)))


def _resolve_safe_xml_fromstring() -> Callable[[str], ET.Element]:
    try:
        mod = importlib.import_module("defusedxml.ElementTree")
        fn: Callable[[str], ET.Element] = mod.fromstring
        return fn
    except ImportError:
        return ET.fromstring


_ALLOWED_COVERAGE_DTD_RE = re.compile(
    r"<!DOCTYPE\s+(?:"
    r'report\s+PUBLIC\s+"-//JACOCO//DTD Report [^"\r\n<>[\]]+//EN"\s+"report\.dtd"'
    r'|coverage\s+SYSTEM\s+"(?:https?://cobertura\.sourceforge\.net/xml/)?'
    r'coverage-04\.dtd"'
    r")\s*>\r?\n?",
    re.IGNORECASE,
)


def _strip_known_coverage_dtd(raw_xml: str) -> str:
    if "<!ENTITY" in raw_xml.upper():
        return raw_xml
    return _ALLOWED_COVERAGE_DTD_RE.sub("", raw_xml)


def _parse_xml_strict(raw_xml: str) -> ET.Element:
    sanitized_xml = _strip_known_coverage_dtd(raw_xml)
    outside_cdata = _CDATA_RE.sub("", sanitized_xml).upper()
    if "<!DOCTYPE" in outside_cdata or "<!ENTITY" in outside_cdata:
        raise SecurityValidationError(
            "Violación Anti-XXE (APSC-DV-002390/002550): "
            "<!DOCTYPE/<!ENTITY prohibido en XML."
        )
    try:
        parse_fn = _resolve_safe_xml_fromstring()
        return parse_fn(sanitized_xml)
    except (ET.ParseError, ValueError, TypeError, LookupError) as exc:
        raise SecurityValidationError(
            f"Reporte XML inválido o corrupto: {exc}"
        ) from exc


def _record_cobertura_class(
    class_elem: ET.Element,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    sources: tuple[str, ...],
    report_stem: str,
) -> None:
    filename = class_elem.attrib.get("filename", "")
    rel_path = normalize_reported_path(filename, workspace_root, sources, report_stem)
    if not rel_path:
        return
    file_cov = _get_or_create_cov(cov_map, rel_path)
    for line_elem in class_elem.findall("./lines/line"):
        _record_cobertura_line(file_cov, line_elem)


def parse_cobertura_xml(
    raw_xml: str,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str = "",
) -> None:
    root = _parse_xml_strict(raw_xml)
    if root.tag == "report":
        _parse_jacoco_root(root, workspace_root, cov_map, report_stem)
        return
    sources = _extract_cobertura_sources(root)
    for class_elem in root.iter("class"):
        _record_cobertura_class(
            class_elem, workspace_root, cov_map, sources, report_stem
        )


_JACOCO_DEFAULT_SOURCES: tuple[str, ...] = (
    "src/main/java",
    "src/main/kotlin",
    "src",
)
_GO_COVER_LINE_RE = re.compile(
    r"^(.+?):(\d+)\.\d+,(\d+)\.\d+\s+\d+\s+(\d+)\s*$"
)
_GO_MOD_MODULE_RE = re.compile(r"(?m)^\s*module\s+(\S+)")


def _record_jacoco_line(file_cov: FileCoverageData, line_elem: ET.Element) -> None:
    try:
        line_num = int(line_elem.attrib["nr"])
        ci = int(line_elem.attrib.get("ci", "0"))
        mb = int(line_elem.attrib.get("mb", "0"))
        cb = int(line_elem.attrib.get("cb", "0"))
    except (KeyError, ValueError, TypeError) as exc:
        raise SecurityValidationError(
            f"Línea JaCoCo XML inválida: {line_elem.attrib!r}"
        ) from exc
    file_cov.merge_line(line_num, 1 if ci > 0 else 0)
    if mb + cb > 0:
        file_cov.merge_branch(line_num, cb, mb + cb)


def _parse_jacoco_sourcefile(
    pkg_name: str,
    sf_elem: ET.Element,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str,
) -> None:
    sf_name = sf_elem.attrib.get("name", "").strip()
    if not sf_name:
        return
    raw_path = f"{pkg_name}/{sf_name}" if pkg_name else sf_name
    rel_path = normalize_reported_path(
        raw_path, workspace_root, _JACOCO_DEFAULT_SOURCES, report_stem
    )
    if not rel_path:
        return
    file_cov = _get_or_create_cov(cov_map, rel_path)
    for line_elem in sf_elem.findall("./line"):
        _record_jacoco_line(file_cov, line_elem)


def _parse_jacoco_root(
    root: ET.Element,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str = "",
) -> None:
    for pkg_elem in root.findall("./package"):
        pkg_name = pkg_elem.attrib.get("name", "").strip("/")
        for sf_elem in pkg_elem.findall("./sourcefile"):
            _parse_jacoco_sourcefile(
                pkg_name, sf_elem, workspace_root, cov_map, report_stem
            )


def parse_jacoco_xml(
    raw_xml: str,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str = "",
) -> None:
    root = _parse_xml_strict(raw_xml)
    _parse_jacoco_root(root, workspace_root, cov_map, report_stem)


def _read_go_module_prefix(workspace_root: Path) -> str:
    go_mod = workspace_root / "go.mod"
    if not go_mod.is_file():
        return ""
    try:
        match = _GO_MOD_MODULE_RE.search(go_mod.read_text(encoding="utf-8"))
        return match.group(1).strip("/") + "/" if match else ""
    except OSError:
        return ""


def _resolve_go_cover_path(
    raw_file: str, mod_prefix: str, workspace_root: Path, report_stem: str
) -> str:
    stripped = raw_file.strip()
    if mod_prefix and stripped.startswith(mod_prefix):
        stripped = stripped[len(mod_prefix) :]
    rel = normalize_reported_path(stripped, workspace_root, (), report_stem)
    if (workspace_root / rel).is_file():
        return rel
    parts = stripped.split("/")
    for idx in range(1, len(parts)):
        candidate = "/".join(parts[idx:])
        if (workspace_root / candidate).is_file():
            return candidate
    return rel


def _apply_go_cover_line(
    line: str,
    mod_prefix: str,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str,
) -> None:
    match = _GO_COVER_LINE_RE.match(line)
    if not match:
        return
    rel_path = _resolve_go_cover_path(
        match.group(1), mod_prefix, workspace_root, report_stem
    )
    if not rel_path:
        return
    start_ln, end_ln, hits = (
        int(match.group(2)),
        int(match.group(3)),
        int(match.group(4)),
    )
    file_cov = _get_or_create_cov(cov_map, rel_path)
    for line_no in range(start_ln, max(start_ln, end_ln) + 1):
        file_cov.merge_line(line_no, hits)


def parse_go_coverprofile(
    raw_profile: str,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str = "",
) -> None:
    mod_prefix = _read_go_module_prefix(workspace_root)
    for raw_line in raw_profile.splitlines():
        line = raw_line.strip()
        if line and not line.startswith("mode:"):
            _apply_go_cover_line(line, mod_prefix, workspace_root, cov_map, report_stem)


def _flush_lcov_branches(
    file_cov: FileCoverageData,
    branches_by_line: dict[int, dict[tuple[str, str], int]],
) -> None:
    for line_no, branch_map in branches_by_line.items():
        total = len(branch_map)
        covered = sum(1 for taken in branch_map.values() if taken > 0)
        file_cov.merge_branch(line_no, covered, total)


def _parse_lcov_da(file_cov: FileCoverageData, payload: str) -> None:
    parts = payload.split(",")
    if len(parts) < 2:
        return
    try:
        line_no, hits = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise SecurityValidationError(
            f"Registro LCOV DA inválido: {payload!r}"
        ) from exc
    file_cov.merge_line(line_no, hits)


def _parse_lcov_brda(
    branches_by_line: dict[int, dict[tuple[str, str], int]],
    payload: str,
) -> None:
    parts = payload.split(",")
    if len(parts) < 4:
        return
    try:
        line_no = int(parts[0])
        taken = 0 if parts[3] == "-" else int(parts[3])
    except ValueError as exc:
        raise SecurityValidationError(
            f"Registro LCOV BRDA inválido: {payload!r}"
        ) from exc
    line_map = branches_by_line.setdefault(line_no, {})
    key = (parts[1], parts[2])
    line_map[key] = max(line_map.get(key, 0), taken)


LcovState = tuple[FileCoverageData | None, dict[int, dict[tuple[str, str], int]]]


def _apply_lcov_record(
    line: str,
    file_cov: FileCoverageData,
    branch_acc: dict[int, dict[tuple[str, str], int]],
) -> None:
    if line.startswith("DA:"):
        _parse_lcov_da(file_cov, line[3:])
    elif line.startswith("BRDA:"):
        _parse_lcov_brda(branch_acc, line[5:])


def _process_lcov_line(
    line: str,
    current: LcovState,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str,
) -> LcovState:
    file_cov, branch_acc = current
    if line.startswith("SF:"):
        rel_path = normalize_reported_path(line[3:], workspace_root, (), report_stem)
        return (_get_or_create_cov(cov_map, rel_path) if rel_path else None), {}
    if line == "end_of_record" and file_cov is not None:
        _flush_lcov_branches(file_cov, branch_acc)
        return None, {}
    if file_cov is not None:
        _apply_lcov_record(line, file_cov, branch_acc)
    return current


def parse_lcov_info(
    raw_lcov: str,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
    report_stem: str = "",
) -> None:
    state: LcovState = (None, {})
    for raw_line in raw_lcov.splitlines():
        state = _process_lcov_line(
            raw_line.strip(), state, workspace_root, cov_map, report_stem
        )
    if state[0] is not None and state[1]:
        _flush_lcov_branches(state[0], state[1])


def _load_single_report(
    report_file: Path,
    workspace_root: Path,
    cov_map: dict[str, FileCoverageData],
) -> None:
    if not report_file.is_file():
        return
    safe_report = _ensure_contained_path(workspace_root, report_file, report_file.name)
    text = safe_report.read_text(encoding="utf-8-sig", errors="replace")
    if safe_report.suffix == ".xml":
        parse_cobertura_xml(text, workspace_root, cov_map, safe_report.stem)
    elif safe_report.suffix == ".info":
        parse_lcov_info(text, workspace_root, cov_map, safe_report.stem)
    elif safe_report.suffix == ".out" or safe_report.name.startswith("coverprofile"):
        parse_go_coverprofile(text, workspace_root, cov_map, safe_report.stem)


def load_coverage_reports(
    workspace_root: Path, reports_dir: Path
) -> dict[str, FileCoverageData]:
    cov_map: dict[str, FileCoverageData] = {}
    loaded: set[Path] = set()
    if reports_dir.is_dir():
        for report_file in sorted(reports_dir.iterdir()):
            _load_single_report(report_file, workspace_root, cov_map)
            loaded.add(report_file.resolve())
    for rel_candidate in STANDARD_WORKSPACE_COVERAGE_REPORTS:
        cand = workspace_root / rel_candidate
        if cand.is_file() and cand.resolve() not in loaded:
            _load_single_report(cand, workspace_root, cov_map)
            loaded.add(cand.resolve())
    return cov_map


def _git_cmd(workspace_root: Path, *args: str) -> list[str]:
    return [
        "git",
        *git_safe_directory_args(workspace_root),
        "-c",
        "core.quotePath=false",
        *args,
    ]


def resolve_git_diff_target(workspace_root: Path, base_ref: str | None) -> str | None:
    if base_ref is None:
        head_check = subprocess.run(
            _git_cmd(workspace_root, "rev-parse", "--verify", "HEAD"),
            cwd=workspace_root,
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
        return "HEAD" if head_check.returncode == 0 else None
    if not SAFE_GIT_REF_RE.match(base_ref) or base_ref.startswith("-"):
        raise SecurityValidationError(
            f"Referencia Git insegura o inválida: {base_ref!r}"
        )
    merge_base = subprocess.run(
        _git_cmd(workspace_root, "merge-base", base_ref, "HEAD"),
        cwd=workspace_root,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    sha = merge_base.stdout.strip()
    return sha if merge_base.returncode == 0 and sha else base_ref


def _handle_diff_metadata(line: str, state: _DiffParseState) -> bool:
    if line.startswith("diff --git "):
        state.flush()
        parts = line.split(" b/", 1)
        state.current_path = parts[1].strip().strip('"') if len(parts) == 2 else None
        state.is_new = False
        state.in_hunk = False
        state.next_line = 0
        return True
    if state.in_hunk:
        return False
    if line.startswith(("new file mode ", "--- /dev/null")):
        state.is_new = True
        return True
    if line.startswith("+++ "):
        target = line[4:].strip().strip('"')
        state.current_path = (
            None if target == "/dev/null" else target.removeprefix("b/")
        )
        return True
    return False


def _apply_hunk_line(line: str, state: _DiffParseState) -> None:
    if line.startswith("+"):
        state.lines[state.next_line] = line[1:]
        state.next_line += 1
    elif line.startswith(" "):
        state.next_line += 1


def _process_diff_line(line: str, state: _DiffParseState) -> None:
    if _handle_diff_metadata(line, state):
        return
    if line.startswith("@@ "):
        match = HUNK_HEADER_RE.match(line)
        state.next_line = int(match.group(1)) if match else 0
        state.in_hunk = state.next_line > 0
        return
    if state.current_path and state.in_hunk:
        _apply_hunk_line(line, state)


def parse_unified_diff(diff_text: str) -> dict[str, DiffFileChange]:
    state = _DiffParseState(changes={})
    for line in diff_text.splitlines():
        _process_diff_line(line, state)
    state.flush()
    return state.changes


_BINARY_UNTRACKED_EXTS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".pyc",
        ".so",
        ".dll",
        ".exe",
        ".bin",
        ".wasm",
    }
)


def _collect_untracked_files(
    workspace_root: Path, changes: dict[str, DiffFileChange]
) -> None:
    res = subprocess.run(
        _git_cmd(workspace_root, "ls-files", "--others", "--exclude-standard"),
        cwd=workspace_root,
        capture_output=True,
        text=True,
        shell=False,
        check=True,
    )
    for rel in sorted(res.stdout.splitlines()):
        clean = rel.strip()
        if not clean or clean in changes:
            continue
        candidate = _ensure_contained_path(
            workspace_root, workspace_root / clean, clean
        )
        if (
            not candidate.is_file()
            or candidate.suffix.lower() in _BINARY_UNTRACKED_EXTS
        ):
            continue
        lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
        if lines:
            changes[clean] = DiffFileChange(
                path=clean,
                is_new_file=True,
                added_lines={idx: text for idx, text in enumerate(lines, 1)},
            )


def _is_ci_env() -> bool:
    return (
        os.environ.get("GITHUB_ACTIONS", "").lower() == "true"
        or os.environ.get("CI", "").lower() == "true"
        or bool(os.environ.get("GITHUB_BASE_REF", "").strip())
    )


def _git_ref_exists(workspace_root: Path, ref: str) -> bool:
    res = subprocess.run(
        _git_cmd(workspace_root, "rev-parse", "--verify", ref),
        cwd=workspace_root,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    return res.returncode == 0


def _resolve_ci_diff_range(workspace_root: Path) -> str | None:
    if not _is_ci_env():
        return None
    gh_base = os.environ.get("GITHUB_BASE_REF", "").strip()
    if (
        gh_base
        and not gh_base.startswith("-")
        and ".." not in gh_base
        and SAFE_GIT_REF_RE.match(gh_base)
    ):
        origin_ref = f"origin/{gh_base}"
        if _git_ref_exists(workspace_root, origin_ref):
            return f"{origin_ref}...HEAD"
    if _git_ref_exists(workspace_root, "HEAD~1"):
        return "HEAD~1..HEAD"
    return None


def _run_git_diff(workspace_root: Path, diff_target: str) -> str:
    diff_args = _git_cmd(
        workspace_root,
        "diff",
        "--unified=0",
        "--no-color",
        "--no-ext-diff",
        diff_target,
    )
    diff_res = subprocess.run(
        diff_args,
        cwd=workspace_root,
        capture_output=True,
        text=True,
        shell=False,
        check=True,
    )
    return diff_res.stdout


def collect_git_changes(
    workspace_root: Path, base_ref: str | None
) -> dict[str, DiffFileChange]:
    target = resolve_git_diff_target(workspace_root, base_ref)
    raw_diff = _run_git_diff(
        workspace_root, target if target is not None else "--cached"
    )
    if base_ref is None and target == "HEAD" and not raw_diff.strip():
        ci_range = _resolve_ci_diff_range(workspace_root)
        if ci_range is not None:
            raw_diff = _run_git_diff(workspace_root, ci_range)
    changes = parse_unified_diff(raw_diff)
    _collect_untracked_files(workspace_root, changes)
    return changes


def _normalize_rel_path(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _is_blueprint_repo(workspace_root: Path) -> bool:
    return (
        workspace_root / "scripts" / "generar-manifiesto.py"
    ).is_file() and (workspace_root / "mcp-server" / "package.json").is_file()


def _is_vendored_qa11x_tooling(
    norm_path: str, workspace_root: Path | None
) -> bool:
    if workspace_root is None or _is_blueprint_repo(workspace_root):
        return False
    if norm_path.startswith(".agents/scripts/") or norm_path in VENDORED_QA11X_PATHS:
        return True
    return Path(norm_path).name == "limpieza.sh"


_GOVERNANCE_MD_PREFIXES: tuple[str, ...] = (
    ".agents/skills/",
    ".agents/rules/",
    ".agents/schemas/",
)


def is_doc_file(rel_path: str) -> bool:
    norm = _normalize_rel_path(rel_path).lower()
    if norm.startswith(_GOVERNANCE_MD_PREFIXES):
        return False
    return norm.endswith((".md", ".mdx"))


def is_test_file(rel_path: str) -> bool:
    norm = _normalize_rel_path(rel_path)
    parts = norm.split("/")
    if any(seg in NON_PRODUCTIVE_DIR_SEGMENTS for seg in parts[:-1]):
        return True
    return bool(NON_PRODUCTIVE_BASENAME_RE.match(parts[-1]))


def is_productive_source_file(
    rel_path: str, workspace_root: Path | None = None
) -> bool:
    norm = _normalize_rel_path(rel_path)
    if norm.endswith(".d.ts") or "alembic/versions/" in norm:
        return False
    if is_doc_file(norm) or is_test_file(norm):
        return False
    if _is_vendored_qa11x_tooling(norm, workspace_root):
        return False
    return Path(norm).suffix.lower() in PRODUCTIVE_EXTENSIONS


def _has_non_trivial_code(added_lines: dict[int, str]) -> bool:
    for text in added_lines.values():
        stripped = text.strip()
        if stripped and not stripped.startswith(("#", "//", "/*", "*", "*/")):
            return True
    return False


def _match_evasion_label(line_text: str) -> str | None:
    for label, pattern in EVASION_PATTERNS:
        if pattern.search(line_text):
            return label
    return None


def _read_prev_source_line(
    workspace_root: Path | None,
    rel_path: str,
    line_no: int,
    file_cache: dict[str, list[str]],
) -> str:
    if workspace_root is None or line_no <= 1:
        return ""
    if rel_path not in file_cache:
        candidate = workspace_root / rel_path
        if candidate.is_file():
            file_cache[rel_path] = candidate.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        else:
            file_cache[rel_path] = []
    lines = file_cache[rel_path]
    idx = line_no - 2
    return lines[idx] if 0 <= idx < len(lines) else ""


def _scan_file_evasions(
    rel_path: str,
    added: dict[int, str],
    workspace_root: Path | None = None,
    file_cache: dict[str, list[str]] | None = None,
) -> list[str]:
    findings: list[str] = []
    cache = file_cache if file_cache is not None else {}
    for line_no in sorted(added):
        label = _match_evasion_label(added[line_no])
        if label is None:
            continue
        prev_line = added.get(line_no - 1)
        if prev_line is None:
            prev_line = _read_prev_source_line(workspace_root, rel_path, line_no, cache)
        if APPROVED_EXCLUSION_RE.search(added[line_no]) or APPROVED_EXCLUSION_RE.search(
            prev_line
        ):
            continue
        findings.append(
            f"{rel_path}:{line_no}: directiva de evasión '{label}' "
            "sin marcador QA11X-APPROVED-EXCLUSION(<motivo>)"
        )
    return findings


def _is_evasion_scan_skipped(rel_path: str) -> bool:
    norm = _normalize_rel_path(rel_path)
    return (
        is_doc_file(norm)
        or is_test_file(norm)
        or norm.lower().endswith((".md", ".mdx"))
    )


def detect_diff_evasions(
    changes: dict[str, DiffFileChange], workspace_root: Path | None = None
) -> tuple[str, ...]:
    findings: list[str] = []
    file_cache: dict[str, list[str]] = {}
    for rel_path in sorted(changes):
        if _is_evasion_scan_skipped(rel_path):
            continue
        effective = _filter_rust_cfg_test_change(
            rel_path, changes[rel_path], workspace_root
        )
        findings.extend(
            _scan_file_evasions(
                rel_path, effective.added_lines, workspace_root, file_cache
            )
        )
    return tuple(findings)


def _compute_file_delta(
    rel_path: str, change: DiffFileChange, cov_data: FileCoverageData
) -> FileDeltaMetrics | None:
    delta_exec = sorted(
        line_no
        for line_no in change.added_lines
        if line_no in cov_data.executable_lines
    )
    delta_branch_lines = sorted(
        line_no for line_no in change.added_lines if line_no in cov_data.branch_counts
    )
    if not delta_exec and not delta_branch_lines:
        return None
    uncovered = tuple(ln for ln in delta_exec if cov_data.line_hits.get(ln, 0) <= 0)
    covered_lines = len(delta_exec) - len(uncovered)
    line_pct = (covered_lines * 100.0 / len(delta_exec)) if delta_exec else 100.0
    cov_b = sum(cov_data.branch_counts[ln][0] for ln in delta_branch_lines)
    tot_b = sum(cov_data.branch_counts[ln][1] for ln in delta_branch_lines)
    branch_pct = (cov_b * 100.0 / tot_b) if tot_b > 0 else 100.0
    return FileDeltaMetrics(
        file_path=rel_path,
        covered_lines=covered_lines,
        total_lines=len(delta_exec),
        line_pct=round(line_pct, 2),
        covered_branches=cov_b,
        total_branches=tot_b,
        branch_pct=round(branch_pct, 2),
        uncovered_lines=uncovered,
        missing_from_reports=False,
    )


def _evaluate_productive_file(
    rel_path: str,
    change: DiffFileChange,
    cov_data: FileCoverageData | None,
) -> FileDeltaMetrics | None:
    if cov_data is not None:
        return _compute_file_delta(rel_path, change, cov_data)
    if _has_non_trivial_code(change.added_lines):
        return FileDeltaMetrics(
            rel_path,
            0,
            len(change.added_lines),
            0.0,
            0,
            0,
            100.0,
            tuple(sorted(change.added_lines)),
            True,
        )
    return None


def _sh_quoted_heredoc_lines(file_path: Path) -> set[int]:
    raw_lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    return set(_scan_sh_non_traceable_info(raw_lines).ignored_lines)


def _is_sh_blank_or_comment(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _find_next_same_block_hits(
    raw_lines: Sequence[str],
    start_ln: int,
    cov_data: FileCoverageData,
    covered: set[int],
) -> int:
    for ln in range(start_ln, len(raw_lines) + 1):
        if _is_sh_blank_or_comment(raw_lines[ln - 1]):
            continue
        if _SH_BLOCK_END_RE.match(raw_lines[ln - 1].strip()):
            return 0
        return max(1, cov_data.line_hits.get(ln, 1)) if ln in covered else 0
    return 0


def _resolve_sh_cmd_heredoc_hits(
    raw_lines: Sequence[str],
    close_ln: int,
    cov_data: FileCoverageData,
    covered: set[int],
) -> int:
    if close_ln in cov_data.executable_lines:
        return cov_data.line_hits.get(close_ln, 0)
    return _find_next_same_block_hits(raw_lines, close_ln + 1, cov_data, covered)


def _reconcile_sh_sq_pairs(
    info: _ShNonTraceableInfo,
    cov_data: FileCoverageData,
    covered: set[int],
    reconciled: dict[int, int],
) -> None:
    for open_ln, close_ln in info.sq_cmd_pairs:
        close_hits = cov_data.line_hits.get(close_ln, 0)
        if cov_data.line_hits.get(open_ln, 0) <= 0 and close_hits > 0:
            reconciled[open_ln] = close_hits
            covered.add(open_ln)


def _reconcile_sh_cmd_heredocs(
    raw_lines: Sequence[str],
    info: _ShNonTraceableInfo,
    cov_data: FileCoverageData,
    covered: set[int],
) -> dict[int, int]:
    reconciled: dict[int, int] = {}
    _reconcile_sh_sq_pairs(info, cov_data, covered, reconciled)
    for open_ln, close_ln in reversed(info.cmd_heredoc_pairs):
        if cov_data.line_hits.get(open_ln, 0) > 0:
            continue
        hits = _resolve_sh_cmd_heredoc_hits(raw_lines, close_ln, cov_data, covered)
        if hits > 0:
            reconciled[open_ln] = hits
            covered.add(open_ln)
    return reconciled


def _apply_sh_cov_reconciliation(
    raw_lines: Sequence[str],
    info: _ShNonTraceableInfo,
    cov_data: FileCoverageData | None,
) -> FileCoverageData | None:
    if cov_data is None:
        return None
    covered = {ln for ln, hits in cov_data.line_hits.items() if hits > 0}
    reconciled = _reconcile_sh_cmd_heredocs(raw_lines, info, cov_data, covered)
    if not reconciled:
        return cov_data
    return FileCoverageData(
        executable_lines=set(cov_data.executable_lines),
        line_hits={**cov_data.line_hits, **reconciled},
        branch_counts=dict(cov_data.branch_counts),
    )


def _can_ignore_sq_close(
    open_ln: int,
    close_ln: int,
    change: DiffFileChange,
    effective_cov: FileCoverageData,
) -> bool:
    if effective_cov.line_hits.get(close_ln, 0) > 0:
        return False
    return (
        effective_cov.line_hits.get(open_ln, 0) > 0 or open_ln in change.added_lines
    )


def _ignored_sq_close_lines(
    info: _ShNonTraceableInfo,
    change: DiffFileChange,
    effective_cov: FileCoverageData | None,
) -> set[int]:
    if effective_cov is None:
        return set()
    return {
        close_ln
        for open_ln, close_ln in info.sq_close_pairs
        if _can_ignore_sq_close(open_ln, close_ln, change, effective_cov)
    }


def _filter_sh_non_traceable_lines(
    rel_path: str,
    change: DiffFileChange,
    workspace_root: Path | None,
    cov_data: FileCoverageData | None = None,
) -> tuple[DiffFileChange, FileCoverageData | None]:
    if workspace_root is None or not rel_path.endswith(".sh"):
        return change, cov_data
    full_path = workspace_root / rel_path
    if not full_path.is_file():
        return change, cov_data
    raw_lines = full_path.read_text(encoding="utf-8", errors="replace").splitlines()
    info = _scan_sh_non_traceable_info(raw_lines)
    effective_cov = _apply_sh_cov_reconciliation(raw_lines, info, cov_data)
    ignored = set(info.ignored_lines) | _ignored_sq_close_lines(
        info, change, effective_cov
    )
    if not ignored:
        return change, effective_cov
    filtered = DiffFileChange(
        path=change.path,
        is_new_file=change.is_new_file,
        added_lines={
            ln: txt for ln, txt in change.added_lines.items() if ln not in ignored
        },
    )
    return filtered, effective_cov


@dataclass
class _RustScanState:
    block_comment_depth: int = 0
    in_string: bool = False
    raw_hashes: int | None = None
    cfg_mode: str = "idle"
    file_brace_depth: int = 0
    target_brace_depth: int = 0
    bracket_depth: int = 0
    attr_depth: int = 0
    attr_is_inner: bool = False
    just_closed_block: bool = False
    scope_has_code: list[bool] = field(default_factory=lambda: [False])
    attr_buf: list[str] = field(default_factory=list)
    attr_lines: list[int] = field(default_factory=list)
    pending_lines: list[int] = field(default_factory=list)
    test_lines: set[int] = field(default_factory=set)
    line_has_prod: bool = False
    line_closed_cfg: bool = False


def _find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, len(text)):
        depth += _RUST_PAREN_DELTA.get(text[idx], 0)
        if depth == 0:
            return idx
    return -1


def _unwrap_rust_call(text: str, pattern: re.Pattern[str]) -> str | None:
    match = pattern.match(text)
    if match is None or not text.endswith(")"):
        return None
    close_idx = _find_matching_paren(text, match.end() - 1)
    if close_idx != len(text) - 1:
        return None
    return text[match.end() : close_idx]


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    start, depth = 0, 0
    for idx, ch in enumerate(text):
        if ch == "," and depth == 0:
            parts.append(text[start:idx])
            start = idx + 1
        else:
            depth = max(0, depth + _RUST_PAREN_DELTA.get(ch, 0))
    parts.append(text[start:])
    return parts


def _is_rust_cfg_test_expr(expr: str) -> bool:
    cleaned = expr.strip()
    if cleaned == "test":
        return True
    inner = _unwrap_rust_call(cleaned, _RUST_ALL_CALL_RE)
    if inner is None:
        return False
    return any(
        _is_rust_cfg_test_expr(part) for part in _split_top_level_commas(inner)
    )


def _consume_rust_block_comment(line: str, idx: int, state: _RustScanState) -> int:
    pair = line[idx : idx + 2]
    if pair == "/*":
        state.block_comment_depth += 1
        return idx + 2
    if pair == "*/":
        state.block_comment_depth -= 1
        if state.block_comment_depth == 0 and state.attr_depth > 0:
            state.attr_buf.append(" ")
        return idx + 2
    return idx + 1


def _consume_rust_raw_string(
    line: str, idx: int, raw_hashes: int, state: _RustScanState
) -> int:
    closing = '"' + ("#" * raw_hashes)
    if line.startswith(closing, idx):
        state.raw_hashes = None
        return idx + len(closing)
    return idx + 1


def _consume_rust_quoted(line: str, idx: int, state: _RustScanState) -> int:
    if line[idx] == "\\":
        return idx + 2
    if line[idx] == '"':
        state.in_string = False
    return idx + 1


def _push_rust_brace(state: _RustScanState) -> None:
    state.file_brace_depth += 1
    state.scope_has_code.append(False)


def _pop_rust_brace(state: _RustScanState) -> None:
    state.file_brace_depth = max(0, state.file_brace_depth - 1)
    if len(state.scope_has_code) > 1:
        state.scope_has_code.pop()


def _commit_rust_pending(state: _RustScanState, from_block: bool = False) -> None:
    state.test_lines.update(state.pending_lines)
    state.pending_lines.clear()
    state.cfg_mode = "idle"
    state.line_closed_cfg = True
    state.just_closed_block = from_block


def _mark_rust_prod_token(state: _RustScanState) -> None:
    state.line_has_prod = True
    state.just_closed_block = False
    state.scope_has_code[-1] = True


_RUST_PENDING_BRACKET_DELTA: dict[str, int] = {"(": 1, "[": 1, ")": -1, "]": -1}


def _apply_rust_pending_brace(ch: str, state: _RustScanState) -> None:
    if ch == "{":
        _push_rust_brace(state)
        if state.bracket_depth == 0:
            state.cfg_mode = "block"
            state.target_brace_depth = state.file_brace_depth - 1
        return
    _pop_rust_brace(state)
    if state.bracket_depth == 0:
        state.pending_lines.clear()
        state.cfg_mode = "idle"


def _apply_rust_pending_delim(ch: str, state: _RustScanState) -> None:
    delta = _RUST_PENDING_BRACKET_DELTA.get(ch)
    if delta is not None:
        state.bracket_depth = max(0, state.bracket_depth + delta)
    elif ch in "{}":
        _apply_rust_pending_brace(ch, state)
    elif state.bracket_depth == 0 and ch == ";":
        _commit_rust_pending(state)


def _apply_rust_block_delim(ch: str, state: _RustScanState) -> None:
    if ch == "{":
        _push_rust_brace(state)
    elif ch == "}":
        was_outer_block = state.cfg_mode == "block"
        _pop_rust_brace(state)
        if state.file_brace_depth <= state.target_brace_depth:
            _commit_rust_pending(state, from_block=was_outer_block)


def _apply_rust_idle_brace(ch: str, state: _RustScanState) -> None:
    if ch == "{":
        _push_rust_brace(state)
    elif ch == "}":
        _pop_rust_brace(state)


def _apply_rust_idle_char(ch: str, state: _RustScanState) -> None:
    if ch in " \t\r":
        return
    if ch == ";" and state.just_closed_block:
        state.just_closed_block = False
        state.line_closed_cfg = True
        return
    _mark_rust_prod_token(state)
    _apply_rust_idle_brace(ch, state)


def _dispatch_rust_char(ch: str, state: _RustScanState) -> None:
    if state.cfg_mode == "idle":
        _apply_rust_idle_char(ch, state)
    elif state.cfg_mode == "pending":
        _apply_rust_pending_delim(ch, state)
    else:
        _apply_rust_block_delim(ch, state)


def _match_rust_literal_start(
    line: str, idx: int, state: _RustScanState
) -> int | None:
    if line[idx] == '"':
        state.in_string = True
        return idx + 1
    prev_is_ident = idx > 0 and (line[idx - 1].isalnum() or line[idx - 1] == "_")
    if prev_is_ident:
        return None
    raw_m = _RUST_RAW_STR_RE.match(line, idx)
    if raw_m is not None:
        state.raw_hashes = len(raw_m.group(1))
        return raw_m.end()
    char_m = _RUST_CHAR_LIT_RE.match(line, idx)
    return char_m.end() if char_m is not None else None


def _enter_rust_inner_cfg_test(state: _RustScanState) -> None:
    if state.scope_has_code[-1]:
        return
    if state.file_brace_depth == 0:
        state.cfg_mode = "file"
        return
    state.cfg_mode = "inner_block"
    state.target_brace_depth = state.file_brace_depth - 1
    state.pending_lines.extend(state.attr_lines)


def _finalize_rust_attr(state: _RustScanState) -> None:
    body = "".join(state.attr_buf).strip()
    state.attr_buf.clear()
    cfg_inner = _unwrap_rust_call(body, _RUST_CFG_CALL_RE)
    if cfg_inner is not None and _is_rust_cfg_test_expr(cfg_inner):
        if state.attr_is_inner:
            _enter_rust_inner_cfg_test(state)
        else:
            state.cfg_mode = "pending"
            state.bracket_depth = 0
            state.pending_lines.extend(state.attr_lines)
    state.attr_lines.clear()


def _consume_rust_attr_char(ch: str, state: _RustScanState) -> None:
    if ch == "[":
        state.attr_depth += 1
        state.attr_buf.append(ch)
        return
    if ch == "]":
        state.attr_depth -= 1
        if state.attr_depth == 0:
            _finalize_rust_attr(state)
            return
    state.attr_buf.append(ch)


def _try_start_rust_attr(line: str, idx: int, state: _RustScanState) -> int | None:
    if state.cfg_mode != "idle" or state.attr_depth > 0 or line[idx] != "#":
        return None
    if line.startswith("#[", idx):
        state.attr_depth = 1
        state.attr_is_inner = False
        state.just_closed_block = False
        return idx + 2
    if line.startswith("#![", idx):
        state.attr_depth = 1
        state.attr_is_inner = True
        state.just_closed_block = False
        return idx + 3
    return None


def _on_rust_literal_matched(state: _RustScanState) -> None:
    if state.attr_depth > 0:
        state.attr_buf.append('""')
    elif state.cfg_mode == "idle":
        _mark_rust_prod_token(state)


def _consume_rust_literal_or_char(
    line: str, idx: int, state: _RustScanState
) -> int:
    lit_end = _match_rust_literal_start(line, idx, state)
    if lit_end is not None:
        _on_rust_literal_matched(state)
        return lit_end
    if state.attr_depth > 0:
        _consume_rust_attr_char(line[idx], state)
    else:
        _dispatch_rust_char(line[idx], state)
    return idx + 1


def _consume_rust_code_token(line: str, idx: int, state: _RustScanState) -> int:
    pair = line[idx : idx + 2]
    if pair == "//":
        return len(line)
    if pair == "/*":
        state.block_comment_depth = 1
        return idx + 2
    attr_start = _try_start_rust_attr(line, idx, state)
    if attr_start is not None:
        return attr_start
    return _consume_rust_literal_or_char(line, idx, state)


def _scan_rust_line_tokens(line: str, state: _RustScanState) -> None:
    idx, n = 0, len(line)
    while idx < n and state.cfg_mode != "file":
        if state.block_comment_depth > 0:
            idx = _consume_rust_block_comment(line, idx, state)
        elif state.raw_hashes is not None:
            idx = _consume_rust_raw_string(line, idx, state.raw_hashes, state)
        elif state.in_string:
            idx = _consume_rust_quoted(line, idx, state)
        else:
            idx = _consume_rust_code_token(line, idx, state)


def _record_rust_open_attr_line(line_no: int, state: _RustScanState) -> None:
    state.attr_buf.append("\n")
    if not state.line_has_prod:
        state.attr_lines.append(line_no)


def _record_rust_line_outcome(line_no: int, state: _RustScanState) -> None:
    if state.attr_depth > 0:
        _record_rust_open_attr_line(line_no, state)
        return
    if state.line_has_prod:
        return
    if state.cfg_mode != "idle":
        state.pending_lines.append(line_no)
    elif state.line_closed_cfg:
        state.test_lines.add(line_no)


def find_rust_cfg_test_lines(lines: Sequence[str]) -> set[int]:
    """Devuelve números de línea (1-based) dentro de bloques #[cfg(test)] en Rust."""
    state = _RustScanState()
    for line_no, line in enumerate(lines, start=1):
        state.line_has_prod = False
        state.line_closed_cfg = False
        _scan_rust_line_tokens(line, state)
        if state.cfg_mode == "file":
            return set(range(1, len(lines) + 1))
        _record_rust_line_outcome(line_no, state)
    return state.test_lines


def _filter_rust_cfg_test_change(
    rel_path: str, change: DiffFileChange, workspace_root: Path | None
) -> DiffFileChange:
    if workspace_root is None or not rel_path.endswith(".rs"):
        return change
    full_path = workspace_root / rel_path
    if not full_path.is_file():
        return change
    raw_lines = full_path.read_text(encoding="utf-8", errors="replace").splitlines()
    ignored = find_rust_cfg_test_lines(raw_lines)
    if not ignored:
        return change
    return DiffFileChange(
        path=change.path,
        is_new_file=change.is_new_file,
        added_lines={
            ln: txt for ln, txt in change.added_lines.items() if ln not in ignored
        },
    )


def _evaluate_file_metrics(
    changes: dict[str, DiffFileChange],
    cov_map: dict[str, FileCoverageData],
    workspace_root: Path | None = None,
) -> tuple[list[FileDeltaMetrics], list[str]]:
    metrics: list[FileDeltaMetrics] = []
    missing_reports: list[str] = []
    for rel_path in sorted(changes):
        if not is_productive_source_file(rel_path, workspace_root):
            continue
        effective_change, effective_cov = _filter_sh_non_traceable_lines(
            rel_path, changes[rel_path], workspace_root, cov_map.get(rel_path)
        )
        effective_change = _filter_rust_cfg_test_change(
            rel_path, effective_change, workspace_root
        )
        delta = _evaluate_productive_file(rel_path, effective_change, effective_cov)
        if delta is not None:
            metrics.append(delta)
            if delta.missing_from_reports:
                missing_reports.append(rel_path)
    return metrics, missing_reports


def _build_failure_report(
    exit_code: int,
    status: str,
    summary_line: str,
    evasion_findings: tuple[str, ...] = (),
    missing_report_files: tuple[str, ...] = (),
    error_detail: str | None = None,
) -> DiffCoverageReport:
    return DiffCoverageReport(
        exit_code=exit_code,
        status=status,
        line_coverage_pct=0.0,
        branch_coverage_pct=0.0,
        covered_delta_lines=0,
        total_delta_lines=0,
        covered_delta_branches=0,
        total_delta_branches=0,
        file_metrics=(),
        evasion_findings=evasion_findings,
        missing_report_files=missing_report_files,
        error_detail=error_detail,
        summary_line=summary_line,
    )


def _compute_global_totals(
    metrics: list[FileDeltaMetrics],
    missing_reports: list[str],
    config: DiffCoverageConfig,
) -> DiffCoverageReport:
    cov_lines = sum(m.covered_lines for m in metrics)
    tot_lines = sum(m.total_lines for m in metrics)
    cov_branches = sum(m.covered_branches for m in metrics)
    tot_branches = sum(m.total_branches for m in metrics)
    line_pct = round((cov_lines * 100.0 / tot_lines) if tot_lines > 0 else 100.0, 2)
    branch_pct = round(
        (cov_branches * 100.0 / tot_branches) if tot_branches > 0 else 100.0, 2
    )
    line_failed = (
        cov_lines < tot_lines
        if config.min_line_cov >= 100.0
        else line_pct < config.min_line_cov
    )
    branch_failed = tot_branches > 0 and (
        cov_branches < tot_branches
        if config.min_branch_cov >= 100.0
        else branch_pct < config.min_branch_cov
    )
    failed_cov = line_failed or branch_failed
    if missing_reports:
        exit_code = EXIT_SECURITY_OR_MISSING_REPORT
        status = "FAILED"
    elif failed_cov:
        exit_code = EXIT_COVERAGE_FAIL
        status = "FAILED"
    elif tot_lines == 0 and tot_branches == 0:
        exit_code = EXIT_OK
        status = "SKIPPED"
    else:
        exit_code = EXIT_OK
        status = "PASSED"
    summary = (
        f"{'✔' if exit_code == EXIT_OK else '❌'} [Diff Coverage] {status} | "
        f"líneas={line_pct:.2f}% ({cov_lines}/{tot_lines}) | "
        f"ramas={branch_pct:.2f}% ({cov_branches}/{tot_branches}) | "
        f"archivos={len(metrics)}"
    )
    return DiffCoverageReport(
        exit_code=exit_code,
        status=status,
        line_coverage_pct=line_pct,
        branch_coverage_pct=branch_pct,
        covered_delta_lines=cov_lines,
        total_delta_lines=tot_lines,
        covered_delta_branches=cov_branches,
        total_delta_branches=tot_branches,
        file_metrics=tuple(metrics),
        evasion_findings=(),
        missing_report_files=tuple(missing_reports),
        error_detail=None,
        summary_line=summary,
        min_branch_cov=config.min_branch_cov,
    )


def _validate_cov_thresholds(config: DiffCoverageConfig) -> None:
    for label, val in (
        ("min_line_cov", config.min_line_cov),
        ("min_branch_cov", config.min_branch_cov),
    ):
        if not math.isfinite(val) or not (0.0 <= val <= 100.0):
            raise SecurityValidationError(
                f"Umbral '{label}' inválido (debe estar en [0, 100]): {val!r}"
            )


def evaluate_diff_coverage(config: DiffCoverageConfig) -> DiffCoverageReport:
    try:
        _validate_cov_thresholds(config)
        workspace_root = config.workspace.resolve()
        reports_path = resolve_contained_reports_dir(workspace_root, config.reports_dir)
        changes = collect_git_changes(workspace_root, config.base_ref)
    except (SecurityValidationError, subprocess.CalledProcessError, OSError) as exc:
        return _build_failure_report(
            EXIT_SECURITY_OR_MISSING_REPORT,
            "FAILED",
            f"❌ [Diff Coverage] ERROR: {exc}",
            error_detail=str(exc),
        )

    if not changes or all(is_doc_file(p) for p in changes):
        reason = "árbol limpio" if not changes else "Fast-Path DOCS_ONLY"
        return DiffCoverageReport(
            EXIT_OK,
            "SKIPPED",
            100.0,
            100.0,
            0,
            0,
            0,
            0,
            (),
            (),
            (),
            None,
            f"✔ [Diff Coverage] SKIPPED ({reason})",
            config.min_branch_cov,
        )

    evasions = detect_diff_evasions(changes, workspace_root=workspace_root)
    if evasions:
        return _build_failure_report(
            EXIT_EVASION_DETECTED,
            "FAILED",
            f"❌ [Diff Coverage] EVASION_DETECTED ({len(evasions)} hallazgo(s))",
            evasion_findings=evasions,
        )

    try:
        cov_map = load_coverage_reports(workspace_root, reports_path)
    except (SecurityValidationError, OSError) as exc:
        return _build_failure_report(
            EXIT_SECURITY_OR_MISSING_REPORT,
            "FAILED",
            f"❌ [Diff Coverage] ERROR: {exc}",
            error_detail=str(exc),
        )

    metrics, missing_reports = _evaluate_file_metrics(
        changes, cov_map, workspace_root
    )
    return _compute_global_totals(metrics, missing_reports, config)


def _format_metric_row(
    metric: FileDeltaMetrics, min_branch_cov: float = 90.0
) -> str | None:
    has_uncovered_branch = (
        metric.total_branches > 0 and metric.branch_pct < min_branch_cov
    )
    if not (
        metric.missing_from_reports or metric.uncovered_lines or has_uncovered_branch
    ):
        return None
    miss_tag = (
        "SIN_REPORTE"
        if metric.missing_from_reports
        else ",".join(str(x) for x in metric.uncovered_lines[:15])
    )
    return (
        f"{metric.file_path} | "
        f"{metric.line_pct:.2f}% ({metric.covered_lines}/{metric.total_lines}) | "
        f"{metric.branch_pct:.2f}% "
        f"({metric.covered_branches}/{metric.total_branches}) | "
        f"{miss_tag or '-'}"
    )


def format_report_output(report: DiffCoverageReport) -> str:
    if report.exit_code == EXIT_OK:
        return report.summary_line
    lines = [report.summary_line]
    lines.extend(f"  - {finding}" for finding in report.evasion_findings)
    rows = [
        row
        for row in (
            _format_metric_row(m, report.min_branch_cov) for m in report.file_metrics
        )
        if row is not None
    ]
    if rows:
        lines.append("Archivo | Líneas | Ramas | Líneas descubiertas")
        lines.extend(rows)
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Auditor determinista de cobertura diferencial multi-stack QA 11X."
    )
    parser.add_argument("--workspace", default=".", help="Ruta raíz del workspace Git")
    parser.add_argument(
        "--base-ref", default=None, help="Referencia Git base para merge-base"
    )
    parser.add_argument(
        "--min-line-cov",
        type=float,
        default=100.0,
        help="Umbral mínimo de líneas delta (%%)",
    )
    parser.add_argument(
        "--min-branch-cov",
        type=float,
        default=90.0,
        help="Umbral mínimo de ramas delta (%%)",
    )
    parser.add_argument(
        "--reports-dir",
        default=".agents/.cache/coverage",
        help="Directorio de reportes XML/LCOV",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    config = DiffCoverageConfig(
        workspace=Path(args.workspace),
        base_ref=args.base_ref,
        min_line_cov=args.min_line_cov,
        min_branch_cov=args.min_branch_cov,
        reports_dir=args.reports_dir,
    )
    report = evaluate_diff_coverage(config)
    stream = sys.stdout if report.exit_code == EXIT_OK else sys.stderr
    print(format_report_output(report), file=stream)
    return report.exit_code


if __name__ == "__main__":  # pragma: no cover  # QA11X-APPROVED-EXCLUSION(CLI)
    raise SystemExit(main())
