#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Lexer compartido de heredocs, comillas multilinea y sustitucion $(...) en Bash."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

QUOTED_HEREDOC_RE = re.compile(
    r"""<<(-?)\s*(?:'([A-Za-z_][A-Za-z0-9_]*)'|"([A-Za-z_][A-Za-z0-9_]*)")"""
)
SH_CMD_CLOSE_RE = re.compile(r'^\)"?(?:\s*(?:#.*)?)$')
SH_TAIL_EXEC_RE = re.compile(r"(?:;|&&|\||`|\$\()")
_COMMENT_PRECEDERS = frozenset({" ", "\t", ";", "&", "|", "(", "{"})


@dataclass(frozen=True)
class BashNonTraceableInfo:
    """Lineas no trazables y pares de cierre para reconciliacion Bash/kcov."""

    ignored_lines: frozenset[int]
    heredoc_end_lines: frozenset[int]
    sq_close_pairs: tuple[tuple[int, int], ...]
    sq_cmd_pairs: tuple[tuple[int, int], ...]
    cmd_heredoc_pairs: tuple[tuple[int, int], ...]


@dataclass
class _ShScanState:
    stack: list[str] = field(default_factory=list)
    heredoc: tuple[str, bool, int, bool] | None = None
    heredoc_pending: list[int] = field(default_factory=list)
    heredoc_ends: set[int] = field(default_factory=set)
    awaiting_hd_close: int | None = None
    sq_open_line: int | None = None
    sq_in_cmd: bool = False
    sq_pending: list[int] = field(default_factory=list)
    ignored: set[int] = field(default_factory=set)
    sq_close_pairs: list[tuple[int, int]] = field(default_factory=list)
    sq_cmd_pairs: list[tuple[int, int]] = field(default_factory=list)
    cmd_heredoc_pairs: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class _ShLineCtx:
    line_no: int
    buf: list[str] = field(default_factory=list)
    tail_buf: list[str] = field(default_factory=list)
    closed_multiline_sq: bool = False
    closed_sq_open: int | None = None


def _is_heredoc_prefix(buf: list[str]) -> bool:
    return "".join(buf).rstrip().endswith(("<<", "<<-"))


def _consume_heredoc_delim(
    line: str, idx: int, quote: str, buf: list[str]
) -> int:
    end = line.find(quote, idx + 1)
    if end == -1:
        buf.extend(line[idx:])
        return len(line)
    buf.extend(line[idx : end + 1])
    return end + 1


def _sh_in_shell_mode(stack: list[str]) -> bool:
    return not stack or stack[-1] in ("$(", "(")


def _sh_in_sq_mode(stack: list[str]) -> bool:
    return bool(stack) and stack[-1] in ("'", "$'")


def _is_sh_comment(line: str, idx: int) -> bool:
    return line[idx] == "#" and (idx == 0 or line[idx - 1] in _COMMENT_PRECEDERS)


def _append_sh_tail(ctx: _ShLineCtx, token: str) -> None:
    if ctx.closed_multiline_sq:
        ctx.tail_buf.append(token)


def _enter_sh_quote(ch: str, line_no: int, state: _ShScanState) -> None:
    state.stack.append(ch)
    if ch in ("'", "$'") and state.sq_open_line is None:
        state.sq_open_line = line_no
        state.sq_in_cmd = "$(" in state.stack


def _on_sh_sq_closed(state: _ShScanState, ctx: _ShLineCtx) -> None:
    state.stack.pop()
    open_ln = state.sq_open_line
    if open_ln is not None and open_ln < ctx.line_no:
        ctx.closed_multiline_sq = True
        ctx.closed_sq_open = open_ln
        state.ignored.update(state.sq_pending)
        state.sq_pending.clear()
        if state.sq_in_cmd:
            state.sq_cmd_pairs.append((open_ln, ctx.line_no))
    state.sq_open_line = None
    state.sq_in_cmd = False


def _consume_sh_sq_char(
    line: str, idx: int, state: _ShScanState, ctx: _ShLineCtx
) -> int:
    if state.stack[-1] == "$'" and line[idx] == "\\":
        return min(idx + 2, len(line))
    if line[idx] == "'":
        _on_sh_sq_closed(state, ctx)
    return idx + 1


def _consume_sh_dq_char(
    line: str, idx: int, state: _ShScanState, ctx: _ShLineCtx
) -> int:
    ch = line[idx]
    if ch == "\\":
        return min(idx + 2, len(line))
    if ch == '"':
        state.stack.pop()
        return idx + 1
    if line.startswith("$(", idx):
        state.stack.append("$(")
        ctx.buf.append("$(")
        _append_sh_tail(ctx, "$(")
        return idx + 2
    if ch == "`":
        _append_sh_tail(ctx, "`")
    return idx + 1


def _consume_sh_cmd_open(
    line: str, idx: int, state: _ShScanState, ctx: _ShLineCtx
) -> int | None:
    if line.startswith("$(", idx):
        state.stack.append("$(")
        ctx.buf.append("$(")
        _append_sh_tail(ctx, "$(")
        return idx + 2
    if line.startswith("$'", idx):
        _enter_sh_quote("$'", ctx.line_no, state)
        return idx + 2
    return None


def _update_sh_paren_stack(ch: str, state: _ShScanState) -> None:
    if ch == "(" and "$(" in state.stack:
        state.stack.append("(")
    elif ch == ")" and state.stack:
        state.stack.pop()


def _consume_sh_plain_char(
    line: str, idx: int, state: _ShScanState, ctx: _ShLineCtx
) -> int:
    special = _consume_sh_cmd_open(line, idx, state, ctx)
    if special is not None:
        return special
    ch = line[idx]
    _update_sh_paren_stack(ch, state)
    ctx.buf.append(ch)
    _append_sh_tail(ctx, ch)
    return idx + 1


