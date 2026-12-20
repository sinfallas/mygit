#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify rendered Zensical EN/ES HTML, a11y attributes, hreflang, and CSP headers."""

from __future__ import annotations

import glob
import os
import subprocess  # nosec B404
import sys
from html.parser import HTMLParser
from pathlib import Path


class _DocsHtmlAudit(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang_buttons: list[dict[str, str | None]] = []
        self.select_lists: list[dict[str, str | None]] = []
        self.x_default_hrefs: list[str] = []
        self.inline_script_count = 0
        self._in_script = False
        self._script_has_src = False
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        cls = amap.get("class") or ""
        if tag == "button" and "md-header__button" in cls and "aria-haspopup" in amap:
            self.lang_buttons.append(amap)
        if tag == "ul" and "md-select__list" in cls:
            self.select_lists.append(amap)
        if tag == "link" and amap.get("hreflang") == "x-default":
            self.x_default_hrefs.append(amap.get("href") or "")
        if tag == "script":
            self._in_script = True
            self._script_has_src = "src" in amap
            self._script_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_script and not self._script_has_src:
            self._script_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_script:
            if not self._script_has_src and "".join(self._script_buf).strip():
                self.inline_script_count += 1
            self._in_script = False


def _find_chromium() -> str | None:
    patterns = [
        "/ms-playwright/chromium-*/chrome-linux/chrome",
        "/ms-playwright/chromium_headless_shell-*/chrome-linux/headless_shell",
    ]
    for pat in patterns:
        matches = sorted(glob.glob(pat))
        if matches:
            return matches[0]
    return None


def _audit_headers(headers_path: Path) -> list[str]:
    errors: list[str] = []
    text = headers_path.read_text(encoding="utf-8")
    csp_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip().lower().startswith("content-security-policy:")
    ]
    if not csp_lines:
        return ["Missing Content-Security-Policy in site/_headers"]
    csp = csp_lines[0]
    for required in (
        "default-src 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
    ):
        if required not in csp:
            errors.append(f"CSP missing required directive: {required}")
    return errors


def _audit_lang_button(html_path: Path, audit: _DocsHtmlAudit) -> list[str]:
    if not audit.lang_buttons:
        return [f"{html_path}: missing accessible language switcher button"]
    btn = audit.lang_buttons[0]
    errors: list[str] = []
    if btn.get("type") != "button":
        errors.append(f"{html_path}: language button missing type='button'")
    if btn.get("aria-expanded") not in {"true", "false"}:
        errors.append(f"{html_path}: language button missing aria-expanded")
    return errors


def _audit_html_page(
    html_path: Path, expected_xdef_suffix: str
) -> tuple[list[str], int]:
    audit = _DocsHtmlAudit()
    audit.feed(html_path.read_text(encoding="utf-8"))
    errors = _audit_lang_button(html_path, audit)
    if not audit.select_lists or audit.select_lists[0].get("role") != "list":
        errors.append(f"{html_path}: .md-select__list missing role='list'")
    if not audit.x_default_hrefs or not audit.x_default_hrefs[0].endswith(
        expected_xdef_suffix
    ):
        errors.append(
            f"{html_path}: x-default hreflang {audit.x_default_hrefs!r} "
            f"does not end with {expected_xdef_suffix!r}"
        )
    return errors, audit.inline_script_count


def _audit_targets(
    targets: list[tuple[Path, str]], chromium: str | None
) -> tuple[list[str], int]:
    errors: list[str] = []
    inline_scripts = 0
    for html_path, suffix in targets:
        if not html_path.is_file():
            errors.append(f"Missing rendered page: {html_path}")
            continue
        page_errors, count = _audit_html_page(html_path, suffix)
        errors.extend(page_errors)
        inline_scripts += count
        if chromium is not None:
            errors.extend(_smoke_chromium_dump(chromium, html_path))
    return errors, inline_scripts


def _smoke_chromium_dump(chromium: str, html_path: Path) -> list[str]:
    uri = html_path.resolve().as_uri()
    cmd = [
        chromium,
        "--headless",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--dump-dom",
        uri,
    ]
    res = subprocess.run(  # noqa: S603  # nosec B603
        cmd, capture_output=True, text=True, timeout=30, check=False
    )
    if res.returncode != 0 or "<html" not in res.stdout.lower():
        return [
            f"Chromium failed to render {html_path}: rc={res.returncode} "
            f"{res.stderr.strip()[:200]}"
        ]
    return []


def main() -> int:
    """Validate built site/ EN/ES pages, a11y attributes, x-default, and CSP."""
    site_dir = Path("site")
    if not site_dir.is_dir():
        print("Error: site/ directory missing; run docs-build first.", file=sys.stderr)
        return 2
    targets = [
        (site_dir / "index.html", "/"),
        (site_dir / "es" / "index.html", "/"),
        (site_dir / "guides" / "configuration" / "index.html", "guides/configuration/"),
        (
            site_dir / "es" / "guides" / "configuration" / "index.html",
            "guides/configuration/",
        ),
    ]
    chromium = _find_chromium() if os.environ.get("DOCS_SKIP_BROWSER") != "1" else None
    target_errors, inline_scripts = _audit_targets(targets, chromium)
    errors = _audit_headers(site_dir / "_headers") + target_errors
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    browser_note = f"chromium={chromium}" if chromium else "html-only"
    print(
        f"OK: rendered EN/ES docs verified ({len(targets)} pages, "
        f"inline_scripts={inline_scripts}, {browser_note})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
