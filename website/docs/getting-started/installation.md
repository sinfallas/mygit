# Installation

## Requirements

- `python3 >= 3.11` (zero external runtime packages required)
- `git`
- `ssh` (for Git SSH transport)
- `gnupg` (optional, for GPG-signed commits and tags via `sup` / `--sign`)

## Ubuntu 24.04 LTS & Ubuntu 26.04 LTS (Launchpad PPA)

Official `.deb` packages are published on Launchpad at [ppa:sinfallas/stuff](https://launchpad.net/~sinfallas/+archive/ubuntu/stuff):

```bash
sudo add-apt-repository ppa:sinfallas/stuff
sudo apt update
sudo apt install mygit
```

Verify the installation:

```bash
mygit --version
```

## PyPI (`mygit-cli`) — Linux, macOS & Windows

Published on PyPI at [mygit-cli](https://pypi.org/project/mygit-cli/) (installs the `mygit` console command):

=== "uv (Recommended)"

    ```bash
    uv tool install mygit-cli
    ```

=== "pipx"

    ```bash
    pipx install mygit-cli
    ```

=== "Ephemeral (`uvx`)"

    ```bash
    uvx --from mygit-cli mygit --help
    ```

=== "pip"

    ```bash
    pip install --user mygit-cli
    ```

## Local Source Checkout or Release Tag

```bash
# Install from a local checkout
pip install --no-build-isolation .

# Run directly via the repository launcher
./mygit --help

# Run as a Python module
PYTHONPATH=src python3 -m mygit --help

# Install a pinned GitHub release tag with pipx
pipx install git+https://github.com/sinfallas/mygit.git@v2.4.0
```

## Keeping `mygit` Up to Date

`mygit` detects how it was installed (`uv-tool`, `pipx`, `pip`, `deb-apt`, or `source`) and protects system packages from accidental mutation:

```bash
# Read-only version check against PyPI
mygit upgrade --check

# Upgrade PyPI-managed installs (uv tool, pipx, or pip)
mygit upgrade

# Non-interactive upgrade (requires explicit confirmation flag)
mygit upgrade --yes --json
```

!!! info "Debian / Ubuntu PPA Packages"
    When `mygit` is installed via `.deb` / `apt`, `mygit upgrade` never mutates system packages and prints the exact manual upgrade command instead:
    ```bash
    sudo apt update && sudo apt upgrade mygit
    ```

### Passive Interactive Update Notice

Interactive human TTY runs display at most one cached (24-hour, `~/.cache/mygit/update-check.json`, mode `0600`) single-line notice on `stderr` when a newer PyPI release is published.

Update checks are **automatically disabled** (zero HTTP calls, zero extra output) whenever any of the following hold:

- `--json` is passed
- `stderr` / `stdin` is non-TTY
- `CI` environment variable is set
- `MYGIT_READ_ONLY=1` is set
- `MYGIT_NO_UPDATE_CHECK=1` is set
