#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com>
# Hardened local Cloudflare Pages deployer for mygit documentation (Rule Zero ephemeral Docker).
#
# Usage:
#   ./scripts/deploy-cloudflare.sh --dry-run
#   ./scripts/deploy-cloudflare.sh --build-image
#   ./scripts/deploy-cloudflare.sh --preview [--env-file .env.cloudflare]
#   ./scripts/deploy-cloudflare.sh --production [--build] [--env-file .env.cloudflare]
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SITE_DIR="$ROOT_DIR/site"
DEPLOYER_DIR="$ROOT_DIR/website/deployer"
IMAGE="${MYGIT_CLOUDFLARE_IMAGE:-mygit-cloudflare-deployer:local}"
PROJECT_NAME="${CF_PAGES_PROJECT:-mygit}"
BRANCH="main"
MODE="production"
DRY_RUN=0
DO_BUILD=0
BUILD_IMAGE_ONLY=0
ENV_FILE=""
UID_NUM="$(id -u)"
GID_NUM="$(id -g)"

usage() {
    cat <<'EOF'
Usage: ./scripts/deploy-cloudflare.sh [OPTIONS]

Deploy compiled static documentation (site/) to Cloudflare Pages inside a hardened
non-root read-only Docker container (Wrangler) using 0600-enforced credentials.

Options:
  --production          Deploy to production branch 'main' (default)
  --preview             Deploy to preview branch (CF_PREVIEW_BRANCH or 'preview')
  --branch NAME         Override target Cloudflare Pages branch name
  --project-name NAME   Override Cloudflare Pages project name (default: mygit)
  --build               Run 'make docs-build' before deploying
  --build-image         Build/refresh local deployer image and run offline smoke test
  --dry-run             Validate site/ artifacts & permissions without contacting Cloudflare
  --env-file PATH       Load CLOUDFLARE_API_TOKEN & CLOUDFLARE_ACCOUNT_ID from a 0600 file
                        (auto-checks .env.cloudflare, then .env)
  -h, --help            Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --production)
            MODE="production"
            BRANCH="main"
            ;;
        --preview)
            MODE="preview"
            BRANCH="${CF_PREVIEW_BRANCH:-preview}"
            ;;
        --branch)
            shift
            [ "$#" -gt 0 ] || { echo "Error: --branch requires a branch name." >&2; exit 2; }
            BRANCH="$1"
            ;;
        --project-name)
            shift
            [ "$#" -gt 0 ] || { echo "Error: --project-name requires a name." >&2; exit 2; }
            PROJECT_NAME="$1"
            ;;
        --build) DO_BUILD=1 ;;
        --build-image) BUILD_IMAGE_ONLY=1 ;;
        --dry-run) DRY_RUN=1 ;;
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

