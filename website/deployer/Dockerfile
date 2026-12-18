# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com>
# Hardened non-root Cloudflare Pages Wrangler deployer image (QA-DOCKER-LOCK-01 / QA-DOCKER-TTY-01).

FROM sinfallas/base-node-ionic@sha256:3349056a95914ff0d8ea2373ef21f9519d2350c5fbf14cbc99b5b87b1904ccf9

USER root
WORKDIR /app

COPY --chown=10001:10001 .npmrc package.json pnpm-workspace.yaml pnpm-lock.yaml ./

RUN mkdir -p /app/.wrangler /tmp/pnpm-store \
    && chown -R 10001:10001 /app /tmp/pnpm-store

USER appuser

ENV HOME=/tmp \
    XDG_CONFIG_HOME=/tmp/.config \
    XDG_CACHE_HOME=/tmp/.cache \
    WRANGLER_LOG=info \
    WRANGLER_SEND_METRICS=false \
    CI=true \
    PATH="/app/node_modules/.bin:${PATH}"

RUN pnpm install --frozen-lockfile --prod --store-dir /tmp/pnpm-store \
    && mkdir -p /app/node_modules/.cache/wrangler \
    && chmod -R a+rX /app/node_modules \
    && rm -rf /tmp/pnpm-store /tmp/.cache

HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD ["wrangler", "--version"]

ENTRYPOINT ["wrangler"]
CMD ["--help"]
