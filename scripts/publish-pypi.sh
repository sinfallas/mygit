#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Hardened local PyPI builder & publisher for mygit-cli (Rule Zero ephemeral Docker).
#
# Usage:
#   ./scripts/publish-pypi.sh --build-only
#   UV_PUBLISH_TOKEN="pypi-..." ./scripts/publish-pypi.sh --test-pypi
#   UV_PUBLISH_TOKEN="pypi-..." ./scripts/publish-pypi.sh
#   ./scripts/publish-pypi.sh --env-file .env.publish [--test-pypi]
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$ROOT_DIR/dist"
IMAGE="${MYGIT_QA_IMAGE:-sinfallas/base-python-uv:3.15@sha256:f6a7cb6b8944065617848b8fe875580e75e0296c318fff4a0465b89f1390610c}"
UID_NUM="$(id -u)"
GID_NUM="$(id -g)"

MODE="pypi"
ENV_FILE=""

usage() {
    cat <<'EOF'
Usage: ./scripts/publish-pypi.sh [OPTIONS]

Build sdist/wheel offline in ephemeral Docker, run a clean wheel smoke test,
and optionally publish to PyPI or TestPyPI using UV_PUBLISH_TOKEN.

Options:
  --build-only       Build dist/ and run offline wheel smoke test only (no upload)
  --test-pypi        Publish built artifacts to TestPyPI (https://test.pypi.org/legacy/)
  --pypi             Publish built artifacts to PyPI (default)
  --env-file PATH    Load UV_PUBLISH_TOKEN from a 0600 file (auto-checks .env.publish, then .env)
  -h, --help         Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --build-only) MODE="build-only" ;;
        --test-pypi) MODE="test-pypi" ;;
        --pypi) MODE="pypi" ;;
        --env-file)
            shift
            [ "$#" -gt 0 ] || { echo "Error: --env-file requires a path." >&2; exit 2; }
            ENV_FILE="$1"
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Error: Unknown option '$1'." >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

load_token_file() {
    local file_path="$1"
    if [ ! -f "$file_path" ]; then
        echo "Error: Token env file not found: $file_path" >&2
        exit 2
    fi
    local perms
    perms="$(stat -c '%a' "$file_path")"
    if [ $(( 8#$perms & 8#077 )) -ne 0 ]; then
        echo "Error: Insecure permissions ($perms) on $file_path. Run: chmod 600 $file_path" >&2
        exit 2
    fi
    local line val
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        case "$line" in
            UV_PUBLISH_TOKEN=*)
                val="${line#UV_PUBLISH_TOKEN=}"
                val="${val%% #*}"
                val="${val%"${val##*[![:space:]]}"}"
                val="${val%\"}"
                val="${val#\"}"
                val="${val%\'}"
                val="${val#\'}"
                UV_PUBLISH_TOKEN="$val"
                export UV_PUBLISH_TOKEN
                ;;
        esac
    done < "$file_path"
}

echo "📦 [mygit-cli] Building clean sdist & wheel offline inside ephemeral Docker..."
rm -rf "$DIST_DIR"
mkdir -p "$DIST_DIR"

docker run --rm --restart=no --network none --read-only \
    --cap-drop=ALL --security-opt=no-new-privileges:true \
    --memory=1g --cpus=2.0 --pids-limit=256 \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=256M \
    -u "${UID_NUM}:${GID_NUM}" \
    -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache -e UV_PYTHON_DOWNLOADS=never \
    -v "$ROOT_DIR/src:/app/src:ro" \
    -v "$ROOT_DIR/pyproject.toml:/app/pyproject.toml:ro" \
    -v "$ROOT_DIR/README.md:/app/README.md:ro" \
    -v "$ROOT_DIR/LICENSE:/app/LICENSE:ro" \
    -v "$ROOT_DIR/COPYING:/app/COPYING:ro" \
    -v "$ROOT_DIR/AUTHORS:/app/AUTHORS:ro" \
    -v "$DIST_DIR:/app/dist:rw" \
    -w /tmp "$IMAGE" \
    bash -euo pipefail -c '
        mkdir -p /tmp/pkg-src
        cp -r /app/src /tmp/pkg-src/src
        cp /app/pyproject.toml /app/README.md /app/LICENSE /app/COPYING /app/AUTHORS /tmp/pkg-src/
        find /tmp/pkg-src/src -type d -name "__pycache__" -exec rm -rf {} +
        uv build --no-build-isolation /tmp/pkg-src --out-dir /app/dist
        echo "🧪 [mygit-cli] Verifying clean wheel install & CLI entrypoint offline..."
        mkdir -p /tmp/smoke-site
        uv pip install --offline --no-deps --target /tmp/smoke-site /app/dist/*.whl
        PYTHONPATH=/tmp/smoke-site python3 -m mygit --version
        PYTHONPATH=/tmp/smoke-site python3 -m mygit capabilities --json | PYTHONPATH=/tmp/smoke-site python3 -c "import json,sys,mygit; d=json.load(sys.stdin); assert d[\"ok\"] and d[\"data\"][\"version\"]==mygit.__version__; print(\"SMOKE_OK:\", mygit.__version__, len(d[\"data\"][\"commands\"]), \"commands\")"
    '

echo "✅ Built artifacts:"
ls -lh "$DIST_DIR"

if [ "$MODE" = "build-only" ]; then
    echo "ℹ️  --build-only requested; skipping upload."
    exit 0
fi

if [ -n "$ENV_FILE" ]; then
    load_token_file "$ENV_FILE"
elif [ -z "${UV_PUBLISH_TOKEN:-}" ]; then
    if [ -f "$ROOT_DIR/.env.publish" ]; then
        load_token_file "$ROOT_DIR/.env.publish"
    elif [ -f "$ROOT_DIR/.env" ]; then
        load_token_file "$ROOT_DIR/.env"
    fi
fi

if [ -z "${UV_PUBLISH_TOKEN:-}" ] || [ "${UV_PUBLISH_TOKEN}" = "<your-pypi-api-token>" ]; then
    echo "Error: UV_PUBLISH_TOKEN is not set. Export UV_PUBLISH_TOKEN or create .env.publish / .env (chmod 600)." >&2
    exit 4
fi

PUBLISH_ARGS=()
TARGET_LABEL="PyPI"
if [ "$MODE" = "test-pypi" ]; then
    PUBLISH_ARGS+=(--publish-url "https://test.pypi.org/legacy/")
    TARGET_LABEL="TestPyPI"
fi

echo "🚀 [mygit-cli] Publishing dist/ to ${TARGET_LABEL} via ephemeral Docker..."
docker run --rm --restart=no --read-only \
    --cap-drop=ALL --security-opt=no-new-privileges:true \
    --memory=512m --cpus=1.0 --pids-limit=128 \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64M \
    -u "${UID_NUM}:${GID_NUM}" \
    -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache \
    -e UV_PUBLISH_TOKEN \
    -v "$DIST_DIR:/app/dist:ro" \
    -w /app "$IMAGE" \
    uv publish "${PUBLISH_ARGS[@]}" /app/dist/*

echo "✅ Published mygit-cli to ${TARGET_LABEL}."
