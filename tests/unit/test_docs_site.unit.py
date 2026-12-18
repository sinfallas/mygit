# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com>
"""Unit verification for Zensical documentation site, llms.txt, and Cloudflare Pages deploy."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_ROOT = REPO_ROOT / "website" / "docs"
DOCS_ES_ROOT = REPO_ROOT / "website" / "docs-es"
ZENSICAL_TOML = REPO_ROOT / "zensical.toml"
ZENSICAL_ES_TOML = REPO_ROOT / "zensical.es.toml"
LLMS_SCRIPT = REPO_ROOT / "scripts" / "generate-llms-txt.py"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-cloudflare.sh"

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_SECRET_LEAK_RE = re.compile(
    r"(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|pypi-AgE[A-Za-z0-9_-]{16,}|"
    r"BEGIN [A-Z ]*PRIVATE KEY)"
)


def _load_llms_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_llms_txt", LLMS_SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _iter_nav_value(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return _iter_nav_paths(value)
    return []


def _iter_nav_paths(nav: list[object]) -> list[str]:
    paths: list[str] = []
    for item in nav:
        if isinstance(item, dict):
            for value in item.values():
                paths.extend(_iter_nav_value(value))
    return paths


def test_req_042_zensical_config_and_nav_isolation(tmp_path: Path) -> None:
    """REQ-042: zensical.toml defines canonical URL, isolated docs_dir, theme, and valid nav."""
    data = tomllib.loads(ZENSICAL_TOML.read_text(encoding="utf-8"))
    project = data["project"]
    assert project["site_url"] == "https://mygit.sinfallas.org/"
    assert project["docs_dir"] == "website/docs"
    assert project["site_dir"] == "site"

    features = set(project["theme"]["features"])
    assert {"content.code.copy", "navigation.instant", "search.highlight"} <= features
    assert project["theme"]["font"] is False
    assert project["theme"]["custom_dir"] == "website/overrides"
    assert "stylesheets/extra.css" in project["extra_css"]
    assert (
        project["markdown_extensions"]["pymdownx"]["highlight"]["anchor_linenums"]
        is False
    )
    assert (DOCS_ROOT / "stylesheets" / "extra.css").is_file()
    source_override = (
        REPO_ROOT / "website" / "overrides" / "partials" / "source.html"
    ).read_text(encoding="utf-8")
    assert 'data-md-component="source"' not in source_override
    schemes = {p.get("scheme") for p in project["theme"]["palette"] if "scheme" in p}
    assert {"default", "slate"} <= schemes

    nav_paths = _iter_nav_paths(project["nav"])
    assert len(nav_paths) >= 11
    for rel in nav_paths:
        assert "specs" not in Path(rel).parts
        assert (DOCS_ROOT / rel).is_file(), f"Missing nav page: {rel}"

    # Verify specs dir stays outside docs_dir
    specs_dir = (REPO_ROOT / "docs" / "specs").resolve()
    assert DOCS_ROOT.resolve() not in specs_dir.parents

    # Missing nav target must fail build validation
    mod = _load_llms_module()
    broken_cfg = tmp_path / "zensical.toml"
    (tmp_path / "website" / "docs").mkdir(parents=True)
    broken_cfg.write_text(
        '[project]\nsite_name = "x"\nsite_description = "y"\n'
        'site_url = "https://mygit.sinfallas.org/"\ndocs_dir = "website/docs"\n'
        'nav = [{ "Missing" = "does-not-exist.md" }]\n',
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError):
        mod.build_outputs(broken_cfg)


def test_req_043_generate_llms_txt_deterministic_and_check_mode(tmp_path: Path) -> None:
    """REQ-043: generate-llms-txt.py emits bounded llms.txt & llms-full.txt and fails --check when stale."""
    mod = _load_llms_module()
    assert mod.main(["--config", str(ZENSICAL_TOML), "--check"]) == 0

    llms_txt = (DOCS_ROOT / "llms.txt").read_text(encoding="utf-8")
    llms_full = (DOCS_ROOT / "llms-full.txt").read_text(encoding="utf-8")
    assert len(llms_txt.encode("utf-8")) <= 4096
    assert "https://mygit.sinfallas.org/" in llms_txt
    assert "https://mygit.sinfallas.org/llms-full.txt" in llms_txt
    assert "SPEC-MYGIT" not in llms_txt
    assert "SPEC-MYGIT" not in llms_full
    assert "docs/specs/" not in llms_full

    # Isolated copy tests write + stale --check failure without mutation
    sample_docs = tmp_path / "website" / "docs"
    sample_docs.mkdir(parents=True)
    (sample_docs / "index.md").write_text("# Demo\n\nHello world.\n", encoding="utf-8")
    cfg = tmp_path / "zensical.toml"
    cfg.write_text(
        '[project]\nsite_name = "mygit"\nsite_description = "Test"\n'
        'site_url = "https://mygit.sinfallas.org/"\ndocs_dir = "website/docs"\n'
        'nav = [{ "Home" = "index.md" }]\n',
        encoding="utf-8",
    )
    assert mod.main(["--config", str(cfg), "--check"]) == 1
    assert not (sample_docs / "llms.txt").exists()

    assert mod.main(["--config", str(cfg)]) == 0
    assert mod.main(["--config", str(cfg), "--check"]) == 0

    # Mutating source must make --check fail without overwriting llms.txt
    before = (sample_docs / "llms-full.txt").read_text(encoding="utf-8")
    (sample_docs / "index.md").write_text("# Demo\n\nUpdated body.\n", encoding="utf-8")
    assert mod.main(["--config", str(cfg), "--check"]) == 1
    assert (sample_docs / "llms-full.txt").read_text(encoding="utf-8") == before


def test_req_044_readme_streamlined_and_homepage_synced() -> None:
    """REQ-044: README.md is <= 160 lines with canonical URLs, and Homepage is synced."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    lines = readme.splitlines()
    assert len(lines) <= 160
    assert "https://mygit.sinfallas.org/" in readme
    assert "https://mygit.sinfallas.org/llms.txt" in readme
    assert "https://mygit.sinfallas.org/llms-full.txt" in readme
    assert "](website/" not in readme
    assert "](docs/" not in readme

    pyproject = tomllib.loads(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    urls = pyproject["project"]["urls"]
    assert urls["Homepage"] == "https://mygit.sinfallas.org/"
    assert urls["Documentation"] == "https://mygit.sinfallas.org/"

    debian_control = (REPO_ROOT / "debian" / "control").read_text(encoding="utf-8")
    assert "Homepage: https://mygit.sinfallas.org/" in debian_control

    from mygit.agent_init import build_agent_snippet
    from mygit.cli_parser import build_parser
    from mygit.doctor import DEFAULT_CONFIG_TEMPLATE

    assert "https://mygit.sinfallas.org/" in build_parser().format_help()
    assert (
        "https://mygit.sinfallas.org/guides/configuration/" in DEFAULT_CONFIG_TEMPLATE
    )
    assert "https://mygit.sinfallas.org/llms.txt" in build_agent_snippet("agents-md")


def test_req_045_docker_compose_docs_hardening_and_zero_github_actions() -> None:
    """REQ-045: docker-compose.docs.yml enforces Rule Zero hardening with zero GitHub Actions."""
    compose = (REPO_ROOT / "docker-compose.docs.yml").read_text(encoding="utf-8")
    assert "zensical/zensical@sha256:" in compose
    assert "read_only: true" in compose
    assert "no-new-privileges:true" in compose
    assert "- ALL" in compose
    assert "network_mode: none" in compose
    assert "127.0.0.1:8000:8000" in compose
    assert "--strict" in compose
    assert 'restart: "no"' in compose

    workflows_dir = REPO_ROOT / ".github" / "workflows"
    assert not workflows_dir.exists() or not any(workflows_dir.iterdir())

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    for target in (
        "docs-llms:",
        "docs-build:",
        "docs-serve:",
        "docs-check:",
        "docs-deploy:",
        "docs-clean:",
    ):
        assert target in makefile


def test_req_046_site_ignored_and_clean_target() -> None:
    """REQ-046: site/ is excluded from Git and Trivy, and docs-clean removes site/."""
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/site/" in gitignore

    trivy = (REPO_ROOT / ".trivy.yaml").read_text(encoding="utf-8")
    assert "**/site" in trivy

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "rm -rf site" in makefile


def test_req_047_markdown_links_and_no_spec_or_secret_leaks() -> None:
    """REQ-047: All internal Markdown links resolve and no specs or secrets leak in public docs."""
    md_files = sorted(DOCS_ROOT.rglob("*.md"))
    assert len(md_files) >= 11
    for md_file in md_files:
        raw = md_file.read_text(encoding="utf-8")
        assert "docs/specs/" not in raw, f"Spec path leaked in {md_file}"
        assert "SPEC-MYGIT-" not in raw, f"Spec ID leaked in {md_file}"
        assert _SECRET_LEAK_RE.search(raw) is None, (
            f"Secret pattern leaked in {md_file}"
        )

        stripped = _FENCE_RE.sub("", raw)
        for match in _MD_LINK_RE.finditer(stripped):
            target = match.group(1).strip().split("#", 1)[0]
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (md_file.parent / target).resolve()
            assert DOCS_ROOT.resolve() in resolved.parents, (
                f"Link escapes docs: {target}"
            )
            assert resolved.is_file(), f"Broken relative link '{target}' in {md_file}"


def test_req_048_cloudflare_pages_artifacts_and_deploy_script_guardrails(
    tmp_path: Path,
) -> None:
    """REQ-048: Cloudflare Pages config, headers, hardened deployer, and script exit-2 guards."""
    wrangler = tomllib.loads((REPO_ROOT / "wrangler.toml").read_text(encoding="utf-8"))
    assert wrangler["name"] == "mygit"
    assert wrangler["pages_build_output_dir"] == "site"

    headers = (DOCS_ROOT / "_headers").read_text(encoding="utf-8")
    for expected in (
        "X-Content-Type-Options: nosniff",
        "X-Frame-Options: DENY",
        "Referrer-Policy:",
        "Permissions-Policy:",
        "Strict-Transport-Security:",
        "Content-Security-Policy:",
        "https://static.cloudflareinsights.com",
        "/llms.txt",
        "/llms-full.txt",
        "Content-Type: text/plain; charset=utf-8",
    ):
        assert expected in headers

    dockerfile = (REPO_ROOT / "website" / "deployer" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "@sha256:" in dockerfile
    assert "USER appuser" in dockerfile
    assert "pnpm install --frozen-lockfile" in dockerfile
    assert "/app/.wrangler" in dockerfile
    assert "/app/node_modules/.cache/wrangler" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/app/node_modules/.cache/wrangler" in DEPLOY_SCRIPT.read_text(
        encoding="utf-8"
    )
    assert (REPO_ROOT / "website" / "deployer" / "pnpm-lock.yaml").is_file()
    assert "ignore-scripts=true" in (
        REPO_ROOT / "website" / "deployer" / ".npmrc"
    ).read_text(encoding="utf-8")

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "CLOUDFLARE_API_TOKEN=" in env_example
    assert "CLOUDFLARE_ACCOUNT_ID=" in env_example

    # Executable bit (QA-GIT-MODE-01)
    assert DEPLOY_SCRIPT.stat().st_mode & stat.S_IXUSR
    assert LLMS_SCRIPT.stat().st_mode & stat.S_IXUSR

    help_res = subprocess.run(
        [str(DEPLOY_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_res.returncode == 0

    # Insecure 0644 env file must fail fast with exit code 2 before Docker
    bad_env = tmp_path / ".env.cloudflare"
    bad_env.write_text("CLOUDFLARE_API_TOKEN=dummy\n", encoding="utf-8")
    os.chmod(bad_env, 0o644)
    perm_res = subprocess.run(
        [str(DEPLOY_SCRIPT), "--dry-run", "--env-file", str(bad_env)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert perm_res.returncode == 2
    assert "Insecure permissions" in perm_res.stderr

    # Missing site/ artifacts in isolated copy must fail fast with exit code 2
    fake_root = tmp_path / "repo"
    (fake_root / "scripts").mkdir(parents=True)
    fake_script = fake_root / "scripts" / "deploy-cloudflare.sh"
    shutil.copy2(DEPLOY_SCRIPT, fake_script)
    shutil.copy2(REPO_ROOT / "wrangler.toml", fake_root / "wrangler.toml")
    miss_res = subprocess.run(
        [str(fake_script), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert miss_res.returncode == 2
    assert "missing or empty" in miss_res.stderr


def _assert_markdown_tree_clean(docs_root: Path) -> list[Path]:
    md_files = sorted(docs_root.rglob("*.md"))
    assert len(md_files) >= 11
    for md_file in md_files:
        raw = md_file.read_text(encoding="utf-8")
        assert "docs/specs/" not in raw, f"Spec path leaked in {md_file}"
        assert "SPEC-MYGIT-" not in raw, f"Spec ID leaked in {md_file}"
        assert _SECRET_LEAK_RE.search(raw) is None, (
            f"Secret pattern leaked in {md_file}"
        )

        stripped = _FENCE_RE.sub("", raw)
        for match in _MD_LINK_RE.finditer(stripped):
            target = match.group(1).strip().split("#", 1)[0]
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (md_file.parent / target).resolve()
            assert docs_root.resolve() in resolved.parents, (
                f"Link escapes docs: {target}"
            )
            assert resolved.is_file(), f"Broken relative link '{target}' in {md_file}"
    return md_files


def test_req_049_bilingual_spanish_site_parity_and_build_guards(
    tmp_path: Path,
) -> None:
    """REQ-049: EN (/) + ES (/es/) dual Zensical config, 1:1 parity, SEO, and deploy guards."""
    en_project = tomllib.loads(ZENSICAL_TOML.read_text(encoding="utf-8"))["project"]
    es_project = tomllib.loads(ZENSICAL_ES_TOML.read_text(encoding="utf-8"))["project"]

    expected_alternate = [
        {"name": "English", "link": "https://mygit.sinfallas.org/", "lang": "en"},
        {"name": "Español", "link": "https://mygit.sinfallas.org/es/", "lang": "es"},
    ]
    assert en_project["extra"]["alternate"] == expected_alternate
    assert es_project["extra"]["alternate"] == expected_alternate

    assert es_project["site_url"] == "https://mygit.sinfallas.org/es/"
    assert es_project["docs_dir"] == "website/docs-es"
    assert es_project["site_dir"] == "site/es"
    assert es_project["edit_uri"] == "edit/master/website/docs-es/"
    assert es_project["theme"]["language"] == "es"
    assert es_project["theme"]["font"] is False
    assert es_project["theme"]["custom_dir"] == "website/overrides"
    assert "stylesheets/extra.css" in es_project["extra_css"]
    assert (
        es_project["markdown_extensions"]["pymdownx"]["highlight"]["anchor_linenums"]
        is False
    )
    es_schemes = {
        p.get("scheme") for p in es_project["theme"]["palette"] if "scheme" in p
    }
    assert {"default", "slate"} <= es_schemes

    en_nav = _iter_nav_paths(en_project["nav"])
    es_nav = _iter_nav_paths(es_project["nav"])
    assert es_nav == en_nav
    for rel in es_nav:
        assert (DOCS_ES_ROOT / rel).is_file(), f"Missing ES nav page: {rel}"

    en_rel_md = sorted(str(p.relative_to(DOCS_ROOT)) for p in DOCS_ROOT.rglob("*.md"))
    es_rel_md = sorted(
        str(p.relative_to(DOCS_ES_ROOT))
        for p in _assert_markdown_tree_clean(DOCS_ES_ROOT)
    )
    assert es_rel_md == en_rel_md

    assert (DOCS_ES_ROOT / "stylesheets" / "extra.css").read_bytes() == (
        DOCS_ROOT / "stylesheets" / "extra.css"
    ).read_bytes()
    for root_only in ("llms.txt", "llms-full.txt", "_headers", "robots.txt"):
        assert not (DOCS_ES_ROOT / root_only).exists()

    main_override = (REPO_ROOT / "website" / "overrides" / "main.html").read_text(
        encoding="utf-8"
    )
    assert 'hreflang="x-default"' in main_override
    assert "https://mygit.sinfallas.org/" in main_override

    alt_override = (
        REPO_ROOT / "website" / "overrides" / "partials" / "alternate.html"
    ).read_text(encoding="utf-8")
    assert 'aria-current="page"' in alt_override
    assert 'lang="{{ alt.lang }}"' in alt_override

    robots = (DOCS_ROOT / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://mygit.sinfallas.org/sitemap.xml" in robots
    assert "Sitemap: https://mygit.sinfallas.org/es/sitemap.xml" in robots

    headers = (DOCS_ROOT / "_headers").read_text(encoding="utf-8")
    assert "/es/assets/*" in headers

    compose = (REPO_ROOT / "docker-compose.docs.yml").read_text(encoding="utf-8")
    assert "docs-build-es:" in compose
    assert "docs-serve-es:" in compose
    assert "zensical.es.toml" in compose

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "docs-build-es" in makefile
    assert "docs-serve-es:" in makefile
    assert "site/es/index.html" in makefile
    assert "site/es/sitemap.xml" in makefile

    # Deployer must reject site/ when EN artifacts exist but site/es/index.html is missing
    fake_root = tmp_path / "repo_es_missing"
    (fake_root / "scripts").mkdir(parents=True)
    (fake_root / "site").mkdir(parents=True)
    fake_script = fake_root / "scripts" / "deploy-cloudflare.sh"
    shutil.copy2(DEPLOY_SCRIPT, fake_script)
    shutil.copy2(REPO_ROOT / "wrangler.toml", fake_root / "wrangler.toml")
    for rel in ("index.html", "_headers", "llms.txt", "llms-full.txt"):
        (fake_root / "site" / rel).write_text("ok\n", encoding="utf-8")
    miss_es = subprocess.run(
        [str(fake_script), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert miss_es.returncode == 2
    assert "es/index.html" in miss_es.stderr
