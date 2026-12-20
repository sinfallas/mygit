#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Normalizador determinista de Cobertura XML generado por kcov sobre suites BATS."""

from __future__ import annotations

import argparse
import importlib
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

_SCRIPT_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from _bash_lexer import (  # noqa: E402
    compute_kcov_sq_and_heredoc_continuations,
    is_heredoc_end,
    match_cmd_heredoc_start,
)
from _common import atomic_write_text  # noqa: E402

_STACKS: tuple[str, ...] = (
    "ai-evals",
    "bash-scripts",
    "dotnet",
    "fastapi",
    "flutter",
    "go",
    "java",
    "mobile-appium",
    "node-backend",
    "php",
    "python",
    "react-frontend",
    "rust",
    "vibe-rescue",
    "vue3",
)
_BS = "\\"
_ARRAY_START_RE = re.compile(
    r"^(?:local\s+-a\s+|declare\s+-a\s+)?[A-Za-z_][A-Za-z0-9_]*=\($"
)
_CMD_SUBST_RE = re.compile(
    r'^(?:(?:local|readonly|export)\s+)?[A-Za-z_][A-Za-z0-9_]*="?\$\('
)
_BLOCK_END_RE = re.compile(r"^(?:fi|done|esac|else|elif\b|\}|;;|\))(?:[\s;]|$|#)")
_CMD_CLOSE_RE = re.compile(r'^\)"?(?:\s*(?:#.*)?)$')
_COND_FRAC_RE = re.compile(r"\((\d+)/(\d+)\)")
_DOCTYPE_RE = re.compile(r"<!DOCTYPE\s+[^[\]<>]+>\s*", re.IGNORECASE)
_BASH_SHEBANG_RE = re.compile(
    rb"^#!\s*/(?:usr/bin/env(?:\s+-S)?\s+bash|bin/bash)(?:\s|$)"
)


@dataclass
class _LineEntry:
    hits: int
    branch: str | None
    condition: str | None


@dataclass
class _RepoIndex:
    repo: pathlib.Path
    tracked: set[str]
    sorted_tracked: list[str]
    uniq_base: dict[str, str]
    real_cache: dict[str, list[str]]
    sq_cache: dict[str, set[int]]


def _is_extensionless_bash_script(path: pathlib.Path) -> bool:
    if "." in path.name or path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as fh:
            head = fh.readline(128)
    except OSError:
        return False
    return bool(_BASH_SHEBANG_RE.match(head))


def _iter_dir_shell_files(repo: pathlib.Path, rel_dir: str) -> set[str]:
    pdir = repo if rel_dir == "." else repo / rel_dir
    if not pdir.is_dir():
        return set()
    found = {
        f.relative_to(repo).as_posix()
        for pattern in ("*.sh", "*.bash", "*.sh.example")
        for f in pdir.glob(pattern)
        if f.is_file()
    }
    found.update(
        f.relative_to(repo).as_posix()
        for f in pdir.iterdir()
        if _is_extensionless_bash_script(f)
    )
    return found


def _collect_tracked_shell_files(repo: pathlib.Path) -> set[str]:
    tracked = {
        rel_file
        for rel_file in ("instalar-hooks.sh", "mcp-server/example/verify-v2.sh")
        if (repo / rel_file).is_file()
    }
    for rel_dir in (".", "src", "bin", "scripts", ".agents/scripts", "bash-scripts"):
        tracked.update(_iter_dir_shell_files(repo, rel_dir))
    tracked.update(
        f"{stack}/limpieza.sh"
        for stack in _STACKS
        if (repo / stack / "limpieza.sh").is_file()
    )
    return tracked


def _build_repo_index(repo: pathlib.Path) -> _RepoIndex:
    tracked = _collect_tracked_shell_files(repo)
    by_base: dict[str, str] = {}
    base_cnt: dict[str, int] = {}
    for rel in sorted(tracked):
        base = pathlib.PurePosixPath(rel).name
        base_cnt[base] = base_cnt.get(base, 0) + 1
        by_base[base] = rel
    uniq_base = {b: r for b, r in by_base.items() if base_cnt.get(b) == 1}
    return _RepoIndex(
        repo=repo,
        tracked=tracked,
        sorted_tracked=sorted(tracked, key=len, reverse=True),
        uniq_base=uniq_base,
        real_cache={},
        sq_cache={},
    )


def _get_lines(idx: _RepoIndex, rel: str) -> list[str]:
    if rel not in idx.real_cache:
        idx.real_cache[rel] = (idx.repo / rel).read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    return idx.real_cache[rel]


_compute_sq_continuations = compute_kcov_sq_and_heredoc_continuations