def _consume_sh_quote_token(
    line: str, idx: int, state: _ShScanState, ctx: _ShLineCtx
) -> int:
    ch = line[idx]
    if _is_heredoc_prefix(ctx.buf):
        return _consume_heredoc_delim(line, idx, ch, ctx.buf)
    _enter_sh_quote(ch, ctx.line_no, state)
    return idx + 1


def _consume_sh_shell_char(
    line: str, idx: int, state: _ShScanState, ctx: _ShLineCtx
) -> int:
    ch = line[idx]
    if ch == "\\":
        ctx.buf.append(line[idx : idx + 2])
        return min(idx + 2, len(line))
    if _is_sh_comment(line, idx):
        return len(line)
    if ch in ("'", '"'):
        return _consume_sh_quote_token(line, idx, state, ctx)
    return _consume_sh_plain_char(line, idx, state, ctx)


def _scan_sh_line(line: str, line_no: int, state: _ShScanState) -> _ShLineCtx:
    ctx = _ShLineCtx(line_no=line_no)
    idx, n = 0, len(line)
    while idx < n:
        if _sh_in_sq_mode(state.stack):
            idx = _consume_sh_sq_char(line, idx, state, ctx)
        elif state.stack and state.stack[-1] == '"':
            idx = _consume_sh_dq_char(line, idx, state, ctx)
        else:
            idx = _consume_sh_shell_char(line, idx, state, ctx)
    return ctx


def is_heredoc_end(line: str, marker: str, strip_tabs: bool) -> bool:
    """Retorna True si la linea cierra el heredoc indicado."""
    candidate = line.lstrip("\t") if strip_tabs else line
    return candidate == marker


def match_cmd_heredoc_start(line: str) -> tuple[str, bool] | None:
    """Detecta un heredoc iniciado dentro de $(...) en una linea Bash."""
    state = _ShScanState()
    ctx = _scan_sh_line(line, 1, state)
    if "$(" not in state.stack or not _sh_in_shell_mode(state.stack):
        return None
    match = QUOTED_HEREDOC_RE.search("".join(ctx.buf))
    if match is None:
        return None
    return (match.group(2) or match.group(3), bool(match.group(1)))


def _consume_sh_heredoc_line(
    line_no: int, line: str, state: _ShScanState
) -> bool:
    if state.heredoc is None:
        return False
    marker, strip_tabs, open_ln, in_cmd = state.heredoc
    if is_heredoc_end(line, marker, strip_tabs):
        state.ignored.update(state.heredoc_pending)
        state.heredoc_pending.clear()
        state.heredoc_ends.add(line_no)
        if in_cmd:
            state.awaiting_hd_close = open_ln
        state.heredoc = None
    else:
        state.heredoc_pending.append(line_no)
    return True


def _resolve_awaiting_hd_close(
    line_no: int, line: str, state: _ShScanState
) -> None:
    if state.awaiting_hd_close is None:
        return
    stripped = line.strip()
    if not stripped:
        return
    if SH_CMD_CLOSE_RE.match(stripped):
        state.cmd_heredoc_pairs.append((state.awaiting_hd_close, line_no))
    state.awaiting_hd_close = None


def _finalize_sh_sq_line(
    line_no: int, started_in_sq: bool, state: _ShScanState, ctx: _ShLineCtx
) -> None:
    if started_in_sq and not ctx.closed_multiline_sq:
        state.sq_pending.append(line_no)
    elif ctx.closed_sq_open is not None and not SH_TAIL_EXEC_RE.search(
        "".join(ctx.tail_buf)
    ):
        state.sq_close_pairs.append((ctx.closed_sq_open, line_no))


def _maybe_start_sh_heredoc(
    line_no: int, state: _ShScanState, ctx: _ShLineCtx
) -> None:
    if not _sh_in_shell_mode(state.stack):
        return
    match = QUOTED_HEREDOC_RE.search("".join(ctx.buf))
    if match is None:
        return
    marker = match.group(2) or match.group(3)
    state.heredoc = (marker, bool(match.group(1)), line_no, "$(" in state.stack)


def scan_sh_non_traceable_info(raw_lines: Sequence[str]) -> BashNonTraceableInfo:
    """Analiza un script Bash y reporta heredocs, comillas multilinea y cierres."""
    state = _ShScanState()
    for line_no, line in enumerate(raw_lines, start=1):
        if _consume_sh_heredoc_line(line_no, line, state):
            continue
        _resolve_awaiting_hd_close(line_no, line, state)
        started_in_sq = _sh_in_sq_mode(state.stack)
        ctx = _scan_sh_line(line, line_no, state)
        _finalize_sh_sq_line(line_no, started_in_sq, state, ctx)
        _maybe_start_sh_heredoc(line_no, state, ctx)
    return BashNonTraceableInfo(
        ignored_lines=frozenset(state.ignored),
        heredoc_end_lines=frozenset(state.heredoc_ends),
        sq_close_pairs=tuple(state.sq_close_pairs),
        sq_cmd_pairs=tuple(state.sq_cmd_pairs),
        cmd_heredoc_pairs=tuple(state.cmd_heredoc_pairs),
    )


def compute_kcov_sq_and_heredoc_continuations(lines: Sequence[str]) -> set[int]:
    """Devuelve lineas interiores/cierre de heredoc y comillas simples para kcov."""
    info = scan_sh_non_traceable_info(lines)
    return (
        set(info.ignored_lines)
        | set(info.heredoc_end_lines)
        | {close_ln for _, close_ln in info.sq_close_pairs}
    )
