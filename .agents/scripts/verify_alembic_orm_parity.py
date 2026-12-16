#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Auditoría políglota de paridad entre modelos ORM y migraciones de base de datos.

Inspecciona modelos SQLAlchemy/Alembic, Django ORM, EF Core (.NET), JPA/Flyway-
Liquibase (Java), Go sqlc/goose/migrate, Rust Diesel/SQLx, Prisma (Node/TS) y
PHP Laravel/Doctrine, acumulando todos los stacks presentes y validando que todas
las tablas declaradas existan tras aplicar cronológicamente sus migraciones (y que
los revision IDs de Alembic no superen VARCHAR(32)).
"""

from __future__ import annotations

import argparse
import ast
import heapq
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import CANONICAL_IGNORED_DIRS  # noqa: E402

_DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
REPO_ROOT = _DEFAULT_REPO_ROOT

_REV_RE = re.compile(
    r'^\s*revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']',
    re.MULTILINE,
)
_IDENT_PART = r'(?:"[^"]+"|`[^`]+`|[A-Za-z_][A-Za-z0-9_]*)'
_QUALIFIED_TABLE = rf"(?:{_IDENT_PART}\s*\.\s*)?({_IDENT_PART})"
_SQL_DDL_RE = re.compile(
    rf"\b(CREATE|DROP)\s+TABLE\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?{_QUALIFIED_TABLE}",
    re.IGNORECASE,
)
_SQL_RENAME_RE = re.compile(
    rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?{_QUALIFIED_TABLE}\s+RENAME\s+TO\s+{_QUALIFIED_TABLE}",
    re.IGNORECASE,
)
_SQL_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_SQL_LINE_COMMENT_RE = re.compile(r"--[^\n]*")


@dataclass(frozen=True)
class _MigrationInfo:
    path: Path
    revision: str | None
    down_revisions: tuple[str, ...]
    ops: tuple[tuple[str, ...], ...]


def _resolve_backend_dir(repo_root: Path | None = None) -> Path:
    """Detecta la carpeta raíz del backend relativa al repositorio."""
    root = repo_root or REPO_ROOT
    for candidate in (root / "fastapi", root / "backend", root):
        has_src = (candidate / "src").is_dir() or (candidate / "models").is_dir()
        if candidate.is_dir() and has_src:
            return candidate
    return root


def _resolve_migrations_dir(
    backend_dir: Path, repo_root: Path | None = None
) -> Path | None:
    """Localiza el directorio de versiones de Alembic."""
    root = repo_root or REPO_ROOT
    candidates = (
        backend_dir / "migrations" / "versions",
        backend_dir / "alembic" / "versions",
        root / "migrations" / "versions",
        root / "alembic" / "versions",
    )
    return next((c for c in candidates if c.is_dir()), None)


def _iter_dir_models(models_dir: Path) -> list[Path]:
    if not models_dir.is_dir():
        return []
    return [
        py_file
        for py_file in sorted(models_dir.rglob("*.py"))
        if py_file.is_file() and py_file.name not in ("__init__.py", "base.py")
    ]


def _resolve_model_files(backend_dir: Path) -> list[Path]:
    """Localiza recursivamente modelos ORM (src/models/**/*.py o src/models.py)."""
    files: list[Path] = [
        p
        for p in (backend_dir / "src" / "models.py", backend_dir / "models.py")
        if p.is_file()
    ]
    seen: set[Path] = set(files)
    for models_dir in (backend_dir / "src" / "models", backend_dir / "models"):
        for py_file in _iter_dir_models(models_dir):
            if py_file not in seen:
                seen.add(py_file)
                files.append(py_file)
    return files


def _iter_migration_files(migrations_dir: Path) -> list[Path]:
    return sorted(
        (
            p
            for p in migrations_dir.rglob("*.py")
            if p.is_file() and p.name != "__init__.py"
        ),
        key=lambda p: p.as_posix(),
    )


def _read_text_safe(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _extract_class_tables(cls_node: ast.ClassDef) -> set[str]:
    tables: set[str] = set()
    for stmt in cls_node.body:
        expr = _extract_assigned_expr(stmt, "__tablename__")
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            tables.add(expr.value)
    return tables


def _extract_tables_from_ast(content: str, file_path: Path | None = None) -> set[str]:
    try:
        tree = ast.parse(content)
    except SyntaxError as exc:
        label = str(file_path) if file_path is not None else "<orm>"
        raise ValueError(f"Error de sintaxis en modelo ORM '{label}': {exc}") from exc
    tables: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            tables.update(_extract_class_tables(node))
    return tables


def get_orm_tables(model_files: list[Path]) -> set[str]:
    """Extrae nombres de tablas a partir de __tablename__ en los modelos ORM."""
    tables: set[str] = set()
    for py_file in model_files:
        content = _read_text_safe(py_file)
        if content is not None:
            tables.update(_extract_tables_from_ast(content, py_file))
    return tables


def _extract_assigned_expr(stmt: ast.stmt, name: str) -> ast.expr | None:
    if isinstance(stmt, ast.Assign):
        if any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets):
            return stmt.value
    if isinstance(stmt, ast.AnnAssign):
        if isinstance(stmt.target, ast.Name) and stmt.target.id == name:
            return stmt.value
    return None


def _expr_to_str_tuple(expr: ast.expr | None) -> tuple[str, ...]:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return (expr.value,)
    if isinstance(expr, ast.Tuple | ast.List):
        return tuple(
            elt.value
            for elt in expr.elts
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
        )
    return ()


def _find_upgrade_node(
    module: ast.Module,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for stmt in module.body:
        if (
            isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef)
            and stmt.name == "upgrade"
        ):
            return stmt
    return None


def _iter_calls_in_order(node: ast.AST) -> Iterator[ast.Call]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Call):
            yield child
        yield from _iter_calls_in_order(child)


def _const_str(expr: ast.expr) -> str | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    return None


def _call_str_arg(call: ast.Call, pos: int, kw_name: str) -> str | None:
    if len(call.args) > pos:
        return _const_str(call.args[pos])
    for kw in call.keywords:
        if kw.arg == kw_name:
            return _const_str(kw.value)
    return None


def _is_text_call(expr: ast.Call) -> bool:
    if isinstance(expr.func, ast.Name):
        return expr.func.id == "text"
    if isinstance(expr.func, ast.Attribute):
        return expr.func.attr == "text"
    return False


def _extract_sql_string(expr: ast.expr) -> str | None:
    direct = _const_str(expr)
    if direct is not None:
        return direct
    if isinstance(expr, ast.Call) and _is_text_call(expr) and expr.args:
        return _const_str(expr.args[0])
    return None


def _unquote_ident(raw: str) -> str:
    return raw.strip().strip('"').strip("`")


_SQL_GOOSE_DOWN_RE = re.compile(r"(?im)^[ \t]*--[ \t]*\+goose[ \t]+down\b")


def _extract_sql_ops(sql: str) -> list[tuple[str, ...]]:
    down_m = _SQL_GOOSE_DOWN_RE.search(sql)
    up_only = sql[: down_m.start()] if down_m is not None else sql
    without_block = _SQL_BLOCK_COMMENT_RE.sub(" ", up_only)
    cleaned = _SQL_LINE_COMMENT_RE.sub("", without_block)
    positioned: list[tuple[int, tuple[str, ...]]] = []
    for match in _SQL_DDL_RE.finditer(cleaned):
        action = match.group(1).lower()
        table_name = _unquote_ident(match.group(2))
        if table_name:
            positioned.append((match.start(), (action, table_name)))
    for match in _SQL_RENAME_RE.finditer(cleaned):
        old_name = _unquote_ident(match.group(1))
        new_name = _unquote_ident(match.group(2))
        if old_name and new_name:
            positioned.append((match.start(), ("rename", old_name, new_name)))
    positioned.sort(key=lambda item: item[0])
    return [op for _, op in positioned]


def _extract_execute_ops(call: ast.Call) -> list[tuple[str, ...]]:
    arg: ast.expr | None = call.args[0] if call.args else None
    if arg is None:
        arg = next(
            (kw.value for kw in call.keywords if kw.arg in ("statement", "clause")),
            None,
        )
    if arg is None:
        return []
    sql = _extract_sql_string(arg)
    return _extract_sql_ops(sql) if sql is not None else []


def _op_method_name(call: ast.Call) -> str | None:
    if not isinstance(call.func, ast.Attribute):
        return None
    val = call.func.value
    if isinstance(val, ast.Name) and val.id == "op":
        return call.func.attr
    return None


def _extract_op_call(call: ast.Call) -> list[tuple[str, ...]]:
    method = _op_method_name(call)
    if method in ("create_table", "drop_table"):
        tbl = _call_str_arg(call, 0, "table_name")
        action = "create" if method == "create_table" else "drop"
        return [(action, tbl)] if tbl else []
    if method == "rename_table":
        old = _call_str_arg(call, 0, "old_table_name")
        new = _call_str_arg(call, 1, "new_table_name")
        return [("rename", old, new)] if old and new else []
    if method == "execute":
        return _extract_execute_ops(call)
    return []


def _extract_upgrade_ops(module: ast.Module) -> tuple[tuple[str, ...], ...]:
    upgrade_node = _find_upgrade_node(module)
    if upgrade_node is None:
        return ()
    ops: list[tuple[str, ...]] = []
    for call in _iter_calls_in_order(upgrade_node):
        ops.extend(_extract_op_call(call))
    return tuple(ops)


def _extract_revision_meta(module: ast.Module) -> tuple[str | None, tuple[str, ...]]:
    revision: str | None = None
    down_revisions: tuple[str, ...] = ()
    for stmt in module.body:
        rev_expr = _extract_assigned_expr(stmt, "revision")
        if rev_expr is not None:
            revs = _expr_to_str_tuple(rev_expr)
            revision = revs[0] if revs else None
        down_expr = _extract_assigned_expr(stmt, "down_revision")
        if down_expr is not None:
            down_revisions = _expr_to_str_tuple(down_expr)
    return revision, down_revisions


def _parse_migration_file(mig_file: Path) -> _MigrationInfo | None:
    content = _read_text_safe(mig_file)
    if content is None:
        return None
    try:
        module = ast.parse(content, filename=str(mig_file))
    except SyntaxError:
        rev_match = _REV_RE.search(content)
        rev = rev_match.group(1) if rev_match else None
        return _MigrationInfo(path=mig_file, revision=rev, down_revisions=(), ops=())
    revision, down_revisions = _extract_revision_meta(module)
    ops = _extract_upgrade_ops(module)
    return _MigrationInfo(
        path=mig_file,
        revision=revision,
        down_revisions=down_revisions,
        ops=ops,
    )


def _index_migration_revisions(records: list[_MigrationInfo]) -> dict[str, int]:
    by_rev: dict[str, int] = {}
    for idx, rec in enumerate(records):
        if rec.revision is None:
            continue
        if rec.revision in by_rev:
            raise ValueError(
                f"Revision Alembic duplicada '{rec.revision}' en '{rec.path.name}'."
            )
        by_rev[rec.revision] = idx
    return by_rev


def _build_migration_graph(
    records: list[_MigrationInfo],
) -> tuple[dict[int, list[int]], list[int]]:
    by_rev = _index_migration_revisions(records)
    children: dict[int, list[int]] = {}
    indegree = [0] * len(records)
    for idx, rec in enumerate(records):
        for parent_rev in rec.down_revisions:
            parent_idx = by_rev.get(parent_rev)
            if parent_idx is not None and parent_idx != idx:
                children.setdefault(parent_idx, []).append(idx)
                indegree[idx] += 1
    return children, indegree


def _order_migrations(records: list[_MigrationInfo]) -> list[_MigrationInfo]:
    children, indegree = _build_migration_graph(records)
    ready = [idx for idx, deg in enumerate(indegree) if deg == 0]
    ordered_indices: list[int] = []
    while ready:
        curr = heapq.heappop(ready)
        ordered_indices.append(curr)
        for nxt in children.get(curr, ()):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(ready, nxt)
    if len(ordered_indices) < len(records):
        seen = set(ordered_indices)
        ordered_indices.extend(i for i in range(len(records)) if i not in seen)
    return [records[i] for i in ordered_indices]


def _apply_migration_ops(tables: set[str], ops: tuple[tuple[str, ...], ...]) -> None:
    for op in ops:
        kind = op[0]
        if kind == "create":
            tables.add(op[1])
        elif kind == "drop":
            tables.discard(op[1])
        elif kind == "rename":
            tables.discard(op[1])
            tables.add(op[2])


def get_migrated_tables(migrations_dir: Path | None) -> set[str]:
    """Extrae tablas activas tras aplicar cronológicamente upgrade()."""
    if not migrations_dir or not migrations_dir.is_dir():
        return set()

    records: list[_MigrationInfo] = []
    for mig_file in _iter_migration_files(migrations_dir):
        parsed = _parse_migration_file(mig_file)
        if parsed is not None:
            records.append(parsed)

    migrated: set[str] = set()
    for rec in _order_migrations(records):
        _apply_migration_ops(migrated, rec.ops)
    return migrated


def _extract_revision_id(mig_file: Path) -> str | None:
    content = _read_text_safe(mig_file)
    if content is None:
        return None
    try:
        module = ast.parse(content, filename=str(mig_file))
    except SyntaxError:
        match = _REV_RE.search(content)
        return match.group(1) if match else None
    revision, _ = _extract_revision_meta(module)
    if revision is not None:
        return revision
    match = _REV_RE.search(content)
    return match.group(1) if match else None


def verify_revision_id_lengths(
    migrations_dir: Path | None,
) -> list[tuple[str, str, int]]:
    """Valida que ningún revision ID supere los 32 caracteres de PostgreSQL."""
    if not migrations_dir or not migrations_dir.is_dir():
        return []
    violations: list[tuple[str, str, int]] = []
    for mig_file in _iter_migration_files(migrations_dir):
        rev_id = _extract_revision_id(mig_file)
        if rev_id is not None and len(rev_id) > 32:
            violations.append((mig_file.name, rev_id, len(rev_id)))
    return violations


def _report_revision_violations(violations: list[tuple[str, str, int]]) -> int:
    print(
        "❌ ERROR: Se detectaron identificadores 'revision' en Alembic "
        "que exceden VARCHAR(32) en PostgreSQL:"
    )
    for fname, rev_id, length in violations:
        print(
            f"   - Archivo: {fname} -> revision='{rev_id}' "
            f"({length} caracteres > máximo 32)"
        )
    print("💡 Solución: Acorta el identificador 'revision' a <= 32 caracteres.")
    return 1


def _report_missing_tables(missing: set[str]) -> int:
    print("❌ ERROR: Se detectaron modelos ORM huérfanos sin migración de Alembic:")
    for table in sorted(missing):
        print(f"   - Tabla: '{table}' definida en ORM pero NO creada en migraciones.")
    print("💡 Solución: Genera la migración (ej. alembic revision -m 'add_<tabla>')")
    return 1


def _validate_orm_migrations(
    orm_tables: set[str], migrations_dir: Path | None
) -> int:
    migrated_tables = get_migrated_tables(migrations_dir)
    missing = orm_tables - migrated_tables
    if missing:
        return _report_missing_tables(missing)

    tables_str = ", ".join(sorted(orm_tables))
    print(
        f"✔ [ORM Parity] {len(orm_tables)} tablas ORM ({tables_str}) "
        "sincronizadas (revisions <= 32 chars)."
    )
    return 0


_DJANGO_MODEL_BASES = frozenset(
    {"Model", "AbstractUser", "AbstractBaseUser", "TimeStampedModel"}
)
_DJANGO_SKIP_SCAN_DIRS = CANONICAL_IGNORED_DIRS | {
    "migrations",
    "tests",
    "test",
    ".agents",
    "scripts",
    "docs",
    "mcp-server",
    "vue3",
    "react-frontend",
    "node-backend",
    "php",
    "bash-scripts",
    "mobile-appium",
    "ai-evals",
    "vibe-rescue",
}


def _module_imports_django(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
            "django"
        ):
            return True
        if isinstance(node, ast.Import) and any(
            alias.name.startswith("django") for alias in node.names
        ):
            return True
    return False


def _base_class_label(base: ast.expr) -> str:
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return ""


def _find_inner_meta(cls_node: ast.ClassDef) -> ast.ClassDef | None:
    for stmt in cls_node.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
            return stmt
    return None


def _is_true_const(expr: ast.expr | None) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is True


def _is_false_const(expr: ast.expr | None) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is False


def _meta_skips_table(stmt: ast.stmt) -> bool:
    if _is_true_const(_extract_assigned_expr(stmt, "abstract")):
        return True
    if _is_true_const(_extract_assigned_expr(stmt, "proxy")):
        return True
    return _is_false_const(_extract_assigned_expr(stmt, "managed"))


def _meta_str_attr(meta_cls: ast.ClassDef, attr_name: str) -> str | None:
    val: str | None = None
    for stmt in meta_cls.body:
        expr = _extract_assigned_expr(stmt, attr_name)
        if expr is not None:
            val = _const_str(expr) or val
    return val


def _read_django_meta(cls_node: ast.ClassDef) -> tuple[bool, str | None, str | None]:
    meta_cls = _find_inner_meta(cls_node)
    if meta_cls is None:
        return False, None, None
    if any(_meta_skips_table(stmt) for stmt in meta_cls.body):
        return True, None, None
    return (
        False,
        _meta_str_attr(meta_cls, "db_table"),
        _meta_str_attr(meta_cls, "app_label"),
    )


def _extract_label_from_app_config(cls_node: ast.ClassDef) -> str | None:
    explicit_label = _meta_str_attr(cls_node, "label")
    if explicit_label:
        return explicit_label
    dotted_name = _meta_str_attr(cls_node, "name")
    return dotted_name.rsplit(".", 1)[-1] if dotted_name else None


def _first_app_config_label(tree: ast.Module) -> str | None:
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            found = _extract_label_from_app_config(stmt)
            if found:
                return found
    return None


def _parse_apps_py_label(apps_py: Path) -> str | None:
    content = _read_text_safe(apps_py) if apps_py.is_file() else None
    if not content:
        return None
    try:
        tree = ast.parse(content, filename=str(apps_py))
    except SyntaxError:
        return None
    return _first_app_config_label(tree)


def _resolve_django_app_label(app_dir: Path) -> str:
    return _parse_apps_py_label(app_dir / "apps.py") or app_dir.name


def _django_class_table(cls_node: ast.ClassDef, default_label: str) -> str | None:
    if not any(_base_class_label(b) in _DJANGO_MODEL_BASES for b in cls_node.bases):
        return None
    skip, db_table, meta_label = _read_django_meta(cls_node)
    if skip:
        return None
    if db_table:
        return _unquote_ident(db_table)
    eff_label = meta_label or default_label
    return f"{eff_label}_{cls_node.name.lower()}"


def _parse_django_model_tree(py_file: Path) -> ast.Module | None:
    content = _read_text_safe(py_file)
    if content is None or "django" not in content:
        return None
    try:
        tree = ast.parse(content, filename=str(py_file))
    except SyntaxError as exc:
        raise ValueError(f"Error de sintaxis en modelo ORM '{py_file}': {exc}") from exc
    return tree if _module_imports_django(tree) else None


def _extract_django_file_tables(py_file: Path, default_label: str) -> set[str]:
    tree = _parse_django_model_tree(py_file)
    if tree is None:
        return set()
    return {
        tbl
        for stmt in tree.body
        if isinstance(stmt, ast.ClassDef)
        and (tbl := _django_class_table(stmt, default_label)) is not None
    }


def _discover_django_app_dirs(root: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _DJANGO_SKIP_SCAN_DIRS)
        curr = Path(dirpath)
        has_models_py = "models.py" in filenames
        has_models_pkg = (curr / "models" / "__init__.py").is_file()
        if (has_models_py or has_models_pkg) and curr not in seen:
            seen.add(curr)
            found.append(curr)
    return found


def _iter_django_app_model_files(app_dir: Path) -> list[Path]:
    files: list[Path] = []
    models_py = app_dir / "models.py"
    if models_py.is_file():
        files.append(models_py)
    files.extend(_iter_dir_models(app_dir / "models"))
    return files


def _kw_expr(call: ast.Call, kw_name: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == kw_name:
            return kw.value
    return None


def _dict_literal_consts(expr: ast.expr | None) -> dict[str, str | bool]:
    if not isinstance(expr, ast.Dict):
        return {}
    out: dict[str, str | bool] = {}
    for k_node, v_node in zip(expr.keys, expr.values, strict=False):
        key = _const_str(k_node) if k_node is not None else None
        if key and isinstance(v_node, ast.Constant) and isinstance(
            v_node.value, str | bool
        ):
            out[key] = v_node.value
    return out


def _op_django_create_model(
    call: ast.Call, app_label: str, model_map: dict[str, str]
) -> list[tuple[str, ...]]:
    name = _call_str_arg(call, 0, "name")
    if not name:
        return []
    opts = _dict_literal_consts(_kw_expr(call, "options"))
    if (
        opts.get("managed") is False
        or opts.get("proxy") is True
        or opts.get("abstract") is True
    ):
        return []
    raw_tbl = opts.get("db_table")
    tbl = (
        _unquote_ident(raw_tbl)
        if isinstance(raw_tbl, str) and raw_tbl
        else f"{app_label}_{name.lower()}"
    )
    model_map[name.lower()] = tbl
    return [("create", tbl)]


def _op_django_delete_model(
    call: ast.Call, app_label: str, model_map: dict[str, str]
) -> list[tuple[str, ...]]:
    name = _call_str_arg(call, 0, "name")
    if not name:
        return []
    tbl = model_map.pop(name.lower(), f"{app_label}_{name.lower()}")
    return [("drop", tbl)]


def _op_django_rename_model(
    call: ast.Call, app_label: str, model_map: dict[str, str]
) -> list[tuple[str, ...]]:
    old = _call_str_arg(call, 0, "old_name")
    new = _call_str_arg(call, 1, "new_name")
    if not old or not new:
        return []
    default_old = f"{app_label}_{old.lower()}"
    prev_tbl = model_map.pop(old.lower(), default_old)
    if prev_tbl != default_old:
        model_map[new.lower()] = prev_tbl
        return []
    next_tbl = f"{app_label}_{new.lower()}"
    model_map[new.lower()] = next_tbl
    return [("rename", prev_tbl, next_tbl)]


def _op_django_alter_table(
    call: ast.Call, app_label: str, model_map: dict[str, str]
) -> list[tuple[str, ...]]:
    name = _call_str_arg(call, 0, "name")
    if not name:
        return []
    prev_tbl = model_map.get(name.lower(), f"{app_label}_{name.lower()}")
    new_raw = _call_str_arg(call, 1, "table")
    next_tbl = _unquote_ident(new_raw) if new_raw else f"{app_label}_{name.lower()}"
    model_map[name.lower()] = next_tbl
    return [("rename", prev_tbl, next_tbl)] if prev_tbl != next_tbl else []


def _op_django_run_sql(
    call: ast.Call, _app_label: str, _model_map: dict[str, str]
) -> list[tuple[str, ...]]:
    sql = _call_str_arg(call, 0, "sql")
    return _extract_sql_ops(sql) if sql else []


_DJANGO_MIG_HANDLERS = {
    "CreateModel": _op_django_create_model,
    "DeleteModel": _op_django_delete_model,
    "RenameModel": _op_django_rename_model,
    "AlterModelTable": _op_django_alter_table,
    "RunSQL": _op_django_run_sql,
}


def _call_class_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def _extract_django_migration_ops(
    mig_file: Path, app_label: str, model_map: dict[str, str]
) -> tuple[tuple[str, ...], ...]:
    content = _read_text_safe(mig_file)
    if content is None:
        return ()
    try:
        tree = ast.parse(content, filename=str(mig_file))
    except SyntaxError:
        return ()
    ops: list[tuple[str, ...]] = []
    for call in _iter_calls_in_order(tree):
        handler = _DJANGO_MIG_HANDLERS.get(_call_class_name(call))
        if handler is not None:
            ops.extend(handler(call, app_label, model_map))
    return tuple(ops)


def _get_django_app_migrated_tables(app_dir: Path, app_label: str) -> set[str]:
    mig_dir = app_dir / "migrations"
    if not mig_dir.is_dir():
        return set()
    tables: set[str] = set()
    model_map: dict[str, str] = {}
    for mig_file in _iter_migration_files(mig_dir):
        _apply_migration_ops(
            tables, _extract_django_migration_ops(mig_file, app_label, model_map)
        )
    return tables


def _collect_django_orm_parity(root: Path) -> tuple[set[str], set[str]]:
    orm_tables: set[str] = set()
    migrated_tables: set[str] = set()
    for app_dir in _discover_django_app_dirs(root):
        app_label = _resolve_django_app_label(app_dir)
        app_orm: set[str] = set()
        for py_file in _iter_django_app_model_files(app_dir):
            app_orm.update(_extract_django_file_tables(py_file, app_label))
        if app_orm:
            orm_tables.update(app_orm)
            migrated_tables.update(_get_django_app_migrated_tables(app_dir, app_label))
    return orm_tables, migrated_tables


def _report_missing_django_tables(missing: set[str]) -> int:
    print("❌ ERROR: Se detectaron modelos ORM Django huérfanos sin migración:")
    for table in sorted(missing):
        print(f"   - Tabla: '{table}' definida en models.Model pero NO migrada.")
    print("💡 Solución: Ejecuta 'python manage.py makemigrations' en Docker efímero.")
    return 1


def _validate_django_orm_if_present(root: Path) -> int | None:
    orm_tables, migrated_tables = _collect_django_orm_parity(root)
    if not orm_tables:
        return None
    missing = orm_tables - migrated_tables
    if missing:
        return _report_missing_django_tables(missing)
    tables_str = ", ".join(sorted(orm_tables))
    print(
        f"✔ [ORM Parity] {len(orm_tables)} tablas ORM Django ({tables_str}) "
        "sincronizadas."
    )
    return 0


_EF_DBSET_RE = re.compile(r"\bDbSet<\s*([A-Za-z_]\w*)\s*>\s+([A-Za-z_]\w*)")
_EF_TABLE_ATTR_RE = re.compile(r'\[\s*Table\s*\(\s*"([^"]+)"')
_EF_TABLE_CLASS_RE = re.compile(
    r'\[\s*Table\s*\(\s*"([^"]+)".*?class\s+([A-Za-z_]\w*)',
    re.DOTALL,
)
_EF_ENTITY_TO_TABLE_RE = re.compile(
    r'\.Entity<\s*([A-Za-z_]\w*)\s*>[^;]{0,200}?\.ToTable\s*\(\s*"([^"]+)"'
)
_EF_TO_TABLE_RE = re.compile(r'\.ToTable\s*\(\s*"([^"]+)"')
_EF_MIG_CREATE_RE = re.compile(
    r'\.CreateTable\s*\([^)]*?name\s*:\s*"([^"]+)"', re.DOTALL
)
_EF_MIG_DROP_RE = re.compile(
    r'\.DropTable\s*\([^)]*?name\s*:\s*"([^"]+)"', re.DOTALL
)
_EF_MIG_RENAME_RE = re.compile(
    r'\.RenameTable\s*\([^)]*?name\s*:\s*"([^"]+)"[^)]*?newName\s*:\s*"([^"]+)"',
    re.DOTALL,
)
_JPA_ENTITY_RE = re.compile(r"@Entity\b")
_JPA_TABLE_RE = re.compile(r'@Table\s*\([^)]*?name\s*=\s*"([^"]+)"')
_JPA_CLASS_RE = re.compile(r"\bclass\s+([A-Za-z_]\w*)")
_LIQUIBASE_CREATE_RE = re.compile(
    r'(?:createTable\s+tableName\s*=\s*"([^"]+)"|tableName:\s*["\']?([A-Za-z0-9_]+))'
)
_DIESEL_TABLE_RE = re.compile(r"\bdiesel::table!\s*\{\s*([A-Za-z_]\w*)\s*\(")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<!^)(?=[A-Z])")


def _iter_polyglot_files(root: Path, suffixes: tuple[str, ...]) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in CANONICAL_IGNORED_DIRS and d != "tests"
        )
        for fname in sorted(filenames):
            if fname.endswith(suffixes):
                found.append(Path(dirpath) / fname)
    return found


def _apply_sql_ops_to_set(ops: list[tuple[str, ...]], tables: set[str]) -> None:
    for op in ops:
        kind = op[0]
        if kind == "create":
            tables.add(op[1].lower())
        elif kind == "drop":
            tables.discard(op[1].lower())
        elif kind == "rename" and len(op) >= 3:
            tables.discard(op[1].lower())
            tables.add(op[2].lower())


def _collect_sql_migrated_tables(sql_files: list[Path]) -> set[str]:
    tables: set[str] = set()
    for sfile in sorted(sql_files):
        raw = _read_text_safe(sfile)
        if raw is not None:
            _apply_sql_ops_to_set(_extract_sql_ops(raw), tables)
    return tables


_EF_UP_METHOD_RE = re.compile(
    r"\b(?:public|protected)\s+(?:override\s+)?void\s+Up\s*\([^)]{0,200}\)"
)
_PHP_UP_METHOD_RE = re.compile(r"\bfunction\s+up\s*\([^)]{0,200}\)", re.IGNORECASE)


def _skip_code_quote(text: str, start: int) -> int:
    quote, idx = text[start], start + 1
    while idx < len(text):
        if text[idx] == "\\":
            idx += 2
            continue
        if text[idx] == quote:
            return idx + 1
        idx += 1
    return len(text)


def _extract_brace_block(text: str, open_idx: int) -> str:
    depth, idx = 0, open_idx
    while idx < len(text):
        ch = text[idx]
        if ch in {"'", '"'}:
            idx = _skip_code_quote(text, idx)
            continue
        depth += (1 if ch == "{" else 0) - (1 if ch == "}" else 0)
        if depth == 0:
            return text[open_idx : idx + 1]
        idx += 1
    return text[open_idx:]


def _scope_to_up_method(content: str, pattern: re.Pattern[str]) -> str:
    m = pattern.search(content)
    if m is None:
        return content
    open_idx = content.find("{", m.end())
    return content if open_idx == -1 else _extract_brace_block(content, open_idx)


def _apply_ef_migration_file(content: str, mig_tables: set[str]) -> None:
    scoped = _scope_to_up_method(content, _EF_UP_METHOD_RE)
    ops: list[tuple[int, tuple[str, ...]]] = [
        (m.start(), ("create", m.group(1))) for m in _EF_MIG_CREATE_RE.finditer(scoped)
    ]
    ops.extend(
        (m.start(), ("drop", m.group(1))) for m in _EF_MIG_DROP_RE.finditer(scoped)
    )
    ops.extend(
        (m.start(), ("rename", m.group(1), m.group(2)))
        for m in _EF_MIG_RENAME_RE.finditer(scoped)
    )
    ops.sort(key=lambda item: item[0])
    _apply_sql_ops_to_set([op for _, op in ops], mig_tables)


def _extract_ef_entity_maps(
    non_mig_contents: list[str],
) -> tuple[dict[str, str], set[str]]:
    entity_map: dict[str, str] = {}
    explicit: set[str] = set()
    for content in non_mig_contents:
        for m in _EF_TABLE_CLASS_RE.finditer(content):
            entity_map[m.group(2)] = m.group(1).lower()
            explicit.add(m.group(1).lower())
        for m in _EF_ENTITY_TO_TABLE_RE.finditer(content):
            entity_map[m.group(1)] = m.group(2).lower()
            explicit.add(m.group(2).lower())
        explicit.update(m.group(1).lower() for m in _EF_TABLE_ATTR_RE.finditer(content))
        explicit.update(m.group(1).lower() for m in _EF_TO_TABLE_RE.finditer(content))
    return entity_map, explicit


def _collect_ef_orm_tables(non_mig_contents: list[str]) -> set[str]:
    entity_map, orm_tables = _extract_ef_entity_maps(non_mig_contents)
    for content in non_mig_contents:
        for m in _EF_DBSET_RE.finditer(content):
            orm_tables.add(entity_map.get(m.group(1), m.group(2).lower()))
    return orm_tables


def _split_ef_cs_files(cs_files: list[Path]) -> tuple[list[Path], list[str]]:
    mig_files: list[Path] = []
    non_mig_contents: list[str] = []
    for fpath in cs_files:
        if "migrations" in {p.lower() for p in fpath.parts}:
            mig_files.append(fpath)
        elif (raw := _read_text_safe(fpath)) is not None:
            non_mig_contents.append(raw)
    return mig_files, non_mig_contents


def _collect_ef_migrated_tables(mig_files: list[Path]) -> set[str]:
    mig_tables: set[str] = set()
    for mpath in sorted(mig_files, key=lambda p: p.name):
        raw = _read_text_safe(mpath)
        if raw is not None:
            _apply_ef_migration_file(raw, mig_tables)
    return mig_tables


def _collect_ef_core_parity(root: Path) -> tuple[str, set[str], set[str]] | None:
    cs_files = _iter_polyglot_files(root, (".cs",))
    if not cs_files:
        return None
    mig_files, non_mig_contents = _split_ef_cs_files(cs_files)
    orm_tables = _collect_ef_orm_tables(non_mig_contents)
    if not orm_tables:
        return None
    return "EF Core", orm_tables, _collect_ef_migrated_tables(mig_files)


def _extract_jpa_entity_table(content: str) -> str | None:
    if not _JPA_ENTITY_RE.search(content):
        return None
    tbl_m = _JPA_TABLE_RE.search(content)
    if tbl_m:
        return tbl_m.group(1).lower()
    cls_m = _JPA_CLASS_RE.search(content)
    return _CAMEL_BOUNDARY_RE.sub("_", cls_m.group(1)).lower() if cls_m else None


def _extract_liquibase_file_tables(fpath: Path) -> set[str]:
    raw = _read_text_safe(fpath)
    if raw is None:
        return set()
    return {
        (m.group(1) or m.group(2)).lower()
        for m in _LIQUIBASE_CREATE_RE.finditer(raw)
        if (m.group(1) or m.group(2))
    }


def _collect_liquibase_tables(root: Path) -> set[str]:
    tables: set[str] = set()
    for fpath in _iter_polyglot_files(root, (".xml", ".yaml", ".yml")):
        if "changelog" in fpath.as_posix().lower():
            tables.update(_extract_liquibase_file_tables(fpath))
    return tables


def _collect_jpa_parity(root: Path) -> tuple[str, set[str], set[str]] | None:
    orm_tables: set[str] = set()
    for fpath in _iter_polyglot_files(root, (".java", ".kt")):
        raw = _read_text_safe(fpath)
        tbl = _extract_jpa_entity_table(raw) if raw is not None else None
        if tbl:
            orm_tables.add(tbl)
    if not orm_tables:
        return None
    sql_migs = [
        p
        for p in _iter_polyglot_files(root, (".sql",))
        if "migration" in p.as_posix().lower() or "changelog" in p.as_posix().lower()
    ]
    mig_tables = _collect_sql_migrated_tables(sql_migs) | _collect_liquibase_tables(
        root
    )
    return "JPA/Flyway-Liquibase", orm_tables, mig_tables


def _collect_rust_diesel_parity(root: Path) -> tuple[str, set[str], set[str]] | None:
    orm_tables: set[str] = set()
    for fpath in _iter_polyglot_files(root, (".rs",)):
        raw = _read_text_safe(fpath)
        if raw is not None:
            orm_tables.update(
                m.group(1).lower() for m in _DIESEL_TABLE_RE.finditer(raw)
            )
    if not orm_tables:
        return None
    sql_migs = [
        p
        for p in _iter_polyglot_files(root, (".sql",))
        if "migrations" in p.as_posix().lower() and not p.name.endswith("down.sql")
    ]
    return "Rust Diesel/SQLx", orm_tables, _collect_sql_migrated_tables(sql_migs)


_SQLC_QUERY_TABLE_RE = re.compile(
    r"\b(?:FROM|INTO|UPDATE|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", re.IGNORECASE
)


def _extract_sql_query_tables(query_files: list[Path]) -> set[str]:
    referenced: set[str] = set()
    for qf in query_files:
        raw = _read_text_safe(qf)
        if raw is not None:
            referenced.update(
                m.group(1).lower() for m in _SQLC_QUERY_TABLE_RE.finditer(raw)
            )
    return referenced


def _dir_has_go_marker(directory: Path) -> bool:
    return (directory / "go.mod").is_file() or (directory / "sqlc.yaml").is_file()


def _has_go_marker_dir(root: Path) -> bool:
    if _dir_has_go_marker(root):
        return True
    try:
        children = sorted(root.iterdir())
    except OSError:
        return False
    return any(
        child.is_dir()
        and child.name not in CANONICAL_IGNORED_DIRS
        and _dir_has_go_marker(child)
        for child in children
    )


def _collect_go_sql_parity(root: Path) -> tuple[str, set[str], set[str]] | None:
    if not _has_go_marker_dir(root):
        return None
    query_files = [
        p
        for p in _iter_polyglot_files(root, (".sql",))
        if "queries" in p.as_posix().lower() or "query" in p.name.lower()
    ]
    referenced = _extract_sql_query_tables(query_files)
    if not referenced:
        return None
    mig_files = [
        p
        for p in _iter_polyglot_files(root, (".sql",))
        if "migration" in p.as_posix().lower() and not p.name.endswith(".down.sql")
    ]
    return "Go sqlc/goose/migrate", referenced, _collect_sql_migrated_tables(mig_files)


_PRISMA_MODEL_RE = re.compile(r"^\s*model\s+([A-Za-z_]\w*)\s*\{", re.MULTILINE)
_PRISMA_MAP_RE = re.compile(r'@@map\(\s*"([^"]+)"\s*\)')
_PHP_ELOQUENT_TABLE_RE = re.compile(r"\$table\s*=\s*['\"]([A-Za-z0-9_]+)['\"]")
_PHP_DOCTRINE_TABLE_RE = re.compile(
    r"ORM\\Table\s*\([^)]{0,160}?name\s*[:=]\s*['\"]([A-Za-z0-9_]+)['\"]"
)
_PHP_SCHEMA_CREATE_RE = re.compile(r"Schema::create\(\s*['\"]([A-Za-z0-9_]+)['\"]")
_PHP_SCHEMA_DROP_RE = re.compile(
    r"Schema::drop(?:IfExists)?\(\s*['\"]([A-Za-z0-9_]+)['\"]"
)
_PHP_SCHEMA_RENAME_RE = re.compile(
    r"Schema::rename\(\s*['\"]([A-Za-z0-9_]+)['\"]\s*,\s*['\"]([A-Za-z0-9_]+)['\"]"
)


def _extract_prisma_schema_tables(raw: str) -> set[str]:
    tables: set[str] = set()
    matches = list(_PRISMA_MODEL_RE.finditer(raw))
    for idx, cur in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        map_m = _PRISMA_MAP_RE.search(raw[cur.start() : end])
        tables.add((map_m.group(1) if map_m else cur.group(1)).lower())
    return tables


def _collect_prisma_parity(root: Path) -> tuple[str, set[str], set[str]] | None:
    schema_files = [
        p for p in _iter_polyglot_files(root, (".prisma",)) if p.name == "schema.prisma"
    ]
    if not schema_files:
        return None
    orm_tables: set[str] = set()
    for sf in schema_files:
        raw = _read_text_safe(sf)
        if raw is not None:
            orm_tables.update(_extract_prisma_schema_tables(raw))
    if not orm_tables:
        return None
    mig_files = [
        p
        for p in _iter_polyglot_files(root, (".sql",))
        if "/prisma/migrations/" in f"/{p.as_posix().lower()}"
        and p.name == "migration.sql"
    ]
    return "Prisma", orm_tables, _collect_sql_migrated_tables(mig_files)


def _apply_php_migration_ops(raw: str, mig_tables: set[str]) -> None:
    scoped = _scope_to_up_method(raw, _PHP_UP_METHOD_RE)
    ops: list[tuple[int, tuple[str, ...]]] = [
        (m.start(), ("create", m.group(1)))
        for m in _PHP_SCHEMA_CREATE_RE.finditer(scoped)
    ]
    ops.extend(
        (m.start(), ("drop", m.group(1))) for m in _PHP_SCHEMA_DROP_RE.finditer(scoped)
    )
    ops.extend(
        (m.start(), ("rename", m.group(1), m.group(2)))
        for m in _PHP_SCHEMA_RENAME_RE.finditer(scoped)
    )
    ops.sort(key=lambda item: item[0])
    _apply_sql_ops_to_set([op for _, op in ops], mig_tables)
    _apply_sql_ops_to_set(_extract_sql_ops(scoped), mig_tables)


def _extract_php_file_orm_tables(raw: str) -> set[str]:
    found = {m.group(1).lower() for m in _PHP_ELOQUENT_TABLE_RE.finditer(raw)}
    found.update(m.group(1).lower() for m in _PHP_DOCTRINE_TABLE_RE.finditer(raw))
    return found


def _split_php_orm_and_migrations(
    php_files: list[Path],
) -> tuple[set[str], list[Path]]:
    orm_tables: set[str] = set()
    mig_files: list[Path] = []
    for fpath in php_files:
        if "/migrations/" in f"/{fpath.as_posix().lower()}":
            mig_files.append(fpath)
        elif (raw := _read_text_safe(fpath)) is not None:
            orm_tables.update(_extract_php_file_orm_tables(raw))
    return orm_tables, mig_files


def _collect_php_migrated_tables(mig_files: list[Path]) -> set[str]:
    mig_tables: set[str] = set()
    for mf in sorted(mig_files, key=lambda p: p.name):
        raw = _read_text_safe(mf)
        if raw is not None:
            _apply_php_migration_ops(raw, mig_tables)
    return mig_tables


def _collect_php_orm_parity(root: Path) -> tuple[str, set[str], set[str]] | None:
    php_files = _iter_polyglot_files(root, (".php",))
    if not php_files:
        return None
    orm_tables, mig_files = _split_php_orm_and_migrations(php_files)
    if not orm_tables:
        return None
    return "PHP Laravel/Doctrine", orm_tables, _collect_php_migrated_tables(mig_files)


def _report_single_polyglot_outcome(
    label: str, orm_tables: set[str], mig_tables: set[str]
) -> bool:
    missing = orm_tables - mig_tables
    if missing:
        print(
            f"❌ ERROR: Se detectaron modelos {label} huérfanos sin migración: "
            f"{', '.join(sorted(missing))}"
        )
        return False
    print(
        f"✔ [ORM Parity] {len(orm_tables)} tablas {label} "
        f"({', '.join(sorted(orm_tables))}) sincronizadas."
    )
    return True


def _try_polyglot_orm_validation(root: Path | None) -> int | None:
    if root is None:
        return None
    collectors = (
        _collect_ef_core_parity,
        _collect_jpa_parity,
        _collect_go_sql_parity,
        _collect_rust_diesel_parity,
        _collect_prisma_parity,
        _collect_php_orm_parity,
    )
    outcomes = [res for col in collectors if (res := col(root)) is not None]
    if not outcomes:
        return None
    ok_list = [_report_single_polyglot_outcome(*item) for item in outcomes]
    return 0 if all(ok_list) else 1


def _try_django_orm_validation(root: Path | None) -> int | None:
    if root is None:
        return None
    try:
        django_rc = _validate_django_orm_if_present(root)
        poly_rc = _try_polyglot_orm_validation(root)
        if django_rc is None and poly_rc is None:
            return None
        return 1 if (django_rc == 1 or poly_rc == 1) else 0
    except ValueError as exc:
        print(f"❌ ERROR: {exc}")
        return 1


def _run_orm_vs_migrations(
    model_files: list[Path],
    migrations_dir: Path | None,
    exit_skipped_code: int,
    root: Path | None = None,
) -> int:
    try:
        orm_tables = get_orm_tables(model_files)
    except ValueError as exc:
        print(f"❌ ERROR: {exc}")
        return 1
    extra_rc = _try_django_orm_validation(root)
    if not orm_tables:
        if extra_rc is not None:
            return extra_rc
        print("⚠️ SKIPPED [ORM Parity]: 0 modelos con __tablename__ detectados.")
        return exit_skipped_code
    try:
        sqla_rc = _validate_orm_migrations(orm_tables, migrations_dir)
    except ValueError as exc:
        print(f"❌ ERROR: {exc}")
        return 1
    return 1 if (sqla_rc == 1 or extra_rc == 1) else 0


def main(target_root: Path | None = None, exit_skipped_code: int = 0) -> int:
    root = REPO_ROOT if target_root is None else target_root.resolve()
    backend_dir = _resolve_backend_dir(root)
    migrations_dir = _resolve_migrations_dir(backend_dir, root)

    rev_violations = verify_revision_id_lengths(migrations_dir)
    if rev_violations:
        return _report_revision_violations(rev_violations)

    model_files = _resolve_model_files(backend_dir)
    if not model_files:
        django_rc = _try_django_orm_validation(root)
        if django_rc is not None:
            return django_rc
        print("⚠️ SKIPPED [ORM Parity]: 0 archivos de modelos ORM detectados.")
        return exit_skipped_code

    return _run_orm_vs_migrations(
        model_files, migrations_dir, exit_skipped_code, root=root
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audita paridad entre modelos ORM SQLAlchemy y migraciones Alembic."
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
