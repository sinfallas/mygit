#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""verify_zero_orphan_vue_components.py — Invariante de Cero Componentes UI Huérfanos.

Audita que cada componente o vista UI (.vue, .tsx, .jsx, .svelte, *.component.ts,
incluyendo Next.js App Router y SvelteKit) posea su suite .unit/.spec/.test dedicada
o esté directamente testeado en una suite unitaria activa.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import CANONICAL_IGNORED_DIRS  # noqa: E402

_UNIT_SUFFIXES = (
    ".unit.ts",
    ".unit.tsx",
    ".unit.js",
    ".unit.jsx",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".test.vue",
    ".test.svelte",
    ".spec.svelte",
)
_UI_EXTENSIONS = frozenset({".vue", ".tsx", ".jsx", ".svelte"})
_CODE_EXTENSIONS = frozenset({".ts", ".tsx", ".js", ".jsx", ".vue", ".svelte"})
_COMPOUND_TEST_EXTS = frozenset({".unit", ".spec", ".test"})
_NON_COMPONENT_FILES = frozenset(
    {
        "main.tsx",
        "main.jsx",
        "index.tsx",
        "index.jsx",
        "vite-env.d.ts",
        "_app.tsx",
        "_app.jsx",
        "_document.tsx",
        "_document.jsx",
        "layout.tsx",
        "layout.jsx",
        "loading.tsx",
        "loading.jsx",
        "error.tsx",
        "error.jsx",
        "global-error.tsx",
        "global-error.jsx",
        "not-found.tsx",
        "not-found.jsx",
        "template.tsx",
        "template.jsx",
        "default.tsx",
        "default.jsx",
        "route.tsx",
        "route.jsx",
        "opengraph-image.tsx",
        "icon.tsx",
        "apple-icon.tsx",
        "+layout.svelte",
        "+error.svelte",
        "app.vue",
        "error.vue",
    }
)
_ROUTE_PAGE_BASENAMES = frozenset({"page.tsx", "page.jsx", "+page.svelte"})
_NUXT_CONFIG_FILES = ("nuxt.config.ts", "nuxt.config.js", "nuxt.config.mjs")
_FRAMEWORK_UI_CONFIGS = (
    "angular.json",
    "svelte.config.js",
    "svelte.config.ts",
    "svelte.config.mjs",
    "next.config.js",
    "next.config.ts",
    "next.config.mjs",
    *_NUXT_CONFIG_FILES,
)
_SRC_UI_SUBDIRS = ("components", "views", "pages", "routes", "lib", "app")
_HOOK_FILE_RE = re.compile(r"^use[A-Z].*\.(?:tsx|jsx)$")
_JS_COMMENT_OR_STR_RE = re.compile(
    r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"
    r"|(/\*[\s\S]*?\*/|//[^\n]*|<!--[\s\S]*?-->)"
)


_IGNORED_DIRS = CANONICAL_IGNORED_DIRS


def _iter_files(directories: list[Path]) -> Iterator[Path]:
    for directory in directories:
        for root, dirnames, files in os.walk(directory):
            dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
            for fname in sorted(files):
                yield Path(root) / fname


def _strip_compound_suffix(path_or_name: str) -> str:
    """Extrae el stem removiendo sufijos compuestos (.unit/.spec/.test + ext)."""
    stem, ext = os.path.splitext(path_or_name)
    if ext not in _CODE_EXTENSIONS:
        return stem
    inner_stem, inner_ext = os.path.splitext(stem)
    if inner_ext in _COMPOUND_TEST_EXTS:
        return inner_stem
    return stem


def _is_excluded_ui_filename(filename: str) -> bool:
    if filename.endswith((".d.ts", *_UNIT_SUFFIXES)):
        return True
    return filename in _NON_COMPONENT_FILES or bool(_HOOK_FILE_RE.match(filename))


def _is_ui_component(filename: str) -> bool:
    if _is_excluded_ui_filename(filename):
        return False
    if filename.endswith(".component.ts"):
        return True
    _, ext = os.path.splitext(filename)
    return ext in _UI_EXTENSIONS