def _sq_continuations(idx: _RepoIndex, rel: str) -> set[int]:
    if rel not in idx.sq_cache:
        idx.sq_cache[rel] = _compute_sq_continuations(_get_lines(idx, rel))
    return idx.sq_cache[rel]


def _match_tmp_path(fn: str, idx: _RepoIndex) -> str | None:
    norm = "/" + fn.lstrip("/")
    for cand in idx.sorted_tracked:
        if norm.endswith("/" + cand):
            return cand
    return idx.uniq_base.get(pathlib.PurePosixPath(norm).name)


def _match_direct_path(fn: str, idx: _RepoIndex) -> tuple[str | None, bool]:
    for prefix in ("/repo/", "repo/"):
        if fn.startswith(prefix) and fn[len(prefix) :] in idx.tracked:
            return fn[len(prefix) :], False
    if fn in idx.tracked:
        return fn, False
    if fn.startswith(("/tmp/", "tmp/")):
        return _match_tmp_path(fn, idx), True
    return None, False


def _validate_tmp_lines(
    idx: _RepoIndex, rel: str, line_elems: list[ET.Element]
) -> bool:
    real_lines = _get_lines(idx, rel)
    try:
        lnums = [int(le.attrib["number"]) for le in line_elems]
    except (KeyError, ValueError):
        return False
    if not lnums or max(lnums) > len(real_lines):
        return False
    for ln in lnums:
        txt = real_lines[ln - 1].strip()
        if not txt or txt.startswith("#"):
            return False
    return not (len(real_lines) >= 15 and (max(lnums) < 10 or len(lnums) < 5))


def _build_path_candidates(raw_fn: str, sources: list[str]) -> list[str]:
    norm_fn = raw_fn.replace("\\", "/").strip()
    cands = [norm_fn]
    if norm_fn and not norm_fn.startswith(("/", "repo/", "tmp/")):
        clean_fn = norm_fn.lstrip("./")
        cands.extend(
            f"{src.replace(chr(92), '/').rstrip('/')}/{clean_fn}" for src in sources
        )
    return cands


def _resolve_rel(
    idx: _RepoIndex, raw_fn: str, sources: list[str], line_elems: list[ET.Element]
) -> str | None:
    for fn in _build_path_candidates(raw_fn, sources):
        rel, from_tmp = _match_direct_path(fn, idx)
        if rel is None or rel not in idx.tracked:
            continue
        if from_tmp and not _validate_tmp_lines(idx, rel, line_elems):
            return None
        return rel
    return None


def _merge_condition(prev: str | None, nxt: str | None) -> str | None:
    if not nxt:
        return prev
    mn = _COND_FRAC_RE.search(nxt)
    mo = _COND_FRAC_RE.search(prev or "")
    if mn and mo:
        c_cov = max(int(mn.group(1)), int(mo.group(1)))
        c_tot = max(int(mn.group(2)), int(mo.group(2)))
        pct = int(round(c_cov * 100.0 / c_tot)) if c_tot else 100
        return f"{pct}% ({c_cov}/{c_tot})"
    return nxt if (mn or not prev) else prev


def _merge_line_element(
    file_lines: dict[int, _LineEntry], le: ET.Element
) -> None:
    ln = int(le.attrib["number"])
    hits = max(0, int(float(le.attrib.get("hits", "0"))))
    branch = le.attrib.get("branch")
    cond = le.attrib.get("condition-coverage")
    cur = file_lines.get(ln)
    if cur is None:
        file_lines[ln] = _LineEntry(hits, branch, cond)
        return
    cur.hits += hits
    if branch == "true":
        cur.branch = "true"
    cur.condition = _merge_condition(cur.condition, cond)


def _propagate_multiline_array(
    rl: list[str], fl: dict[int, _LineEntry], start: int
) -> int:
    end = start + 1
    while end < len(rl) and rl[end].strip() != ")":
        head = fl.get(start + 1)
        cur = fl.get(end + 1)
        if head and head.hits > 0 and cur and cur.hits == 0:
            cur.hits = head.hits
        end += 1
    return end + 1


def _next_same_block_entry(
    rl: list[str], fl: dict[int, _LineEntry], start: int
) -> _LineEntry | None:
    nxt = start
    while nxt < len(rl) and (not rl[nxt].strip() or rl[nxt].strip().startswith("#")):
        nxt += 1
    if nxt < len(rl) and not _BLOCK_END_RE.match(rl[nxt].strip()):
        return fl.get(nxt + 1)
    return None


def _propagate_multiline_cmd(
    rl: list[str], fl: dict[int, _LineEntry], start: int
) -> int:
    end = start + 1
    while end < len(rl) and rl[end].rstrip().endswith((_BS, "|")):
        end += 1
    head = fl.get(start + 1)
    tail = _next_same_block_entry(rl, fl, end + 1)
    if head and head.hits == 0 and tail and tail.hits > 0:
        head.hits = tail.hits
    return end + 1


