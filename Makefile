.PHONY: qa-lint qa-unit qa-integration qa-bats qa-mutation qa-live-smoke qa-ci certify qa-all clean-cache clean qa-clean \
	docs-llms docs-build docs-serve docs-serve-es docs-a11y docs-check docs-deploy docs-clean

COMPOSE_FILE ?= docker-compose.qa.yml
DOCS_COMPOSE_FILE ?= docker-compose.docs.yml
SERVICE_NAME ?= qa-backend
PROJECT_DIR ?= $(CURDIR)
QA_UID ?= $(shell id -u)
QA_GID ?= $(shell id -g)
QA_OFFLINE ?= 1
export QA_UID QA_GID QA_OFFLINE

qa-lint:
	@echo "🔍 [11X] Running Ruff, Mypy --strict, Radon Grade A CC/MI, and Bandit SAST..."
	@[ ! -x ./scripts/verificar-secretos.sh ] || ./scripts/verificar-secretos.sh
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -euo pipefail -c '\
		ruff check src/ tests/ scripts/verify-docs-site.py && \
		ruff format --check src/ tests/ scripts/verify-docs-site.py && \
		mypy --strict --cache-dir=/tmp/mypy-cache src/ && \
		cc_out="$$(radon cc --min B -s src/)" && if [ -n "$$cc_out" ]; then echo "$$cc_out" >&2; exit 1; fi && \
		mi_out="$$(radon mi --min B -s src/)" && if [ -n "$$mi_out" ]; then echo "$$mi_out" >&2; exit 1; fi && \
		bandit -c pyproject.toml -q -r src/'

qa-unit:
	@echo "🧪 [11X] Running Unit Tests and Branch Coverage >= 95% (Pytest + coverage.xml)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e COVERAGE_FILE=/app/.agents/.cache/coverage/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -euo pipefail -c '\
		mkdir -p /app/.agents/.cache/coverage && rm -f /app/.agents/.cache/coverage/.coverage && \
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m "not integration" --cov-report=xml:coverage.xml --cov-report=term-missing:skip-covered'

qa-integration:
	@echo "🧪 [11X] Running Local Integration Tests (bare Git repos + local HTTP mock, appended coverage)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e COVERAGE_FILE=/app/.agents/.cache/coverage/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -euo pipefail -c '\
		mkdir -p /app/.agents/.cache/coverage && \
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m "integration" --cov-append --cov-report=xml:coverage.xml --cov-report=term-missing:skip-covered'

qa-live-smoke:
	@echo "🌐 [11X] Running Opt-In Live Sandbox Smoke Tests (requires MYGIT_LIVE_TEST=1; MYGIT_GITHUB_TOKEN optional)..."
	@docker run --rm --restart=no --cap-drop=ALL --security-opt=no-new-privileges:true -u "$(QA_UID):$(QA_GID)" \
		-e HOME=/tmp -e PYTHONPATH=/app/src -e MYGIT_LIVE_TEST="$${MYGIT_LIVE_TEST:-0}" -e MYGIT_GITHUB_TOKEN="$${MYGIT_GITHUB_TOKEN:-}" \
		-v "$(PROJECT_DIR):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m live --no-cov tests/live/sandbox_github.live.py

qa-bats:
	@echo "🧪 [11X] Running BATS tests for shell scripts and hooks..."
	@docker run --rm --restart=no --network none --read-only --cap-drop=ALL --security-opt=no-new-privileges:true \
		--memory=512m --pids-limit=128 --tmpfs /tmp:size=64M,nosuid,nodev \
		-u "$(QA_UID):$(QA_GID)" -e HOME=/tmp -e QA11X_INSIDE_DOCKER=1 \
		-v "$(PROJECT_DIR):/repo:ro" -w /repo \
		sinfallas/base-bash-qa:latest@sha256:9aa9aff39303b33268917378585f1706cfec079a02aaabc6bf29c8df2cd5059d \
		bats tests/bats

qa-mutation:
	@echo "🧬 [11X] Running opt-in Mutation Testing (mutmut)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) \
		bash -euo pipefail -c 'if command -v mutmut >/dev/null 2>&1; then mutmut run; else echo "ℹ️ mutmut not installed in base image (opt-in target)."; fi'

qa-ci: qa-lint qa-unit qa-integration qa-bats
	@echo "✅ [11X] Local Pre-Commit QA Parity (lint + unit + integration + bats) passed."

certify:
	@if [ -x ./.agents/scripts/certify_task_completion.sh ]; then ./.agents/scripts/certify_task_completion.sh; else echo "⚠️ [SKIPPED] certify_task_completion.sh not installed."; fi

qa-all: qa-ci
	@echo "✅ Standalone Python QA pipeline completed."

clean-cache:
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" down --remove-orphans >/dev/null 2>&1 || true

clean: clean-cache
	@if [ -x ./scripts/limpieza.sh ]; then ./scripts/limpieza.sh; fi

qa-clean: clean

docs-llms:
	@echo "📚 [DOCS] Generating deterministic llms.txt & llms-full.txt..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) \
		python3 scripts/generate-llms-txt.py --config zensical.toml

docs-build: docs-llms
	@echo "🏗️  [DOCS] Building EN (/) and ES (/es/) static documentation sites offline via Zensical Docker..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(DOCS_COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" docs-build
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(DOCS_COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" docs-build-es
	@if [ -f website/docs/_headers ] && [ ! -f site/_headers ]; then cp website/docs/_headers site/_headers; fi
	@rm -rf .cache

docs-serve: docs-llms
	@echo "🌐 [DOCS] Serving live English preview at http://127.0.0.1:8000 (Ctrl+C to stop)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(DOCS_COMPOSE_FILE)" run --rm --service-ports -u "$(QA_UID):$(QA_GID)" docs-serve

docs-serve-es:
	@echo "🌐 [DOCS] Serving live Spanish preview at http://127.0.0.1:8000 (Ctrl+C to stop)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(DOCS_COMPOSE_FILE)" run --rm --service-ports -u "$(QA_UID):$(QA_GID)" docs-serve-es

docs-a11y:
	@echo "🌐 [DOCS] Checking rendered EN/ES HTML, a11y, x-default, CSP, and headless Chromium..."
	@docker run --rm --restart=no --network none --cap-drop=ALL --security-opt=no-new-privileges:true \
		--memory=1g --pids-limit=256 \
		-u "$(QA_UID):$(QA_GID)" -e HOME=/tmp \
		-v "$(PROJECT_DIR):/app:ro" -w /app \
		mcr.microsoft.com/playwright:v1.52.0-noble@sha256:a021500a801bab0611049217ffad6b9697d827205c15babb86a53bc1a61c02d5 \
		python3 scripts/verify-docs-site.py

docs-check:
	@echo "✅ [DOCS] Verifying llms.txt freshness, EN/ES site/ integrity, and Cloudflare dry-run..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -euo pipefail -c '\
		python3 scripts/generate-llms-txt.py --config zensical.toml --check && \
		for f in site/index.html site/es/index.html site/_headers site/llms.txt site/llms-full.txt site/robots.txt site/sitemap.xml site/es/sitemap.xml; do \
			test -s "$$f" || { echo "Missing or empty docs artifact: $$f" >&2; exit 1; }; \
		done && \
		if find site \( -path "site/specs*" -o -name "*.spec.md" -o -name "*.spec.html" \) | grep -q .; then \
			echo "Internal specs leaked into site/" >&2; exit 1; \
		fi'
	@./scripts/deploy-cloudflare.sh --dry-run

docs-deploy:
	@./scripts/deploy-cloudflare.sh --production --build

docs-clean:
	@rm -rf site .cache