def _is_nuxt_layout_vue(path: Path) -> bool:
    return path.suffix == ".vue" and "layouts" in path.parent.parts


def _scan_frontend_files(frontend_dirs: list[Path]) -> tuple[list[str], set[str]]:
    ui_files: list[str] = []
    unit_files_set: set[str] = set()
    for path in _iter_files(frontend_dirs):
        if _is_ui_component(path.name) and not _is_nuxt_layout_vue(path):
            ui_files.append(str(path))
        if path.name.endswith(_UNIT_SUFFIXES):
            unit_files_set.add(str(path))
    return ui_files, unit_files_set


def _scan_test_dir_files(test_dirs: list[Path]) -> set[str]:
    unit_files_set: set[str] = set()
    for path in _iter_files(test_dirs):
        if path.name.endswith(_UNIT_SUFFIXES):
            unit_files_set.add(str(path))
    return unit_files_set


def _has_ui_framework_config(base: Path) -> bool:
    return any((base / cfg).is_file() for cfg in _FRAMEWORK_UI_CONFIGS)


def _dir_has_ui_markup(directory: Path) -> bool:
    return directory.is_dir() and any(
        p.suffix in _UI_EXTENSIONS for p in _iter_files([directory])
    )


def _has_nuxt_config(base: Path) -> bool:
    return any((base / cfg).is_file() for cfg in _NUXT_CONFIG_FILES)


def _append_nuxt_root_dirs(base: Path, target: list[Path]) -> None:
    if not _has_nuxt_config(base):
        return
    for sub in ("pages", "components"):
        cand = base / sub
        if cand.is_dir() and cand not in target:
            target.append(cand)


def _resolve_stack_ui_dirs(stack_dir: Path) -> list[Path]:
    found: list[Path] = []
    if (stack_dir / "src").exists():
        found.append(stack_dir / "src")
    if (stack_dir / "package.json").is_file() and _dir_has_ui_markup(stack_dir / "app"):
        found.append(stack_dir / "app")
    _append_nuxt_root_dirs(stack_dir, found)
    return found


def _collect_stack_roots(repo_root: Path) -> list[tuple[Path, Path | None]]:
    roots: list[tuple[Path, Path | None]] = []
    for stack_name in ("vue3", "react-frontend", "frontend"):
        stack_dir = repo_root / stack_name
        for ui_dir in _resolve_stack_ui_dirs(stack_dir):
            roots.append((ui_dir, stack_dir))
    return roots


def _should_include_root_src(repo_root: Path, root_src: Path) -> bool:
    if not root_src.exists():
        return False
    has_ui_sub = any((root_src / d).exists() for d in _SRC_UI_SUBDIRS)
    if not has_ui_sub and not _has_ui_framework_config(repo_root):
        return False
    return (repo_root / "package.json").is_file() or any(
        (root_src / d).exists() for d in ("components", "views", "pages", "routes")
    )


def _collect_frontend_roots(repo_root: Path) -> list[tuple[Path, Path | None]]:
    roots = _collect_stack_roots(repo_root)
    if roots:
        return roots
    root_src = repo_root / "src"
    if _should_include_root_src(repo_root, root_src):
        roots.append((root_src, None))
    root_app = repo_root / "app"
    if (repo_root / "package.json").is_file() and _dir_has_ui_markup(root_app):
        roots.append((root_app, None))
    nuxt_dirs: list[Path] = []
    _append_nuxt_root_dirs(repo_root, nuxt_dirs)
    for nd in nuxt_dirs:
        roots.append((nd, None))
    return roots


def _collect_shared_test_dirs(repo_root: Path, root_scope: Path | None) -> list[Path]:
    base = root_scope if root_scope is not None else repo_root
    return [base / tname for tname in ("tests", "test") if (base / tname).exists()]


