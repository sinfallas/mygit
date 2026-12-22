# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com>
"""Unit verification for canonical docs-11x links and standalone site retirement (REQ-044)."""

from __future__ import annotations

import tomllib
from pathlib import Path

from mygit.agent_init import build_agent_snippet
from mygit.cli_parser import build_parser
from mygit.doctor import DEFAULT_CONFIG_TEMPLATE

REPO_ROOT = Path(__file__).resolve().parents[2]
CANONICAL_DOCS_EN = "https://docs-11x.tecnoconsultores.net/mygit/"
CANONICAL_DOCS_ES = "https://docs-11x.tecnoconsultores.net/es/mygit/"
CANONICAL_LLMS_TXT = "https://docs-11x.tecnoconsultores.net/llms.txt"
CANONICAL_LLMS_FULL = "https://docs-11x.tecnoconsultores.net/llms-full.txt"

RETIRED_STANDALONE_PATHS = (
    "website",
    "zensical.toml",
    "zensical.es.toml",
    "wrangler.toml",
    "docker-compose.docs.yml",
    "scripts/generate-llms-txt.py",
    "scripts/deploy-cloudflare.sh",
    "scripts/verify-docs-site.py",
)


def test_req_044_readme_packaging_and_cli_use_canonical_docs_11x_urls() -> None:
    """REQ-044: README, packaging metadata, and CLI templates link to docs-11x."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert len(readme.splitlines()) <= 160
    assert CANONICAL_DOCS_EN in readme
    assert CANONICAL_DOCS_ES in readme
    assert CANONICAL_LLMS_TXT in readme
    assert CANONICAL_LLMS_FULL in readme
    assert "](website/" not in readme
    assert "](docs/" not in readme
    assert "https://mygit.sinfallas.org" not in readme

    pyproject = tomllib.loads(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    urls = pyproject["project"]["urls"]
    assert urls["Homepage"] == CANONICAL_DOCS_EN
    assert urls["Documentation"] == CANONICAL_DOCS_EN

    debian_control = (REPO_ROOT / "debian" / "control").read_text(encoding="utf-8")
    assert f"Homepage: {CANONICAL_DOCS_EN}" in debian_control

    assert CANONICAL_DOCS_EN in build_parser().format_help()
    assert f"{CANONICAL_DOCS_EN}guides/configuration/" in DEFAULT_CONFIG_TEMPLATE
    assert CANONICAL_LLMS_TXT in build_agent_snippet("agents-md")


def test_req_044_standalone_docs_site_retired_and_zero_github_actions() -> None:
    """REQ-044: Legacy Zensical/Cloudflare files are removed and zero GH Actions exist."""
    for rel in RETIRED_STANDALONE_PATHS:
        assert not (REPO_ROOT / rel).exists(), (
            f"Retired docs artifact still present: {rel}"
        )

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "CLOUDFLARE_API_TOKEN" not in env_example
    assert "UV_PUBLISH_TOKEN=" in env_example

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "docs-deploy:" not in makefile
    assert "verify-docs-site.py" not in makefile

    workflows_dir = REPO_ROOT / ".github" / "workflows"
    if workflows_dir.exists():
        workflow_names = {p.name for p in workflows_dir.iterdir()}
        assert not any(
            "docs" in name.lower() or "pages" in name.lower() for name in workflow_names
        )