def _find_heredoc_close(
    rl: list[str], start: int, marker: str, strip_tabs: bool
) -> int | None:
    for pos in range(start + 1, len(rl)):
        if is_heredoc_end(rl[pos], marker, strip_tabs):
            return pos
    return None


def _find_cmd_close_line(rl: list[str], eof_idx: int) -> int | None:
    pos = eof_idx + 1
    while pos < len(rl) and not rl[pos].strip():
        pos += 1
    if pos < len(rl) and _CMD_CLOSE_RE.match(rl[pos].strip()):
        return pos
    return None


def _reconcile_heredoc_pair(
    rl: list[str], fl: dict[int, _LineEntry], start: int, close_idx: int
) -> None:
    head = fl.get(start + 1)
    if not head or head.hits > 0:
        return
    close_entry = fl.get(close_idx + 1)
    source = (
        close_entry
        if close_entry is not None
        else _next_same_block_entry(rl, fl, close_idx + 1)
    )
    if source and source.hits > 0:
        head.hits = source.hits


def _collect_heredoc_cmd_pair(
    rl: list[str], pos: int, hd_pairs: list[tuple[int, int]]
) -> int:
    hd_info = match_cmd_heredoc_start(rl[pos])
    if hd_info is None:
        return pos + 1
    eof_idx = _find_heredoc_close(rl, pos, hd_info[0], hd_info[1])
    if eof_idx is None:
        return pos + 1
    close_idx = _find_cmd_close_line(rl, eof_idx)
    if close_idx is None:
        return eof_idx + 1
    hd_pairs.append((pos, close_idx))
    return close_idx + 1


def _step_reconcile_line(
    rl: list[str],
    fl: dict[int, _LineEntry],
    pos: int,
    hd_pairs: list[tuple[int, int]],
) -> int:
    stripped = rl[pos].strip()
    if _ARRAY_START_RE.match(stripped):
        return _propagate_multiline_array(rl, fl, pos)
    if _CMD_SUBST_RE.match(stripped):
        if rl[pos].rstrip().endswith((_BS, "|")):
            return _propagate_multiline_cmd(rl, fl, pos)
        return _collect_heredoc_cmd_pair(rl, pos, hd_pairs)
    return pos + 1


def _reconcile_multiline_hits(
    idx: _RepoIndex, merged: dict[str, dict[int, _LineEntry]]
) -> None:
    for rel, fl in merged.items():
        rl = _get_lines(idx, rel)
        hd_pairs: list[tuple[int, int]] = []
        pos = 0
        while pos < len(rl):
            pos = _step_reconcile_line(rl, fl, pos, hd_pairs)
        for start, close_idx in reversed(hd_pairs):
            _reconcile_heredoc_pair(rl, fl, start, close_idx)


def _calc_branches(lines_dict: dict[int, _LineEntry]) -> tuple[int, int]:
    covered, total = 0, 0
    for entry in lines_dict.values():
        if entry.condition:
            match = _COND_FRAC_RE.search(entry.condition)
            if match:
                covered += int(match.group(1))
                total += int(match.group(2))
    return covered, total


def _build_cobertura_xml(merged: dict[str, dict[int, _LineEntry]]) -> str:
    tot_v = sum(len(v) for v in merged.values())
    tot_c = sum(1 for v in merged.values() for e in v.values() if e.hits > 0)
    rate = (tot_c / tot_v) if tot_v else 1.0
    tot_bc = sum(_calc_branches(v)[0] for v in merged.values())
    tot_bt = sum(_calc_branches(v)[1] for v in merged.values())
    br_rate = (tot_bc / tot_bt) if tot_bt else 1.0
    cov_el = ET.Element(
        "coverage",
        {
            "line-rate": f"{rate:.4f}",
            "branch-rate": f"{br_rate:.4f}",
            "lines-covered": str(tot_c),
            "lines-valid": str(tot_v),
            "branches-covered": str(tot_bc),
            "branches-valid": str(tot_bt),
            "complexity": "1.0",
            "version": "1.9",
            "timestamp": "0",
        },
    )
    srcs_el = ET.SubElement(cov_el, "sources")
    ET.SubElement(srcs_el, "source").text = "/repo/"
    pkgs_el = ET.SubElement(cov_el, "packages")
    pkg_el = ET.SubElement(
        pkgs_el,
        "package",
        {
            "name": "bats",
            "line-rate": f"{rate:.4f}",
            "branch-rate": f"{br_rate:.4f}",
            "complexity": "1.0",
        },
    )
    clss_el = ET.SubElement(pkg_el, "classes")
    for idx_num, rel in enumerate(sorted(merged)):
        _append_class_el(clss_el, idx_num, rel, merged[rel])
    ET.indent(cov_el, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        cov_el, encoding="unicode"
    ) + "\n"