def _collect_ui_and_unit_groups(
    repo_root: Path,
) -> tuple[list[tuple[list[str], list[str]]], list[str], list[str]]:
    groups: list[tuple[list[str], list[str]]] = []
    all_ui: set[str] = set()
    all_units: set[str] = set()
    for src_dir, stack_scope in _collect_frontend_roots(repo_root):
        ui_files, unit_set = _scan_frontend_files([src_dir])
        test_dirs = _collect_shared_test_dirs(repo_root, stack_scope)
        if stack_scope is not None:
            for tname in ("tests", "test"):
                root_t = repo_root / tname
                if root_t.exists():
                    test_dirs.append(root_t)
        unit_set.update(_scan_test_dir_files(test_dirs))
        groups.append((sorted(ui_files), sorted(unit_set)))
        all_ui.update(ui_files)
        all_units.update(unit_set)
    return groups, sorted(all_ui), sorted(all_units)


def _candidate_unit_names(name: str) -> set[str]:
    camel_name = name[0].lower() + name[1:] if name else name
    candidates: set[str] = set()
    for sfx in _UNIT_SUFFIXES:
        candidates.add(f"{name}{sfx}")
        candidates.add(f"{camel_name}{sfx}")
    return candidates


def _clean_route_segment(seg: str) -> str:
    if seg.startswith("(") and seg.endswith(")"):
        return ""
    cleaned = seg.strip("[]").lstrip(".")
    return cleaned.split("=", 1)[0]


def _collect_route_page_segments(uf: str) -> list[str]:
    segs: list[str] = []
    for seg in reversed(Path(uf).parent.parts):
        if seg in ("app", "routes", "src", "frontend"):
            break
        cleaned = _clean_route_segment(seg)
        if cleaned:
            segs.append(cleaned)
    segs.reverse()
    return segs


def _extract_route_page_segment(uf: str) -> str:
    segs = _collect_route_page_segments(uf)
    if not segs:
        return "index"
    if Path(uf).parent.name.startswith("[") and len(segs) >= 2:
        return f"{segs[-2]}-{segs[-1]}"
    return segs[-1]


def _has_colocated_stem_unit(uf_dir: str, stems: tuple[str, ...]) -> bool:
    sub_dirs = (uf_dir, os.path.join(uf_dir, "__tests__"))
    return any(
        os.path.exists(os.path.join(d, f"{stem}{sfx}"))
        for d in sub_dirs
        for stem in stems
        for sfx in _UNIT_SUFFIXES
    )


def _route_page_global_candidates(seg: str) -> set[str]:
    pascal = "".join(part.capitalize() for part in re.split(r"[-_]", seg) if part)
    stems = (f"{seg}.page", f"{seg}-page", f"{seg}Page", f"{pascal}Page")
    return {f"{stem}{sfx}" for stem in stems for sfx in _UNIT_SUFFIXES}


def _has_direct_unit(uf: str, name: str, unit_basenames: set[str]) -> bool:
    base = os.path.basename(uf)
    if base in _ROUTE_PAGE_BASENAMES:
        seg = _extract_route_page_segment(uf)
        if _has_colocated_stem_unit(os.path.dirname(uf), ("page", "+page", seg)):
            return True
        return bool(_route_page_global_candidates(seg) & unit_basenames)
    uf_stem = _strip_compound_suffix(uf)
    if _has_colocated_stem_unit(os.path.dirname(uf), (os.path.basename(uf_stem),)):
        return True
    return bool(_candidate_unit_names(name) & unit_basenames)


def _strip_js_comments(content: str) -> str:
    """Elimina comentarios JS/TS/HTML preservando literales de cadena."""
    return _JS_COMMENT_OR_STR_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else " ",
        content,
    )


def _derive_symbol_variants(name: str) -> tuple[str, ...]:
    if not name.endswith(".component"):
        return (name,)
    raw = name.removesuffix(".component")
    pascal = "".join(part.capitalize() for part in re.split(r"[-_.]", raw) if part)
    return (name, f"{pascal}Component") if pascal else (name,)


def _resolve_route_import_prefix(uf: str) -> str:
    parts = Path(uf).parent.parts
    if not parts:
        return "app"
    trailing: list[str] = []
    for part in reversed(parts):
        trailing.append(re.escape(part))
        if not part.startswith(("[", "(", "@")):
            break
    trailing.reverse()
    return "/".join(trailing)