check_env_permissions() {
    local file_path="$1"
    if [ ! -f "$file_path" ]; then
        echo "Error: Env file not found: $file_path" >&2
        exit 2
    fi
    local perms
    perms="$(stat -c '%a' "$file_path")"
    if [ $(( 8#$perms & 8#077 )) -ne 0 ]; then
        echo "Error: Insecure permissions ($perms) on $file_path. Run: chmod 600 $file_path" >&2
        exit 2
    fi
}

strip_env_value() {
    local val="$1"
    val="${val%$'\r'}"
    val="${val%% #*}"
    val="${val%"${val##*[![:space:]]}"}"
    val="${val#\"}"
    val="${val%\"}"
    val="${val#\'}"
    val="${val%\'}"
    printf '%s' "$val"
}

load_cf_env_file() {
    local file_path="$1"
    check_env_permissions "$file_path"
    local line val
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        case "$line" in
            CLOUDFLARE_API_TOKEN=*)
                val="$(strip_env_value "${line#CLOUDFLARE_API_TOKEN=}")"
                CLOUDFLARE_API_TOKEN="$val"
                export CLOUDFLARE_API_TOKEN
                ;;
            CLOUDFLARE_ACCOUNT_ID=*)
                val="$(strip_env_value "${line#CLOUDFLARE_ACCOUNT_ID=}")"
                CLOUDFLARE_ACCOUNT_ID="$val"
                export CLOUDFLARE_ACCOUNT_ID
                ;;
        esac
    done < "$file_path"
}

validate_site_artifacts() {
    local required=(
        "$ROOT_DIR/wrangler.toml"
        "$SITE_DIR/index.html"
        "$SITE_DIR/es/index.html"
        "$SITE_DIR/_headers"
        "$SITE_DIR/llms.txt"
        "$SITE_DIR/llms-full.txt"
        "$SITE_DIR/robots.txt"
        "$SITE_DIR/sitemap.xml"
        "$SITE_DIR/es/sitemap.xml"
    )
    local missing=0
    local path
    for path in "${required[@]}"; do
        if [ ! -s "$path" ]; then
            echo "Error: Required Cloudflare Pages artifact missing or empty: $path" >&2
            missing=1
        fi
    done
    if [ "$missing" -ne 0 ]; then
        echo "Hint: Run 'make docs-build' first to compile site/." >&2
        exit 2
    fi
}

build_deployer_image() {
    echo "🐳 Building hardened Cloudflare deployer image: $IMAGE"
    docker build -f "$DEPLOYER_DIR/Dockerfile" -t "$IMAGE" "$DEPLOYER_DIR"
    echo "🔍 Running offline smoke test on $IMAGE (QA-DOCKER-LOCK-01)..."
    docker run --rm --restart=no --network none --read-only \
        --cap-drop=ALL --security-opt=no-new-privileges:true \
        --memory=512m --pids-limit=128 \
        -u "$UID_NUM:$GID_NUM" \
        --tmpfs /tmp:size=32M,noexec,nosuid,nodev \
        --tmpfs /app/.wrangler:size=32M,mode=1777,noexec,nosuid,nodev \
        --tmpfs /app/node_modules/.cache/wrangler:size=32M,mode=1777,noexec,nosuid,nodev \
        -e HOME=/tmp \
        "$IMAGE" --version
}

if [ "$BUILD_IMAGE_ONLY" -eq 1 ]; then
    build_deployer_image
    exit 0
fi

if [ -n "$ENV_FILE" ]; then
    load_cf_env_file "$ENV_FILE"
elif [ -f "$ROOT_DIR/.env.cloudflare" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
        check_env_permissions "$ROOT_DIR/.env.cloudflare"
    elif [ -z "${CLOUDFLARE_API_TOKEN:-}" ] || [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
        load_cf_env_file "$ROOT_DIR/.env.cloudflare"
    fi
elif [ -f "$ROOT_DIR/.env" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
        check_env_permissions "$ROOT_DIR/.env"
    elif [ -z "${CLOUDFLARE_API_TOKEN:-}" ] || [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
        load_cf_env_file "$ROOT_DIR/.env"
    fi
fi

if [ "$DO_BUILD" -eq 1 ]; then
    if command -v make >/dev/null 2>&1; then
        make -C "$ROOT_DIR" docs-build
    else
        QA_UID="$UID_NUM" QA_GID="$GID_NUM" QA_OFFLINE=1 \
            docker compose --project-directory "$ROOT_DIR" -f "$ROOT_DIR/docker-compose.qa.yml" \
            run --rm -T -u "$UID_NUM:$GID_NUM" qa-backend \
            python3 scripts/generate-llms-txt.py --config zensical.toml
        QA_UID="$UID_NUM" QA_GID="$GID_NUM" \
            docker compose --project-directory "$ROOT_DIR" -f "$ROOT_DIR/docker-compose.docs.yml" \
            run --rm -T -u "$UID_NUM:$GID_NUM" docs-build
        QA_UID="$UID_NUM" QA_GID="$GID_NUM" \
            docker compose --project-directory "$ROOT_DIR" -f "$ROOT_DIR/docker-compose.docs.yml" \
            run --rm -T -u "$UID_NUM:$GID_NUM" docs-build-es
        if [ -f "$ROOT_DIR/website/docs/_headers" ] && [ ! -f "$SITE_DIR/_headers" ]; then
            cp "$ROOT_DIR/website/docs/_headers" "$SITE_DIR/_headers"
        fi
        rm -rf "$ROOT_DIR/.cache"
    fi
fi

validate_site_artifacts

DEPLOY_DIRTY_ARGS=()
if [ "$MODE" != "production" ]; then
    DEPLOY_DIRTY_ARGS=(--commit-dirty=true)
fi

if [ "$DRY_RUN" -eq 1 ]; then
    echo "✅ [DRY-RUN] Cloudflare Pages artifacts verified for project '$PROJECT_NAME' (mode=$MODE, branch=$BRANCH)."
    echo "Command: docker run --rm --restart=no --read-only --cap-drop=ALL --security-opt=no-new-privileges:true --memory=1g --pids-limit=256 -u $UID_NUM:$GID_NUM --tmpfs /tmp:size=64M,noexec,nosuid,nodev --tmpfs /app/.wrangler:size=64M,mode=1777,noexec,nosuid,nodev --tmpfs /app/node_modules/.cache/wrangler:size=64M,mode=1777,noexec,nosuid,nodev -v $SITE_DIR:/site:ro -v $ROOT_DIR/wrangler.toml:/app/wrangler.toml:ro $IMAGE pages deploy /site --project-name $PROJECT_NAME --branch $BRANCH ${DEPLOY_DIRTY_ARGS[*]}"
    exit 0
fi

if [ -z "${CLOUDFLARE_API_TOKEN:-}" ] || [ "${CLOUDFLARE_API_TOKEN}" = "<your-cloudflare-pages-api-token>" ]; then
    echo "Error: CLOUDFLARE_API_TOKEN is missing or placeholder. Set it in a chmod 600 .env.cloudflare file or environment." >&2
    exit 2
fi
if [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ] || [ "${CLOUDFLARE_ACCOUNT_ID}" = "<your-cloudflare-account-id>" ]; then
    echo "Error: CLOUDFLARE_ACCOUNT_ID is missing or placeholder. Set it in a chmod 600 .env.cloudflare file or environment." >&2
    exit 2
fi

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    build_deployer_image
fi

echo "🚀 Deploying site/ to Cloudflare Pages project '$PROJECT_NAME' (mode=$MODE, branch=$BRANCH)..."
docker run --rm --restart=no --read-only \
    --cap-drop=ALL --security-opt=no-new-privileges:true \
    --memory=1g --pids-limit=256 \
    -u "$UID_NUM:$GID_NUM" \
    --tmpfs /tmp:size=64M,noexec,nosuid,nodev \
    --tmpfs /app/.wrangler:size=64M,mode=1777,noexec,nosuid,nodev \
    --tmpfs /app/node_modules/.cache/wrangler:size=64M,mode=1777,noexec,nosuid,nodev \
    -e HOME=/tmp \
    -e CLOUDFLARE_API_TOKEN \
    -e CLOUDFLARE_ACCOUNT_ID \
    -v "$SITE_DIR:/site:ro" \
    -v "$ROOT_DIR/wrangler.toml:/app/wrangler.toml:ro" \
    "$IMAGE" pages deploy /site \
        --project-name "$PROJECT_NAME" \
        --branch "$BRANCH" \
        ${DEPLOY_DIRTY_ARGS[@]+"${DEPLOY_DIRTY_ARGS[@]}"}
