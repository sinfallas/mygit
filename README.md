# mygit v2

A zero-dependency **Python 3.11+ stdlib** CLI for daily Git workflows, multi-remote pushes, direction-agnostic multi-forge mirroring (GitHub, GitLab, Forgejo/Codeberg/Gitea, Bitbucket Cloud, `generic-ssh`, and local bare backups), parallel worktrees, SemVer releases, and token-efficient AI coding agent automation.

- **Web Documentation (Docs-11X):** [English (`https://docs-11x.tecnoconsultores.net/mygit/`)](https://docs-11x.tecnoconsultores.net/mygit/) · [Español (`https://docs-11x.tecnoconsultores.net/es/mygit/`)](https://docs-11x.tecnoconsultores.net/es/mygit/)
- **AI / LLM Index:** [llms.txt](https://docs-11x.tecnoconsultores.net/llms.txt) · [llms-full.txt](https://docs-11x.tecnoconsultores.net/llms-full.txt)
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

### PyPI (`mygit-cli`) — Linux & macOS (Windows via WSL2)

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

Keep `mygit` up to date with `mygit upgrade` (`mygit upgrade --check` for read-only status) on PyPI installs, or `sudo apt update && sudo apt upgrade mygit` on Ubuntu PPA installs. See the [Installation Guide](https://docs-11x.tecnoconsultores.net/mygit/getting-started/installation/).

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

For multi-forge mirroring or custom defaults (such as raising `git_timeout_sec` for repositories with long `pre-push` hooks), configure `~/.config/mygit/config.toml` (`chmod 600`) — either minimally or via `mygit init` — verify with `mygit doctor`, and audit with `mygit mirror status` before running `mygit mirror sync`. Full section-by-section reference: [Configuration (`config.toml`)](https://docs-11x.tecnoconsultores.net/mygit/guides/configuration/) ([Español](https://docs-11x.tecnoconsultores.net/es/mygit/guides/configuration/)).

## AI Coding Agents (Token-Efficient JSON)

Discover capabilities, fetch compact byte-capped Git views (`--json`), or install an instruction block into `AGENTS.md` / `CLAUDE.md` / `.cursorrules`:

```bash
command -v mygit && mygit capabilities --command release --json
mygit context --recent 5 --with-diff-stat --json
mygit diff-summary --json
mygit agent-init --format agents-md --write AGENTS.md --json
```

Export `MYGIT_READ_ONLY=1` in read-only subagents so every mutating command aborts immediately with exit code `6`. Full decision matrix, JSON envelope contract, and prompt snippet: [AI Coding Agent Playbook](https://docs-11x.tecnoconsultores.net/mygit/ai-agents/playbook/).

## Documentation Map

Full bilingual documentation is published in the unified 11X portal at **[https://docs-11x.tecnoconsultores.net/mygit/](https://docs-11x.tecnoconsultores.net/mygit/)** (English) and **[https://docs-11x.tecnoconsultores.net/es/mygit/](https://docs-11x.tecnoconsultores.net/es/mygit/)** (Español) (`mygit.sinfallas.org` redirects `301` automatically):

| Guide | English | Español |
| :--- | :--- | :--- |
| Installation & Upgrades | [Installation](https://docs-11x.tecnoconsultores.net/mygit/getting-started/installation/) | [Instalación](https://docs-11x.tecnoconsultores.net/es/mygit/getting-started/installation/) |
| Quick Start | [Quick Start](https://docs-11x.tecnoconsultores.net/mygit/getting-started/quick-start/) | [Inicio rápido](https://docs-11x.tecnoconsultores.net/es/mygit/getting-started/quick-start/) |
| Why `mygit`? (Comparison) | [Why `mygit`?](https://docs-11x.tecnoconsultores.net/mygit/getting-started/why-mygit/) | [¿Por qué `mygit`?](https://docs-11x.tecnoconsultores.net/es/mygit/getting-started/why-mygit/) |
| Declarative Configuration (`config.toml`) | [Configuration](https://docs-11x.tecnoconsultores.net/mygit/guides/configuration/) | [Configuración](https://docs-11x.tecnoconsultores.net/es/mygit/guides/configuration/) |
| Multi-Forge Mirroring & Timers | [Mirroring](https://docs-11x.tecnoconsultores.net/mygit/guides/mirroring/) | [Espejado](https://docs-11x.tecnoconsultores.net/es/mygit/guides/mirroring/) |
| SemVer Releases & Worktrees | [Releases & Worktrees](https://docs-11x.tecnoconsultores.net/mygit/guides/releases-and-worktrees/) | [Releases y Worktrees](https://docs-11x.tecnoconsultores.net/es/mygit/guides/releases-and-worktrees/) |
| Command Reference | [Commands](https://docs-11x.tecnoconsultores.net/mygit/reference/commands/) | [Comandos](https://docs-11x.tecnoconsultores.net/es/mygit/reference/commands/) |
| Semantic Exit Codes (`0`, `1`, `2`, `4`, `5`, `6`) | [Exit Codes](https://docs-11x.tecnoconsultores.net/mygit/reference/exit-codes/) | [Códigos de salida](https://docs-11x.tecnoconsultores.net/es/mygit/reference/exit-codes/) |
| AI Coding Agent Playbook | [AI Playbook](https://docs-11x.tecnoconsultores.net/mygit/ai-agents/playbook/) | [Guía IA](https://docs-11x.tecnoconsultores.net/es/mygit/ai-agents/playbook/) |

## Testing, Security & License

- **Testing Strategy:** [TESTING.md](https://github.com/sinfallas/mygit/blob/master/TESTING.md) (offline ephemeral Docker QA: `qa-lint`, `qa-unit`, `qa-integration`, `qa-bats`, `qa-mutation`).
- **Security Policy:** [SECURITY.md](https://github.com/sinfallas/mygit/blob/master/SECURITY.md).
- **Release History:** [CHANGELOG.md](https://github.com/sinfallas/mygit/blob/master/CHANGELOG.md).
- **License:** GNU General Public License v2.0 only (`GPL-2.0-only`) — see [LICENSE](https://github.com/sinfallas/mygit/blob/master/LICENSE).
