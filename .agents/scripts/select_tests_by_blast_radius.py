#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Selector determinista Zero-LLM de suites QA por radio de impacto AST (Graphify)."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from _budgets import (  # noqa: E402
    HIGH_BLAST_CALLERS_THRESHOLD,
    MODERATE_BLAST_CALLERS_THRESHOLD,
    SECURITY_BLAST_KEYWORDS,
    STRUCTURAL_AST_RELATIONS,
    is_manifest_tracked_doc,
)
from _common import (  # noqa: E402
    DEFAULT_TOKEN_ECON_LIMIT,
    atomic_write_text,
    compact_json_dumps,
    git_safe_directory_args,
    reject_duplicate_json_keys,
    truncate_json_list,
)

CRITICAL_EXACT: frozenset[str] = frozenset(
    {
        ".trivy.yaml",
        "Makefile",
        "docker-compose.qa.yml",
        "docker-compose.yml",
        "lefthook.yml",
    }
)
CRITICAL_PREFIXES: tuple[str, ...] = (
    ".agents/rules/",
    ".agents/skills/",
    ".github/actions/",
    ".github/workflows/",
    "architecture/",
    "docker/",
    "mcp-server/src/security/",
)
_EVENT_ALIASES: dict[str, str] = {
    "pull_request_target": "pull_request",
    "merge_group": "pull_request",
}
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/~^-]+$")
SELF_STRUCTURAL_RELATIONS: frozenset[str] = STRUCTURAL_AST_RELATIONS
PRIMARY_SUITES: tuple[str, ...] = (
    "run_frontend",
    "run_mobile",
    "run_backend",
    "run_mcp",
    "run_ai_offline",
    "run_meta_qa",
)
OUTPUT_KEYS: tuple[str, ...] = (
    "tier",
    "run_frontend",
    "run_mobile",
    "run_backend",
    "run_mcp",
    "run_ai_offline",
    "run_meta_qa",
    "validate_calm",
    "run_full_regression",
    "estimated_savings_pct",
)
MUTATION_MIN_MSI_PCT = 80
MUTATION_SUMMARY_SCHEMA_VERSION = "1.0"
DEFAULT_MUTATION_SUMMARY_REL = ".agents/.cache/mutation_summary.json"
VALID_MUTATION_STATUSES: frozenset[str] = frozenset(
    {"PASSED", "FAILED", "SKIPPED", "PLANNED"}
)
PROTECTED_MUTATION_BRANCHES: frozenset[str] = frozenset({"main", "master"})
_PROD_SOURCE_SUFFIXES: frozenset[str] = frozenset(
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
        ".java",
        ".rs",
        ".go",
        ".cs",
        ".php",
        ".dart",
    }
)
_TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|e2e|fixtures)/"
    r"|\.(?:unit|spec|test|e2e)\.[a-z0-9]+$"
    r"|(?:^|/)test_[^/]+\.(?:py|php)$"
    r"|_test\.(?:py|go|dart|rs)$"
    r"|(?:Test|Tests)\.(?:php|cs|java|kt)$",
    re.IGNORECASE,
)


def _norm_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _read_files_source(files_path: str | None) -> str:
    if files_path == "-":
        return "" if sys.stdin.isatty() else sys.stdin.read()
    if files_path:
        path_obj = Path(files_path)
        return path_obj.read_text(encoding="utf-8") if path_obj.is_file() else ""
    return ""


