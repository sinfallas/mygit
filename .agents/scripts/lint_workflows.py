#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Validador estático de workflows GitHub Actions, composite actions y sub-Makefiles."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import CANONICAL_IGNORED_DIRS  # noqa: E402

_DOL = "$"
_SQ = "'"
_DQ = '"'

_SECRET_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"
    r"|(?:npm|ghp|gho|ghu|ghs)_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{20,}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|xox[baprs]-[A-Za-z0-9_-]{12,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|(?:password|passwd|secret|api_key|token)\s*[=:]\s*"
    + f"[{_SQ}{_DQ}]?[A-Za-z0-9_/-]{{16,}}[{_SQ}{_DQ}]?",
    re.I,
)
_IGNORE_SECRET_RE = re.compile(
    re.escape(_DOL + "{{")
    + r"|"
    + re.escape(_DOL + "{")
    + r"|placeholder|example|dummy|TU_TOKEN|changeme",
    re.I,
)
_USES_RE = re.compile(r"^\s*(?:-\s+)?uses\s*:\s*([^\s#]+)")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_CI_ESCAPE_RE = re.compile(re.escape(_DOL + _DOL) + r"[({][A-Za-z_]")
_MAKE_PWD_RE = re.compile(re.escape(_DOL) + r"(?:\(PWD\)|\{PWD\})")
_UNTRUSTED_GHA_RE = re.compile(
    re.escape(_DOL + "{{")
    + r"\s*(?:github\.head_ref|github\.event\."
    + r"(?:pull_request|issue|comment|discussion|commits|head_commit|pages|review)"
    + r"\.[A-Za-z0-9_.\[\]]{1,80})\s*\}\}"
)
_RUN_KEY_RE = re.compile(r"^(\s*(?:-\s+)?)run\s*:(.*)$")
_BLOCK_SCALAR_RE = re.compile(r"^[|>][+-]?\d*$")
_PR_HEAD_REF_RE = re.compile(r"github\.(?:event\.pull_request\.head|head_ref)\b")
_PERSIST_CREDS_FALSE_RE = re.compile(
    r"persist-credentials\s*:\s*false\b", re.IGNORECASE
)
_IGNORED_MAKE_DIRS = CANONICAL_IGNORED_DIRS | {"tests", "test", "__tests__"}


class _UniqueKeySafeLoader(yaml.SafeLoader):  # type: ignore[misc]
    pass


def _construct_unique_mapping(
    loader: Any, node: Any, deep: bool = False
) -> dict[Any, Any]:
    seen: set[tuple[type[Any], Any]] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        token = (type(key), key)
        if token in seen:
            raise yaml.constructor.ConstructorError(
                "mapping",
                node.start_mark,
                f"clave duplicada {key!r}",
                key_node.start_mark,
            )
        seen.add(token)
    result: dict[Any, Any] = yaml.SafeLoader.construct_mapping(loader, node, deep=deep)
    return result


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _iter_active_lines(
    lines: list[str], ignore_marker: str
) -> list[tuple[int, str]]:
    if any(ignore_marker in line for line in lines[:5]):
        return []
    active: list[tuple[int, str]] = []
    prev = ""
    for line_no, line in enumerate(lines, 1):
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            prev = line
            continue
        if ignore_marker not in line and ignore_marker not in prev:
            active.append((line_no, line))
        prev = line
    return active


def _check_uses(src_path: Path, src_txt: str, errors: list[str]) -> None:
    active = _iter_active_lines(src_txt.splitlines(), "sec-ci-action-ref-ok")
    for line_no, line in active:
        match = _USES_RE.match(line)
        if not match:
            continue
        target = match.group(1).strip(_DQ + _SQ)
        if target.startswith(("./", "../", "docker://")):
            continue
        at_idx = target.rfind("@")
        ref = target[at_idx + 1 :] if at_idx > 0 else ""
        if not _SHA40_RE.match(ref):
            errors.append(
                f"{src_path}:{line_no}: [SEC-CI-ACTION-REF] uses: {target!r} "
                "debe fijarse con SHA de 40 caracteres"
            )