def _build_route_page_patterns(uf: str) -> tuple[re.Pattern[str], ...]:
    route_prefix = _resolve_route_import_prefix(uf)
    page_stem = re.escape(os.path.splitext(os.path.basename(uf))[0])
    route_import_re = re.compile(
        rf"['\"][^'\"]*{route_prefix}/{page_stem}(?:\.[a-zA-Z0-9]+)?['\"]"
    )
    return (route_import_re,)


def _build_usage_patterns(
    uf: str, base: str, name: str
) -> tuple[re.Pattern[str], ...]:
    if base in _ROUTE_PAGE_BASENAMES:
        return _build_route_page_patterns(uf)
    esc_base = re.escape(base)
    sym_alts = "|".join(re.escape(sym) for sym in _derive_symbol_variants(name))
    import_path_re = re.compile(
        rf"\bimport(?:\s+(?!type\b)[^;\n]*?\bfrom\s+|\s*\(\s*|\s+)"
        rf"['\"][^'\"]*(?<=[\"'/])(?:{esc_base}|{re.escape(name)}(?:\.[a-zA-Z0-9]+)?)['\"]"
    )
    import_spec_re = re.compile(
        rf"\bimport\s+(?!type\b)"
        rf"(?:(?:{sym_alts})\b|\{{[^}}]*\b(?:{sym_alts})\b[^}}]*\}})"
        rf"(?:\s*,\s*(?:\{{[^}}]*\}}|\*\s+as\s+\w+))?\s+\bfrom\s+['\"][^'\"]+['\"]"
    )
    jsx_tag_re = re.compile(rf"(?<![\w$])<(?:{sym_alts})(?:[\s/>.]|$)")
    mount_call_re = re.compile(
        rf"\b(?:mount|shallowMount|render|createElement|h|createComponent)"
        rf"\s*(?:<[^>]+>)?\s*\(\s*<?\s*(?:{sym_alts})\b"
    )
    return (import_path_re, import_spec_re, jsx_tag_re, mount_call_re)


def _read_unit_safe(unit_f: str) -> str | None:
    try:
        return Path(unit_f).read_text(encoding="utf-8")
    except OSError:
        return None


