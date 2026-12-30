# SPDX-License-Identifier: GPL-2.0-only
<!-- QA-11X Enterprise Governance -->

# 🤖 AI Agent Directives & Technical Governance — mygit

<!-- QA_11X_MCP_CONNECTOR_START -->
## 🤖 QA 11X Thin-Repo Connector (`@sinfallas/mcp-qa-11x`)

Project `mygit` enforces **Enterprise QA-11X** (`v3.30.1`, stacks: `python, bash-scripts`). Do NOT duplicate global skills/rules locally in `.agents/`.

- **Language Policy:** Interact in the user's prompt language; write commits, code, specs, and repo docs (`README.md`, `CHANGELOG.md`, `TESTING.md`, `SECURITY.md`, `.agents/**`) in **English**.
- **Tier & Routing (`qa-11x-architect` + MCP `qa-11x`):** Announce `[QA-11X | Tier: enterprise | Path: <DOCS_ONLY|MICRO_CHANGE|FULL_11X>]` (`.qa-11x.json` v3; sync `CHANGELOG`/`TESTING`/`ROADMAP` pre-commit). Paths: `DOCS_ONLY` (`0` Docker), `MICRO_CHANGE` (`<=3` files), `FULL_11X` (`/plan` + `session_flight_recorder`).
- **Gates:** (1) **Rule Zero** — tests/linters/builds in non-root ephemeral Docker (`run_ephemeral_qa`/`make`, serialized 1 container at a time; zero parallel subagent `docker run`; `--rm --restart=no --network none` offline); (2) **AST-First & Objective Critique** — `inspect_ast_blast_radius` before edits, skip praise, verify premises; (3) **`QA-TEST-SYNC-01`** — co-evolve unit (`>=95%`), integration, BATS (`kcov >= 75%`), and 9-module `mutmut` (`MSI >= 80%`); (4) **`QA-GIT-GATE-01`** — `certify_11x_gate`, `clean_workspace_11x` (caches; keep reports/images), local `git commit` only (NEVER auto-`git push`).
<!-- QA_11X_MCP_CONNECTOR_END -->
