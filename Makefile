.PHONY: qa-lint qa-unit qa-integration qa-bats qa-mutation qa-live-smoke qa-ci certify qa-all clean-cache clean qa-clean

COMPOSE_FILE ?= docker-compose.qa.yml
SERVICE_NAME ?= qa-backend
PROJECT_DIR ?= $(CURDIR)
QA_UID ?= $(shell id -u)
QA_GID ?= $(shell id -g)
QA_OFFLINE ?= 1
export QA_UID QA_GID QA_OFFLINE

qa-lint:
	@echo "🔍 [11X] Running Ruff, Mypy --strict, Radon Grade A CC/MI, and Bandit SAST..."
	@[ -x ./scripts/verificar-secretos.sh ] || { echo "❌ ERROR: ./scripts/verificar-secretos.sh missing or not executable" >&2; exit 1; }
	@./scripts/verificar-secretos.sh
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -euo pipefail -c '\
		ruff check src/ tests/ mutmut_gates.py && \
		ruff format --check src/ tests/ mutmut_gates.py && \
		mypy --strict --cache-dir=/tmp/mypy-cache src/ mutmut_gates.py && \
		cc_out="$$(radon cc --min B -s src/ mutmut_gates.py)" && if [ -n "$$cc_out" ]; then echo "$$cc_out" >&2; exit 1; fi && \
		mi_out="$$(radon mi --min B -s src/ mutmut_gates.py)" && if [ -n "$$mi_out" ]; then echo "$$mi_out" >&2; exit 1; fi && \
		bandit -c pyproject.toml -q -r src/ mutmut_gates.py'

qa-unit:
	@echo "🧪 [11X] Running Unit Tests and Branch Coverage >= 95% (Pytest + coverage.xml)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -euo pipefail -c '\
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m "not integration" --cov-report=xml:/tmp/coverage.xml --cov-report=term-missing:skip-covered'

qa-integration:
	@echo "🧪 [11X] Running Local Integration Tests (bare Git repos + local HTTP mock)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -euo pipefail -c '\
		pytest -q --tb=short --no-cov -o cache_dir=/tmp/pytest-cache -m "integration"'

qa-live-smoke:
	@echo "🌐 [11X] Running Opt-In Live Sandbox Smoke Tests (requires MYGIT_LIVE_TEST=1; MYGIT_GITHUB_TOKEN optional)..."
	@docker run --rm --restart=no --read-only --cap-drop=ALL --security-opt=no-new-privileges:true \
		--memory=512m --pids-limit=128 --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64M \
		-u "$(QA_UID):$(QA_GID)" \
		-e HOME=/tmp -e PYTHONPATH=/app/src -e MYGIT_LIVE_TEST="$${MYGIT_LIVE_TEST:-0}" -e MYGIT_GITHUB_TOKEN="$${MYGIT_GITHUB_TOKEN:-}" \
		-v "$(PROJECT_DIR):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:f6a7cb6b8944065617848b8fe875580e75e0296c318fff4a0465b89f1390610c \
		pytest -q --tb=short -o cache_dir=/tmp/pytest-cache -m live --no-cov tests/live/sandbox_github.live.py

qa-bats:
	@echo "🧪 [11X] Running ShellCheck, shfmt, and BATS + kcov (>= 75%) for shell scripts..."
	@docker run --rm --restart=no --network none --read-only --cap-drop=ALL --security-opt=no-new-privileges:true \
		--memory=512m --pids-limit=128 --tmpfs /tmp:rw,exec,nosuid,nodev,size=64M \
		-u "$(QA_UID):$(QA_GID)" -e HOME=/tmp -e QA11X_INSIDE_DOCKER=1 \
		-v "$(PROJECT_DIR):/repo:ro" -w /repo \
		sinfallas/base-bash-qa@sha256:9aa9aff39303b33268917378585f1706cfec079a02aaabc6bf29c8df2cd5059d \
		bash -euo pipefail -c '\
			shellcheck -x -S warning scripts/*.sh instalar-hooks.sh mygit debian/preinst && \
			shfmt -i 2 -ci -d scripts/*.sh instalar-hooks.sh mygit debian/preinst && \
			kcov --bash-method=PS4 --include-path=/repo/scripts,/repo/instalar-hooks.sh,/repo/mygit /tmp/kcov-out bats tests/bats && \
			cov_json="$$(find /tmp/kcov-out -name coverage.json | sort | head -n 1)" && \
			[ -n "$$cov_json" ] && \
			pct="$$(grep -E '\''^[[:space:]]*"percent_covered"'\'' "$$cov_json" | tail -n 1 | sed -nE '\''s/.*"percent_covered"[[:space:]]*:[[:space:]]*"?([0-9]+(\.[0-9]+)?)"?.*/\1/p'\'')" && \
			echo "[kcov] Overall shell line coverage: $${pct}% (min=75%)" && \
			awk -v p="$${pct}" '\''BEGIN { exit (p + 0 >= 75.0) ? 0 : 1 }'\'''

qa-mutation:
	@echo "🧬 [11X] Running blocking Mutation Testing gate (mutmut MSI >= 80%)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) \
		bash -euo pipefail -c 'mkdir -p /tmp/mut_work && cp -r /app/pyproject.toml /app/mutmut_gates.py /app/src /app/tests /app/debian /app/architecture /app/docs /app/.agents /app/.github /app/scripts /app/.qa-11x.json /app/README.md /app/SECURITY.md /app/TESTING.md /app/ROADMAP.md /app/AGENTS.md /app/Makefile /app/.env.example /app/CHANGELOG.md /app/mygit /tmp/mut_work/ && cd /tmp/mut_work && python3 mutmut_gates.py'

qa-ci: qa-lint qa-unit qa-integration qa-bats
	@echo "✅ [11X] Local Pre-Commit QA Parity (lint + unit + integration + bats) passed."

certify:
	@echo "ℹ️ [Thin-Repo] Invoke @sinfallas/mcp-qa-11x certify_11x_gate & validate_calm_architecture."

qa-all: qa-ci qa-mutation
	@echo "✅ Standalone Python QA pipeline completed."

clean-cache:
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" down --remove-orphans >/dev/null 2>&1 || true

clean: clean-cache
	@if [ -x ./scripts/limpieza.sh ]; then ./scripts/limpieza.sh; fi

qa-clean: clean
