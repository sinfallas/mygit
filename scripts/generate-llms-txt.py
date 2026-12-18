#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com>
"""Generate deterministic llms.txt and llms-full.txt from zensical.toml and website/docs/."""

from __future__ import annotations

import argparse
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_LLMS_INDEX_BYTES = 4096


@dataclass(frozen=True)
class NavPage:
    """Flattened navigation entry from zensical.toml."""

    section: str
    title: str
    rel_path: str


@dataclass(frozen=True)
class SiteMeta:
    """Parsed site metadata from zensical.toml."""

    name: str
    description: str
    url: str
    docs_root: Path


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate or check llms.txt and llms-full.txt for Zensical docs.",
    )
    parser.add_argument(
        "--config",
        default="zensical.toml",
        help="Path to zensical.toml (default: zensical.toml).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit with code 1 if llms.txt or llms-full.txt is missing or stale.",
    )
    return parser.parse_args(argv)


def _flatten_entry(label: str, value: Any, section: str) -> list[NavPage]:
    if isinstance(value, str):
        return [NavPage(section=section, title=label, rel_path=value)]
    if isinstance(value, list):
        return _flatten_nav(value, section=label)
    return []


def _flatten_nav(items: list[Any], section: str = "Overview") -> list[NavPage]:
    pages: list[NavPage] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        for label, value in entry.items():
            pages.extend(_flatten_entry(str(label), value, section))
    return pages


def _canonical_url(site_url: str, rel_path: str) -> str:
    base = site_url.rstrip("/")
    clean = rel_path.lstrip("/")
    if clean == "index.md":
        return f"{base}/"
    if clean.endswith("/index.md"):
        return f"{base}/{clean[: -len('index.md')]}"
    if clean.endswith(".md"):
        return f"{base}/{clean[: -len('.md')]}/"
    return f"{base}/{clean}"


def _resolve_doc_path(docs_root: Path, rel_path: str) -> Path:
    candidate = (docs_root / rel_path).resolve()
    root_resolved = docs_root.resolve()
    if root_resolved not in candidate.parents and candidate != root_resolved:
        raise ValueError(f"Nav path escapes docs_dir: {rel_path}")
    if "specs" in candidate.relative_to(root_resolved).parts:
        raise ValueError(f"Internal specs path forbidden in public docs: {rel_path}")
    if not candidate.is_file():
        raise FileNotFoundError(
            f"Missing documentation page declared in nav: {rel_path}"
        )
    return candidate


def _extract_first_summary(markdown_text: str) -> str:
    for line in markdown_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(
            ("#", "```", "===", "!!!", "|", "-", "---")
        ):
            continue
        return stripped[:120]
    return ""


def _render_llms_index(meta: SiteMeta, pages: list[NavPage]) -> str:
    lines: list[str] = [
        f"# {meta.name}",
        "",
        f"> {meta.description}",
        "",
        "Canonical links for AI coding agents and documentation tools:",
        "",
    ]
    current_section = ""
    for page in pages:
        if page.section != current_section:
            if current_section:
                lines.append("")
            current_section = page.section
            lines.append(f"## {current_section}")
            lines.append("")
        url = _canonical_url(meta.url, page.rel_path)
        lines.append(f"- [{page.title}]({url})")
    base = meta.url.rstrip("/")
    lines.extend(
        [
            "",
            "## Full Documentation Corpus",
            "",
            f"- [Complete Markdown Reference]({base}/llms-full.txt)",
            "",
        ]
    )
    rendered = "\n".join(lines)
    size = len(rendered.encode("utf-8"))
    if size > MAX_LLMS_INDEX_BYTES:
        raise ValueError(
            f"Generated llms.txt exceeds {MAX_LLMS_INDEX_BYTES} bytes ({size} bytes)"
        )
    return rendered


def _render_llms_full(meta: SiteMeta, pages: list[NavPage]) -> str:
    chunks: list[str] = [
        f"# {meta.name} — Complete Documentation",
        "",
        f"> {meta.description}",
        f"> Canonical site: {meta.url.rstrip('/')}/",
        "",
    ]
    for page in pages:
        doc_path = _resolve_doc_path(meta.docs_root, page.rel_path)
        url = _canonical_url(meta.url, page.rel_path)
        body = doc_path.read_text(encoding="utf-8").strip()
        summary = _extract_first_summary(body)
        chunks.extend(
            [
                "---",
                "",
                f"<!-- Section: {page.section} | Title: {page.title} | URL: {url} -->",
                f"Source: {url}",
                *([] if not summary else [f"Summary: {summary}"]),
                "",
                body,
                "",
            ]
        )
    return "\n".join(chunks).rstrip() + "\n"


def build_outputs(config_path: Path) -> tuple[Path, str, Path, str]:
    """Load zensical.toml and render (llms_path, llms_txt, full_path, llms_full_txt)."""
    data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    project = data.get("project", {})
    nav = project.get("nav", [])
    if not isinstance(nav, list) or not nav:
        raise ValueError("zensical.toml must define a non-empty [project].nav list")

    meta = SiteMeta(
        name=str(project["site_name"]),
        description=str(project["site_description"]),
        url=str(project["site_url"]),
        docs_root=(config_path.parent / str(project.get("docs_dir", "docs"))).resolve(),
    )
    pages = _flatten_nav(nav)
    for page in pages:
        _resolve_doc_path(meta.docs_root, page.rel_path)

    llms_index = _render_llms_index(meta, pages)
    llms_full = _render_llms_full(meta, pages)
    return (
        meta.docs_root / "llms.txt",
        llms_index,
        meta.docs_root / "llms-full.txt",
        llms_full,
    )


def _sync_target(path: Path, expected: str, check_only: bool) -> str | None:
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    if current == expected:
        return None
    if check_only:
        return str(path)
    path.write_text(expected, encoding="utf-8")
    return None


def _check_or_write(targets: list[tuple[Path, str]], check_only: bool) -> int:
    stale = [
        item
        for path, expected in targets
        if (item := _sync_target(path, expected, check_only)) is not None
    ]
    if stale:
        print(
            "Stale or missing LLM documentation files (run `make docs-llms`): "
            + ", ".join(stale),
            file=sys.stderr,
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = _parse_args(argv)
    config_path = Path(args.config).resolve()
    llms_path, llms_txt, full_path, llms_full_txt = build_outputs(config_path)
    return _check_or_write(
        [(llms_path, llms_txt), (full_path, llms_full_txt)],
        check_only=bool(args.check),
    )


if __name__ == "__main__":
    raise SystemExit(main())
