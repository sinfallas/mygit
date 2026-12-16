#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""find_test_polluter.py — Bisección O(log N) de tests contaminantes (Docker)."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

RunBatchFn = Callable[[list[str]], int]

_SEC_PATH_PREFIX = "[SEC-PATH-01]"
_FORBIDDEN_TOKENS: tuple[str, ...] = ("\x00", "\r", "\n")


@dataclass(frozen=True)
class PolluterResult:
    """Resultado estructurado de búsqueda de test contaminante."""

    status: str  # FOUND | CLEAN | PREEXISTING | NO_TESTS | ERROR
    artifact: str
    polluter: str | None
    tests_scanned: int
    runs_executed: int
    mode: str
    message: str


def validate_confined_relative_path(root: Path, raw_rel: str, label: str) -> Path:
    """Valida que raw_rel sea relativa y permanezca confinada dentro de root."""
    cleaned = raw_rel.strip().replace("\\", "/")
    if not cleaned or any(tok in cleaned for tok in _FORBIDDEN_TOKENS):
        raise ValueError(
            f"{_SEC_PATH_PREFIX} '{label}' vacío o con caracteres de control."
        )
    candidate = Path(cleaned)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(
            f"{_SEC_PATH_PREFIX} '{label}' rechaza ruta absoluta o '..'."
        )
    resolved_root = root.resolve()
    resolved_target = (resolved_root / candidate).resolve()
    if resolved_target == resolved_root or not resolved_target.is_relative_to(
        resolved_root
    ):
        raise ValueError(
            f"{_SEC_PATH_PREFIX} '{label}' escapa fuera de '{resolved_root}'."
        )
    return resolved_target


def discover_test_files(root: Path, pattern: str) -> list[str]:
    """Descubre archivos de prueba ordenados de forma determinista bajo root."""
    cleaned = pattern.strip().removeprefix("./")
    if not cleaned or ".." in Path(cleaned).parts:
        raise ValueError(f"{_SEC_PATH_PREFIX} patrón '--glob' inválido: '{pattern}'.")
    resolved_root = root.resolve()
    matches = sorted(
        p.relative_to(resolved_root).as_posix()
        for p in resolved_root.glob(cleaned)
        if p.is_file() and p.resolve().is_relative_to(resolved_root)
    )
    return matches


def build_batch_command(cmd_template: str, test_files: list[str]) -> list[str]:
    """Construye argv seguro (shell=False) expandiendo el marcador {tests}."""
    tokens = shlex.split(cmd_template)
    if not tokens:
        raise ValueError("El parámetro '--cmd-template' no puede estar vacío.")
    argv: list[str] = []
    replaced = False
    for tok in tokens:
        if tok == "{tests}":
            argv.extend(test_files)
            replaced = True
        else:
            argv.append(tok)
    if not replaced:
        argv.extend(test_files)
    return argv


def _artifact_exists(artifact_path: Path) -> bool:
    return artifact_path.exists() or artifact_path.is_symlink()


def _remove_artifact(artifact_path: Path) -> None:
    if artifact_path.is_dir() and not artifact_path.is_symlink():
        shutil.rmtree(artifact_path)
    elif _artifact_exists(artifact_path):
        artifact_path.unlink()


def _make_subprocess_runner(root: Path, cmd_template: str) -> RunBatchFn:
    def _run(batch: list[str]) -> int:
        argv = build_batch_command(cmd_template, batch)
        completed = subprocess.run(
            argv,
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            check=False,
        )
        return int(completed.returncode)

    return _run


def _probe_batch(
    batch: list[str],
    artifact_path: Path,
    runner: RunBatchFn,
    *,
    clean_between_runs: bool,
) -> bool:
    runner(batch)
    detected = _artifact_exists(artifact_path)
    if detected and clean_between_runs:
        _remove_artifact(artifact_path)
    return detected


def _bisect_binary(
    candidates: list[str],
    artifact_path: Path,
    runner: RunBatchFn,
    *,
    clean_between_runs: bool,
) -> tuple[str | None, int]:
    runs = 1
    if not _probe_batch(
        candidates, artifact_path, runner, clean_between_runs=clean_between_runs
    ):
        return None, runs
    low, high = 0, len(candidates)
    while high - low > 1:
        mid = (low + high) // 2
        runs += 1
        left = candidates[low:mid]
        if _probe_batch(
            left, artifact_path, runner, clean_between_runs=clean_between_runs
        ):
            high = mid
        else:
            low = mid
    return candidates[low], runs


