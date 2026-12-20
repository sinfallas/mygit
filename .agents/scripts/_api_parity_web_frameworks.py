#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""_api_parity_web_frameworks.py — Extractores NestJS, Koa, Hono, Fastify y Nitro."""

from __future__ import annotations

import os
import re
from pathlib import Path

from _api_parity_frameworks import (
    RawRouteTuple,
    _iter_filtered_files,
    _normalize_fs_route_segment,
    _strip_js_comments_keep_lines,
    join_url_paths,
)

_NODE_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs")

_NEST_GLOBAL_PREFIX_RE = re.compile(r"\bsetGlobalPrefix\(\s*['\"`]([^'\"`]+)['\"`]")
_NEST_CTRL_RE = re.compile(r"@Controller\s*\(([^)]*)\)")
_NEST_VERSION_RE = re.compile(r"@Version\s*\(([^)]*)\)")
_NEST_METHOD_RE = re.compile(
    r"@(Get|Post|Put|Patch|Delete)\s*\(\s*(?:['\"`]([^'\"`]*)['\"`])?\s*\)"
)
_QUOTED_STR_RE = re.compile(r"['\"`]([^'\"`]*)['\"`]")
_OBJ_PATH_RE = re.compile(r"\bpath\s*:\s*['\"`]([^'\"`]*)['\"`]")
_OBJ_VERSION_RE = re.compile(r"\bversion\s*:\s*(\[[^\]]+\]|['\"`][^'\"`]+['\"`])")

