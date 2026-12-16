# SPDX-License-Identifier: GPL-2.0-only
<!-- QA-11X Standard Governance -->

# 🤖 AI Agent Directives & Technical Governance — mygit

<!-- QA_11X_MCP_CONNECTOR_START -->
## 🤖 QA 11X Thin-Repo Connector (`@sinfallas/mcp-qa-11x`)

Project `mygit` enforces **Standard QA-11X** (stacks: `python`). Do NOT duplicate global skills/rules locally in `.agents/`.

- **Language Policy:** Interact, explain reasoning, and write commits/docs strictly in **Spanish** (keep AGENTS.md & .agents/** concise English).
- **Tier & Routing (`qa-11x-architect` + MCP `qa-11x`):** Announce `[QA-11X | Tier: <tier> | Path: <DOCS_ONLY|MICRO_CHANGE|FULL_11X>]` (`.qa-11x.json` v3; default `standard`; ask once if `!tierConfirmedByUser`/missing gov docs; `/plan` reads `<=80L`; sync `CHANGELOG`/`TESTING`/`ROADMAP` pre-commit). Paths: `DOCS_ONLY` (`0` Docker), `MICRO_CHANGE` (`<=3` files), `FULL_11X` (`/plan` + `session_flight_recorder`).
- **Gates:** (1) **Rule Zero** — tests/linters/migrations in non-root ephemeral Docker (`run_ephemeral_qa`/`make`, serialized 1 container at a time; zero parallel subagent `docker run`; `--rm --restart=no --network none` offline); (2) **AST-First & Objective Critique** — `inspect_ast_blast_radius` before edits, skip praise, verify premises; (3) **`QA-TEST-SYNC-01`** — co-evolve unit (`>=95%`), BATS & Karate; (4) **`QA-GIT-GATE-01`** — `certify_11x_gate`, `clean_workspace_11x` (caches; keep reports/images), local `git commit` only (NEVER auto-`git push`).
<!-- QA_11X_MCP_CONNECTOR_END -->
