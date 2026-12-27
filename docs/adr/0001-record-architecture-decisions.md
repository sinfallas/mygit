# 0001. Architecture Decisions, Security Posture & Packaging Compatibility (`v2.6.0`)

- **Date:** 2026-12-27
- **Status:** Accepted

## Context
`mygit-cli` (`v2.6.0`, stacks: `python, bash-scripts`) operates at QA-11X `enterprise` tier (`v3.27.0`) and is distributed both via PyPI (`mygit-cli`) and Ubuntu 24.04/26.04 LTS Launchpad PPA (`mygit`). A full repository audit identified five architectural trade-offs requiring explicit, durable decisions.

## Decisions

1. **Enterprise PR CI Parity:** Keep `.github/workflows/qa-11x-pr.yml` and `.github/CODEOWNERS` active as read-only PR verification mirroring local Rule Zero Docker QA (`qa-lint`, `qa-unit`, `qa-integration`, `qa-bats`, `auditar-infra.sh`, FINOS CALM validation, `qa-mutation`). Release publishing (`PyPI` / `Launchpad`) remains strictly maintainer-driven locally.
2. **Trust-Tiered Git Subprocess Hardening (`git_runner.py`):** Always inject `protocol.ext.allow=never`, `core.fsmonitor=false`, and safe `core.sshCommand` (both TTY and non-TTY). Inject `core.hooksPath=/dev/null` by default on untrusted/read-only/mirror/clone operations (`allow_repo_hooks=False`), while explicitly enabling `allow_repo_hooks=True` on local user mutating commands (`up`, `sup`, `push`, `release tag`) so developer `pre-commit`/`pre-push` hooks continue working as expected.
3. **Explicit Self-Hosted Private Network Opt-In (`allow_private_network`):** Keep global-IP-only pre-DNS pinning as the fail-closed default for all providers and `[notifications]`, add explicit `allow_private_network = false` opt-in for self-hosted RFC1918/CGNAT/ULA instances, preserve real TLS SNI on IP-pinned sockets, permit at most `3` same-origin redirects with per-hop DNS re-validation, and ALWAYS block cloud metadata endpoints (`169.254.0.0/16`, `100.100.100.200/32`, `fd00:ec2::254/128`).
4. **Official POSIX Platform Scope:** Declare official support for POSIX platforms (**Linux & macOS**; Windows via WSL2) in `pyproject.toml` and `README.md`, matching POSIX primitives (`fcntl`, `O_NOFOLLOW`, `os.killpg`, `chmod 0600`).
5. **Ubuntu 24.04 PPA `setuptools>=68.0` Packaging Transition Plan:** Retain `requires = ["setuptools>=68.0"]` and `license = { text = "GPL-2.0-only" }` in `pyproject.toml` (with `python3-pytest` in `debian/control`) so Launchpad builds succeed cleanly on Ubuntu 24.04 LTS (`python3-setuptools 68.1.2`) while also building cleanly on `setuptools 84.x` (`uv build`). **Migration trigger:** migrate back to PEP 639 `license = "GPL-2.0-only"` + `license-files` (`setuptools>=77.0`) prior to setuptools' `2027-02-18` deprecation deadline or once Ubuntu 24.04 PPA builds are retired/backported.

## Consequences
- Zero breaking changes for self-hosted GitLab/Forgejo/ntfy operators and Ubuntu 24.04 PPA users.
- Strong defense-in-depth against SSRF/DNS rebinding, untrusted repository hooks/SSH injection, staged index leaks, and symlink escapes.
- Clear, auditable architectural context for engineers and AI coding agents.