def _matches_any_pattern(cleaned: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(pat.search(cleaned) for pat in patterns)


def _is_referenced_in_units(
    uf: str,
    base: str,
    name: str,
    unit_files: list[str],
    cleaned_cache: dict[str, str],
) -> bool:
    patterns = _build_usage_patterns(uf, base, name)
    for unit_f in unit_files:
        cleaned = cleaned_cache.get(unit_f)
        if cleaned is None:
            raw = _read_unit_safe(unit_f)
            if raw is None:
                continue
            cleaned = _strip_js_comments(raw)
            cleaned_cache[unit_f] = cleaned
        if _matches_any_pattern(cleaned, patterns):
            return True
    return False


def _find_orphan_components(
    repo_root: Path,
    ui_files: list[str],
    unit_files: list[str],
    cleaned_cache: dict[str, str] | None = None,
) -> list[str]:
    cache = cleaned_cache if cleaned_cache is not None else {}
    unit_basenames = {os.path.basename(u) for u in unit_files}
    orphans: list[str] = []
    for uf in ui_files:
        base = os.path.basename(uf)
        name = _strip_compound_suffix(base)
        if _has_direct_unit(uf, name, unit_basenames) or _is_referenced_in_units(
            uf, base, name, unit_files, cache
        ):
            continue
        orphans.append(os.path.relpath(uf, repo_root))
    return orphans


def _report_orphans(orphans: list[str], ui_count: int, unit_count: int) -> int:
    print(
        f"❌ Se detectaron {len(orphans)} componente(s) UI huérfano(s) "
        f"sin pruebas unitarias ({ui_count} componentes / {unit_count} suites):"
    )
    for orphan in orphans:
        print(f"   - {orphan}")
    print(
        "Directiva Incumplida: Invariante de Cero Componentes UI Huérfanos "
        "(.agents/rules/mandatory_qa_pyramid_and_doc_sync.md)"
    )
    return 1


_FLUTTER_WIDGET_RE = re.compile(
    r"\bclass\s+([A-Z][A-Za-z0-9_]*)\s+extends\s+(?:Stateless|Stateful)Widget\b"
)


def _scan_flutter_widget_files(lib_dir: Path) -> list[tuple[Path, str]]:
    widgets: list[tuple[Path, str]] = []
    for dart_f in _iter_files([lib_dir]):
        if dart_f.suffix != ".dart" or dart_f.name == "main.dart":
            continue
        match = _FLUTTER_WIDGET_RE.search(_read_unit_safe(str(dart_f)) or "")
        if match:
            widgets.append((dart_f, match.group(1)))
    return widgets


def _collect_flutter_widgets_and_tests(
    repo_root: Path,
) -> tuple[list[tuple[Path, str]], list[str]]:
    lib_dir = repo_root / "lib"
    if not ((repo_root / "pubspec.yaml").is_file() and lib_dir.is_dir()):
        return [], []
    widgets = _scan_flutter_widget_files(lib_dir)
    test_dir = repo_root / "test"
    tests = (
        [str(p) for p in _iter_files([test_dir]) if p.name.endswith("_test.dart")]
        if test_dir.is_dir()
        else []
    )
    return widgets, tests


def _is_flutter_widget_tested(
    widget_file: Path, class_name: str, test_contents: list[str]
) -> bool:
    stem = widget_file.stem
    return any(class_name in body or stem in body for body in test_contents)


def _validate_flutter_widgets_if_present(repo_root: Path) -> int | None:
    widgets, test_files = _collect_flutter_widgets_and_tests(repo_root)
    if not widgets:
        return None
    test_contents = [_read_unit_safe(tf) or "" for tf in test_files]
    orphans = [
        os.path.relpath(str(wf), repo_root)
        for wf, cls in widgets
        if not _is_flutter_widget_tested(wf, cls, test_contents)
    ]
    if orphans:
        return _report_orphans(orphans, len(widgets), len(test_files))
    print(
        f"✔ [UI Orphans] {len(widgets)} widgets Flutter / "
        f"{len(test_files)} suites unitarias (0 huérfanos)."
    )
    return 0


def _handle_no_js_frontend(repo_root: Path, exit_skipped_code: int) -> int:
    flutter_rc = _validate_flutter_widgets_if_present(repo_root)
    if flutter_rc is not None:
        return flutter_rc
    print("⚠️ SKIPPED [UI Orphans]: Sin directorio frontend activo.")
    return exit_skipped_code


def main(target_root: Path | None = None, exit_skipped_code: int = 0) -> int:
    repo_root = target_root or Path(__file__).resolve().parent.parent.parent
    if not _collect_frontend_roots(repo_root):
        return _handle_no_js_frontend(repo_root, exit_skipped_code)

    groups, ui_files, unit_files = _collect_ui_and_unit_groups(repo_root)
    if not ui_files:
        print(
            "⚠️ SKIPPED [UI Orphans]: 0 componentes UI (.vue / .tsx / .jsx) detectados."
        )
        return exit_skipped_code

    cleaned_cache: dict[str, str] = {}
    orphans: list[str] = []
    for group_ui, group_units in groups:
        orphans.extend(
            _find_orphan_components(
                repo_root, group_ui, group_units, cleaned_cache=cleaned_cache
            )
        )
    if orphans:
        return _report_orphans(orphans, len(ui_files), len(unit_files))

    print(
        f"✔ [UI Orphans] {len(ui_files)} componentes / "
        f"{len(unit_files)} suites unitarias (0 huérfanos)."
    )
    return 0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audita el invariante de cero componentes UI huérfanos."
    )
    parser.add_argument("target_root", nargs="?", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--exit-skipped-code", type=int, default=0)
    return parser.parse_args(argv)


def cli_main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    target = args.workspace if args.workspace is not None else args.target_root
    return main(
        target_root=target,
        exit_skipped_code=args.exit_skipped_code,
    )


if __name__ == "__main__":
    sys.exit(cli_main())