_KOA_ROUTER_CTOR_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"new\s+(?:Koa)?Router\s*\(\s*\{[^}]*\bprefix\s*:\s*['\"`]([^'\"`]+)['\"`]"
)
_KOA_PREFIX_CALL_RE = re.compile(
    r"\b([A-Za-z_$][\w$]*)\.prefix\(\s*['\"`]([^'\"`]+)['\"`]\s*\)"
)
_HONO_BASEPATH_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"([A-Za-z_$][\w$]*)\.basePath\(\s*['\"`]([^'\"`]+)['\"`]\s*\)"
)
_HONO_ROUTE_MOUNT_RE = re.compile(
    r"\b([A-Za-z_$][\w$]*)\.route\(\s*['\"`]([^'\"`]+)['\"`]\s*,\s*"
    r"([A-Za-z_$][\w$]*)\s*\)"
)
_CHAIN_VERB_RE = re.compile(
    r"\.\s*(get|post|put|patch|delete)\(\s*['\"`]([^'\"`\r\n]+)['\"`]",
    re.IGNORECASE,
)
_RECEIVER_VERB_RE = re.compile(
    r"\b([A-Za-z_$][\w$]*)\s*\.\s*(get|post|put|patch|delete)\(\s*"
    r"['\"`]([^'\"`\r\n]+)['\"`]",
    re.IGNORECASE,
)
_INLINE_BASEPATH_RE = re.compile(r"\.basePath\(\s*['\"`]([^'\"`]+)['\"`]\s*\)")
_INLINE_BASEPATH_RECV_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\.basePath\(")
_HONO_CREATE_ROUTE_VAR_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*createRoute\s*\(\s*\{"
)
_HONO_INLINE_OPENAPI_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\.openapi\s*\(")
_OBJ_METHOD_RE = re.compile(
    r"\bmethod\s*:\s*['\"`](get|post|put|patch|delete)['\"`]",
    re.IGNORECASE,
)
_NODE_IMPORT_RE = re.compile(
    r"^\s*import\s+(?:\{\s*)?([A-Za-z_$][\w$]*)(?:\s*\})?\s+from\s+"
    r"['\"]([^'\"]+)['\"]",
    re.MULTILINE,
)
_NITRO_HANDLER_RE = re.compile(r"\b(?:defineEventHandler|eventHandler)\s*\(")
_NITRO_SUFFIX_RE = re.compile(r"\.(get|post|put|patch|delete)$", re.IGNORECASE)
_KOA_HONO_TOKENS = (
    "new Router(",
    "new KoaRouter(",
    ".prefix(",
    ".basePath(",
    ".openapi(",
)
_HONO_STR_ROUTE_RE = re.compile(r"\.route\(\s*['\"`][^'\"`\r\n]+['\"`]\s*,")
_BARE_CHAIN_RECV_RE = re.compile(r"^([A-Za-z_$][\w$]*)$")
_CHAIN_CONT_HEAD_RE = re.compile(r"^\.(?:get|post|put|patch|delete|basePath)\(", re.I)

_FASTIFY_MARKERS = (
    "from 'fastify'",
    'from "fastify"',
    "require('fastify')",
    'require("fastify")',
    "FastifyInstance",
    "FastifyPluginAsync",
    "FastifyPluginCallback",
    "autoPrefix",
)
_FASTIFY_CALL_MARKER_RE = re.compile(
    r"\b(?:Fastify|fastify)\s*\(|\bfastify\.(?:register|route)\s*\("
)
_FASTIFY_CTOR_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:Fastify|fastify)\s*\("
)
_FASTIFY_INSTANCE_PARAM_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*:\s*FastifyInstance\b")
_FASTIFY_EXPORTED_FN_RE = re.compile(
    r"\bexport\s+(?:default\s+)?(?:async\s+)?function\s+"
    r"[A-Za-z_$]?[\w$]*\s*\(\s*([A-Za-z_$][\w$]*)"
)
_FASTIFY_AUTO_PREFIX_RE = re.compile(
    r"\bexport\s+(?:const|let|var)\s+autoPrefix\s*=\s*['\"`]([^'\"`\r\n]+)['\"`]"
)
_FASTIFY_REGISTER_RE = re.compile(r"\b[A-Za-z_$][\w$]*\.register\s*\(")
_FASTIFY_FIRST_IDENT_RE = re.compile(r"^\s*([A-Za-z_$][\w$]*)\s*(?:,|\)|$)")
_FASTIFY_INLINE_HEAD_RE = re.compile(
    r"^\s*(?:async\s+)?(?:function\s*[A-Za-z_$]?[\w$]*\s*)?\(\s*([A-Za-z_$][\w$]*)"
)
_FASTIFY_PREFIX_PROP_RE = re.compile(r"\bprefix\s*:\s*['\"`]([^'\"`\r\n]+)['\"`]")
_FASTIFY_SHORTHAND_RE = re.compile(
    r"\b([A-Za-z_$][\w$]*)\.(get|post|put|patch|delete)"
    r"(?:<[^>\r\n]{1,160}>)?\(\s*['\"`]([^'\"`\r\n]+)['\"`]",
    re.IGNORECASE,
)
_FASTIFY_ROUTE_OBJ_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\.route\s*\(\s*\{")
_FASTIFY_URL_PROP_RE = re.compile(r"\burl\s*:\s*['\"`]([^'\"`\r\n]+)['\"`]")
_FASTIFY_METHOD_SINGLE_RE = re.compile(r"\bmethod\s*:\s*['\"`]([A-Za-z]+)['\"`]")
_FASTIFY_METHOD_ARRAY_RE = re.compile(r"\bmethod\s*:\s*\[([^\]]{1,120})\]")
_FASTIFY_VERBS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_FASTIFY_INLINE_KW = frozenset({"async", "function"})
_FASTIFY_DEFAULT_RECVS = frozenset({"fastify", "app", "server"})


def _line_no(text: str, pos: int) -> int:
    return text[:pos].count("\n") + 1


def _find_brace_end(text: str, open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, min(len(text), open_idx + 1200)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return idx
    return min(len(text), open_idx + 400)


def _parse_version_tokens(raw_val: str) -> list[str]:
    tokens = _QUOTED_STR_RE.findall(raw_val)
    return [f"/v{t.lstrip('vV')}" for t in tokens if t.strip()]


def _parse_nest_controller_obj(stripped: str) -> tuple[str, list[str]]:
    path_m = _OBJ_PATH_RE.search(stripped)
    ver_m = _OBJ_VERSION_RE.search(stripped)
    vers = _parse_version_tokens(ver_m.group(1)) if ver_m else [""]
    return (path_m.group(1) if path_m else ""), (vers or [""])


def _parse_nest_controller_arg(arg_body: str) -> tuple[str, list[str]]:
    stripped = arg_body.strip()
    if not stripped:
        return "", [""]
    if stripped.startswith("{"):
        return _parse_nest_controller_obj(stripped)
    str_m = _QUOTED_STR_RE.search(stripped)
    return (str_m.group(1) if str_m else ""), [""]


def _collect_nest_global_prefix(files: list[Path]) -> str:
    for fpath in files:
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        m = _NEST_GLOBAL_PREFIX_RE.search(cleaned)
        if m:
            return join_url_paths("/", m.group(1))
    return ""


def _scan_adjacent_nest_version(
    lines: list[str], start: int, step: int
) -> list[str]:
    idx = start + step
    while 0 <= idx < len(lines):
        stripped = lines[idx].strip()
        if not stripped or not stripped.startswith("@"):
            break
        vm = _NEST_VERSION_RE.search(stripped)
        if vm:
            return _parse_version_tokens(vm.group(1)) or [""]
        idx += step
    return []


def _parse_nest_method_version(lines: list[str], line_idx: int) -> list[str]:
    return _scan_adjacent_nest_version(
        lines, line_idx, -1
    ) or _scan_adjacent_nest_version(lines, line_idx, 1)


def _build_nest_method_routes(
    verb: str,
    sub: str,
    ctrl_path: str,
    vers: list[str],
    meta: tuple[str, str, int],
) -> list[RawRouteTuple]:
    global_pref, rel_file, line_num = meta
    out: list[RawRouteTuple] = []
    for ver in vers:
        base = join_url_paths(global_pref, ver)
        full_p = join_url_paths(join_url_paths(base, ctrl_path), sub)
        out.append((verb, full_p, rel_file, line_num, line_num))
    return out


def _extract_nest_file_routes(
    cleaned: str, rel_file: str, global_pref: str
) -> list[RawRouteTuple]:
    if "@Controller" not in cleaned:
        return []
    lines = cleaned.splitlines()
    ctrl_path = ""
    ctrl_vers = [""]
    routes: list[RawRouteTuple] = []
    for idx, line in enumerate(lines):
        cm = _NEST_CTRL_RE.search(line)
        if cm:
            ctrl_path, ctrl_vers = _parse_nest_controller_arg(cm.group(1))
            continue
        mm = _NEST_METHOD_RE.search(line)
        if not mm:
            continue
        vers = _parse_nest_method_version(lines, idx) or ctrl_vers
        routes.extend(
            _build_nest_method_routes(
                mm.group(1).upper(),
                mm.group(2) or "",
                ctrl_path,
                vers,
                (global_pref, rel_file, idx + 1),
            )
        )
    return routes


def extract_nestjs_routes_from_scope(
    scope_dirs: list[Path], repo_root: Path
) -> list[RawRouteTuple]:
    files = list(_iter_filtered_files(scope_dirs, _NODE_EXTS))
    if not files:
        return []
    global_pref = _collect_nest_global_prefix(files)
    routes: list[RawRouteTuple] = []
    for fpath in files:
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        rel_file = fpath.relative_to(repo_root).as_posix()
        routes.extend(_extract_nest_file_routes(cleaned, rel_file, global_pref))
    return routes


def _resolve_node_import_file(
    importer: Path, spec: str, known: dict[Path, str]
) -> str | None:
    if not spec.startswith("."):
        return None
    base = re.sub(r"\.[cm]?[jt]s$", "", spec)
    for ext in (".ts", ".js", ".mts", ".mjs", "/index.ts", "/index.js"):
        cand = (importer.parent / f"{base}{ext}").resolve()
        if cand in known:
            return known[cand]
    return None


def _collect_local_router_prefixes(cleaned: str) -> dict[str, str]:
    prefs: dict[str, str] = {}
    for m in _KOA_ROUTER_CTOR_RE.finditer(cleaned):
        prefs[m.group(1)] = join_url_paths("/", m.group(2))
    for m in _KOA_PREFIX_CALL_RE.finditer(cleaned):
        prefs[m.group(1)] = join_url_paths("/", m.group(2))
    for m in _HONO_BASEPATH_RE.finditer(cleaned):
        parent_p = prefs.get(m.group(2), "")
        prefs[m.group(1)] = join_url_paths(parent_p, m.group(3))
    return prefs


def _collect_create_route_defs(cleaned: str) -> dict[str, tuple[str, str]]:
    defs: dict[str, tuple[str, str]] = {}
    for m in _HONO_CREATE_ROUTE_VAR_RE.finditer(cleaned):
        open_idx = cleaned.find("{", m.start())
        body = cleaned[open_idx : _find_brace_end(cleaned, open_idx) + 1]
        mm = _OBJ_METHOD_RE.search(body)
        pm = _OBJ_PATH_RE.search(body)
        if mm and pm:
            defs[m.group(1)] = (mm.group(1).upper(), pm.group(1))
    return defs


def _parse_inline_create_route(tail: str) -> tuple[str, str] | None:
    open_b = tail.find("{")
    if open_b < 0:
        return None
    end_b = _find_brace_end(tail, open_b) + 1
    body = tail[open_b:end_b]
    mm = _OBJ_METHOD_RE.search(body)
    pm = _OBJ_PATH_RE.search(body)
    if mm and pm:
        return mm.group(1).upper(), pm.group(1)
    return None


def _resolve_openapi_call(
    tail: str, route_defs: dict[str, tuple[str, str]]
) -> tuple[str, str] | None:
    if tail.lstrip().startswith("createRoute"):
        return _parse_inline_create_route(tail)
    id_m = re.match(r"\s*([A-Za-z_$][\w$]*)", tail)
    if id_m and id_m.group(1) in route_defs:
        return route_defs[id_m.group(1)]
    return None


def _resolve_openapi_prefix(
    recv: str, prefs: dict[str, str], outer_pref: str
) -> str:
    fallback = "" if recv in ("app", "server") else outer_pref
    return prefs.get(recv) or fallback


def _extract_openapi_calls(
    cleaned: str,
    meta: tuple[str, dict[str, str], str],
    route_defs: dict[str, tuple[str, str]],
) -> list[RawRouteTuple]:
    rel_file, prefs, outer_pref = meta
    routes: list[RawRouteTuple] = []
    for m in _HONO_INLINE_OPENAPI_RE.finditer(cleaned):
        pref = _resolve_openapi_prefix(m.group(1), prefs, outer_pref)
        tail = cleaned[m.end() : m.end() + 400]
        resolved = _resolve_openapi_call(tail, route_defs)
        if resolved is None:
            continue
        verb, sub = resolved
        ln = _line_no(cleaned, m.start())
        routes.append((verb, join_url_paths(pref, sub), rel_file, ln, ln))
    return routes


def _resolve_line_receiver_prefix(
    recv: str, line: str, prefs: dict[str, str], outer_pref: str
) -> str:
    fallback = "" if recv in ("app", "server") else outer_pref
    pref = prefs.get(recv) or fallback
    bp_m = _INLINE_BASEPATH_RE.search(line)
    if bp_m:
        return join_url_paths(pref, bp_m.group(1))
    return pref


def _extract_line_chained_routes(
    line: str, pref: str, rel_file: str, line_idx: int
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for vm in _CHAIN_VERB_RE.finditer(line):
        sub = vm.group(2).strip()
        if not sub.startswith("/"):
            continue
        full_p = join_url_paths(pref, sub)
        routes.append((vm.group(1).upper(), full_p, rel_file, line_idx, line_idx))
    return routes


def _find_chain_start_receiver(line: str, next_trimmed: str) -> str | None:
    first = _RECEIVER_VERB_RE.search(line) or _INLINE_BASEPATH_RECV_RE.search(line)
    if first is not None:
        return first.group(1)
    bare = _BARE_CHAIN_RECV_RE.match(line.strip())
    if bare is not None and _CHAIN_CONT_HEAD_RE.match(next_trimmed):
        return bare.group(1)
    return None


def _step_chain_line(
    line: str,
    next_trimmed: str,
    active_pref: str | None,
    ctx: tuple[dict[str, str], str],
) -> tuple[str | None, str | None]:
    prefs, outer_pref = ctx
    trimmed = line.strip()
    start_recv = _find_chain_start_receiver(line, next_trimmed)
    if start_recv is not None:
        pref = _resolve_line_receiver_prefix(start_recv, line, prefs, outer_pref)
        return pref, (None if trimmed.endswith(";") else pref)
    if active_pref is not None and trimmed.startswith("."):
        bp_m = _INLINE_BASEPATH_RE.search(trimmed)
        pref = join_url_paths(active_pref, bp_m.group(1)) if bp_m else active_pref
        return pref, (None if trimmed.endswith(";") else pref)
    next_active = None if trimmed else active_pref
    return None, next_active


def _extract_chained_and_prefixed_routes(
    cleaned: str, rel_file: str, prefs: dict[str, str], outer_pref: str
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    lines = cleaned.splitlines()
    active_pref: str | None = None
    for idx, line in enumerate(lines):
        next_trimmed = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
        use_pref, active_pref = _step_chain_line(
            line, next_trimmed, active_pref, (prefs, outer_pref)
        )
        if use_pref is not None:
            routes.extend(
                _extract_line_chained_routes(line, use_pref, rel_file, idx + 1)
            )
    return routes


def _collect_file_imports(
    fpath: Path, cleaned: str, known: dict[Path, str]
) -> dict[str, str]:
    imports: dict[str, str] = {}
    for im in _NODE_IMPORT_RE.finditer(cleaned):
        resolved = _resolve_node_import_file(fpath, im.group(2), known)
        if resolved:
            imports[im.group(1)] = resolved
    return imports


def _collect_hono_mounts(
    files: list[Path],
    texts: dict[str, str],
    known: dict[Path, str],
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    file_mounts: dict[str, str] = {}
    local_mounts: dict[str, dict[str, str]] = {}
    for fpath in files:
        rel = known[fpath.resolve()]
        cleaned = texts[rel]
        imports = _collect_file_imports(fpath, cleaned, known)
        for mm in _HONO_ROUTE_MOUNT_RE.finditer(cleaned):
            mount_pref, target = join_url_paths("/", mm.group(2)), mm.group(3)
            if target in imports:
                file_mounts[imports[target]] = mount_pref
            else:
                local_mounts.setdefault(rel, {})[target] = mount_pref
    return file_mounts, local_mounts


def is_koa_or_hono_code(cleaned: str) -> bool:
    return any(tok in cleaned for tok in _KOA_HONO_TOKENS) or bool(
        _HONO_STR_ROUTE_RE.search(cleaned)
    )


def _is_koa_or_hono_file(cleaned: str, rel: str, file_mounts: dict[str, str]) -> bool:
    return rel in file_mounts or is_koa_or_hono_code(cleaned)


def extract_koa_hono_routes_from_scope(
    scope_dirs: list[Path], repo_root: Path
) -> list[RawRouteTuple]:
    files = list(_iter_filtered_files(scope_dirs, _NODE_EXTS))
    if not files:
        return []
    known = {f.resolve(): f.relative_to(repo_root).as_posix() for f in files}
    texts = {
        known[f.resolve()]: _strip_js_comments_keep_lines(
            f.read_text(encoding="utf-8", errors="ignore")
        )
        for f in files
    }
    file_mounts, local_mounts = _collect_hono_mounts(files, texts, known)
    routes: list[RawRouteTuple] = []
    for fpath in files:
        rel = known[fpath.resolve()]
        cleaned = texts[rel]
        if not _is_koa_or_hono_file(cleaned, rel, file_mounts):
            continue
        prefs = _collect_local_router_prefixes(cleaned)
        for sym, mpref in local_mounts.get(rel, {}).items():
            prefs[sym] = join_url_paths(mpref, prefs.get(sym, ""))
        outer = file_mounts.get(rel, "")
        route_defs = _collect_create_route_defs(cleaned)
        routes.extend(_extract_openapi_calls(cleaned, (rel, prefs, outer), route_defs))
        routes.extend(_extract_chained_and_prefixed_routes(cleaned, rel, prefs, outer))
    return routes


def _collect_nitro_segments(rel_parts: tuple[str, ...], clean_stem: str) -> list[str]:
    raw_segs = list(rel_parts[:-1])
    if clean_stem and clean_stem != "index":
        raw_segs.append(clean_stem)
    out: list[str] = []
    for seg in raw_segs:
        norm = _normalize_fs_route_segment(seg)
        if norm is not None:
            out.append(norm)
    return out


def _parse_nitro_file_route(
    rel_parts: tuple[str, ...], base_prefix: str
) -> tuple[str, str]:
    stem, _ = os.path.splitext(rel_parts[-1])
    suffix_m = _NITRO_SUFFIX_RE.search(stem)
    verb = suffix_m.group(1).upper() if suffix_m else "*"
    clean_stem = stem[: suffix_m.start()] if suffix_m else stem
    norm_segs = _collect_nitro_segments(rel_parts, clean_stem)
    sub_path = "/" + "/".join(norm_segs) if norm_segs else "/"
    return verb, join_url_paths(base_prefix, sub_path)


def _extract_nitro_mount_dir(
    base_dir: Path, base_pref: str, repo_root: Path
) -> list[RawRouteTuple]:
    if not base_dir.is_dir():
        return []
    routes: list[RawRouteTuple] = []
    for fpath in _iter_filtered_files([base_dir], _NODE_EXTS):
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        m = _NITRO_HANDLER_RE.search(cleaned)
        if not m:
            continue
        verb, url_path = _parse_nitro_file_route(
            fpath.relative_to(base_dir).parts, base_pref
        )
        ln = _line_no(cleaned, m.start())
        rel_file = fpath.relative_to(repo_root).as_posix()
        routes.append((verb, url_path, rel_file, ln, ln))
    return routes


def extract_nuxt_nitro_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    mounts = (
        (scope_dir / "server" / "api", "/api"),
        (scope_dir / "server" / "routes", ""),
    )
    routes: list[RawRouteTuple] = []
    for base_dir, base_pref in mounts:
        routes.extend(_extract_nitro_mount_dir(base_dir, base_pref, repo_root))
    return routes


def is_fastify_code(cleaned: str) -> bool:
    return any(tok in cleaned for tok in _FASTIFY_MARKERS) or bool(
        _FASTIFY_CALL_MARKER_RE.search(cleaned)
    )


def _step_delim_quote(ch: str, quote: str | None) -> tuple[str | None, bool]:
    if quote is not None:
        return (None if ch == quote else quote), True
    if ch in ("'", '"', "`"):
        return ch, True
    return None, False


def _find_delim_end(text: str, open_idx: int, open_ch: str, close_ch: str) -> int:
    depth, quote, idx = 0, None, open_idx
    limit = min(len(text), open_idx + 4000)
    while idx < limit:
        ch = text[idx]
        if quote is not None and ch == "\\":
            idx += 2
            continue
        quote, in_str = _step_delim_quote(ch, quote)
        if not in_str:
            depth += (1 if ch == open_ch else 0) - (1 if ch == close_ch else 0)
            if depth == 0:
                return idx
        idx += 1
    return limit - 1


def _join_distinct_prefix(outer: str, inner: str) -> str:
    if not outer:
        return inner
    if not inner or inner == outer or inner.startswith(f"{outer}/"):
        return inner or outer
    return join_url_paths(outer, inner)


def _is_fastify_route_path(raw_path: str) -> bool:
    return raw_path.startswith("/") or raw_path == "*"


def _normalize_fastify_path(raw_path: str) -> str:
    trimmed = raw_path.strip()
    if trimmed in ("/*", "*"):
        return "/{wildcard:path}"
    if trimmed.endswith("/*"):
        return f"{trimmed[:-2]}/{{wildcard:path}}"
    return trimmed


def _extract_register_prefix(body: str) -> str:
    pm = _FASTIFY_PREFIX_PROP_RE.search(body)
    return join_url_paths("/", pm.group(1)) if pm else ""


def _scan_file_fastify_mounts(
    rel: str, cleaned: str, imports: dict[str, str]
) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for m in _FASTIFY_REGISTER_RE.finditer(cleaned):
        open_p = m.end() - 1
        close_p = _find_delim_end(cleaned, open_p, "(", ")")
        body = cleaned[open_p + 1 : close_p]
        first_m = _FASTIFY_FIRST_IDENT_RE.match(body)
        sym = first_m.group(1) if first_m else ""
        if sym and sym not in _FASTIFY_INLINE_KW and sym in imports:
            found.append((rel, imports[sym], _extract_register_prefix(body)))
    return found


def _collect_fastify_file_mounts(
    files: list[Path],
    texts: dict[str, str],
    known: dict[Path, str],
) -> list[tuple[str, str, str]]:
    mounts: list[tuple[str, str, str]] = []
    for fpath in files:
        rel = known[fpath.resolve()]
        cleaned = texts[rel]
        if is_fastify_code(cleaned) and ".register(" in cleaned:
            imports = _collect_file_imports(fpath, cleaned, known)
            mounts.extend(_scan_file_fastify_mounts(rel, cleaned, imports))
    return mounts


def _add_unique_pref(
    file_prefs: dict[str, list[str]], rel: str, pref: str
) -> bool:
    bucket = file_prefs.setdefault(rel, [])
    if pref in bucket:
        return False
    bucket.append(pref)
    return True


def _run_fastify_mount_hop(
    mounts: list[tuple[str, str, str]], file_prefs: dict[str, list[str]]
) -> bool:
    changed = False
    for owner, target, pref in mounts:
        for owner_pref in file_prefs.get(owner, ()):
            if _add_unique_pref(
                file_prefs, target, _join_distinct_prefix(owner_pref, pref)
            ):
                changed = True
    return changed


def _seed_fastify_root_mounts(
    mounts: list[tuple[str, str, str]],
    mounted: set[str],
    file_prefs: dict[str, list[str]],
) -> None:
    for owner, target, pref in mounts:
        if owner not in mounted:
            _add_unique_pref(file_prefs, target, pref)


def _propagate_fastify_mounts(
    mounts: list[tuple[str, str, str]],
) -> tuple[dict[str, list[str]], set[str]]:
    file_prefs: dict[str, list[str]] = {}
    mounted: set[str] = {target for _, target, _ in mounts}
    _seed_fastify_root_mounts(mounts, mounted, file_prefs)
    for _ in range(4):
        if not _run_fastify_mount_hop(mounts, file_prefs):
            break
    for _, target, pref in mounts:
        if target not in file_prefs:
            _add_unique_pref(file_prefs, target, pref)
    return file_prefs, mounted


def _collect_fastify_receivers(cleaned: str, is_mounted: bool) -> set[str]:
    recvs = set(_FASTIFY_DEFAULT_RECVS)
    recvs.update(m.group(1) for m in _FASTIFY_CTOR_RE.finditer(cleaned))
    recvs.update(m.group(1) for m in _FASTIFY_INSTANCE_PARAM_RE.finditer(cleaned))
    if is_mounted or "FastifyPlugin" in cleaned:
        recvs.update(m.group(1) for m in _FASTIFY_EXPORTED_FN_RE.finditer(cleaned))
    return recvs


def _find_inline_body_brace(body: str) -> int:
    param_open = body.find("(")
    if param_open < 0:
        return body.find("{")
    param_close = _find_delim_end(body, param_open, "(", ")")
    return body.find("{", param_close + 1)


def _collect_fastify_inline_blocks(
    cleaned: str,
) -> list[tuple[int, int, str, str]]:
    blocks: list[tuple[int, int, str, str]] = []
    for m in _FASTIFY_REGISTER_RE.finditer(cleaned):
        open_p = m.end() - 1
        close_p = _find_delim_end(cleaned, open_p, "(", ")")
        body = cleaned[open_p + 1 : close_p]
        head = _FASTIFY_INLINE_HEAD_RE.match(body)
        rel_brace = _find_inline_body_brace(body)
        if head and rel_brace >= 0:
            open_b = open_p + 1 + rel_brace
            close_b = _find_delim_end(cleaned, open_b, "{", "}")
            pref = _extract_register_prefix(cleaned[close_b + 1 : close_p])
            blocks.append((open_b, close_b, pref, head.group(1)))
    return blocks


def _resolve_fastify_prefixes_at(
    idx: int,
    recv: str,
    scope: tuple[list[str], set[str], list[tuple[int, int, str, str]]],
) -> list[str] | None:
    base_prefs, recvs, blocks = scope
    enclosing = [b for b in blocks if b[0] < idx < b[1]]
    if recv not in recvs and not any(b[3] == recv for b in enclosing):
        return None
    inline_pref = ""
    for _, _, blk_pref, _ in enclosing:
        inline_pref = _join_distinct_prefix(inline_pref, blk_pref)
    return list(
        dict.fromkeys(_join_distinct_prefix(bp, inline_pref) for bp in base_prefs)
    )


def _parse_fastify_obj_verbs(obj_body: str) -> list[str]:
    arr = _FASTIFY_METHOD_ARRAY_RE.search(obj_body)
    if arr:
        verbs = [
            tok.upper()
            for tok in _QUOTED_STR_RE.findall(arr.group(1))
            if tok.upper() in _FASTIFY_VERBS
        ]
        return list(dict.fromkeys(verbs))
    single = _FASTIFY_METHOD_SINGLE_RE.search(obj_body)
    if single and single.group(1).upper() in _FASTIFY_VERBS:
        return [single.group(1).upper()]
    return []


def _append_scoped_fastify(
    routes: list[RawRouteTuple],
    prefs: list[str],
    verb: str,
    meta: tuple[str, str, int],
) -> None:
    raw_path, rel, ln = meta
    norm_sub = _normalize_fastify_path(raw_path)
    for pref in prefs:
        routes.append((verb, join_url_paths(pref, norm_sub), rel, ln, ln))


def _extract_fastify_shorthand(
    cleaned: str,
    rel: str,
    scope: tuple[list[str], set[str], list[tuple[int, int, str, str]]],
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for m in _FASTIFY_SHORTHAND_RE.finditer(cleaned):
        raw_path = m.group(3).strip()
        prefs = (
            _resolve_fastify_prefixes_at(m.start(), m.group(1), scope)
            if _is_fastify_route_path(raw_path)
            else None
        )
        if prefs is not None:
            _append_scoped_fastify(
                routes,
                prefs,
                m.group(2).upper(),
                (raw_path, rel, _line_no(cleaned, m.start())),
            )
    return routes


def _extract_fastify_route_objs(
    cleaned: str,
    rel: str,
    scope: tuple[list[str], set[str], list[tuple[int, int, str, str]]],
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for m in _FASTIFY_ROUTE_OBJ_RE.finditer(cleaned):
        prefs = _resolve_fastify_prefixes_at(m.start(), m.group(1), scope)
        if prefs is None:
            continue
        open_b = m.end() - 1
        obj_body = cleaned[open_b : _find_delim_end(cleaned, open_b, "{", "}") + 1]
        url_m = _FASTIFY_URL_PROP_RE.search(obj_body)
        raw_path = url_m.group(1).strip() if url_m else ""
        if not _is_fastify_route_path(raw_path):
            continue
        meta = (raw_path, rel, _line_no(cleaned, m.start()))
        for verb in _parse_fastify_obj_verbs(obj_body):
            _append_scoped_fastify(routes, prefs, verb, meta)
    return routes


def _build_fastify_base_prefixes(
    cleaned: str, mount_prefs: list[str] | None
) -> list[str]:
    auto_m = _FASTIFY_AUTO_PREFIX_RE.search(cleaned)
    auto_pref = join_url_paths("/", auto_m.group(1)) if auto_m else ""
    outer_list = mount_prefs if mount_prefs else [""]
    return list(
        dict.fromkeys(_join_distinct_prefix(outer, auto_pref) for outer in outer_list)
    )


def _scan_single_fastify_file(
    cleaned: str, rel: str, mount_prefs: list[str] | None, is_mounted: bool
) -> list[RawRouteTuple]:
    scope = (
        _build_fastify_base_prefixes(cleaned, mount_prefs),
        _collect_fastify_receivers(cleaned, is_mounted),
        _collect_fastify_inline_blocks(cleaned),
    )
    return [
        *_extract_fastify_shorthand(cleaned, rel, scope),
        *_extract_fastify_route_objs(cleaned, rel, scope),
    ]


def extract_fastify_routes_with_handled(
    scope_dirs: list[Path], repo_root: Path
) -> tuple[list[RawRouteTuple], set[str]]:
    files = list(_iter_filtered_files(scope_dirs, _NODE_EXTS))
    if not files:
        return [], set()
    known = {f.resolve(): f.relative_to(repo_root).as_posix() for f in files}
    texts = {
        known[f.resolve()]: _strip_js_comments_keep_lines(
            f.read_text(encoding="utf-8", errors="ignore")
        )
        for f in files
    }
    file_prefs, mounted = _propagate_fastify_mounts(
        _collect_fastify_file_mounts(files, texts, known)
    )
    routes: list[RawRouteTuple] = []
    handled: set[str] = set()
    for fpath in files:
        rel = known[fpath.resolve()]
        cleaned = texts[rel]
        is_mounted = rel in mounted
        if is_fastify_code(cleaned) or is_mounted:
            handled.add(rel)
            routes.extend(
                _scan_single_fastify_file(cleaned, rel, file_prefs.get(rel), is_mounted)
            )
    return routes, handled


def extract_fastify_routes_from_scope(
    scope_dirs: list[Path], repo_root: Path
) -> list[RawRouteTuple]:
    routes, _ = extract_fastify_routes_with_handled(scope_dirs, repo_root)
    return routes