def _scan_linear(
    candidates: list[str],
    artifact_path: Path,
    runner: RunBatchFn,
    *,
    clean_between_runs: bool,
) -> tuple[str | None, int]:
    runs = 0
    for test_file in candidates:
        runs += 1
        if _probe_batch(
            [test_file], artifact_path, runner, clean_between_runs=clean_between_runs
        ):
            return test_file, runs
    return None, runs


def _precheck_polluter_inputs(
    artifact_rel: str,
    artifact_path: Path,
    test_files: list[str],
    mode: str,
) -> PolluterResult | None:
    if not test_files:
        return PolluterResult(
            "NO_TESTS", artifact_rel, None, 0, 0, mode, "Sin archivos de prueba."
        )
    if _artifact_exists(artifact_path):
        return PolluterResult(
            "PREEXISTING",
            artifact_rel,
            None,
            len(test_files),
            0,
            mode,
            f"El artefacto '{artifact_rel}' ya existe antes de ejecutar pruebas.",
        )
    return None


def find_polluter(
    root: Path,
    artifact_rel: str,
    test_files: list[str],
    runner: RunBatchFn,
    *,
    linear: bool = False,
    clean_between_runs: bool = False,
) -> PolluterResult:
    """Aísla qué archivo de prueba genera artifact_rel dentro de root."""
    mode = "linear" if linear else "binary"
    artifact_path = validate_confined_relative_path(root, artifact_rel, "artifact")
    early = _precheck_polluter_inputs(artifact_rel, artifact_path, test_files, mode)
    if early is not None:
        return early
    search_fn = _scan_linear if linear else _bisect_binary
    polluter, runs = search_fn(
        test_files, artifact_path, runner, clean_between_runs=clean_between_runs
    )
    if polluter is not None:
        return PolluterResult(
            "FOUND",
            artifact_rel,
            polluter,
            len(test_files),
            runs,
            mode,
            f"Contaminante aislado: {polluter} ({runs} ejecuciones, modo {mode}).",
        )
    return PolluterResult(
        "CLEAN",
        artifact_rel,
        None,
        len(test_files),
        runs,
        mode,
        f"Sin contaminantes tras {len(test_files)} archivos ({runs} ejecuciones).",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bisección O(log N) de tests contaminantes (QA-11X Rule Zero)."
    )
    parser.add_argument("--root", default=".", help="Raíz del workspace.")
    parser.add_argument(
        "--artifact", required=True, help="Ruta relativa del archivo/dir no deseado."
    )
    parser.add_argument(
        "--glob", required=True, help="Patrón glob de archivos de prueba."
    )
    parser.add_argument(
        "--cmd-template",
        default="pytest -q {tests}",
        help="Plantilla de comando con {tests} (shell=False).",
    )
    parser.add_argument(
        "--linear", action="store_true", help="Usa escaneo lineal en lugar de binario."
    )
    parser.add_argument(
        "--clean-between-runs",
        action="store_true",
        help="Elimina el artefacto detectado entre iteraciones dentro del contenedor.",
    )
    parser.add_argument("--json", action="store_true", help="Emite salida JSON.")
    return parser


def _emit_result(result: PolluterResult, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(asdict(result), ensure_ascii=False))
        return
    print(f"[{result.status}] {result.message}")


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI determinista para ejecución dentro de Docker."""
    args = _build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    try:
        test_files = discover_test_files(root, args.glob)
        runner = _make_subprocess_runner(root, args.cmd_template)
        result = find_polluter(
            root,
            args.artifact,
            test_files,
            runner,
            linear=args.linear,
            clean_between_runs=args.clean_between_runs,
        )
    except ValueError as exc:
        err = PolluterResult("ERROR", args.artifact, None, 0, 0, "error", str(exc))
        _emit_result(err, as_json=args.json)
        return 2
    _emit_result(result, as_json=args.json)
    return 0 if result.status == "CLEAN" else 1


if __name__ == "__main__":
    raise SystemExit(main())
