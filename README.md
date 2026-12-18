# mygit v2

A zero-dependency **Python 3.11+ stdlib** CLI for daily Git workflows, multi-remote pushes, direction-agnostic multi-forge mirroring (GitHub, GitLab, Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh`, and local bare backups), parallel worktrees, SemVer releases, and token-efficient AI coding agent automation.

- **Web Documentation:** [English (`https://mygit.sinfallas.org/`)](https://mygit.sinfallas.org/) · [Español (`https://mygit.sinfallas.org/es/`)](https://mygit.sinfallas.org/es/)
- **AI / LLM Index:** [llms.txt](https://mygit.sinfallas.org/llms.txt) · [llms-full.txt](https://mygit.sinfallas.org/llms-full.txt)
- **Packages:** [PyPI (`mygit-cli`)](https://pypi.org/project/mygit-cli/) · [Ubuntu PPA (`ppa:sinfallas/stuff`)](https://launchpad.net/~sinfallas/+archive/ubuntu/stuff)

## Requirements

- `python3 >= 3.11` (zero external runtime dependencies)
- `git`
- `ssh` (for Git transport) and `gnupg` (optional, for GPG-signed commits/tags via `sup` / `--sign`)

## Installation

### Ubuntu 24.04 LTS & Ubuntu 26.04 LTS (Launchpad PPA)

```bash
sudo add-apt-repository ppa:sinfallas/stuff
sudo apt update
sudo apt install mygit
```

### PyPI (`mygit-cli`) — Linux, macOS & Windows

```bash
# Recommended isolated CLI installs:
uv tool install mygit-cli
# or:
pipx install mygit-cli

# Ephemeral run without installing:
uvx --from mygit-cli mygit --help

# Or via pip:
pip install --user mygit-cli
```

### From a Local Source Checkout

```bash
pip install --no-build-isolation .
# Or execute directly via the root launcher:
./mygit --help
```

Keep `mygit` up to date with `mygit upgrade` (`mygit upgrade --check` for read-only status) on PyPI installs, or `sudo apt update && sudo apt upgrade mygit` on Ubuntu PPA installs. See the [Installation Guide](https://mygit.sinfallas.org/getting-started/installation/).

## Quick Start

Most everyday commands work immediately inside any Git repository without creating a `config.toml`:

```bash
mygit up "feat: add login"       # Safety scan + commit + push current branch
mygit refresh                    # Fetch --all --prune + pull --rebase --autostash
mygit context                    # Concise human summary of branch, dirty counts & sync state
mygit diff-summary               # List touched files (+ins/-del), skipping lockfiles/binaries
mygit status-all                 # Inspect every Git repo in the current folder
mygit rel start feat             # Start collision-free release/vX.Y.Z branch
mygit rel tag --push             # Create verbatim Conventional-Commit tag & push branch + tag
mygit upgrade --check            # Check PyPI for a newer release
```

For multi-forge mirroring or custom defaults (such as raising `git_timeout_sec` for repositories with long `pre-push` hooks), configure `~/.config/mygit/config.toml` (`chmod 600`) — either minimally or via `mygit init` — verify with `mygit doctor`, and audit with `mygit mirror status` before running `mygit mirror sync`. Full section-by-section reference: [Configuration (`config.toml`)](https://mygit.sinfallas.org/guides/configuration/) ([Español](https://mygit.sinfallas.org/es/guides/configuration/)).

## AI Coding Agents (Token-Efficient JSON)

Discover capabilities, fetch compact byte-capped Git views (`--json`), or install an instruction block into `AGENTS.md` / `CLAUDE.md` / `.cursorrules`:

```bash
command -v mygit && mygit capabilities --command release --json
mygit context --recent 5 --with-diff-stat --json
mygit diff-summary --json
mygit agent-init --format agents-md --write AGENTS.md --json
```

Export `MYGIT_READ_ONLY=1` in read-only subagents so every mutating command aborts immediately with exit code `6`. Full decision matrix, JSON envelope contract, and prompt snippet: [AI Coding Agent Playbook](https://mygit.sinfallas.org/ai-agents/playbook/).

## Documentation Map

Full bilingual documentation is published at **[https://mygit.sinfallas.org/](https://mygit.sinfallas.org/)** (English) and **[https://mygit.sinfallas.org/es/](https://mygit.sinfallas.org/es/)** (Español):

| Guide | English | Español |
| :--- | :--- | :--- |
| Installation & Upgrades | [Installation](https://mygit.sinfallas.org/getting-started/installation/) | [Instalación](https://mygit.sinfallas.org/es/getting-started/installation/) |
| Quick Start | [Quick Start](https://mygit.sinfallas.org/getting-started/quick-start/) | [Inicio rápido](https://mygit.sinfallas.org/es/getting-started/quick-start/) |
| Why `mygit`? (Comparison) | [Why `mygit`?](https://mygit.sinfallas.org/getting-started/why-mygit/) | [¿Por qué `mygit`?](https://mygit.sinfallas.org/es/getting-started/why-mygit/) |
| Declarative Configuration (`config.toml`) | [Configuration](https://mygit.sinfallas.org/guides/configuration/) | [Configuración](https://mygit.sinfallas.org/es/guides/configuration/) |
| Multi-Forge Mirroring & Timers | [Mirroring](https://mygit.sinfallas.org/guides/mirroring/) | [Espejado](https://mygit.sinfallas.org/es/guides/mirroring/) |
| SemVer Releases & Worktrees | [Releases & Worktrees](https://mygit.sinfallas.org/guides/releases-and-worktrees/) | [Releases y Worktrees](https://mygit.sinfallas.org/es/guides/releases-and-worktrees/) |
| Command Reference | [Commands](https://mygit.sinfallas.org/reference/commands/) | [Comandos](https://mygit.sinfallas.org/es/reference/commands/) |
| Semantic Exit Codes (`0`, `1`, `2`, `4`, `5`, `6`) | [Exit Codes](https://mygit.sinfallas.org/reference/exit-codes/) | [Códigos de salida](https://mygit.sinfallas.org/es/reference/exit-codes/) |
| AI Coding Agent Playbook | [AI Playbook](https://mygit.sinfallas.org/ai-agents/playbook/) | [Guía IA](https://mygit.sinfallas.org/es/ai-agents/playbook/) |

## Testing, Security & License

- **Testing Strategy:** [TESTING.md](https://github.com/sinfallas/mygit/blob/master/TESTING.md) (offline ephemeral Docker QA + `make docs-build` / `make docs-check` / `make docs-deploy`).
- **Security Policy:** [SECURITY.md](https://github.com/sinfallas/mygit/blob/master/SECURITY.md).
- **Release History:** [CHANGELOG.md](https://github.com/sinfallas/mygit/blob/master/CHANGELOG.md).
- **License:** GNU General Public License v2.0 only (`GPL-2.0-only`) — see [LICENSE](https://github.com/sinfallas/mygit/blob/master/LICENSE).
