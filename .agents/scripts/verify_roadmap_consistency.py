#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""verify_roadmap_consistency.py — Validador ROADMAP.md y ACTIVE_TASK.md.

Audita de forma bidireccional y determinista:
1. Coherencia interna en ROADMAP.md:
   - Que cada hito listado en la tabla de resumen superior coincida exactamente
     en estado (Completado vs Pendiente vs En Progreso) y porcentaje con las
     tareas marcadas ([x] vs [ ]) en las secciones detalladas correspondientes.
   - Que un hito con 100% de tareas completadas NO figure como Pendiente / 0%.
   - Que un hito sin tareas completadas NO figure como Completado / 100%.
   - Que el encabezado de sección (## ✅ vs ## ⏳ vs ## 🚧) coincida con el estado.
2. Coherencia operativa en .agents/ACTIVE_TASK.md:
   - Que el archivo exista y declare un estado formal
     (CERTIFIED_CLEAN / legacy COMPLETED vs IN_PROGRESS).
   - Que si está marcado como CERTIFIED_CLEAN (o legacy COMPLETED (100%)),
     no contenga casillas pendientes '- [ ]'.
   - Que si está IN_PROGRESS, tenga tareas o fases declaradas.

Ejecución determinista estática en < 1 segundo (sin dependencias externas).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from _common import atomic_write_text  # noqa: E402

_ROW_PATTERN = re.compile(
    r"\|\s*\*{0,2}(?:Hito|Milestone)\s+([0-9]+(?:\.[0-9]+)?)\*{0,2}"
    r"\s*\|([^|]+)\|([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|",
    re.IGNORECASE,
)
_SECTION_HEADER_PATTERN = re.compile(
    r"^##\s+([✅⏳🚧]?)\s*(?:Hito|Milestone)\s+"
    r"([0-9]+(?:\.[0-9]+)?)\s*[:—\-]\s*(.*)$",
    re.MULTILINE | re.IGNORECASE,
)


def parse_roadmap_table(content: str) -> list[dict[str, Any]]:
    """Extrae las filas de la tabla de resumen de hitos en ROADMAP.md."""
    hitos: list[dict[str, Any]] = []
    for line in content.splitlines():
        line_clean = line.strip()
        if not line_clean.startswith("|"):
            continue
        match = _ROW_PATTERN.search(line_clean)
        if not match:
            continue
        hito_num = match.group(1).strip()
        estado = match.group(4).strip()
        progreso_str = (
            match.group(5).strip().replace("`", "").replace("%", "").strip()
        )
        try:
            progreso_num = int(float(progreso_str))
        except ValueError:
            progreso_num = -1
        estado_low = estado.lower()
        is_completed = (
            "completado" in estado_low
            or "completed" in estado_low
            or "✅" in estado
        )
        is_pending = (
            "pendiente" in estado_low or "pending" in estado_low or "⏳" in estado
        )
        is_in_progress = (
            "progreso" in estado_low
            or "progress" in estado_low
            or "curso" in estado_low
            or "🚧" in estado
        )
        hitos.append(
            {
                "hito_num": hito_num,
                "nombre": match.group(2).strip(),
                "spec": match.group(3).strip(),
                "estado_raw": estado,
                "is_completed": is_completed,
                "is_pending": is_pending,
                "is_in_progress": is_in_progress,
                "progreso_pct": progreso_num,
                "line": line_clean,
            }
        )
    return hitos


def _flush_roadmap_section(
    sections: dict[str, dict[str, Any]],
    current_hito: str | None,
    current_header_icon: str,
    current_title: str,
    current_lines: list[str],
) -> None:
    if current_hito is not None:
        sections[current_hito] = _analyze_section_tasks(
            current_hito, current_header_icon, current_title, current_lines
        )


def parse_roadmap_sections(content: str) -> dict[str, dict[str, Any]]:
    """Extrae las secciones de hitos y cuenta sus casillas [x] y [ ]."""
    sections: dict[str, dict[str, Any]] = {}
    current_hito: str | None = None
    current_header_icon = ""
    current_title = ""
    current_lines: list[str] = []

    for line in content.splitlines():
        stripped = line.strip()
        header_match = _SECTION_HEADER_PATTERN.match(stripped)
        if header_match:
            _flush_roadmap_section(
                sections,
                current_hito,
                current_header_icon,
                current_title,
                current_lines,
            )
            current_header_icon = header_match.group(1).strip()
            current_hito = header_match.group(2).strip()
            current_title = header_match.group(3).strip()
            current_lines = []
        elif current_hito is not None:
            if stripped.startswith("## ") and not stripped.startswith("## ---"):
                _flush_roadmap_section(
                    sections,
                    current_hito,
                    current_header_icon,
                    current_title,
                    current_lines,
                )
                current_hito = None
                current_lines = []
            else:
                current_lines.append(line)

    _flush_roadmap_section(
        sections, current_hito, current_header_icon, current_title, current_lines
    )
    return sections


def _analyze_section_tasks(
    hito_num: str, header_icon: str, title: str, lines: list[str]
) -> dict[str, Any]:
    """Cuenta casillas de verificación dentro del cuerpo de una sección de hito."""
    total_tasks = 0
    completed_tasks = 0

    for line in lines:
        stripped = line.strip()
        if re.match(r"^-\s*\[x\]", stripped, re.IGNORECASE):
            total_tasks += 1
            completed_tasks += 1
        elif re.match(r"^-\s*\[\s*\]", stripped):
            total_tasks += 1

    pct = int((completed_tasks / total_tasks) * 100) if total_tasks > 0 else 0
    return {
        "hito_num": hito_num,
        "header_icon": header_icon,
        "title": title,
        "total_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "calculated_pct": pct,
        "is_all_completed": total_tasks > 0 and completed_tasks == total_tasks,
        "is_all_pending": total_tasks > 0 and completed_tasks == 0,
        "is_partial": total_tasks > 0 and 0 < completed_tasks < total_tasks,
    }


def _check_all_completed_hito(
    num: str,
    t_hito: dict[str, Any],
    sec: dict[str, Any],
    *,
    require_living: bool = False,
) -> list[str]:
    if require_living:
        return [
            f"[ROADMAP-GRADUATE-01] Hito/Milestone {num} está al 100% en ROADMAP.md; "
            "gradúe el resumen en CHANGELOG.md (## [Unreleased]) y retírelo con "
            f"--graduate {num} --apply."
        ]
    errors: list[str] = []
    done = sec["completed_tasks"]
    total = sec["total_tasks"]
    if not t_hito["is_completed"] or t_hito["progreso_pct"] != 100:
        errors.append(
            f"Inconsistencia en Hito {num}: La tabla de resumen indica "
            f"'{t_hito['estado_raw']} | {t_hito['progreso_pct']}%', pero todas "
            f"sus tareas ({done}/{total}) están completadas [x]. "
            "Debe actualizarse la tabla a '✅ Completado | 100%'."
        )
    if sec["header_icon"] not in ("✅", ""):
        errors.append(
            f"Inconsistencia en Hito {num}: El encabezado de sección tiene "
            f"icono '{sec['header_icon']}', pero todas las tareas están "
            f"completadas. Debe llevar '## ✅ Hito {num}:'."
        )
    return errors


def _check_all_pending_hito(
    num: str, t_hito: dict[str, Any], sec: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    total = sec["total_tasks"]
    if not t_hito["is_pending"] or t_hito["progreso_pct"] != 0:
        errors.append(
            f"Inconsistencia en Hito {num}: La tabla de resumen indica "
            f"'{t_hito['estado_raw']} | {t_hito['progreso_pct']}%', pero tiene "
            f"0 tareas completadas [x] de {total}. "
            "Debe actualizarse la tabla a '⏳ Pendiente | 0%'."
        )
    if sec["header_icon"] not in ("⏳", ""):
        errors.append(
            f"Inconsistencia en Hito {num}: El encabezado de sección tiene "
            f"icono '{sec['header_icon']}', pero ninguna tarea está completada. "
            f"Debe llevar '## ⏳ Hito {num}:'."
        )
    return errors


def _check_partial_hito(
    num: str, t_hito: dict[str, Any], sec: dict[str, Any]
) -> list[str]:
    done = sec["completed_tasks"]
    total = sec["total_tasks"]
    pct = sec["calculated_pct"]
    errors: list[str] = []
    if t_hito["is_completed"] or t_hito["progreso_pct"] == 100:
        errors.append(
            f"Inconsistencia en Hito {num}: La tabla de resumen marca "
            f"'Completado' o 100%, pero solo tiene {done}/{total} tareas completadas "
            f"({pct}%). Debe figurar '🚧 En Progreso'."
        )
    if t_hito["is_pending"] or t_hito["progreso_pct"] == 0:
        errors.append(
            f"Inconsistencia en Hito {num}: La tabla de resumen marca "
            f"'Pendiente' o 0%, pero ya cuenta con {done}/{total} tareas completadas "
            f"({pct}%). Debe figurar '🚧 En Progreso'."
        )
    if sec["header_icon"] in ("✅", "⏳"):
        errors.append(
            f"Inconsistencia en Hito {num}: El encabezado de sección tiene "
            f"icono '{sec['header_icon']}', pero el avance es parcial "
            f"({done}/{total}). Debe llevar '## 🚧 Hito {num}:'."
        )
    tbl_pct = t_hito["progreso_pct"]
    if 0 < tbl_pct < 100 and abs(tbl_pct - pct) > 1:
        errors.append(
            f"Inconsistencia en Hito {num}: La tabla indica {tbl_pct}%, "
            f"pero las tareas completadas ({done}/{total}) equivalen a {pct}%."
        )
    return errors


def _dispatch_hito_checks(
    num: str,
    t_hito: dict[str, Any],
    sec: dict[str, Any],
    *,
    require_living: bool = False,
) -> list[str]:
    if sec["is_all_completed"]:
        return _check_all_completed_hito(
            num, t_hito, sec, require_living=require_living
        )
    if sec["is_all_pending"]:
        return _check_all_pending_hito(num, t_hito, sec)
    if sec["is_partial"]:
        return _check_partial_hito(num, t_hito, sec)
    return []


def _validate_single_hito(
    t_hito: dict[str, Any],
    sections: dict[str, dict[str, Any]],
    *,
    require_living: bool = False,
) -> list[str]:
    num = t_hito["hito_num"]
    if num not in sections:
        return [
            f"Hito {num} figura en la tabla de resumen pero carece de sección "
            f"'## Hito {num}:' en el cuerpo."
        ]
    sec = sections[num]
    if sec["total_tasks"] == 0:
        if require_living and t_hito["is_completed"] and t_hito["progreso_pct"] == 100:
            return [
                f"[ROADMAP-GRADUATE-01] Hito/Milestone {num} está al 100% en "
                "ROADMAP.md; gradúe el resumen en CHANGELOG.md (## [Unreleased]) "
                f"y retírelo con --graduate {num} --apply."
            ]
        return []
    return _dispatch_hito_checks(num, t_hito, sec, require_living=require_living)


def validate_roadmap_consistency(
    roadmap_path: Path, *, require_living: bool = False
) -> list[str]:
    """Comprueba consistencia entre la tabla de resumen y secciones de ROADMAP.md."""
    if not roadmap_path.is_file():
        return [f"Archivo no encontrado: {roadmap_path}"]

    content = roadmap_path.read_text(encoding="utf-8")
    table_hitos = parse_roadmap_table(content)
    sections = parse_roadmap_sections(content)

    if not table_hitos:
        return [
            f"Hito huérfano {orphan_num}: existe sección '## Hito {orphan_num}:' "
            "sin fila correspondiente en la tabla de resumen."
            for orphan_num in sorted(sections)
        ]

    errors: list[str] = []
    table_nums = {row["hito_num"] for row in table_hitos}
    for t_hito in table_hitos:
        errors.extend(
            _validate_single_hito(t_hito, sections, require_living=require_living)
        )
    for orphan_num in sorted(set(sections) - table_nums):
        errors.append(
            f"Hito huérfano {orphan_num}: existe sección '## Hito {orphan_num}:' "
            "sin fila correspondiente en la tabla de resumen."
        )
    return errors


def collect_roadmap_graduation_warnings(roadmap_path: Path) -> list[str]:
    """Emite avisos no bloqueantes cuando existen hitos al 100% en modo cumulative."""
    if not roadmap_path.is_file():
        return []
    content = roadmap_path.read_text(encoding="utf-8")
    sections = parse_roadmap_sections(content)
    warnings: list[str] = []
    for row in parse_roadmap_table(content):
        num = row["hito_num"]
        sec = sections.get(num)
        is_done = bool(
            sec
            and (
                sec["is_all_completed"]
                or (row["is_completed"] and row["progreso_pct"] == 100)
            )
        )
        if is_done:
            warnings.append(
                f"[ROADMAP-GRADUATE-01] {roadmap_path.name}: Hito/Milestone {num} "
                "al 100% pendiente de graduarse a CHANGELOG.md (--graduate "
                f"{num} --apply)."
            )
    return warnings


def _extract_active_task_state(lines: list[str]) -> str | None:
    pattern = re.compile(r"\*{0,2}(?:Estado|Status)\*{0,2}\s*:\s*(.+)$", re.IGNORECASE)
    for line in lines:
        match = pattern.search(line)
        if match:
            return match.group(1).strip()
    return None


def validate_active_task(active_task_path: Path) -> list[str]:
    """Valida la estructura y coherencia del archivo .agents/ACTIVE_TASK.md."""
    if not active_task_path.is_file():
        return []

    lines = active_task_path.read_text(encoding="utf-8").splitlines()
    state_match = _extract_active_task_state(lines)
    if not state_match:
        return [
            ".agents/ACTIVE_TASK.md carece del campo obligatorio '**Estado:**' "
            "(ej. 'IN_PROGRESS' o 'CERTIFIED_CLEAN')."
        ]

    state_low = state_match.lower()
    is_closed = (
        "certified_clean" in state_low
        or "completed" in state_low
        or "100%" in state_match
    )
    pending_tasks = [
        line.strip() for line in lines if re.match(r"^-\s*\[\s*\]", line.strip())
    ]
    if is_closed and pending_tasks:
        return [
            f".agents/ACTIVE_TASK.md figura como '{state_match}', pero aún "
            f"contiene {len(pending_tasks)} casillas pendientes sin marcar "
            "'- [ ]'. Debe completarlas o actualizar el estado a IN_PROGRESS."
        ]
    return []


def _check_certified_checkpoint_parity(
    data: dict[str, Any], active_task_path: Path
) -> list[str]:
    errors: list[str] = []
    planned = data.get("planned_steps", [])
    if isinstance(planned, list) and planned:
        errors.append(
            "session_checkpoint.json en CERTIFIED_CLEAN aún tiene "
            "planned_steps pendientes."
        )
    if active_task_path.is_file():
        state_val = _extract_active_task_state(
            active_task_path.read_text(encoding="utf-8").splitlines()
        )
        state_low = (state_val or "").lower()
        if "certified_clean" not in state_low and "completed" not in state_low:
            errors.append(
                "session_checkpoint.json CERTIFIED_CLEAN difiere de ACTIVE_TASK.md."
            )
    return errors


def _load_checkpoint_dict(
    checkpoint_path: Path,
) -> tuple[dict[str, Any] | None, list[str]]:
    if not checkpoint_path.exists() and not checkpoint_path.is_symlink():
        return None, []
    if checkpoint_path.is_symlink():
        return None, [".agents/.cache/session_checkpoint.json no puede ser symlink."]
    try:
        data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f".agents/.cache/session_checkpoint.json corrupto: {exc}"]
    if not isinstance(data, dict):
        return None, [".agents/.cache/session_checkpoint.json debe ser un objeto JSON."]
    return data, []


def _is_valid_checkpoint_intent(intent: Any) -> bool:
    return (
        isinstance(intent, str)
        and 1 <= len(intent) <= 140
        and "\n" not in intent
        and "\r" not in intent
    )


def _check_in_progress_checkpoint_drift(active_task_path: Path) -> list[str]:
    if not active_task_path.is_file():
        return []
    md_state = (
        _extract_active_task_state(
            active_task_path.read_text(encoding="utf-8").splitlines()
        )
        or ""
    ).lower()
    if "certified_clean" in md_state or "completed" in md_state:
        return [
            "session_checkpoint.json IN_PROGRESS difiere de ACTIVE_TASK.md "
            f"({md_state})."
        ]
    return []


def _check_checkpoint_status_parity(
    status: object, data: dict[str, Any], active_task_path: Path
) -> list[str]:
    if status == "CERTIFIED_CLEAN":
        return _check_certified_checkpoint_parity(data, active_task_path)
    if status == "IN_PROGRESS":
        return _check_in_progress_checkpoint_drift(active_task_path)
    return []


def validate_session_checkpoint(
    checkpoint_path: Path, active_task_path: Path
) -> list[str]:
    """Valida estructura y coherencia de .agents/.cache/session_checkpoint.json."""
    data, load_errors = _load_checkpoint_dict(checkpoint_path)
    if data is None:
        return load_errors
    errors: list[str] = []
    status = data.get("status")
    if status not in ("IN_PROGRESS", "CERTIFIED_CLEAN"):
        errors.append("session_checkpoint.json tiene status inválido.")
    if not _is_valid_checkpoint_intent(data.get("intent_140chars")):
        errors.append(
            "session_checkpoint.json viola longitud de intent_140chars (1..140)."
        )
    errors.extend(_check_checkpoint_status_parity(status, data, active_task_path))
    return errors


def _compare_bilingual_milestone_rows(
    en_map: dict[str, dict[str, Any]], es_map: dict[str, dict[str, Any]]
) -> list[str]:
    errors: list[str] = []
    common = sorted(
        set(en_map.keys()) & set(es_map.keys()),
        key=lambda val: tuple(int(part) for part in val.split(".")),
    )
    for num in common:
        en_item = en_map[num]
        es_item = es_map[num]
        if (
            en_item["progreso_pct"] != es_item["progreso_pct"]
            or en_item["is_completed"] != es_item["is_completed"]
        ):
            errors.append(
                f"Desfase bilingüe en Hito/Milestone {num}: ROADMAP.md "
                f"({en_item['progreso_pct']}%) != ROADMAP.es.md "
                f"({es_item['progreso_pct']}%)."
            )
    return errors


def validate_bilingual_roadmap_parity(
    roadmap_en: Path, roadmap_es: Path
) -> list[str]:
    """Comprueba paridad de hitos entre ROADMAP.md (EN) y ROADMAP.es.md (ES)."""
    if not roadmap_en.is_file() or not roadmap_es.is_file():
        return []
    en_rows = parse_roadmap_table(roadmap_en.read_text(encoding="utf-8"))
    es_rows = parse_roadmap_table(roadmap_es.read_text(encoding="utf-8"))
    if not en_rows and not es_rows:
        return []
    en_map = {row["hito_num"]: row for row in en_rows}
    es_map = {row["hito_num"]: row for row in es_rows}
    errors: list[str] = []
    if set(en_map.keys()) != set(es_map.keys()):
        missing_es = sorted(set(en_map.keys()) - set(es_map.keys()))
        missing_en = sorted(set(es_map.keys()) - set(en_map.keys()))
        errors.append(
            "Desfase bilingüe ROADMAP.md vs ROADMAP.es.md: "
            f"faltan en ES={missing_es}, faltan en EN={missing_en}."
        )
    errors.extend(_compare_bilingual_milestone_rows(en_map, es_map))
    return errors


def _read_qa11x_config_dict(repo_root: Path) -> dict[str, Any] | None:
    cfg_path = repo_root / ".qa-11x.json"
    if not cfg_path.is_file() or cfg_path.is_symlink():
        return None
    try:
        parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _is_roadmap_legacy_preserved(repo_root: Path) -> bool:
    """Devuelve True si .qa-11x.json marca ROADMAP.md como legacy_preserved."""
    parsed = _read_qa11x_config_dict(repo_root)
    if parsed is None:
        return False
    gov = parsed.get("governanceDocs")
    if not isinstance(gov, dict):
        return False
    return gov.get("ROADMAP.md") == "legacy_preserved"


def _is_living_roadmap_policy(
    repo_root: Path, *, require_living_flag: bool = False
) -> bool:
    if require_living_flag:
        return True
    parsed = _read_qa11x_config_dict(repo_root)
    policy = parsed.get("roadmapPolicy") if parsed else None
    if isinstance(policy, str) and policy.strip().lower() in ("living", "cumulative"):
        return policy.strip().lower() == "living"
    return (
        (repo_root / "manifest.json").is_file()
        and (repo_root / "scripts" / "generar-manifiesto.py").is_file()
        and (repo_root / "mcp-server" / "package.json").is_file()
    )


def _extract_unreleased_lines(lines: list[str]) -> list[str]:
    captured: list[str] = []
    in_unreleased = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## [Unreleased]"):
            in_unreleased = True
            continue
        if in_unreleased and stripped.startswith("## ["):
            break
        if in_unreleased:
            captured.append(stripped)
    return captured


def has_unreleased_changelog_entries(changelog_path: Path) -> bool:
    """Verifica fail-closed que CHANGELOG.md tenga entradas bajo ## [Unreleased]."""
    if not changelog_path.is_file() or changelog_path.is_symlink():
        return False
    lines = changelog_path.read_text(encoding="utf-8").splitlines()
    return any(
        re.match(r"^[-*]\s+\S", stripped)
        for stripped in _extract_unreleased_lines(lines)
    )


def _next_section_skip_state(
    stripped: str, hito_num: str, skipping: bool
) -> tuple[bool, bool]:
    header_match = _SECTION_HEADER_PATTERN.match(stripped)
    if header_match:
        is_target = header_match.group(2).strip() == hito_num
        return is_target, is_target
    if skipping and stripped.startswith("## ") and not stripped.startswith("## ---"):
        return False, False
    return skipping, False


def _strip_milestone_section_lines(
    lines: list[str], hito_num: str
) -> tuple[list[str], bool]:
    out: list[str] = []
    skipping = False
    removed = False
    for line in lines:
        skipping, matched = _next_section_skip_state(line.strip(), hito_num, skipping)
        removed = removed or matched
        if not skipping:
            out.append(line)
    return out, removed


def _collapse_excess_separators(lines: list[str]) -> list[str]:
    cleaned: list[str] = []
    for line in lines:
        is_sep = line.strip() == "---"
        prev_sep = bool(cleaned) and cleaned[-1].strip() == "---"
        if is_sep and prev_sep:
            continue
        cleaned.append(line)
    while cleaned and cleaned[-1].strip() in ("", "---"):
        cleaned.pop()
    return cleaned


def _strip_milestone_table_rows(
    lines: list[str], hito_num: str
) -> tuple[list[str], bool]:
    filtered: list[str] = []
    removed = False
    for line in lines:
        stripped = line.strip()
        match = _ROW_PATTERN.search(stripped) if stripped.startswith("|") else None
        if match and match.group(1).strip() == hito_num:
            removed = True
            continue
        filtered.append(line)
    return filtered, removed


def _append_empty_roadmap_note(rendered: str, lang: str) -> str:
    if parse_roadmap_table(rendered) or parse_roadmap_sections(rendered):
        return rendered
    empty_note = (
        "> ✅ *Sin hitos activos ni pendientes por ahora. "
        "Para el historial de entregas, consulta [`CHANGELOG.es.md`](CHANGELOG.es.md).*"
        if lang == "es"
        else "> ✅ *No active or planned milestones right now. "
        "For delivered history, see [`CHANGELOG.md`](CHANGELOG.md).*"
    )
    return rendered if empty_note in rendered else f"{rendered}\n{empty_note}\n"


def remove_milestone_from_roadmap_text(
    content: str, hito_num: str, *, lang: str = "en"
) -> tuple[str, bool]:
    """Retira la fila y sección del hito graduado preservando formato limpio."""
    filtered_rows, removed_row = _strip_milestone_table_rows(
        content.splitlines(), hito_num
    )
    no_sec_lines, removed_sec = _strip_milestone_section_lines(filtered_rows, hito_num)
    if not (removed_row or removed_sec):
        return content, False
    cleaned = _collapse_excess_separators(no_sec_lines)
    rendered = _append_empty_roadmap_note("\n".join(cleaned) + "\n", lang)
    return rendered, True


def _atomic_write_utf8(target: Path, text: str) -> None:
    atomic_write_text(target, text, fsync=True)


def _is_milestone_row_done(
    row: dict[str, Any] | None, sec: dict[str, Any] | None
) -> bool:
    if sec is None:
        return False
    if sec["total_tasks"] > 0:
        return bool(sec["is_all_completed"])
    return bool(row and row["is_completed"] and row["progreso_pct"] == 100)


def _check_milestone_ready_to_graduate(
    roadmap_path: Path, hito_num: str
) -> list[str]:
    if not roadmap_path.is_file():
        return [f"No se encontró {roadmap_path.name} para graduar Hito {hito_num}."]
    content = roadmap_path.read_text(encoding="utf-8")
    table_map = {r["hito_num"]: r for r in parse_roadmap_table(content)}
    sections = parse_roadmap_sections(content)
    if hito_num not in table_map and hito_num not in sections:
        return [f"Hito/Milestone {hito_num} no encontrado en {roadmap_path.name}."]
    if not _is_milestone_row_done(table_map.get(hito_num), sections.get(hito_num)):
        return [
            f"Hito/Milestone {hito_num} aún no está al 100% completado en "
            f"{roadmap_path.name}; no puede graduarse."
        ]
    return []


def _collect_graduation_precheck_errors(
    repo_root: Path, hito_num: str
) -> list[str]:
    roadmap_en = repo_root / "ROADMAP.md"
    roadmap_es = repo_root / "ROADMAP.es.md"
    changelog_en = repo_root / "CHANGELOG.md"
    changelog_es = repo_root / "CHANGELOG.es.md"

    errors = _check_milestone_ready_to_graduate(roadmap_en, hito_num)
    if roadmap_es.is_file():
        errors.extend(_check_milestone_ready_to_graduate(roadmap_es, hito_num))
    if not has_unreleased_changelog_entries(changelog_en):
        errors.append(
            "CHANGELOG.md no tiene entradas registradas bajo '## [Unreleased]'; "
            "documente primero el resumen de cambios antes de graduar el hito."
        )
    if changelog_es.is_file() and not has_unreleased_changelog_entries(changelog_es):
        errors.append(
            "CHANGELOG.es.md no tiene entradas registradas bajo '## [Unreleased]'; "
            "sincronice el espejo español antes de graduar el hito."
        )
    return errors


def _graduate_single_roadmap(
    path: Path, lang: str, hito_num: str, apply_changes: bool
) -> str | None:
    if not path.is_file():
        return None
    updated, changed = remove_milestone_from_roadmap_text(
        path.read_text(encoding="utf-8"), hito_num, lang=lang
    )
    if not changed:
        return None
    if apply_changes:
        _atomic_write_utf8(path, updated)
        return f"✔ Graduado Hito/Milestone {hito_num} de {path.name}."
    return (
        f"[DRY-RUN] Retiraría Hito/Milestone {hito_num} de {path.name} "
        "(use --apply para persistir)."
    )


def graduate_milestone(
    repo_root: Path, hito_num: str, *, apply_changes: bool = False
) -> tuple[int, list[str]]:
    """Gradúa fail-closed un hito 100% completado fuera de ROADMAP.{md,es.md}."""
    errors = _collect_graduation_precheck_errors(repo_root, hito_num)
    if errors:
        return 1, errors

    messages: list[str] = []
    for rel_name, lang in (("ROADMAP.md", "en"), ("ROADMAP.es.md", "es")):
        msg = _graduate_single_roadmap(
            repo_root / rel_name, lang, hito_num, apply_changes
        )
        if msg:
            messages.append(msg)
    return 0, messages


def _collect_all_consistency_errors(
    repo_root: Path, *, require_living: bool = False
) -> list[str]:
    roadmap_path = repo_root / "ROADMAP.md"
    roadmap_es_path = repo_root / "ROADMAP.es.md"
    active_task_path = repo_root / ".agents" / "ACTIVE_TASK.md"
    checkpoint_path = repo_root / ".agents" / ".cache" / "session_checkpoint.json"

    errors: list[str] = []
    if not _is_roadmap_legacy_preserved(repo_root):
        if roadmap_path.is_file():
            errors.extend(
                validate_roadmap_consistency(
                    roadmap_path, require_living=require_living
                )
            )
        if roadmap_es_path.is_file():
            errors.extend(
                validate_roadmap_consistency(
                    roadmap_es_path, require_living=require_living
                )
            )
        errors.extend(
            validate_bilingual_roadmap_parity(roadmap_path, roadmap_es_path)
        )
    if active_task_path.is_file():
        errors.extend(validate_active_task(active_task_path))
    errors.extend(validate_session_checkpoint(checkpoint_path, active_task_path))
    return errors


def _has_governance_docs(repo_root: Path) -> bool:
    if _is_roadmap_legacy_preserved(repo_root):
        return any(
            (repo_root / rel).is_file()
            for rel in (
                ".agents/ACTIVE_TASK.md",
                ".agents/.cache/session_checkpoint.json",
            )
        )
    return any(
        (repo_root / rel).is_file()
        for rel in (
            "ROADMAP.md",
            "ROADMAP.es.md",
            ".agents/ACTIVE_TASK.md",
            ".agents/.cache/session_checkpoint.json",
        )
    )


def _emit_graduation_warnings(repo_root: Path, require_living: bool) -> None:
    if require_living or _is_roadmap_legacy_preserved(repo_root):
        return
    for rel_name in ("ROADMAP.md", "ROADMAP.es.md"):
        for warn in collect_roadmap_graduation_warnings(repo_root / rel_name):
            print(f"⚠️ {warn}")


def main(
    target_root: Path | None = None,
    exit_skipped_code: int = 20,
    *,
    require_living_roadmap: bool = False,
) -> int:
    repo_root = (
        target_root.resolve()
        if target_root is not None
        else Path(__file__).resolve().parent.parent.parent
    )
    if not _has_governance_docs(repo_root):
        print(
            "⚠️ SKIPPED [Governance Sync]: Sin ROADMAP.md ni ACTIVE_TASK.md "
            "en el workspace."
        )
        return exit_skipped_code
    require_living = _is_living_roadmap_policy(
        repo_root, require_living_flag=require_living_roadmap
    )
    all_errors = _collect_all_consistency_errors(
        repo_root, require_living=require_living
    )

    if all_errors:
        print(
            "❌ Se detectaron discrepancias de consistencia operativa en "
            "ROADMAP.md / ROADMAP.es.md / ACTIVE_TASK.md:"
        )
        for err in all_errors:
            print(f"   - {err}")
        print(
            "💡 Directiva: Mantén sincronizadas las tablas de resumen con el "
            "desglose granular y gradúa hitos al 100% hacia CHANGELOG.md."
        )
        return 1

    _emit_graduation_warnings(repo_root, require_living)
    print(
        "✔ [Governance Sync] ROADMAP.{md,es.md} y ACTIVE_TASK.md verificados "
        "en perfecta coherencia y sincronía."
    )
    return 0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Valida consistencia de ROADMAP.{md,es.md} y ACTIVE_TASK.md."
    )
    parser.add_argument("target_root", nargs="?", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--exit-skipped-code", type=int, default=20)
    parser.add_argument("--require-living-roadmap", action="store_true")
    parser.add_argument(
        "--graduate",
        default=None,
        help="Hito al 100% a retirar de ROADMAP.{md,es.md} tras actualizar CHANGELOG.",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    return parser.parse_args(argv)


def cli_main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    target = args.workspace if args.workspace is not None else args.target_root
    if args.graduate:
        repo_root = (
            target.resolve()
            if target is not None
            else Path(__file__).resolve().parent.parent.parent
        )
        rc, msgs = graduate_milestone(
            repo_root,
            args.graduate.strip(),
            apply_changes=bool(args.apply and not args.dry_run),
        )
        for msg in msgs:
            print(msg)
        return rc
    return main(
        target_root=target,
        exit_skipped_code=args.exit_skipped_code,
        require_living_roadmap=bool(args.require_living_roadmap),
    )


if __name__ == "__main__":
    sys.exit(cli_main())