def _dedupe_normalized(tokens: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for token in tokens:
        norm = _norm_path(token)
        if norm and norm not in seen:
            seen.add(norm)
            ordered.append(norm)
    return ordered


def parse_changed_files(
    raw_csv: str, files_path: str | None = None
) -> list[str]:
    """Parsea rutas modificadas desde CSV o archivo sin bloquear TTY."""
    joined = "\n".join(filter(None, (raw_csv, _read_files_source(files_path))))
    return _dedupe_normalized(joined.replace(",", "\n").splitlines())


def is_doc_file(rel_posix: str) -> bool:
    """Determina si una ruta es doc humano (excluye archivos de manifest.json)."""
    if is_manifest_tracked_doc(rel_posix):
        return False
    name = Path(rel_posix).name
    return (
        rel_posix.endswith(".md")
        or rel_posix.startswith("docs/")
        or name in {"COPYING", "LICENSE", "NOTICE"}
    )


def _is_security_token(tok: str) -> bool:
    if tok in SECURITY_BLAST_KEYWORDS:
        return True
    return len(tok) > 3 and tok.endswith("s") and tok[:-1] in SECURITY_BLAST_KEYWORDS


def _has_security_keyword(text: str) -> bool:
    """Detecta palabras clave de seguridad por segmentos identificadores."""
    split_camel = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", text).lower()
    return any(_is_security_token(tok) for tok in _NON_ALNUM_RE.split(split_camel))


def is_critical_file(rel_posix: str) -> bool:
    """Determina si el archivo exige regresión completa por impacto transversal."""
    path_obj = Path(rel_posix)
    is_compose = path_obj.name.startswith("docker-compose") and path_obj.suffix in {
        ".yaml",
        ".yml",
    }
    return (
        rel_posix in CRITICAL_EXACT
        or is_compose
        or rel_posix.startswith(CRITICAL_PREFIXES)
    )


def load_ast_graph(graph_path: Path) -> dict[str, Any] | None:
    """Carga graphify-out/graph.json de forma tolerante a ausencia o corrupción."""
    if not graph_path.is_file():
        return None
    try:
        data = json.loads(graph_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _qualify_subgraph_path(prefix: str, raw_file: str) -> str:
    cleaned = _norm_path(raw_file)
    if not cleaned:
        return ""
    if prefix and not cleaned.startswith(f"{prefix}/"):
        return f"{prefix}/{cleaned}"
    return cleaned


def _append_prefixed_nodes(
    merged_nodes: list[dict[str, Any]],
    raw_nodes: list[Any],
    prefix: str,
    id_prefix: str,
) -> None:
    for node in raw_nodes:
        if isinstance(node, dict) and isinstance(node.get("id"), str):
            merged_nodes.append(
                {
                    **node,
                    "id": f"{id_prefix}{node['id']}",
                    "source_file": _qualify_subgraph_path(
                        prefix, str(node.get("source_file") or "")
                    ),
                }
            )


def _append_prefixed_links(
    merged_links: list[dict[str, Any]],
    raw_links: list[Any],
    prefix: str,
    id_prefix: str,
) -> None:
    for link in raw_links:
        if not isinstance(link, dict):
            continue
        src = str(link.get("source") or "")
        tgt = str(link.get("target") or "")
        if not (src and tgt):
            continue
        merged_links.append(
            {
                **link,
                "source": f"{id_prefix}{src}",
                "target": f"{id_prefix}{tgt}",
                "source_file": _qualify_subgraph_path(
                    prefix, str(link.get("source_file") or "")
                ),
            }
        )


def _merge_single_graph(
    merged_nodes: list[dict[str, Any]],
    merged_links: list[dict[str, Any]],
    graph_file: Path,
    prefix: str,
) -> bool:
    data = load_ast_graph(graph_file)
    if data is None:
        return False
    id_prefix = f"{prefix}::" if prefix else ""
    _append_prefixed_nodes(merged_nodes, data.get("nodes", []), prefix, id_prefix)
    _append_prefixed_links(merged_links, data.get("links", []), prefix, id_prefix)
    return True


def load_ast_graph_merged(graph_path: Path) -> dict[str, Any] | None:
    """Carga el grafo primario y fusiona subgrafos */graphify-out/graph.json."""
    merged_nodes: list[dict[str, Any]] = []
    merged_links: list[dict[str, Any]] = []
    loaded_any = _merge_single_graph(merged_nodes, merged_links, graph_path, "")
    if graph_path.parent.name == "graphify-out" and graph_path.name == "graph.json":
        workspace_root = graph_path.parent.parent
        for sub_graph in sorted(workspace_root.glob("*/graphify-out/graph.json")):
            sub_prefix = sub_graph.parent.parent.name
            if _merge_single_graph(merged_nodes, merged_links, sub_graph, sub_prefix):
                loaded_any = True
    if not loaded_any:
        return None
    return {"nodes": merged_nodes, "links": merged_links}


def _index_node_files(graph: dict[str, Any]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for node in graph.get("nodes", []):
        if isinstance(node, dict) and isinstance(node.get("id"), str):
            mapping[node["id"]] = _norm_path(str(node.get("source_file") or ""))
    return mapping


def _is_self_structural(
    link: dict[str, Any], _node_files: dict[str, str] | None = None
) -> bool:
    relation = str(link.get("relation") or "calls")
    return relation in SELF_STRUCTURAL_RELATIONS


def _build_reverse_index(
    graph: dict[str, Any], node_files: dict[str, str]
) -> dict[str, list[tuple[str, str]]]:
    reverse: dict[str, list[tuple[str, str]]] = {}
    for link in graph.get("links", []):
        if not isinstance(link, dict) or _is_self_structural(link, node_files):
            continue
        src_id = str(link.get("source") or "")
        tgt_id = str(link.get("target") or "")
        if not src_id or not tgt_id:
            continue
        src_file = _norm_path(
            str(link.get("source_file") or node_files.get(src_id, ""))
        )
        reverse.setdefault(tgt_id, []).append((src_id, src_file))
    return reverse


def _bfs_reverse_callers(
    seeds: set[str], reverse: dict[str, list[tuple[str, str]]]
) -> tuple[set[str], set[str]]:
    visited = set(seeds)
    queue: deque[str] = deque(seeds)
    callers: set[str] = set()
    impacted_files: set[str] = set()
    while queue:
        current = queue.popleft()
        for caller_id, caller_file in reverse.get(current, ()):
            callers.add(caller_id)
            if caller_file:
                impacted_files.add(caller_file)
            if caller_id not in visited:
                visited.add(caller_id)
                queue.append(caller_id)
    return callers, impacted_files


def compute_blast_impact(
    changed_files: Sequence[str], graph: dict[str, Any] | None
) -> tuple[set[str], int, bool]:
    """Propaga llamadores entrantes desde graph.json o cae a prefijos locales."""
    changed_set = set(changed_files)
    if graph is None:
        return changed_set, 0, False
    node_files = _index_node_files(graph)
    seeds = {nid for nid, sfile in node_files.items() if sfile in changed_set}
    if not seeds:
        return changed_set, 0, True
    reverse = _build_reverse_index(graph, node_files)
    callers, impacted = _bfs_reverse_callers(seeds, reverse)
    return changed_set | impacted, len(callers), True


def _matches_any_prefix(files: set[str], prefixes: tuple[str, ...]) -> bool:
    return any(item.startswith(prefixes) for item in files)


def classify_suites(union_files: set[str]) -> dict[str, bool]:
    """Asigna suites QA afectadas según archivos modificados y propagados."""
    linter_touched = any(
        Path(item).name == "lint_test_antipatterns.py" for item in union_files
    )
    run_frontend = (
        _matches_any_prefix(union_files, ("vue3/", "react-frontend/", "frontend/"))
        or linter_touched
    )
    run_mobile = (
        _matches_any_prefix(union_files, ("mobile-appium/", "flutter/"))
        or linter_touched
    )
    run_backend = (
        _matches_any_prefix(
            union_files,
            (
                "fastapi/",
                "python/",
                "node-backend/",
                "php/",
                "bash-scripts/",
                "backend/",
                "vibe-rescue/",
                "dotnet/",
                "java/",
                "go/",
                "rust/",
            ),
        )
        or linter_touched
    )
    run_mcp = (
        _matches_any_prefix(union_files, ("mcp-server/",))
        or ("manifest.json" in union_files)
        or linter_touched
    )
    run_ai_offline = _matches_any_prefix(union_files, ("ai-evals/", "tests/evals/"))
    run_meta_qa = (
        _matches_any_prefix(
            union_files,
            (
                ".agents/rules/",
                ".agents/schemas/",
                ".agents/scripts/",
                ".agents/skills/",
                "scripts/",
                "vibe-rescue/",
                "catalogs/",
                "architecture/",
            ),
        )
        or any(
            f.startswith("tests/") and not f.startswith("tests/evals/")
            for f in union_files
        )
        or any(is_manifest_tracked_doc(f) for f in union_files)
        or ("manifest.json" in union_files)
        or ("instalar-hooks.sh" in union_files)
    )
    suites = {
        "run_frontend": run_frontend,
        "run_mobile": run_mobile,
        "run_backend": run_backend,
        "run_mcp": run_mcp,
        "run_ai_offline": run_ai_offline,
        "run_meta_qa": run_meta_qa,
        "validate_calm": _matches_any_prefix(
            union_files, ("mcp-server/", "architecture/")
        ),
    }
    if not any(suites[key] for key in PRIMARY_SUITES):
        suites["run_meta_qa"] = True
    return suites


@dataclass(frozen=True)
class _PlanBuildSpec:
    tier: str
    suites: dict[str, bool]
    run_full_regression: bool
    savings: int
    caller_count: int
    graph_loaded: bool
    changed_files: Sequence[str]
    impacted_files: Sequence[str]


def _build_plan_payload(spec: _PlanBuildSpec) -> dict[str, Any]:
    return {
        "tier": spec.tier,
        **spec.suites,
        "run_full_regression": spec.run_full_regression,
        "estimated_savings_pct": spec.savings,
        "caller_count": spec.caller_count,
        "graph_loaded": spec.graph_loaded,
        "changed_files": list(spec.changed_files),
        "impacted_files": sorted(spec.impacted_files),
    }


def _all_suites(enabled: bool) -> dict[str, bool]:
    return {
        "run_frontend": enabled,
        "run_mobile": enabled,
        "run_backend": enabled,
        "run_mcp": enabled,
        "run_ai_offline": enabled,
        "run_meta_qa": enabled,
        "validate_calm": enabled,
    }


def _build_full_or_targeted_plan(
    *,
    norm_changed: list[str],
    graph_path: Path,
    has_critical: bool,
    high_blast_threshold: int,
) -> dict[str, Any]:
    graph = load_ast_graph_merged(graph_path)
    union_files, caller_count, graph_loaded = compute_blast_impact(norm_changed, graph)
    has_security = any(
        _has_security_keyword(item)
        for item in union_files
        if not is_doc_file(item) and not item.lower().endswith(".md")
    )
    if (
        not norm_changed
        or has_critical
        or has_security
        or caller_count >= high_blast_threshold
    ):
        return _build_plan_payload(
            _PlanBuildSpec(
                tier="full-regression",
                suites=_all_suites(True),
                run_full_regression=True,
                savings=0,
                caller_count=caller_count,
                graph_loaded=graph_loaded,
                changed_files=norm_changed,
                impacted_files=sorted(union_files),
            )
        )
    suites = classify_suites(union_files)
    active_count = sum(1 for key in PRIMARY_SUITES if suites[key])
    savings = round((len(PRIMARY_SUITES) - active_count) * 100 / len(PRIMARY_SUITES))
    return _build_plan_payload(
        _PlanBuildSpec(
            tier="pr-targeted",
            suites=suites,
            run_full_regression=False,
            savings=savings,
            caller_count=caller_count,
            graph_loaded=graph_loaded,
            changed_files=norm_changed,
            impacted_files=sorted(union_files),
        )
    )


def select_test_plan(
    *,
    event: str,
    changed_files: Sequence[str],
    graph_path: Path,
    high_blast_threshold: int = HIGH_BLAST_CALLERS_THRESHOLD,
) -> dict[str, Any]:
    """Calcula el plan escalonado QA-11X desde el evento CI y el grafo AST."""
    normalized_event = _EVENT_ALIASES.get(event, event)
    norm_changed = _dedupe_normalized(changed_files)
    if normalized_event in {"schedule", "workflow_dispatch"}:
        return _build_plan_payload(
            _PlanBuildSpec(
                tier="nightly-full",
                suites=_all_suites(True),
                run_full_regression=True,
                savings=0,
                caller_count=0,
                graph_loaded=graph_path.is_file(),
                changed_files=norm_changed,
                impacted_files=norm_changed,
            )
        )
    has_critical = any(is_critical_file(item) for item in norm_changed)
    if (
        norm_changed
        and not has_critical
        and all(is_doc_file(item) for item in norm_changed)
    ):
        return _build_plan_payload(
            _PlanBuildSpec(
                tier="docs-only",
                suites=_all_suites(False),
                run_full_regression=False,
                savings=85,
                caller_count=0,
                graph_loaded=graph_path.is_file(),
                changed_files=norm_changed,
                impacted_files=norm_changed,
            )
        )
    return _build_full_or_targeted_plan(
        norm_changed=norm_changed,
        graph_path=graph_path,
        has_critical=has_critical,
        high_blast_threshold=high_blast_threshold,
    )


def _format_output_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def write_github_outputs(plan: dict[str, Any], output_path: Path) -> None:
    """Persiste claves tier/booleanas en formato GITHUB_OUTPUT."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key}={_format_output_value(plan[key])}" for key in OUTPUT_KEYS]
    with output_path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _validate_base_ref(raw_ref: str) -> str:
    cleaned = raw_ref.strip()
    if (
        not cleaned
        or cleaned.startswith("-")
        or ".." in cleaned
        or not _SAFE_GIT_REF_RE.match(cleaned)
    ):
        raise ValueError(f"Referencia Git base insegura: {raw_ref!r}")
    return cleaned


def _run_git_diff_names(workspace: Path, diff_expr: str) -> tuple[int, list[str]]:
    try:
        res = subprocess.run(
            [
                "git",
                *git_safe_directory_args(workspace),
                "-c",
                "core.quotePath=false",
                "diff",
                "--name-only",
                diff_expr,
            ],
            cwd=workspace,
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return 1, []
    return res.returncode, _dedupe_normalized(res.stdout.splitlines())


def _resolve_git_changed_files(base_ref: str, workspace: Path) -> list[str]:
    safe_ref = _validate_base_ref(base_ref)
    for expr in (f"{safe_ref}...HEAD", f"{safe_ref}..HEAD"):
        rc, files = _run_git_diff_names(workspace, expr)
        if rc == 0:
            return files
    if not safe_ref.startswith("origin/"):
        rc_orig, orig_files = _run_git_diff_names(
            workspace, f"origin/{safe_ref}...HEAD"
        )
        if rc_orig == 0:
            return orig_files
    return []


def _is_production_source_file(rel_posix: str) -> bool:
    norm = _norm_path(rel_posix)
    if not norm or is_doc_file(norm) or norm.startswith((".agents/", ".github/")):
        return False
    if _TEST_PATH_RE.search(norm):
        return False
    return Path(norm).suffix.lower() in _PROD_SOURCE_SUFFIXES


def _is_protected_mutation_branch(branch: str) -> bool:
    cleaned = branch.strip().removeprefix("refs/heads/")
    return cleaned in PROTECTED_MUTATION_BRANCHES or cleaned.startswith("release/")


def _has_symlink_or_escape(base_dir: Path, target: Path) -> bool:
    try:
        base_real = base_dir.resolve()
        candidate = target if target.is_absolute() else (base_real / target)
        rel = candidate.relative_to(base_real)
    except ValueError:
        return True
    cursor = base_real
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            return True
    return not candidate.resolve().is_relative_to(base_real)


def _is_valid_graph_payload(doc: Any) -> bool:
    return (
        isinstance(doc, dict)
        and isinstance(doc.get("nodes"), list)
        and isinstance(doc.get("links"), list)
    )


def _load_strict_mutation_graph(
    graph_path: Path, workspace: Path
) -> dict[str, Any] | None:
    if _has_symlink_or_escape(workspace, graph_path):
        return None
    full_path = graph_path if graph_path.is_absolute() else (workspace / graph_path)
    if not full_path.is_file():
        return None
    try:
        doc = json.loads(
            full_path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_json_keys,
        )
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return load_ast_graph_merged(full_path) if _is_valid_graph_payload(doc) else None


def _collect_one_hop_direct_callers(
    changed_prod: Sequence[str], graph: dict[str, Any]
) -> tuple[list[str], int]:
    changed_set = set(changed_prod)
    node_files = _index_node_files(graph)
    seeds = {nid for nid, sfile in node_files.items() if sfile in changed_set}
    if not seeds:
        return [], 0
    reverse = _build_reverse_index(graph, node_files)
    edges = [
        (caller_id, caller_file)
        for seed_id in seeds
        for caller_id, caller_file in reverse.get(seed_id, ())
        if caller_id not in seeds
    ]
    caller_nodes = {cid for cid, _ in edges}
    caller_files = {
        cfile
        for _, cfile in edges
        if cfile and cfile not in changed_set and _is_production_source_file(cfile)
    }
    return sorted(caller_files), len(caller_nodes)


def _has_security_or_critical_path(files: Iterable[str]) -> bool:
    return any(is_critical_file(item) or _has_security_keyword(item) for item in files)


def _collect_static_escalation_reasons(
    event: str, branch: str, force_full: bool, changed_files: Sequence[str]
) -> list[str]:
    reasons: list[str] = []
    if force_full:
        reasons.append("explicit_full_flag")
    if _is_protected_mutation_branch(branch):
        reasons.append(f"protected_branch:{branch.strip()}")
    if event in {"schedule", "workflow_dispatch"}:
        reasons.append(f"ci_event:{event}")
    if _has_security_or_critical_path(changed_files):
        reasons.append("security_or_critical_path")
    return reasons


def compute_mutation_targets(
    *,
    event: str,
    changed_files: Sequence[str],
    graph_path: Path,
    branch: str = "",
    force_full: bool = False,
    workspace: Path | None = None,
) -> dict[str, Any]:
    """Calcula alcance incremental AST (diff+1-hop) con escalado fail-closed."""
    ws = workspace if workspace is not None else Path.cwd()
    normalized = [_norm_path(f) for f in changed_files if _norm_path(f)]
    changed_prod = sorted({f for f in normalized if _is_production_source_file(f)})
    reasons = _collect_static_escalation_reasons(event, branch, force_full, normalized)

    graph = _load_strict_mutation_graph(graph_path, ws)
    caller_files: list[str] = []
    callers_count = 0
    if graph is None:
        reasons.append("missing_or_corrupt_graph")
    else:
        caller_files, callers_count = _collect_one_hop_direct_callers(
            changed_prod, graph
        )
        if callers_count >= MODERATE_BLAST_CALLERS_THRESHOLD:
            reasons.append(
                f"direct_callers_gte_{MODERATE_BLAST_CALLERS_THRESHOLD}:{callers_count}"
            )
        if _has_security_or_critical_path(caller_files):
            reasons.append("caller_security_or_critical_path")

    if reasons:
        return {
            "mode": "full",
            "escalation_reasons": reasons,
            "files": [],
            "changed_production_files": changed_prod,
            "direct_caller_files": caller_files,
            "direct_callers_count": callers_count,
            "min_msi_pct": MUTATION_MIN_MSI_PCT,
        }
    return {
        "mode": "incremental",
        "escalation_reasons": [],
        "files": sorted(set(changed_prod) | set(caller_files)),
        "changed_production_files": changed_prod,
        "direct_caller_files": caller_files,
        "direct_callers_count": callers_count,
        "min_msi_pct": MUTATION_MIN_MSI_PCT,
    }


def _infer_mutation_status(plan: dict[str, Any], msi_pct: float | None) -> str:
    if msi_pct is not None:
        return "PASSED" if msi_pct >= int(plan["min_msi_pct"]) else "FAILED"
    if plan["mode"] == "incremental" and not plan["files"]:
        return "SKIPPED"
    return "PLANNED"


def _resolve_mutation_status(
    plan: dict[str, Any], msi_pct: float | None, explicit_status: str | None
) -> str:
    if explicit_status is None:
        return _infer_mutation_status(plan, msi_pct)
    if explicit_status not in VALID_MUTATION_STATUSES:
        raise ValueError(f"Estado de mutación inválido: {explicit_status!r}")
    return explicit_status


def _normalize_optional_msi(msi_pct: float | None) -> float | None:
    if msi_pct is None:
        return None
    if isinstance(msi_pct, bool) or not (
        math.isfinite(msi_pct) and 0.0 <= msi_pct <= 100.0
    ):
        raise ValueError(f"mutation_msi_pct fuera de rango [0, 100]: {msi_pct!r}")
    return round(float(msi_pct), 2)


def build_mutation_summary(
    plan: dict[str, Any],
    *,
    msi_pct: float | None = None,
    status: str | None = None,
    mutator: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Construye el artefacto dedicado mutation_summary.json (schema_version 1.0)."""
    norm_msi = _normalize_optional_msi(msi_pct)
    resolved_status = _resolve_mutation_status(plan, norm_msi, status)
    if norm_msi is None and resolved_status in {"PASSED", "FAILED"}:
        raise ValueError(
            f"mutation_msi_pct es obligatorio cuando status={resolved_status!r}"
        )
    generated = timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload: dict[str, Any] = {
        "schema_version": MUTATION_SUMMARY_SCHEMA_VERSION,
        "generated_at_utc": generated,
        "mutation_mode": plan["mode"],
        "mutation_msi_pct": norm_msi,
        "min_msi_pct": int(plan["min_msi_pct"]),
        "status": resolved_status,
        "escalation_reasons": list(plan["escalation_reasons"]),
        "scope_files": list(plan["files"]),
        "changed_production_files": list(plan["changed_production_files"]),
        "direct_caller_files": list(plan["direct_caller_files"]),
        "direct_callers_count": int(plan["direct_callers_count"]),
    }
    if mutator:
        payload["mutator"] = mutator
    return payload


def write_mutation_summary(
    summary: dict[str, Any], output_rel: str, workspace: Path
) -> Path:
    """Persiste mutation_summary.json bajo SEC-PATH-01 con escritura atómica."""
    cleaned = output_rel.strip()
    if not cleaned or "\0" in cleaned:
        raise ValueError("Ruta de salida mutation_summary.json vacía o inválida.")
    ws_real = workspace.resolve()
    raw_obj = Path(cleaned)
    candidate = raw_obj if raw_obj.is_absolute() else (ws_real / raw_obj)
    lexical = Path(os.path.normpath(str(candidate)))
    if not lexical.is_relative_to(ws_real) or _has_symlink_or_escape(ws_real, lexical):
        raise ValueError(f"Ruta fuera de contención SEC-PATH-01: {output_rel}")
    atomic_write_text(
        lexical, json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    return lexical


def _resolve_current_branch(workspace: Path, explicit_branch: str | None) -> str:
    if explicit_branch is not None:
        return explicit_branch.strip()
    cmd = [
        "git",
        *git_safe_directory_args(workspace),
        "rev-parse",
        "--abbrev-ref",
        "HEAD",
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=workspace, capture_output=True, text=True, check=False
        )
    except OSError:
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Selector determinista de suites por radio de impacto AST.",
        epilog=(
            "Examples:\n"
            "  python3 .agents/scripts/select_tests_by_blast_radius.py "
            "--base-ref main --json\n"
            "  python3 .agents/scripts/select_tests_by_blast_radius.py "
            "--emit-mutation-targets --base-ref main "
            "--write-summary .agents/.cache/mutation_summary.json --json\n\n"
            "Exit codes: 0=PASS, 2=CLI/path error."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--event",
        default="pull_request",
        choices=[
            "pull_request",
            "pull_request_target",
            "merge_group",
            "push",
            "schedule",
            "workflow_dispatch",
        ],
        help="Evento CI desencadenante.",
    )
    parser.add_argument(
        "--changed-files",
        default="",
        help="Lista CSV o multilínea de rutas relativas modificadas.",
    )
    parser.add_argument(
        "--changed-files-file",
        default=None,
        help="Ruta a archivo con rutas modificadas ('-' lee stdin si no es TTY).",
    )
    parser.add_argument(
        "--base-ref",
        "--base",
        dest="base_ref",
        default=None,
        help="Referencia Git base para resolver diff vía git diff --name-only.",
    )
    parser.add_argument(
        "--graph",
        default="graphify-out/graph.json",
        help="Ruta al grafo AST Graphify (por defecto: graphify-out/graph.json).",
    )
    parser.add_argument(
        "--high-blast-threshold",
        type=int,
        default=HIGH_BLAST_CALLERS_THRESHOLD,
        help=(
            "Umbral de llamadores para escalar a regresión completa "
            f"(default: {HIGH_BLAST_CALLERS_THRESHOLD})."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emite el plan estructurado en formato JSON.",
    )
    parser.add_argument(
        "--github-output",
        default=None,
        help="Archivo destino GITHUB_OUTPUT para exportar banderas del plan.",
    )
    parser.add_argument(
        "--emit-mutation-targets",
        action="store_true",
        help="Emite plan de mutación incremental AST con escalado fail-closed.",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Fuerza modo full en --emit-mutation-targets.",
    )
    parser.add_argument(
        "--branch",
        default=None,
        help="Rama Git actual para escalado protegido en --emit-mutation-targets.",
    )
    parser.add_argument(
        "--write-summary",
        default=None,
        help="Escribe artefacto dedicado mutation_summary.json (schema_version 1.0).",
    )
    parser.add_argument(
        "--msi-pct",
        type=float,
        default=None,
        help="Porcentaje MSI (0..100) opcional al escribir --write-summary.",
    )
    parser.add_argument(
        "--mutation-status",
        default=None,
        choices=sorted(VALID_MUTATION_STATUSES),
        help="Estado explícito opcional para --write-summary.",
    )
    parser.add_argument(
        "--mutator",
        default=None,
        help="Nombre opcional del motor de mutación (stryker, mutmut, pitest, etc.).",
    )
    parser.add_argument(
        "--timestamp",
        default=None,
        help="Timestamp UTC ISO-8601 determinista para --write-summary.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_TOKEN_ECON_LIMIT,
        help="Máximo de elementos en arreglos JSON stdout (defecto: 20; 0=sin límite).",
    )
    parser.add_argument(
        "--full-json",
        action="store_true",
        help="Desactiva truncamiento --limit en JSON stdout.",
    )
    return parser


def _resolve_input_changed_files(args: argparse.Namespace) -> list[str]:
    changed = parse_changed_files(args.changed_files, args.changed_files_file)
    if not changed and args.base_ref:
        return _resolve_git_changed_files(args.base_ref, Path.cwd())
    return changed


def _maybe_write_mutation_summary(
    args: argparse.Namespace, result: dict[str, Any], workspace: Path
) -> bool:
    if not args.write_summary:
        return True
    try:
        summary = build_mutation_summary(
            result,
            msi_pct=args.msi_pct,
            status=args.mutation_status,
            mutator=args.mutator,
            timestamp=args.timestamp,
        )
        write_mutation_summary(summary, args.write_summary, workspace)
    except (ValueError, OSError) as exc:
        print(f"❌ [mutation-targets] {exc}", file=sys.stderr)
        return False
    return True


def _bound_mutation_stdout(
    result: dict[str, Any], *, limit: int, full: bool
) -> dict[str, Any]:
    files, f_trunc, f_rem = truncate_json_list(
        result.get("files", []), limit=limit, full=full
    )
    callers, c_trunc, c_rem = truncate_json_list(
        result.get("direct_callers", []), limit=limit, full=full
    )
    out = dict(result)
    out["files"] = files
    out["direct_callers"] = callers
    if f_trunc or c_trunc:
        out["truncated"] = True
        out["remaining"] = f_rem + c_rem
    return out


def _emit_mutation_plan_output(args: argparse.Namespace, changed: list[str]) -> int:
    workspace = Path.cwd()
    branch = _resolve_current_branch(workspace, args.branch)
    result = compute_mutation_targets(
        event=args.event,
        changed_files=changed,
        graph_path=Path(args.graph),
        branch=branch,
        force_full=bool(args.full),
        workspace=workspace,
    )
    if not _maybe_write_mutation_summary(args, result, workspace):
        return 2
    if args.json:
        bounded = _bound_mutation_stdout(
            result, limit=int(args.limit), full=bool(args.full_json)
        )
        print(compact_json_dumps(bounded))
    else:
        reasons = ",".join(result["escalation_reasons"]) or "none"
        print(
            f"✅ [mutation-targets] mode={result['mode']} "
            f"files={len(result['files'])} callers={result['direct_callers_count']} "
            f"min_msi={result['min_msi_pct']}% reasons={reasons}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI con salida Pass-Quiet o JSON estructurado."""
    args = _build_parser().parse_args(argv)
    try:
        changed = _resolve_input_changed_files(args)
    except ValueError as exc:
        print(f"❌ [blast-selector] {exc}", file=sys.stderr)
        return 2
    if args.emit_mutation_targets:
        return _emit_mutation_plan_output(args, changed)
    plan = select_test_plan(
        event=args.event,
        changed_files=changed,
        graph_path=Path(args.graph),
        high_blast_threshold=args.high_blast_threshold,
    )
    if args.github_output:
        write_github_outputs(plan, Path(args.github_output))
    if args.json:
        print(compact_json_dumps(plan))
    else:
        active = [key.removeprefix("run_") for key in PRIMARY_SUITES if plan[key]]
        print(
            f"✅ [blast-selector] tier={plan['tier']} "
            f"callers={plan['caller_count']} "
            f"savings={plan['estimated_savings_pct']}% "
            f"suites=[{','.join(active)}]"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