def _leading_spaces(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_exempt_line(line: str, prev: str, marker: str) -> bool:
    stripped = line.lstrip()
    return (
        not stripped
        or stripped.startswith("#")
        or marker in line
        or marker in prev
    )


def _record_run_inject_error(
    src_path: Path, line_ctx: tuple[int, str, str], target: str, errors: list[str]
) -> None:
    line_no, line, prev = line_ctx
    if not _is_exempt_line(line, prev, "sec-ci-inject-ok") and _UNTRUSTED_GHA_RE.search(
        target
    ):
        errors.append(
            f"{src_path}:{line_no}: [SEC-CI-INJECT-01] template-injection "
            "en bloque run:; pase la expresión por env:"
        )


def _check_run_template_injection(
    src_path: Path, lines: list[str], errors: list[str]
) -> None:
    if any("sec-ci-inject-ok" in ln for ln in lines[:5]):
        return
    in_run, run_indent, prev = False, -1, ""
    for line_no, line in enumerate(lines, 1):
        if in_run and line.strip() and _leading_spaces(line) <= run_indent:
            in_run = False
        if in_run:
            _record_run_inject_error(src_path, (line_no, line, prev), line, errors)
        else:
            in_run, run_indent = _inspect_single_run_line(
                src_path, (line_no, line, prev), errors
            )
        prev = line


def _inspect_single_run_line(
    src_path: Path,
    line_ctx: tuple[int, str, str],
    errors: list[str],
) -> tuple[bool, int]:
    _, line, _ = line_ctx
    match = _RUN_KEY_RE.match(line)
    if not match:
        return False, -1
    after = match.group(2).strip()
    if _BLOCK_SCALAR_RE.match(after):
        return True, len(match.group(1))
    _record_run_inject_error(src_path, line_ctx, after, errors)
    return False, -1


def _effective_key_indent(line: str) -> tuple[int, int, str, bool]:
    item_indent = _leading_spaces(line)
    sliced = line[item_indent:]
    is_dash = sliced.startswith("- ")
    rest = sliced[2:].lstrip(" ") if is_dash else sliced
    key_indent = item_indent + (len(sliced) - len(rest)) if is_dash else item_indent
    return item_indent, key_indent, rest, is_dash


def _find_step_start(lines: list[str], uses_idx: int, key_indent: int) -> int:
    start = uses_idx
    for idx in range(uses_idx - 1, -1, -1):
        stripped = lines[idx].strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _leading_spaces(lines[idx]) < key_indent:
            return idx if stripped.startswith("- ") else start
        start = idx
    return start


def _find_step_end(lines: list[str], uses_idx: int, key_indent: int) -> int:
    end = uses_idx
    for idx in range(uses_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _leading_spaces(lines[idx]) < key_indent:
            break
        end = idx
    return end


def _collect_step_with_lines(lines: list[str], uses_idx: int) -> list[str]:
    _, key_indent, _, is_dash = _effective_key_indent(lines[uses_idx])
    start = uses_idx if is_dash else _find_step_start(lines, uses_idx, key_indent)
    end = _find_step_end(lines, uses_idx, key_indent)
    collected: list[str] = []
    with_indent = -1
    for cur in lines[start : end + 1]:
        stripped = cur.strip()
        if not stripped or stripped.startswith("#"):
            continue
        with_indent = _accumulate_with_line(
            cur, stripped, (key_indent, with_indent), collected
        )
    return collected


def _accumulate_with_line(
    cur: str,
    stripped: str,
    indents: tuple[int, int],
    collected: list[str],
) -> int:
    key_indent, with_indent = indents
    item_indent, cur_key_indent, rest, _ = _effective_key_indent(cur)
    if with_indent >= 0 and item_indent > with_indent:
        collected.append(stripped)
        return with_indent
    if cur_key_indent == key_indent and rest.startswith("with:"):
        return cur_key_indent
    return -1


def _is_checkout_step(line: str) -> bool:
    match = _USES_RE.match(line)
    if not match:
        return False
    target = match.group(1).strip(_DQ + _SQ).lower()
    return target.startswith("actions/checkout")


def _check_checkout_zizmor(
    src_path: Path, lines: list[str], errors: list[str]
) -> None:
    has_pr_target = any(
        "pull_request_target" in ln and not ln.lstrip().startswith("#") for ln in lines
    )
    skip_pr = any("sec-ci-pr-target-ok" in ln for ln in lines[:5])
    skip_arti = any("sec-ci-artipacked-ok" in ln for ln in lines[:5])
    for idx, line in enumerate(lines):
        if not _is_checkout_step(line):
            continue
        prev = lines[idx - 1] if idx > 0 else ""
        with_lines = _collect_step_with_lines(lines, idx)
        _check_checkout_step_rules(
            src_path,
            (idx + 1, line, prev),
            (has_pr_target, skip_pr, skip_arti),
            with_lines,
            errors,
        )


def _check_checkout_step_rules(
    src_path: Path,
    line_ctx: tuple[int, str, str],
    flags: tuple[bool, bool, bool],
    with_lines: list[str],
    errors: list[str],
) -> None:
    line_no, line, prev = line_ctx
    has_pr_target, skip_pr, skip_arti = flags
    unsafe_ref = any(
        wl.startswith("ref:") and _PR_HEAD_REF_RE.search(wl) for wl in with_lines
    )
    pr_exempt = (
        skip_pr
        or _is_exempt_line(line, prev, "sec-ci-pr-target-ok")
        or any("sec-ci-pr-target-ok" in wl.lower() for wl in with_lines)
    )
    if has_pr_target and not pr_exempt and unsafe_ref:
        errors.append(
            f"{src_path}:{line_no}: [SEC-CI-PR-TARGET-01] pull_request_target "
            "con checkout inseguro de github.event.pull_request.head.*"
        )
    has_persist_false = any(_PERSIST_CREDS_FALSE_RE.search(wl) for wl in with_lines)
    arti_exempt = skip_arti or _is_exempt_line(line, prev, "sec-ci-artipacked-ok")
    if not arti_exempt and not has_persist_false:
        errors.append(
            f"{src_path}:{line_no}: [SEC-CI-ARTIPACKED-01] actions/checkout "
            "sin with.persist-credentials: false"
        )


def _check_zizmor_security(src_path: Path, src_txt: str, errors: list[str]) -> None:
    lines = src_txt.splitlines()
    _check_run_template_injection(src_path, lines, errors)
    _check_checkout_zizmor(src_path, lines, errors)


def _check_ci_escape(src_path: Path, src_txt: str, errors: list[str]) -> None:
    for line_no, line in _iter_active_lines(src_txt.splitlines(), "qa-ci-escape-ok"):
        if _CI_ESCAPE_RE.search(line):
            errors.append(
                f"{src_path}:{line_no}: [QA-CI-ESCAPE-01] escape Makefile/Compose "
                f"en GitHub Actions; use {_DOL}(...) o {_DOL}{{...}}"
            )


def _check_plaintext_secrets(src_path: Path, src_txt: str, errors: list[str]) -> None:
    for line_no, line in enumerate(src_txt.splitlines(), 1):
        for match in _SECRET_RE.finditer(line):
            token = match.group(0)
            if not _IGNORE_SECRET_RE.search(token):
                errors.append(f"{src_path}:{line_no}: posible secreto en texto plano")
                break


def _load_yaml_doc(path: Path, txt: str, errors: list[str]) -> dict[str, Any] | None:
    try:
        doc = yaml.load(txt, Loader=_UniqueKeySafeLoader)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{path}: {exc}")
        return None
    if not isinstance(doc, dict):
        errors.append(f"{path}: raíz YAML inválida")
        return None
    return doc


def _has_valid_job_timeout(job_cfg: Any) -> bool:
    if isinstance(job_cfg, dict) and job_cfg.get("uses"):
        return True
    timeout = job_cfg.get("timeout-minutes") if isinstance(job_cfg, dict) else None
    return isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0


def _validate_workflow_jobs(
    wf_path: Path, doc: dict[str, Any], errors: list[str]
) -> None:
    if not doc.get("permissions"):
        errors.append(f"{wf_path}: falta permissions:")
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{wf_path}: falta jobs:")
        return
    for job_name, job_cfg in jobs.items():
        if not _has_valid_job_timeout(job_cfg):
            errors.append(f"{wf_path}: job {job_name!r} sin timeout-minutes > 0")


def _validate_workflows(root: Path, errors: list[str]) -> int:
    wf_dir = root / ".github" / "workflows"
    files = (
        sorted([*wf_dir.glob("*.yml"), *wf_dir.glob("*.yaml")])
        if wf_dir.is_dir()
        else []
    )
    if not files:
        errors.append("No se encontraron workflows en .github/workflows/")
        return 0
    for wf in files:
        rel = wf.relative_to(root)
        txt = wf.read_text(encoding="utf-8")
        doc = _load_yaml_doc(rel, txt, errors)
        if doc is not None:
            _validate_workflow_jobs(rel, doc, errors)
        _check_plaintext_secrets(rel, txt, errors)
        _check_uses(rel, txt, errors)
        _check_ci_escape(rel, txt, errors)
        _check_zizmor_security(rel, txt, errors)
    return len(files)


def _validate_actions(root: Path, errors: list[str]) -> int:
    act_dir = root / ".github" / "actions"
    files = (
        sorted([*act_dir.glob("*/action.yml"), *act_dir.glob("*/action.yaml")])
        if act_dir.is_dir()
        else []
    )
    for af in files:
        rel = af.relative_to(root)
        txt = af.read_text(encoding="utf-8")
        doc = _load_yaml_doc(rel, txt, errors)
        if doc is not None:
            runs_cfg = doc.get("runs")
            if not isinstance(runs_cfg, dict) or runs_cfg.get("using") != "composite":
                errors.append(f"{rel}: falta runs.using == composite")
        _check_plaintext_secrets(rel, txt, errors)
        _check_uses(rel, txt, errors)
        _check_ci_escape(rel, txt, errors)
        _check_zizmor_security(rel, txt, errors)
    return len(files)


def _validate_sub_makefiles(root: Path, errors: list[str]) -> None:
    sub_makefiles = sorted(
        path
        for pat in ("Makefile", "Makefile.example")
        for path in root.rglob(pat)
        if len(path.relative_to(root).parts) >= 2
        and not any(part in _IGNORED_MAKE_DIRS for part in path.relative_to(root).parts)
    )
    for mf in sub_makefiles:
        rel = mf.relative_to(root)
        lines = mf.read_text(encoding="utf-8").splitlines()
        for line_no, line in _iter_active_lines(lines, "qa-make-curdir-ok"):
            if _MAKE_PWD_RE.search(line.replace(_DOL + _DOL, "__DBL__")):
                errors.append(
                    f"{rel}:{line_no}: [QA-MAKE-CURDIR-01] sub-Makefile usa "
                    f"{_DOL}(PWD)/{_DOL}{{PWD}}; use {_DOL}(CURDIR)"
                )


def lint_workflows_workspace(root: Path) -> tuple[int, list[str], int, int]:
    """Ejecuta las validaciones de workflows, actions y sub-Makefiles."""
    errors: list[str] = []
    wf_count = _validate_workflows(root, errors)
    act_count = _validate_actions(root, errors)
    _validate_sub_makefiles(root, errors)
    return (1 if errors else 0), errors, wf_count, act_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lint estático de workflows QA 11X.")
    parser.add_argument("--workspace", default=".", help="Raíz del repositorio.")
    args = parser.parse_args(argv)
    ws = Path(args.workspace).resolve()
    rc, errors, wf_count, act_count = lint_workflows_workspace(ws)
    for err in errors:
        print(f"❌ [lint-workflows] {err}", file=sys.stderr)
    if rc == 0:
        print(
            f"✅ [lint-workflows] {wf_count} workflows y {act_count} actions "
            "validados sin hallazgos"
        )
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
