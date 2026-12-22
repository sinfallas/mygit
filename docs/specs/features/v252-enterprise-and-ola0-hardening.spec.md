# EARS Specification — `mygit` Enterprise Governance & Ola 0 Security Hardening

- **Status:** APPROVED
- **Standard:** QA-11X v3.24 (Enterprise)
- **Scope:** `SEG-01`, `SEG-19`, `SEG-20`, `ARQ-06`, `QA-09`, `QA-11`

## EARS Requirements

- **REQ-041:** IF `mygit.http_client` resolves a hostname to any non-global, private, CGNAT, loopback, metadata, or IPv4-mapped IPv6 address, THEN it SHALL reject the request fail-closed before connecting and connect directly to the validated IP while preserving TLS SNI.
- **REQ-042:** IF a file passed to `seed_worktree_files` or `safety.py` is a symlink or contains secret patterns (including `npm_` tokens), THEN `mygit` SHALL reject it fail-closed using `O_NOFOLLOW` regular-file verification.
- **REQ-043:** When executing Git subprocesses (`git_runner.py`), `mygit` SHALL inject `core.hooksPath=/dev/null`, `protocol.ext.allow=never`, `core.fsmonitor=false`, and safe `core.sshCommand` via `GIT_CONFIG_*` environment variables.
- **REQ-044:** All packaging artifacts (`debian/*`), `__main__.py`, and shell scripts (`scripts/*.sh`, `instalar-hooks.sh`) SHALL be covered by automated tests with zero orphan web scripts (`audit-edge.sh`, `auditar-pagespeed.sh`).
- **REQ-045:** `mygit` SHALL operate at `enterprise` tier with FINOS CALM (`architecture/mygit.calm.json`), `.agents/boundaries.json`, `CODEOWNERS`, PR workflow, Thin-Repo layout, and blocking mutation testing (`MSI >= 80%`).

## Conformance Matrix

| REQ-ID | Priority | Status | Implementation | Verification Test | Notes |
| --- | --- | --- | --- | --- | --- |
| REQ-041 | MUST | PASS | `src/mygit/http_client.py:L90` | `tests/unit/test_ola0_hardening.unit.py:L39` | Pre-DNS SSRF + IPv4-mapped IPv6 + SNI |
| REQ-042 | MUST | PASS | `src/mygit/worktree_ops.py:L90` | `tests/unit/test_ola0_hardening.unit.py:L66` | O_NOFOLLOW + content secret scan |
| REQ-043 | MUST | PASS | `src/mygit/git_runner.py:L109` | `tests/unit/test_ola0_hardening.unit.py:L129` | Neutralize malicious repo hooks/ssh |
| REQ-044 | MUST | PASS | `src/mygit/__main__.py:L1` | `tests/unit/test_ola0_hardening.unit.py:L153` | __main__, debian/*, BATS+kcov |
| REQ-045 | MUST | PASS | `.qa-11x.json:L1` | `tests/unit/test_ola0_hardening.unit.py:L177` | Enterprise promotion & Thin-Repo |