def _append_class_el(
    clss_el: ET.Element,
    idx_num: int,
    rel: str,
    ld: dict[int, _LineEntry],
) -> None:
    if not ld:
        return
    fv = len(ld)
    fc = sum(1 for e in ld.values() if e.hits > 0)
    fbc, fbt = _calc_branches(ld)
    fbr = (fbc / fbt) if fbt else 1.0
    ce = ET.SubElement(
        clss_el,
        "class",
        {
            "name": re.sub(r"[^a-zA-Z0-9_]", "_", rel) + f"__{idx_num}",
            "filename": rel,
            "branch-rate": f"{fbr:.4f}",
            "complexity": "1.0",
            "line-rate": f"{(fc / fv) if fv else 1.0:.4f}",
        },
    )
    le_root = ET.SubElement(ce, "lines")
    for ln in sorted(ld):
        entry = ld[ln]
        attrs = {"number": str(ln), "hits": str(entry.hits)}
        if entry.branch is not None:
            attrs["branch"] = entry.branch
        if entry.condition is not None:
            attrs["condition-coverage"] = entry.condition
        ET.SubElement(le_root, "line", attrs)


def _parse_xml_safely(raw_xml: str) -> ET.Element:
    """Parsea XML de Cobertura rechazando declaraciones XXE/ENTITY (SEC-04)."""
    if "<!ENTITY" in raw_xml.upper():
        raise ValueError("Declaración XML <!ENTITY prohibida (protección XXE SEC-04).")
    sanitized = _DOCTYPE_RE.sub("", raw_xml)
    if "<!DOCTYPE" in sanitized.upper():
        raise ValueError(
            "Declaración XML <!DOCTYPE con subconjunto interno prohibida (SEC-04)."
        )
    try:
        defused_et: Any = importlib.import_module("defusedxml.ElementTree")
        parsed: ET.Element = defused_et.fromstring(sanitized)
        return parsed
    except ImportError:
        return ET.fromstring(sanitized)


def _ingest_cobertura_file(
    xml_path: pathlib.Path,
    idx: _RepoIndex,
    merged: dict[str, dict[int, _LineEntry]],
) -> None:
    raw = xml_path.read_text(encoding="utf-8")
    root = _parse_xml_safely(raw)
    srcs = [
        node.text.strip()
        for node in root.findall("./sources/source")
        if node.text and node.text.strip()
    ]
    for ce in root.iter("class"):
        les = ce.findall("./lines/line")
        rel = _resolve_rel(idx, ce.attrib.get("filename", ""), srcs, les)
        if rel is None:
            continue
        fl = merged.setdefault(rel, {})
        skip = _sq_continuations(idx, rel)
        for le in les:
            ln = int(le.attrib["number"])
            hits = int(float(le.attrib.get("hits", "0")))
            if ln not in skip or hits > 0:
                _merge_line_element(fl, le)


def normalize_kcov_reports(
    repo: pathlib.Path, kcov_dir: pathlib.Path, output_xml: pathlib.Path
) -> int:
    """Consolida reportes kcov cobertura.xml en un archivo normalizado."""
    xmls = sorted(
        p for p in kcov_dir.rglob("cobertura.xml") if not p.parent.is_symlink()
    )
    if not xmls:
        return 1
    merged_xmls = [p for p in xmls if p.parent.name == "kcov-merged"]
    target_xmls = merged_xmls if merged_xmls else xmls
    idx = _build_repo_index(repo)
    merged: dict[str, dict[int, _LineEntry]] = {}
    for xp in target_xmls:
        _ingest_cobertura_file(xp, idx, merged)
    _reconcile_multiline_hits(idx, merged)
    atomic_write_text(output_xml, _build_cobertura_xml(merged), mode=0o600)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normaliza cobertura.xml generado por kcov para BATS."
    )
    parser.add_argument("--repo", default="/repo", help="Raíz del repositorio.")
    parser.add_argument(
        "--kcov-dir", default="/tmp/kcov-bash", help="Directorio de salida kcov."
    )
    parser.add_argument(
        "--output", default="/cov-out/bash.xml", help="Archivo XML de salida."
    )
    args = parser.parse_args(argv)
    return normalize_kcov_reports(
        pathlib.Path(args.repo),
        pathlib.Path(args.kcov_dir),
        pathlib.Path(args.output),
    )


if __name__ == "__main__":
    raise SystemExit(main())
