.PHONY: qa-lint qa-unit qa-integration qa-ci certify qa-all clean-cache clean qa-clean

COMPOSE_FILE ?= docker-compose.qa.yml
SERVICE_NAME ?= qa-backend
PROJECT_DIR ?= $(CURDIR)
QA_UID ?= $(shell id -u)
QA_GID ?= $(shell id -g)
QA_OFFLINE ?= 1
export QA_UID QA_GID QA_OFFLINE

qa-lint:
	@echo "🔍 [11X] Ejecutando Ruff, Mypy --strict, Radon CC/MI Grado A y Bandit SAST..."
	@[ ! -x ./scripts/verificar-secretos.sh ] || ./scripts/verificar-secretos.sh
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -euo pipefail -c '\
		ruff check src/ tests/ && \
		ruff format --check src/ tests/ && \
		mypy --strict --cache-dir=/tmp/mypy-cache src/ && \
		cc_out="$$(radon cc --min B src/)" && test -z "$$cc_out" && \
		mi_out="$$(radon mi --min B src/)" && test -z "$$mi_out" && \
		bandit -c pyproject.toml -q -r src/'

qa-unit:
	@echo "🧪 [11X] Ejecutando Pruebas Unitarias y Cobertura >= 95% (Pytest + coverage.xml)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -euo pipefail -c '\
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m "not integration" --cov-report=xml:coverage.xml --cov-report=term-missing:skip-covered'

qa-integration:
	@echo "🧪 [11X] Ejecutando Pruebas de Integración locales (repos Git bare + mock HTTP)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -euo pipefail -c '\
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m "integration" --no-cov'

qa-ci: qa-lint qa-unit qa-integration
	@echo "✅ [11X] Paridad Pre-Push 1:1 con CI (lint + unit + integration) certificada."

certify:
	@if [ -x ./.agents/scripts/certify_task_completion.sh ]; then ./.agents/scripts/certify_task_completion.sh; else echo "⚠️ [SKIPPED] certify_task_completion.sh no instalado."; fi

qa-all: qa-ci
	@echo "✅ Pipeline QA Python Standalone completado."

clean-cache:
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" down --remove-orphans >/dev/null 2>&1 || true

clean: clean-cache
	@if [ -x ./scripts/limpieza.sh ]; then ./scripts/limpieza.sh; fi

qa-clean: clean
