# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Extractores multi-framework de rutas API para verify_no_orphan_api_endpoints.py.

Cubre sin requerir nuevas imágenes Docker base:
1. PHP (Laravel routes/api.php + grupos + apiResource y Symfony #[Route] + routes.yaml).
2. Python Django / Django REST Framework (urls.py, include, ViewSets, @action, APIView).
3. Node Full-Stack Next.js App Router (app/**/route.ts) y SvelteKit (+server.ts).
"""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from _common import CANONICAL_IGNORED_DIRS

RawRouteTuple = tuple[str, str, str, int, int]

_HTTP_VERBS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_API_PATH_PREFIXES = ("/api/", "/health", "/metrics", "/users/me")
_PHP_STR_OR_COMMENT_RE = re.compile(
    r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    r"|(/\*[\s\S]*?\*/|//[^\n]*|#(?![\[])[^\n]*)"
)
_JS_STR_OR_COMMENT_RE = re.compile(
    r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`)'
    r"|(/\*[\s\S]*?\*/|//[^\n]*)"
)
_PAREN_SCAN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|[()]'
)
_BRACE_SCAN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|[{}]'
)
_QUOTED_WORD_RE = re.compile(r"['\"]([A-Za-z_][A-Za-z0-9_-]*)['\"]")
_LARAVEL_PREFIX_CALL_RE = re.compile(
    r"\bRoute\s*::[^;{]{0,160}?\bprefix\s*\(\s*['\"]([^'\"]+)['\"]\s*\)"
    r"[^;{]{0,160}?->\s*group\s*\(",
    re.IGNORECASE,
)
_LARAVEL_INLINE_PREFIX_RE = re.compile(
    r"\bprefix\s*\(\s*['\"]([^'\"]+)['\"]\s*\)",
    re.IGNORECASE,
)
_LARAVEL_GROUP_ARR_RE = re.compile(
    r"\bRoute\s*::\s*group\s*\(\s*\[[^\]]*?"
    r"['\"]prefix['\"]\s*=>\s*['\"]([^'\"]+)['\"][^\]]*?\]\s*,",
    re.IGNORECASE,
)
_LARAVEL_VERB_RE = re.compile(
    r"\bRoute\s*::([^;{]*?)(?:->\s*|\s*)"
    r"\b(get|post|put|patch|delete|any)\s*\(\s*['\"]([^'\"]*)['\"]",
    re.IGNORECASE,
)
_LARAVEL_MATCH_RE = re.compile(
    r"\bRoute\s*::([^;{]*?)(?:->\s*|\s*)"
    r"\bmatch\s*\(\s*\[([^\]]+)\]\s*,\s*['\"]([^'\"]*)['\"]",
    re.IGNORECASE,
)
_LARAVEL_RESOURCE_RE = re.compile(
    r"\bRoute\s*::([^;{]*?)(?:->\s*|\s*)"
    r"\b(apiResource|resource)\s*\(\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)
_LARAVEL_RESOURCES_ARR_RE = re.compile(
    r"\bRoute\s*::([^;{]*?)(?:->\s*|\s*)"
    r"\b(?:apiResources|resources)\s*\(\s*\[([^\]]+)\]",
    re.IGNORECASE,
)
_PHP_ASSOC_KEY_RE = re.compile(r"['\"]([^'\"]+)['\"]\s*=>")
_ONLY_CHAIN_RE = re.compile(r"->\s*only\s*\(\s*\[([^\]]+)\]\s*\)")
_EXCEPT_CHAIN_RE = re.compile(r"->\s*except\s*\(\s*\[([^\]]+)\]\s*\)")
_SYMFONY_ATTR_HEAD_RE = re.compile(r"#\[\s*(?:[\w\\]*\\)?Route\s*\(")
_SYMFONY_NAMED_PATH_RE = re.compile(
    r"\bpath\s*:\s*(?:\[\s*['\"][a-zA-Z_-]+['\"]\s*=>\s*)?['\"]([^'\"]*)['\"]"
)
_SYMFONY_POS_PATH_RE = re.compile(r"^\s*['\"]([^'\"]*)['\"]")
_SYMFONY_METHODS_LIST_RE = re.compile(r"\bmethods\s*:\s*\[([^\]]*)\]", re.IGNORECASE)
_SYMFONY_METHODS_STR_RE = re.compile(
    r"\bmethods\s*:\s*['\"]([A-Za-z|]+)['\"]", re.IGNORECASE
)
_PHP_CLASS_HEAD_RE = re.compile(
    r"(?:\s*(?:#\[[\s\S]*?\]|(?:final|readonly|abstract)\s+))*\s*class\s+\w+[^{]*\{",
    re.IGNORECASE,
)
_JS_EXPORT_FN_RE = re.compile(
    r"\bexport\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE|fallback)\b"
)
_JS_EXPORT_CONST_RE = re.compile(
    r"\bexport\s+(?:const|let)\s+(GET|POST|PUT|PATCH|DELETE|fallback)\b"
)
_JS_EXPORT_BRACE_RE = re.compile(
    r"\bexport\s+(?:(?:const|let)\s*|(?!type\b))\s*\{([^}]+)\}"
)
_DJANGO_CONVERTER_RE = re.compile(r"<(?:([a-zA-Z_]\w*):)?([a-zA-Z_]\w*)>")
_DJANGO_RE_GROUP_RE = re.compile(r"\(\?P<([a-zA-Z_]\w*)>[^)]+\)")

_API_RESOURCE_ACTIONS: tuple[tuple[str, str, str], ...] = (
    ("index", "GET", ""),
    ("store", "POST", ""),
    ("show", "GET", "/{id}"),
    ("update", "PUT|PATCH", "/{id}"),
    ("destroy", "DELETE", "/{id}"),
)

_DRF_GENERIC_VERBS: dict[str, tuple[str, ...]] = {
    "ListAPIView": ("GET",),
    "CreateAPIView": ("POST",),
    "ListCreateAPIView": ("GET", "POST"),
    "RetrieveAPIView": ("GET",),
    "DestroyAPIView": ("DELETE",),
    "UpdateAPIView": ("PUT|PATCH",),
    "RetrieveUpdateAPIView": ("GET", "PUT|PATCH"),
    "RetrieveDestroyAPIView": ("GET", "DELETE"),
    "RetrieveUpdateDestroyAPIView": ("GET", "PUT|PATCH", "DELETE"),
}


def join_url_paths(prefix: str, sub_path: str) -> str:
    clean_p = prefix.strip().rstrip("/")
    clean_s = sub_path.strip()
    if not clean_p:
        if not clean_s or clean_s == "/":
            return "/"
        return clean_s if clean_s.startswith("/") else f"/{clean_s}"
    lead_p = clean_p if clean_p.startswith("/") else f"/{clean_p}"
    if not clean_s or clean_s == "/":
        return lead_p
    return re.sub(r"/{2,}", "/", f"{lead_p}/{clean_s.lstrip('/')}")


def _preserve_newlines_blank(text: str) -> str:
    return "".join("\n" if ch == "\n" else " " for ch in text)


def strip_php_comments(raw: str) -> str:
    return _PHP_STR_OR_COMMENT_RE.sub(
        lambda m: m.group(1)
        if m.group(1) is not None
        else _preserve_newlines_blank(m.group(0)),
        raw,
    )


def _strip_js_comments_keep_lines(raw: str) -> str:
    return _JS_STR_OR_COMMENT_RE.sub(
        lambda m: m.group(1)
        if m.group(1) is not None
        else _preserve_newlines_blank(m.group(0)),
        raw,
    )


def _find_matching_delim(
    text: str,
    open_idx: int,
    scan_re: re.Pattern[str],
    delims: tuple[str, str],
) -> int:
    depth = 0
    for match in scan_re.finditer(text, open_idx):
        tok = match.group(0)
        if tok == delims[0]:
            depth += 1
        elif tok == delims[1]:
            depth -= 1
            if depth == 0:
                return match.end()
    return len(text)


def _iter_dir_matching_files(
    base: Path, suffixes: tuple[str, ...], scan_ignored: frozenset[str]
) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in scan_ignored)
        for fname in sorted(filenames):
            if fname.endswith(suffixes):
                yield Path(dirpath) / fname


def _iter_filtered_files(
    roots: list[Path], suffixes: tuple[str, ...]
) -> Iterator[Path]:
    scan_ignored = CANONICAL_IGNORED_DIRS | {
        ".agents",
        "scripts",
        "docs",
        "tests",
        "test",
        "__tests__",
        "e2e",
    }
    seen: set[Path] = set()
    for base in roots:
        if not base.is_dir():
            continue
        for fpath in _iter_dir_matching_files(base, suffixes, scan_ignored):
            if fpath not in seen:
                seen.add(fpath)
                yield fpath


def _laravel_group_span(
    cleaned: str, match: re.Match[str]
) -> tuple[int, int, str] | None:
    prefix = match.group(1).strip()
    tail = cleaned[match.end() :]
    brace_rel = tail.find("{")
    semi_rel = tail.find(";")
    if 0 <= brace_rel and (semi_rel == -1 or brace_rel < semi_rel):
        b_open = match.end() + brace_rel
        b_close = _find_matching_delim(cleaned, b_open, _BRACE_SCAN_RE, ("{", "}"))
        return b_open, b_close, prefix
    if semi_rel > 0:
        return match.end(), match.end() + semi_rel, prefix
    return None


def _collect_laravel_group_spans(cleaned: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for pattern in (_LARAVEL_PREFIX_CALL_RE, _LARAVEL_GROUP_ARR_RE):
        for match in pattern.finditer(cleaned):
            span = _laravel_group_span(cleaned, match)
            if span is not None:
                spans.append(span)
    spans.sort(key=lambda item: (item[0], -item[1]))
    return spans


def _active_laravel_prefix(pos: int, spans: list[tuple[int, int, str]]) -> str:
    acc = ""
    for start, end, pref in spans:
        if start <= pos < end:
            acc = join_url_paths(acc, pref)
    return acc


def _laravel_stmt_prefix(
    pos: int, chain_head: str, spans: list[tuple[int, int, str]]
) -> str:
    pref = _active_laravel_prefix(pos, spans)
    for inline_m in _LARAVEL_INLINE_PREFIX_RE.finditer(chain_head):
        pref = join_url_paths(pref, inline_m.group(1))
    return pref


def _apply_laravel_file_prefix(rel_file: str, route_path: str) -> str | None:
    norm_rel = rel_file.replace("\\", "/")
    is_api_file = norm_rel.endswith("routes/api.php") or "/routes/api/" in norm_rel
    if (
        is_api_file
        and route_path != "/api"
        and not route_path.startswith(_API_PATH_PREFIXES)
    ):
        return join_url_paths("/api", route_path)
    if norm_rel.endswith("routes/web.php") and not route_path.startswith(
        _API_PATH_PREFIXES
    ):
        return None
    return route_path


def _parse_resource_filters(stmt_tail: str) -> tuple[set[str] | None, set[str]]:
    only_m = _ONLY_CHAIN_RE.search(stmt_tail)
    only_set = set(_QUOTED_WORD_RE.findall(only_m.group(1))) if only_m else None
    exc_m = _EXCEPT_CHAIN_RE.search(stmt_tail)
    exc_set = set(_QUOTED_WORD_RE.findall(exc_m.group(1))) if exc_m else set()
    return only_set, exc_set


def _action_allowed(
    action: str, only_set: set[str] | None, exc_set: set[str]
) -> bool:
    if only_set is not None and action not in only_set:
        return False
    return action not in exc_set


def _expand_laravel_resource(
    res_name: str,
    prefix: str,
    rel_file: str,
    lines_span: tuple[int, int],
    stmt_tail: str,
) -> list[RawRouteTuple]:
    only_set, exc_set = _parse_resource_filters(stmt_tail)
    base_path = join_url_paths(prefix, res_name.replace(".", "/{id}/"))
    out: list[RawRouteTuple] = []
    for action, verb, suffix in _API_RESOURCE_ACTIONS:
        if not _action_allowed(action, only_set, exc_set):
            continue
        final_p = _apply_laravel_file_prefix(rel_file, f"{base_path}{suffix}")
        if final_p is not None:
            out.append((verb, final_p, rel_file, lines_span[0], lines_span[1]))
    return out


def _extract_laravel_direct_verbs(
    cleaned: str, rel_file: str, spans: list[tuple[int, int, str]]
) -> list[RawRouteTuple]:
    out: list[RawRouteTuple] = []
    for match in _LARAVEL_VERB_RE.finditer(cleaned):
        raw_verb = match.group(2).upper()
        verb = "*" if raw_verb == "ANY" else raw_verb
        pref = _laravel_stmt_prefix(match.start(), match.group(1), spans)
        eff = _apply_laravel_file_prefix(rel_file, join_url_paths(pref, match.group(3)))
        if eff is not None:
            line_no = cleaned[: match.start()].count("\n") + 1
            end_ln = cleaned[: match.end()].count("\n") + 1
            out.append((verb, eff, rel_file, line_no, end_ln))
    return out


def _extract_laravel_matches(
    cleaned: str, rel_file: str, spans: list[tuple[int, int, str]]
) -> list[RawRouteTuple]:
    out: list[RawRouteTuple] = []
    for match in _LARAVEL_MATCH_RE.finditer(cleaned):
        verbs = [
            v.upper()
            for v in _QUOTED_WORD_RE.findall(match.group(2))
            if v.upper() in _HTTP_VERBS
        ] or ["GET"]
        pref = _laravel_stmt_prefix(match.start(), match.group(1), spans)
        eff = _apply_laravel_file_prefix(rel_file, join_url_paths(pref, match.group(3)))
        if eff is not None:
            line_no = cleaned[: match.start()].count("\n") + 1
            end_ln = cleaned[: match.end()].count("\n") + 1
            out.extend((v, eff, rel_file, line_no, end_ln) for v in verbs)
    return out


def _extract_laravel_resources(
    cleaned: str, rel_file: str, spans: list[tuple[int, int, str]]
) -> list[RawRouteTuple]:
    out: list[RawRouteTuple] = []
    for match in _LARAVEL_RESOURCE_RE.finditer(cleaned):
        semi = cleaned.find(";", match.end())
        stmt_end = semi if semi != -1 else min(len(cleaned), match.end() + 200)
        pref = _laravel_stmt_prefix(match.start(), match.group(1), spans)
        span = (
            cleaned[: match.start()].count("\n") + 1,
            cleaned[:stmt_end].count("\n") + 1,
        )
        out.extend(
            _expand_laravel_resource(
                match.group(3), pref, rel_file, span, cleaned[match.end() : stmt_end]
            )
        )
    return out


def _extract_laravel_plural_resources(
    cleaned: str, rel_file: str, spans: list[tuple[int, int, str]]
) -> list[RawRouteTuple]:
    out: list[RawRouteTuple] = []
    for match in _LARAVEL_RESOURCES_ARR_RE.finditer(cleaned):
        pref = _laravel_stmt_prefix(match.start(), match.group(1), spans)
        span = (
            cleaned[: match.start()].count("\n") + 1,
            cleaned[: match.end()].count("\n") + 1,
        )
        for res_name in _PHP_ASSOC_KEY_RE.findall(match.group(2)):
            out.extend(_expand_laravel_resource(res_name, pref, rel_file, span, ""))
    return out


def _extract_symfony_raw_path(attr_body: str) -> str | None:
    named_m = _SYMFONY_NAMED_PATH_RE.search(attr_body)
    if named_m:
        return named_m.group(1)
    pos_m = _SYMFONY_POS_PATH_RE.match(attr_body)
    return pos_m.group(1) if pos_m else None


def _extract_symfony_verbs(attr_body: str) -> list[str]:
    list_m = _SYMFONY_METHODS_LIST_RE.search(attr_body)
    if list_m:
        verbs = [
            v.upper()
            for v in _QUOTED_WORD_RE.findall(list_m.group(1))
            if v.upper() in _HTTP_VERBS
        ]
        return verbs or ["GET"]
    str_m = _SYMFONY_METHODS_STR_RE.search(attr_body)
    if str_m:
        verbs = [
            v.upper() for v in str_m.group(1).split("|") if v.upper() in _HTTP_VERBS
        ]
        return verbs or ["GET"]
    return ["GET"]


@dataclass(frozen=True)
class _SymfonyAttr:
    start: int
    end: int
    path: str
    verbs: tuple[str, ...]
    line_no: int
    end_line: int


def _collect_symfony_attrs(cleaned: str) -> list[_SymfonyAttr]:
    attrs: list[_SymfonyAttr] = []
    for match in _SYMFONY_ATTR_HEAD_RE.finditer(cleaned):
        open_p = match.end() - 1
        close_p = _find_matching_delim(cleaned, open_p, _PAREN_SCAN_RE, ("(", ")"))
        close_br = cleaned.find("]", close_p)
        attr_end = close_br + 1 if close_br != -1 else close_p
        body = cleaned[open_p + 1 : max(open_p + 1, close_p - 1)]
        raw_path = _extract_symfony_raw_path(body)
        if raw_path is not None:
            attrs.append(
                _SymfonyAttr(
                    start=match.start(),
                    end=attr_end,
                    path=raw_path,
                    verbs=tuple(_extract_symfony_verbs(body)),
                    line_no=cleaned[: match.start()].count("\n") + 1,
                    end_line=cleaned[:attr_end].count("\n") + 1,
                )
            )
    return attrs


def _resolve_symfony_class_scopes(
    cleaned: str, attrs: list[_SymfonyAttr]
) -> tuple[list[tuple[int, int, _SymfonyAttr]], set[int]]:
    scopes: list[tuple[int, int, _SymfonyAttr]] = []
    class_starts: set[int] = set()
    for attr in attrs:
        cls_m = _PHP_CLASS_HEAD_RE.match(cleaned, attr.end)
        if cls_m is not None:
            b_open = cls_m.end() - 1
            b_close = _find_matching_delim(cleaned, b_open, _BRACE_SCAN_RE, ("{", "}"))
            scopes.append((b_open, b_close, attr))
            class_starts.add(attr.start)
    return scopes, class_starts


def _emit_attr_routes(
    attr: _SymfonyAttr, prefix: str, rel_file: str
) -> list[RawRouteTuple]:
    full_p = join_url_paths(prefix, attr.path)
    return [(v, full_p, rel_file, attr.line_no, attr.end_line) for v in attr.verbs]


def _find_enclosing_scope(
    pos: int, scopes: list[tuple[int, int, _SymfonyAttr]]
) -> tuple[int, _SymfonyAttr] | None:
    for idx, (b_open, b_close, c_attr) in enumerate(scopes):
        if b_open <= pos < b_close:
            return idx, c_attr
    return None


def _emit_invokable_class_routes(
    cleaned: str,
    scopes: list[tuple[int, int, _SymfonyAttr]],
    used_scopes: set[int],
    rel_file: str,
) -> list[RawRouteTuple]:
    out: list[RawRouteTuple] = []
    for idx, (b_open, b_close, c_attr) in enumerate(scopes):
        if idx not in used_scopes and "function __invoke" in cleaned[b_open:b_close]:
            out.extend(_emit_attr_routes(c_attr, "", rel_file))
    return out


def _extract_symfony_routes_from_cleaned(
    cleaned: str, rel_file: str
) -> list[RawRouteTuple]:
    attrs = _collect_symfony_attrs(cleaned)
    if not attrs:
        return []
    scopes, class_starts = _resolve_symfony_class_scopes(cleaned, attrs)
    out: list[RawRouteTuple] = []
    used_scopes: set[int] = set()
    for attr in attrs:
        if attr.start in class_starts:
            continue
        enc = _find_enclosing_scope(attr.start, scopes)
        if enc is not None:
            used_scopes.add(enc[0])
        out.extend(_emit_attr_routes(attr, enc[1].path if enc else "", rel_file))
    out.extend(_emit_invokable_class_routes(cleaned, scopes, used_scopes, rel_file))
    return out


def extract_php_file_routes(fpath: Path, repo_root: Path) -> list[RawRouteTuple]:
    rel_file = fpath.relative_to(repo_root).as_posix()
    cleaned = strip_php_comments(fpath.read_text(encoding="utf-8", errors="ignore"))
    spans = _collect_laravel_group_spans(cleaned)
    return [
        *_extract_laravel_direct_verbs(cleaned, rel_file, spans),
        *_extract_laravel_matches(cleaned, rel_file, spans),
        *_extract_laravel_resources(cleaned, rel_file, spans),
        *_extract_laravel_plural_resources(cleaned, rel_file, spans),
        *_extract_symfony_routes_from_cleaned(cleaned, rel_file),
    ]


def _parse_symfony_yaml_verbs(raw_methods: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z]+", raw_methods)
    verbs = [t.upper() for t in tokens if t.upper() in _HTTP_VERBS]
    return verbs or ["GET"]


def _flush_yaml_route(
    block: dict[str, tuple[str, int]], rel_file: str, out: list[RawRouteTuple]
) -> None:
    if "path" not in block or "controller" not in block:
        return
    r_path, line_no = block["path"]
    norm_p = join_url_paths("", r_path)
    if norm_p.startswith(_API_PATH_PREFIXES):
        methods_raw = block.get("methods", ("GET", line_no))[0]
        for verb in _parse_symfony_yaml_verbs(methods_raw):
            out.append((verb, norm_p, rel_file, line_no, line_no))


def _record_yaml_kv(
    stripped: str, idx: int, current: dict[str, tuple[str, int]]
) -> None:
    if ":" not in stripped:
        return
    key, val = stripped.strip().split(":", 1)
    clean_k = key.strip()
    clean_v = val.strip().strip("'\"")
    if clean_k in ("path", "controller", "methods") and clean_v:
        current[clean_k] = (clean_v, idx)


def _extract_symfony_yaml_routes(fpath: Path, repo_root: Path) -> list[RawRouteTuple]:
    rel_file = fpath.relative_to(repo_root).as_posix()
    lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
    out: list[RawRouteTuple] = []
    current: dict[str, tuple[str, int]] = {}
    for idx, line in enumerate(lines, 1):
        stripped = line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        if not line.startswith((" ", "\t")) and stripped.endswith(":"):
            _flush_yaml_route(current, rel_file, out)
            current = {}
        else:
            _record_yaml_kv(stripped, idx, current)
    _flush_yaml_route(current, rel_file, out)
    return out


def extract_php_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    php_dirs = [
        d
        for d in (scope_dir / "routes", scope_dir / "src", scope_dir / "app")
        if d.is_dir()
    ]
    routes = [
        r
        for fpath in _iter_filtered_files(php_dirs, (".php",))
        for r in extract_php_file_routes(fpath, repo_root)
    ]
    cfg_dirs = [scope_dir / "config"] if (scope_dir / "config").is_dir() else []
    for ypath in _iter_filtered_files(cfg_dirs, (".yaml", ".yml")):
        if "routes" in ypath.name:
            routes.extend(_extract_symfony_yaml_routes(ypath, repo_root))
    return routes


# ============================================================================
# 🐍 Extractor Django / Django REST Framework (AST Determinista)
# ============================================================================


@dataclass(frozen=True)
class _DjangoViewSpec:
    direct_verbs: tuple[str, ...]
    viewset_actions: tuple[tuple[str, str], ...]
    is_api: bool


def _replace_django_converter(match: re.Match[str]) -> str:
    conv_type = match.group(1) or ""
    name = match.group(2)
    return f"{{{name}:path}}" if conv_type == "path" else f"{{{name}}}"


def _normalize_django_subpath(raw: str) -> str:
    cleaned = raw.strip().lstrip("^").rstrip("$")
    cleaned = _DJANGO_RE_GROUP_RE.sub(r"{\1}", cleaned)
    return _DJANGO_CONVERTER_RE.sub(_replace_django_converter, cleaned)


def _ast_const_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _ast_str_list(node: ast.expr | None) -> list[str]:
    if not isinstance(node, ast.List | ast.Tuple | ast.Set):
        return []
    return [
        elt.value.upper()
        for elt in node.elts
        if isinstance(elt, ast.Constant)
        and isinstance(elt.value, str)
        and elt.value.upper() in _HTTP_VERBS
    ]


def _expr_tail_name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return ""


def _decorator_name_and_call(dec: ast.expr) -> tuple[str, ast.Call | None]:
    if isinstance(dec, ast.Call):
        return _expr_tail_name(dec.func), dec
    return _expr_tail_name(dec), None


def _fbv_decorator_spec(d_name: str, d_call: ast.Call | None) -> _DjangoViewSpec | None:
    if d_name == "api_view":
        arg0 = d_call.args[0] if d_call and d_call.args else None
        return _DjangoViewSpec(tuple(_ast_str_list(arg0) or ["GET"]), (), True)
    if d_name == "require_http_methods" and d_call and d_call.args:
        verbs = tuple(_ast_str_list(d_call.args[0]) or ["GET"])
        return _DjangoViewSpec(verbs, (), False)
    static_map: dict[str, tuple[str, ...]] = {
        "require_GET": ("GET",),
        "require_safe": ("GET",),
        "require_POST": ("POST",),
    }
    static_verbs = static_map.get(d_name)
    return _DjangoViewSpec(static_verbs, (), False) if static_verbs else None


def _extract_fbv_spec(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> _DjangoViewSpec | None:
    for dec in fn_node.decorator_list:
        d_name, d_call = _decorator_name_and_call(dec)
        spec = _fbv_decorator_spec(d_name, d_call)
        if spec is not None:
            return spec
    return None


def _parse_action_keywords(
    d_call: ast.Call, default_slug: str
) -> tuple[bool, list[str], str]:
    detail = False
    methods = ["GET"]
    url_path = default_slug
    for kw in d_call.keywords:
        if kw.arg == "detail" and isinstance(kw.value, ast.Constant):
            detail = bool(kw.value.value)
        elif kw.arg == "methods":
            methods = _ast_str_list(kw.value) or ["GET"]
        elif kw.arg == "url_path":
            url_path = _ast_const_str(kw.value) or url_path
    return detail, methods, url_path


def _extract_drf_action_decorator(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[str, str]]:
    for dec in fn_node.decorator_list:
        d_name, d_call = _decorator_name_and_call(dec)
        if d_name == "action" and d_call is not None:
            detail, methods, url_path = _parse_action_keywords(
                d_call, fn_node.name.replace("_", "-")
            )
            prefix = "/{id}" if detail else ""
            clean_u = url_path.strip("/")
            sub = f"{prefix}/{clean_u}" if clean_u else prefix
            return [(v, sub) for v in methods]
    return []


def _resolve_update_vs_action(
    bases: set[str], method_names: set[str]
) -> tuple[str, str] | None:
    if "UpdateModelMixin" in bases or {"update", "partial_update"} <= method_names:
        return ("PUT|PATCH", "/{id}")
    if "update" in method_names:
        return ("PUT", "/{id}")
    if "partial_update" in method_names:
        return ("PATCH", "/{id}")
    return None


_MIXIN_SIMPLE_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("ListModelMixin", "list", "GET", ""),
    ("CreateModelMixin", "create", "POST", ""),
    ("RetrieveModelMixin", "retrieve", "GET", "/{id}"),
    ("DestroyModelMixin", "destroy", "DELETE", "/{id}"),
)


def _resolve_viewset_base_actions(
    bases: set[str], method_names: set[str]
) -> list[tuple[str, str]]:
    if "ModelViewSet" in bases:
        return [
            ("GET", ""),
            ("POST", ""),
            ("GET", "/{id}"),
            ("PUT|PATCH", "/{id}"),
            ("DELETE", "/{id}"),
        ]
    if "ReadOnlyModelViewSet" in bases:
        return [("GET", ""), ("GET", "/{id}")]
    actions = [
        (verb, suffix)
        for mixin, m_name, verb, suffix in _MIXIN_SIMPLE_RULES
        if mixin in bases or m_name in method_names
    ]
    upd = _resolve_update_vs_action(bases, method_names)
    if upd is not None:
        actions.append(upd)
    return actions


def _collect_cbv_direct_verbs(bases: list[str], m_names: set[str]) -> list[str]:
    from_bases = [v for b in bases for v in _DRF_GENERIC_VERBS.get(b, ())]
    from_methods = [
        v.upper()
        for v in ("get", "post", "put", "patch", "delete")
        if v in m_names
    ]
    return list(dict.fromkeys([*from_bases, *from_methods]))


def _extract_cbv_spec(cls_node: ast.ClassDef) -> _DjangoViewSpec | None:
    bases = [_expr_tail_name(b) for b in cls_node.bases if _expr_tail_name(b)]
    methods = [
        s
        for s in cls_node.body
        if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    m_names = {m.name for m in methods}
    if any("ViewSet" in b or "ModelMixin" in b for b in bases):
        vs_actions = _resolve_viewset_base_actions(set(bases), m_names)
        for m_node in methods:
            vs_actions.extend(_extract_drf_action_decorator(m_node))
        return _DjangoViewSpec((), tuple(vs_actions), True)
    direct = _collect_cbv_direct_verbs(bases, m_names)
    is_api = any("APIView" in b for b in bases)
    if not direct and not is_api:
        return None
    return _DjangoViewSpec(tuple(direct or ["GET"]), (), is_api)


def _module_key_for_py(py_file: Path, scope_dir: Path) -> str:
    rel = py_file.relative_to(scope_dir).with_suffix("").as_posix()
    if rel.endswith("/__init__"):
        rel = rel.removesuffix("/__init__")
    return rel.replace("/", ".")


def _stmt_to_view_spec(stmt: ast.stmt) -> tuple[str, _DjangoViewSpec] | None:
    if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
        fbv = _extract_fbv_spec(stmt)
        return (stmt.name, fbv) if fbv is not None else None
    if isinstance(stmt, ast.ClassDef):
        cbv = _extract_cbv_spec(stmt)
        return (stmt.name, cbv) if cbv is not None else None
    return None


def _index_module_views(
    tree: ast.Module, mod_key: str, specs: dict[tuple[str, str], _DjangoViewSpec]
) -> None:
    for stmt in tree.body:
        pair = _stmt_to_view_spec(stmt)
        if pair is not None:
            specs[(mod_key, pair[0])] = pair[1]


def _index_django_views(
    py_files: list[Path], scope_dir: Path
) -> tuple[dict[tuple[str, str], _DjangoViewSpec], dict[str, ast.Module]]:
    specs: dict[tuple[str, str], _DjangoViewSpec] = {}
    trees: dict[str, ast.Module] = {}
    for py_file in py_files:
        try:
            src = py_file.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(src, filename=str(py_file))
        except SyntaxError:
            continue
        mod_key = _module_key_for_py(py_file, scope_dir)
        trees[mod_key] = tree
        _index_module_views(tree, mod_key, specs)
    return specs, trees


def _resolve_py_import_mod(
    curr_mod: str, raw_module: str | None, level: int, known_mods: set[str]
) -> str:
    if level > 0:
        pkg_parts = curr_mod.split(".")[:-1]
        base_parts = pkg_parts[: max(0, len(pkg_parts) - max(0, level - 1))]
        suffix = raw_module.split(".") if raw_module else []
        return ".".join([*base_parts, *suffix])
    cand = raw_module or ""
    if cand in known_mods:
        return cand
    return next((km for km in known_mods if km.endswith(f".{cand}")), cand)


def _record_from_import(
    stmt: ast.ImportFrom,
    mod_key: str,
    known_mods: set[str],
    aliases: dict[str, tuple[str, str | None]],
) -> None:
    base_mod = _resolve_py_import_mod(mod_key, stmt.module, stmt.level, known_mods)
    for alias in stmt.names:
        local = alias.asname or alias.name
        sub_mod = f"{base_mod}.{alias.name}" if base_mod else alias.name
        aliases[local] = (
            (sub_mod, None) if sub_mod in known_mods else (base_mod, alias.name)
        )


def _collect_urls_imports(
    tree: ast.Module, mod_key: str, known_mods: set[str]
) -> dict[str, tuple[str, str | None]]:
    aliases: dict[str, tuple[str, str | None]] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom):
            _record_from_import(stmt, mod_key, known_mods, aliases)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                aliases[local] = (
                    _resolve_py_import_mod(mod_key, alias.name, 0, known_mods),
                    None,
                )
    return aliases


def _resolve_symbol_ref(
    expr: ast.expr,
    mod_key: str,
    aliases: dict[str, tuple[str, str | None]],
) -> tuple[str, str] | None:
    if isinstance(expr, ast.Name):
        target = aliases.get(expr.id)
        return (target[0], target[1]) if target and target[1] else (mod_key, expr.id)
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        target = aliases.get(expr.value.id)
        return (target[0], expr.attr) if target else None
    return None


def _is_router_register_call(node: ast.AST) -> ast.Call | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "register"
        and isinstance(node.func.value, ast.Name)
        and len(node.args) >= 2
    ):
        return node
    return None


def _collect_drf_router_registrations(
    tree: ast.Module,
    mod_key: str,
    aliases: dict[str, tuple[str, str | None]],
) -> dict[str, list[tuple[str, tuple[str, str], int, int]]]:
    routers: dict[str, list[tuple[str, tuple[str, str], int, int]]] = {}
    for node in ast.walk(tree):
        call = _is_router_register_call(node)
        if call is None or not isinstance(call.func, ast.Attribute):
            continue
        r_var = call.func.value.id  # type: ignore[attr-defined]
        prefix = _ast_const_str(call.args[0])
        sym = _resolve_symbol_ref(call.args[1], mod_key, aliases)
        if prefix is not None and sym is not None:
            routers.setdefault(r_var, []).append(
                (prefix, sym, call.lineno, call.end_lineno or call.lineno)
            )
    return routers


def _unwrap_include_first_arg(call: ast.Call) -> ast.expr | None:
    if not call.args:
        return None
    arg0 = call.args[0]
    if isinstance(arg0, ast.Tuple | ast.List) and arg0.elts:
        return arg0.elts[0]
    return arg0


def _parse_include_urls_attr(
    arg0: ast.Attribute,
    aliases: dict[str, tuple[str, str | None]],
    known_mods: set[str],
) -> tuple[str, str] | None:
    if arg0.attr != "urls" or not isinstance(arg0.value, ast.Name):
        return None
    if arg0.value.id == "site" or "admin" in ast.unparse(arg0):
        return "ignore", ""
    target = aliases.get(arg0.value.id)
    if target and target[1] is None and target[0] in known_mods:
        return "module", target[0]
    return "router", arg0.value.id


def _parse_include_arg(
    call: ast.Call,
    aliases: dict[str, tuple[str, str | None]],
    known_mods: set[str],
    mod_key: str,
) -> tuple[str, str] | None:
    arg0 = _unwrap_include_first_arg(call)
    if arg0 is None:
        return None
    mod_str = _ast_const_str(arg0)
    if mod_str:
        return "module", _resolve_py_import_mod(mod_key, mod_str, 0, known_mods)
    if isinstance(arg0, ast.Attribute):
        return _parse_include_urls_attr(arg0, aliases, known_mods)
    return None


def _is_include_call(expr: ast.expr) -> ast.Call | None:
    if isinstance(expr, ast.Call) and _expr_tail_name(expr.func) == "include":
        return expr
    return None


def _is_url_path_call(node: ast.AST) -> ast.Call | None:
    if (
        isinstance(node, ast.Call)
        and len(node.args) >= 2
        and _expr_tail_name(node.func) in ("path", "re_path")
    ):
        return node
    return None


def _dict_mapped_verbs(expr: ast.expr) -> list[str] | None:
    if not isinstance(expr, ast.Dict):
        return None
    mapped = [
        k.value.upper()
        for k in expr.keys
        if isinstance(k, ast.Constant)
        and isinstance(k.value, str)
        and k.value.upper() in _HTTP_VERBS
    ]
    return mapped or None


def _extract_as_view_target(
    expr: ast.expr,
    mod_key: str,
    aliases: dict[str, tuple[str, str | None]],
) -> tuple[tuple[str, str] | None, list[str] | None]:
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "as_view"
    ):
        sym = _resolve_symbol_ref(expr.func.value, mod_key, aliases)
        mapped = _dict_mapped_verbs(expr.args[0]) if expr.args else None
        return sym, mapped
    return _resolve_symbol_ref(expr, mod_key, aliases), None


@dataclass(frozen=True)
class _DjangoUrlsContext:
    mod_to_file: dict[str, str]
    specs: dict[tuple[str, str], _DjangoViewSpec]
    known_mods: set[str]


def _extract_module_include_edges(
    tree: ast.Module, mod_key: str, known_mods: set[str]
) -> list[tuple[str, str, str]]:
    aliases = _collect_urls_imports(tree, mod_key, known_mods)
    edges: list[tuple[str, str, str]] = []
    for node in ast.walk(tree):
        call = _is_url_path_call(node)
        if call is None:
            continue
        raw_p = _ast_const_str(call.args[0])
        inc_call = _is_include_call(call.args[1])
        if raw_p is None or inc_call is None:
            continue
        parsed = _parse_include_arg(inc_call, aliases, known_mods, mod_key)
        if parsed and parsed[0] == "module" and parsed[1]:
            edges.append((parsed[1], mod_key, _normalize_django_subpath(raw_p)))
    return edges


def _merge_parent_prefixes(
    parents: list[tuple[str, str]], resolved: dict[str, list[str]]
) -> list[str]:
    joined = [
        join_url_paths(base_p, edge_p)
        for p_mod, edge_p in parents
        for base_p in resolved.get(p_mod, [""])
    ]
    return list(dict.fromkeys(joined))


def _propagate_django_prefixes(
    url_mods: list[str], incoming: dict[str, list[tuple[str, str]]]
) -> dict[str, list[str]]:
    resolved: dict[str, list[str]] = {m: [""] for m in url_mods if m not in incoming}
    for _ in range(4):
        for child_mod, parents in incoming.items():
            prefs = _merge_parent_prefixes(parents, resolved)
            if prefs:
                resolved[child_mod] = prefs
    return resolved


def _collect_url_module_edges(
    trees: dict[str, ast.Module], known_mods: set[str]
) -> dict[str, list[str]]:
    url_mods = [m for m in trees if m == "urls" or m.endswith(".urls")]
    incoming: dict[str, list[tuple[str, str]]] = {}
    for mod_key in url_mods:
        for child_m, parent_m, sub_p in _extract_module_include_edges(
            trees[mod_key], mod_key, known_mods
        ):
            incoming.setdefault(child_m, []).append((parent_m, sub_p))
    return _propagate_django_prefixes(url_mods, incoming)


def _emit_viewset_routes(
    base_prefix: str,
    reg_prefix: str,
    spec: _DjangoViewSpec,
    rel_file: str,
    span: tuple[int, int],
) -> list[RawRouteTuple]:
    root_p = join_url_paths(base_prefix, _normalize_django_subpath(reg_prefix))
    return [
        (verb, join_url_paths(root_p, sub_p), rel_file, span[0], span[1])
        for verb, sub_p in spec.viewset_actions
    ]


def _expand_router_registrations(
    regs: list[tuple[str, tuple[str, str], int, int]],
    eff_prefixes: list[str],
    sub_norm: str,
    rel_file: str,
    specs: dict[tuple[str, str], _DjangoViewSpec],
) -> list[RawRouteTuple]:
    out: list[RawRouteTuple] = []
    for r_pref, sym, l1, l2 in regs:
        spec = specs.get(sym)
        if spec is None:
            continue
        for b_pref in eff_prefixes:
            joined = join_url_paths(b_pref, sub_norm) if sub_norm else b_pref
            out.extend(_emit_viewset_routes(joined, r_pref, spec, rel_file, (l1, l2)))
    return out


@dataclass(frozen=True)
class _UrlModuleScan:
    mod_key: str
    eff_prefixes: list[str]
    aliases: dict[str, tuple[str, str | None]]
    routers: dict[str, list[tuple[str, tuple[str, str], int, int]]]
    ctx: _DjangoUrlsContext


def _emit_view_target_routes(
    target_expr: ast.expr,
    sub_norm: str,
    span: tuple[int, int],
    scan: _UrlModuleScan,
) -> list[RawRouteTuple]:
    if "admin.site" in ast.unparse(target_expr):
        return []
    sym, mapped_verbs = _extract_as_view_target(
        target_expr, scan.mod_key, scan.aliases
    )
    spec = scan.ctx.specs.get(sym) if sym is not None else None
    verbs = mapped_verbs or (
        list(spec.direct_verbs) if spec and spec.direct_verbs else ["GET"]
    )
    is_api = bool(mapped_verbs) or (spec.is_api if spec is not None else False)
    rel_file = scan.ctx.mod_to_file[scan.mod_key]
    out: list[RawRouteTuple] = []
    for b_pref in scan.eff_prefixes:
        full_p = join_url_paths(b_pref, sub_norm)
        if is_api or full_p.startswith(_API_PATH_PREFIXES):
            out.extend((v, full_p, rel_file, span[0], span[1]) for v in verbs)
    return out


def _emit_direct_url_call(call: ast.Call, scan: _UrlModuleScan) -> list[RawRouteTuple]:
    raw_sub = _ast_const_str(call.args[0])
    if raw_sub is None:
        return []
    sub_norm = _normalize_django_subpath(raw_sub)
    inc_call = _is_include_call(call.args[1])
    if inc_call is not None:
        parsed = _parse_include_arg(
            inc_call, scan.aliases, scan.ctx.known_mods, scan.mod_key
        )
        if parsed and parsed[0] == "router":
            return _expand_router_registrations(
                scan.routers.get(parsed[1], []),
                scan.eff_prefixes,
                sub_norm,
                scan.ctx.mod_to_file[scan.mod_key],
                scan.ctx.specs,
            )
        return []
    span = (call.lineno, call.end_lineno or call.lineno)
    return _emit_view_target_routes(call.args[1], sub_norm, span, scan)


def _urls_adds_router_directly(tree: ast.Module, router_var: str) -> bool:
    src = ast.unparse(tree)
    return f"{router_var}.urls" in src and f"include({router_var}.urls" not in src


def _extract_single_urls_module(
    tree: ast.Module, mod_key: str, eff_prefixes: list[str], ctx: _DjangoUrlsContext
) -> list[RawRouteTuple]:
    aliases = _collect_urls_imports(tree, mod_key, ctx.known_mods)
    routers = _collect_drf_router_registrations(tree, mod_key, aliases)
    scan = _UrlModuleScan(mod_key, eff_prefixes, aliases, routers, ctx)
    routes: list[RawRouteTuple] = []
    for node in ast.walk(tree):
        call = _is_url_path_call(node)
        if call is not None:
            routes.extend(_emit_direct_url_call(call, scan))
    for r_var, regs in routers.items():
        if _urls_adds_router_directly(tree, r_var):
            routes.extend(
                _expand_router_registrations(
                    regs, eff_prefixes, "", ctx.mod_to_file[mod_key], ctx.specs
                )
            )
    return routes


def extract_django_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    py_files = list(_iter_filtered_files([scope_dir], (".py",)))
    if not any(f.name.endswith("urls.py") for f in py_files):
        return []
    specs, trees = _index_django_views(py_files, scope_dir)
    mod_to_file = {
        _module_key_for_py(f, scope_dir): f.relative_to(repo_root).as_posix()
        for f in py_files
    }
    ctx = _DjangoUrlsContext(mod_to_file, specs, set(trees.keys()))
    mod_prefixes = _collect_url_module_edges(trees, ctx.known_mods)
    routes: list[RawRouteTuple] = []
    for mod_key, eff_prefixes in mod_prefixes.items():
        routes.extend(
            _extract_single_urls_module(trees[mod_key], mod_key, eff_prefixes, ctx)
        )
    return routes


# ============================================================================
# ⚡ Extractor Next.js App Router (route.ts) & SvelteKit (+server.ts)
# ============================================================================


def _normalize_fs_route_segment(seg: str) -> str | None:
    if (seg.startswith("(") and seg.endswith(")")) or seg.startswith("@"):
        return None
    if seg.startswith(("[[...", "[...")) and seg.endswith("]"):
        return f"{{{seg.strip('[]').lstrip('.')}:path}}"
    if seg.startswith("[[") and seg.endswith("]]"):
        return f"{{{seg[2:-2]}?}}"
    if seg.startswith("[") and seg.endswith("]"):
        return f"{{{seg[1:-1].split('=', 1)[0]}}}"
    return seg


def _fs_segments_to_url_path(segments: tuple[str, ...]) -> str:
    kept = [
        norm
        for seg in segments
        if (norm := _normalize_fs_route_segment(seg)) is not None
    ]
    return "/" + "/".join(kept) if kept else "/"


def _collect_direct_js_exports(
    cleaned: str, seen: set[str]
) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for pattern in (_JS_EXPORT_FN_RE, _JS_EXPORT_CONST_RE):
        for match in pattern.finditer(cleaned):
            raw_v = match.group(1)
            verb = "*" if raw_v == "fallback" else raw_v.upper()
            if verb not in seen:
                seen.add(verb)
                found.append((verb, cleaned[: match.start()].count("\n") + 1))
    return found


def _parse_brace_export_token(item: str) -> str:
    no_default = item.split("=", 1)[0].strip()
    if " as " in no_default:
        return no_default.split(" as ")[-1].strip()
    if ":" in no_default:
        return no_default.split(":", 1)[-1].strip()
    return no_default


def _extract_exported_js_verbs(cleaned: str) -> list[tuple[str, int]]:
    seen: set[str] = set()
    found = _collect_direct_js_exports(cleaned, seen)
    for match in _JS_EXPORT_BRACE_RE.finditer(cleaned):
        line_no = cleaned[: match.start()].count("\n") + 1
        for item in match.group(1).split(","):
            tok = _parse_brace_export_token(item)
            verb = "*" if tok == "fallback" else tok
            if (verb in _HTTP_VERBS or verb == "*") and verb not in seen:
                seen.add(verb)
                found.append((verb, line_no))
    return found


def _last_segment_index(parts: tuple[str, ...], target: str) -> int:
    for idx in range(len(parts) - 1, -1, -1):
        if parts[idx] == target:
            return idx
    return -1


def _nextjs_route_segments(rel_parts: tuple[str, ...]) -> tuple[str, ...] | None:
    if not rel_parts:
        return None
    app_idx = _last_segment_index(rel_parts[:-1], "app")
    if app_idx < 0:
        return None
    stem, ext = os.path.splitext(rel_parts[-1])
    if stem != "route" or ext not in (".ts", ".tsx", ".js", ".jsx"):
        return None
    return rel_parts[app_idx + 1 : -1]


def _sveltekit_route_segments(rel_parts: tuple[str, ...]) -> tuple[str, ...] | None:
    if not rel_parts or rel_parts[-1] not in ("+server.ts", "+server.js"):
        return None
    routes_idx = _last_segment_index(rel_parts[:-1], "routes")
    if routes_idx < 0:
        return None
    return rel_parts[routes_idx + 1 : -1]


def extract_fullstack_js_routes(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    scan_dirs = [
        d
        for d in (
            scope_dir / "app",
            scope_dir / "src" / "app",
            scope_dir / "src" / "routes",
            scope_dir / "routes",
        )
        if d.is_dir()
    ]
    routes: list[RawRouteTuple] = []
    for fpath in _iter_filtered_files(scan_dirs, (".ts", ".tsx", ".js", ".jsx")):
        rel_scope = fpath.relative_to(scope_dir).parts
        segs = _nextjs_route_segments(rel_scope) or _sveltekit_route_segments(rel_scope)
        if segs is None:
            continue
        url_path = _fs_segments_to_url_path(segs)
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        rel_file = fpath.relative_to(repo_root).as_posix()
        routes.extend(
            (verb, url_path, rel_file, ln, ln)
            for verb, ln in _extract_exported_js_verbs(cleaned)
        )
    return routes


# ============================================================================
# 🌐 Extractores Políglotas (.NET, Java Spring Boot, Go, Rust) — Hitos 38-40
# ============================================================================

_CS_CLASS_RE = re.compile(r"\bclass\s+([A-Za-z_]\w*)")
_CS_ROUTE_ATTR_RE = re.compile(r'\[\s*Route\s*\(\s*"([^"]*)"\s*\)\s*\]')
_CS_HTTP_ATTR_RE = re.compile(
    r'\[\s*Http(Get|Post|Put|Patch|Delete)\s*(?:\(\s*"([^"]*)"\s*\))?\s*\]'
    r'(?:\s*\[[^\]]*\])*\s*(?:public|private|internal|protected)?'
    r'(?:\s+(?:async|static|virtual|override|sealed))*\s+[\w<>?\[\],.\s]+\s+'
    r'([A-Za-z_]\w*)\s*\(',
    re.MULTILINE,
)
_CS_MINIMAL_GROUP_RE = re.compile(
    r'\b(\w+)\s*=\s*\w+\.MapGroup\s*\(\s*"([^"]*)"\s*\)'
)
_CS_MINIMAL_MAP_RE = re.compile(
    r'\b(\w+)\.Map(Get|Post|Put|Patch|Delete)\s*\(\s*"([^"]*)"'
)

_JAVA_CLASS_DECL_RE = re.compile(r"\bclass\s+[A-Z]\w*")
_JAVA_NAMED_PATH_RE = re.compile(r'\b(?:value|path)\s*=\s*(?:\{\s*)?"([^"]*)"')
_JAVA_POS_PATH_RE = re.compile(r'^\s*(?:\{\s*)?"([^"]*)"')
_JAVA_METHOD_HEAD_RE = re.compile(r"@(Get|Post|Put|Patch|Delete)Mapping\b")
_JAVA_REQ_HEAD_RE = re.compile(r"@RequestMapping\b")
_JAVA_REQ_VERB_RE = re.compile(r"RequestMethod\.(GET|POST|PUT|PATCH|DELETE)\b")

_GO_NET_HTTP_RE = re.compile(
    r'\b\w+\.Handle(?:Func)?\s*\(\s*"([^"]+)"',
)
_GO_GROUP_RE = re.compile(
    r'\b(\w+)\s*:?=\s*\w+\.(?:Group|Route)\s*\(\s*"([^"]*)"',
)
_GO_ROUTER_VERB_RE = re.compile(
    r'\b(\w+)\.(GET|POST|PUT|PATCH|DELETE|Get|Post|Put|Patch|Delete)\s*\(\s*"([^"]*)"'
)

_RUST_ACTIX_ATTR_RE = re.compile(
    r'#\[\s*(?:actix_web::)?(get|post|put|patch|delete)\s*\(\s*"([^"]*)"\s*\)\s*\]'
)
_RUST_AXUM_ROUTE_RE = re.compile(
    r'\.route\s*\(\s*"([^"]+)"\s*,\s*([^;\n]+)'
)
_RUST_AXUM_VERB_RE = re.compile(
    r'\b(?:routing::)?(get|post|put|patch|delete)\s*\('
)
_RUST_NEST_RE = re.compile(
    r'(?:\.nest|web::scope)\s*\(\s*"([^"]+)"'
)


def _line_of_offset(text: str, pos: int) -> int:
    return text[:pos].count("\n") + 1


def _resolve_cs_tokens(raw_path: str, ctrl_name: str, action_name: str) -> str:
    clean_ctrl = re.sub(r"Controller$", "", ctrl_name, flags=re.IGNORECASE)
    resolved = re.sub(
        r"\[controller\]", clean_ctrl.lower(), raw_path, flags=re.IGNORECASE
    )
    return re.sub(r"\[action\]", action_name.lower(), resolved, flags=re.IGNORECASE)


def _join_cs_action_path(prefix: str, sub: str) -> str:
    if sub.startswith("~/"):
        return join_url_paths("", sub[1:])
    if sub.startswith("/"):
        return join_url_paths("", sub)
    return join_url_paths(prefix, sub)


def _extract_dotnet_controller_routes(
    cleaned: str, rel_file: str
) -> list[RawRouteTuple]:
    cls_m = _CS_CLASS_RE.search(cleaned)
    ctrl_name = cls_m.group(1) if cls_m else ""
    prefix = ""
    if cls_m:
        head = cleaned[: cls_m.start()]
        r_matches = list(_CS_ROUTE_ATTR_RE.finditer(head))
        if r_matches:
            prefix = r_matches[-1].group(1)
    routes: list[RawRouteTuple] = []
    for match in _CS_HTTP_ATTR_RE.finditer(cleaned):
        verb = match.group(1).upper()
        sub = match.group(2) or ""
        action = match.group(3)
        full = _join_cs_action_path(prefix, sub)
        resolved = _resolve_cs_tokens(full, ctrl_name, action)
        ln = _line_of_offset(cleaned, match.start())
        routes.append((verb, resolved, rel_file, ln, ln))
    return routes


def _extract_dotnet_minimal_routes(
    cleaned: str, rel_file: str
) -> list[RawRouteTuple]:
    groups = {m.group(1): m.group(2) for m in _CS_MINIMAL_GROUP_RE.finditer(cleaned)}
    routes: list[RawRouteTuple] = []
    for match in _CS_MINIMAL_MAP_RE.finditer(cleaned):
        recv, verb, sub = match.group(1), match.group(2).upper(), match.group(3)
        full = join_url_paths(groups.get(recv, ""), sub)
        ln = _line_of_offset(cleaned, match.start())
        routes.append((verb, full, rel_file, ln, ln))
    return routes


def extract_dotnet_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for fpath in _iter_filtered_files([scope_dir], (".cs",)):
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        rel_file = fpath.relative_to(repo_root).as_posix()
        routes.extend(_extract_dotnet_controller_routes(cleaned, rel_file))
        routes.extend(_extract_dotnet_minimal_routes(cleaned, rel_file))
    return routes


def _read_optional_paren_body(text: str, start_idx: int) -> str:
    idx = start_idx
    while idx < len(text) and text[idx].isspace():
        idx += 1
    if idx >= len(text) or text[idx] != "(":
        return ""
    close_end = _find_matching_delim(text, idx, _PAREN_SCAN_RE, ("(", ")"))
    return text[idx + 1 : max(idx + 1, close_end - 1)]


def _extract_spring_mapping_path(paren_inner: str) -> str:
    named = _JAVA_NAMED_PATH_RE.search(paren_inner)
    if named is not None:
        return named.group(1)
    pos = _JAVA_POS_PATH_RE.match(paren_inner)
    return pos.group(1) if pos is not None else ""


def _find_java_class_offset(cleaned: str) -> int:
    cls_m = _JAVA_CLASS_DECL_RE.search(cleaned)
    return cls_m.start() if cls_m is not None else 0


def _extract_java_class_prefix(cleaned: str) -> str:
    cls_start = _find_java_class_offset(cleaned)
    if cls_start <= 0:
        return ""
    header = cleaned[:cls_start]
    req_m = _JAVA_REQ_HEAD_RE.search(header)
    if req_m is None:
        return ""
    inner = _read_optional_paren_body(header, req_m.end())
    return _extract_spring_mapping_path(inner)


def _extract_java_req_mapping_routes(
    cleaned: str, body_start: int, prefix: str, rel_file: str
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for m in _JAVA_REQ_HEAD_RE.finditer(cleaned, body_start):
        inner = _read_optional_paren_body(cleaned, m.end())
        verbs = list(dict.fromkeys(_JAVA_REQ_VERB_RE.findall(inner)))
        if not verbs:
            continue
        sub = _extract_spring_mapping_path(inner)
        full = join_url_paths(prefix, sub)
        ln = _line_of_offset(cleaned, m.start())
        routes.extend((v, full, rel_file, ln, ln) for v in verbs)
    return routes


def extract_java_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for fpath in _iter_filtered_files([scope_dir], (".java", ".kt")):
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        if "@RestController" not in cleaned and "@Controller" not in cleaned:
            continue
        rel_file = fpath.relative_to(repo_root).as_posix()
        prefix = _extract_java_class_prefix(cleaned)
        body_start = _find_java_class_offset(cleaned)
        for m in _JAVA_METHOD_HEAD_RE.finditer(cleaned):
            ln = _line_of_offset(cleaned, m.start())
            sub = _extract_spring_mapping_path(
                _read_optional_paren_body(cleaned, m.end())
            )
            full = join_url_paths(prefix, sub)
            routes.append((m.group(1).upper(), full, rel_file, ln, ln))
        routes.extend(
            _extract_java_req_mapping_routes(cleaned, body_start, prefix, rel_file)
        )
    return routes


def _parse_go_net_http_pattern(raw: str) -> tuple[str, str]:
    parts = raw.strip().split(None, 1)
    if len(parts) == 2 and parts[0].upper() in _HTTP_VERBS:
        return parts[0].upper(), join_url_paths("", parts[1])
    return "*", join_url_paths("", raw)


def _extract_go_file_routes(cleaned: str, rel_file: str) -> list[RawRouteTuple]:
    groups = {m.group(1): m.group(2) for m in _GO_GROUP_RE.finditer(cleaned)}
    routes: list[RawRouteTuple] = []
    for m in _GO_NET_HTTP_RE.finditer(cleaned):
        verb, path_val = _parse_go_net_http_pattern(m.group(1))
        ln = _line_of_offset(cleaned, m.start())
        routes.append((verb, path_val, rel_file, ln, ln))
    for m in _GO_ROUTER_VERB_RE.finditer(cleaned):
        recv, verb, sub = m.group(1), m.group(2).upper(), m.group(3)
        ln = _line_of_offset(cleaned, m.start())
        full = join_url_paths(groups.get(recv, ""), sub)
        routes.append((verb, full, rel_file, ln, ln))
    return routes


def extract_go_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for fpath in _iter_filtered_files([scope_dir], (".go",)):
        if fpath.name.endswith("_test.go"):
            continue
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        rel_file = fpath.relative_to(repo_root).as_posix()
        routes.extend(_extract_go_file_routes(cleaned, rel_file))
    return routes


def _collect_rust_nest_spans(cleaned: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for m in _RUST_NEST_RE.finditer(cleaned):
        open_p = cleaned.find("(", m.start())
        close_end = _find_matching_delim(cleaned, open_p, _PAREN_SCAN_RE, ("(", ")"))
        spans.append((open_p, close_end, m.group(1)))
    spans.sort(key=lambda item: (item[0], -item[1]))
    return spans


def _active_rust_prefix(pos: int, spans: list[tuple[int, int, str]]) -> str:
    acc = ""
    for start, end, pref in spans:
        if start <= pos < end:
            acc = join_url_paths(acc, pref)
    return acc


def _extract_rust_file_routes(cleaned: str, rel_file: str) -> list[RawRouteTuple]:
    spans = _collect_rust_nest_spans(cleaned)
    routes: list[RawRouteTuple] = []
    for m in _RUST_ACTIX_ATTR_RE.finditer(cleaned):
        ln = _line_of_offset(cleaned, m.start())
        full = join_url_paths(_active_rust_prefix(m.start(), spans), m.group(2))
        routes.append((m.group(1).upper(), full, rel_file, ln, ln))
    for m in _RUST_AXUM_ROUTE_RE.finditer(cleaned):
        ln = _line_of_offset(cleaned, m.start())
        verbs = [v.upper() for v in _RUST_AXUM_VERB_RE.findall(m.group(2))] or ["GET"]
        full = join_url_paths(_active_rust_prefix(m.start(), spans), m.group(1))
        routes.extend((v, full, rel_file, ln, ln) for v in verbs)
    return routes


def extract_rust_routes_from_scope(
    scope_dir: Path, repo_root: Path
) -> list[RawRouteTuple]:
    routes: list[RawRouteTuple] = []
    for fpath in _iter_filtered_files([scope_dir], (".rs",)):
        cleaned = _strip_js_comments_keep_lines(
            fpath.read_text(encoding="utf-8", errors="ignore")
        )
        rel_file = fpath.relative_to(repo_root).as_posix()
        routes.extend(_extract_rust_file_routes(cleaned, rel_file))
    return routes
