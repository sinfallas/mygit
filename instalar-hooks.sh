#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Inicializar la barrera de entrada Git (Lefthook o hooks POSIX puros) respetando Rule Zero (cero contaminación del host).

export LC_ALL=C
set -Eeuo pipefail
shopt -s inherit_errexit

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${QA11X_REPO_ROOT:-${SCRIPT_DIR}}"
cd "${REPO_ROOT}"

echo "🛡️ Configurando Barrera de Entrada Corporativa (Estándar QA 11X)..."

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "❌ Error: No se encontró un repositorio Git válido en $(pwd)." >&2
  exit 1
fi

if command -v lefthook >/dev/null 2>&1; then
  lefthook install
  echo "✅ ¡Barrera Lefthook activada! Todo 'git commit' y 'git push' ejecutará validaciones efímeras."
  exit 0
fi

HOOKS_DIR="$(git rev-parse --git-path hooks)"
mkdir -p "${HOOKS_DIR}"
BACKUP_TS="$(date +%Y%m%d%H%M%S)"

backup_hook_if_unmanaged() {
  local hook_path="$1"
  if { [ -e "${hook_path}" ] || [ -L "${hook_path}" ]; } &&
    ! grep -qF "# Managed by QA-11X instalar-hooks.sh" "${hook_path}" 2>/dev/null; then
    local backup_path="${hook_path}.bak.${BACKUP_TS}"
    mv "${hook_path}" "${backup_path}"
    echo "📦 Hook previo respaldado en: ${backup_path}"
  fi
}

backup_hook_if_unmanaged "${HOOKS_DIR}/pre-commit"
cat >"${HOOKS_DIR}/pre-commit" <<'EOF'
#!/usr/bin/env bash
# Managed by QA-11X instalar-hooks.sh
set -euo pipefail
STAGED_FILES=()
while IFS= read -r staged_file; do
	[ -n "${staged_file}" ] && STAGED_FILES+=("${staged_file}")
done < <(git -c core.quotePath=false diff --cached --name-only --diff-filter=ACMR)
if [ "${#STAGED_FILES[@]}" -gt 0 ] && [ -x "./scripts/verificar-secretos.sh" ]; then
	./scripts/verificar-secretos.sh "${STAGED_FILES[@]}"
fi
if [ -f "./.agents/scripts/sync_governance.py" ] && [ -f "./manifest.json" ]; then
	docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(pwd):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
		python3 .agents/scripts/sync_governance.py --check
fi
if [ -f "./.agents/scripts/verify_docs_invariants.py" ]; then
	docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(pwd):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
		python3 .agents/scripts/verify_docs_invariants.py
fi
PY_STAGED=()
SH_STAGED=()
MCP_TS_STAGED=()
FASTAPI_PY_STAGED=()
PYTHON_STACK_STAGED=()
VUE3_STAGED=()
REACT_STAGED=()
NODE_STAGED=()
PHP_STAGED=()
DOTNET_STAGED=()
JAVA_STAGED=()
GO_STAGED=()
FLUTTER_STAGED=()
RUST_STAGED=()
for sfile in "${STAGED_FILES[@]+"${STAGED_FILES[@]}"}"; do
	[ -f "${sfile}" ] || continue
	case "${sfile}" in
		.venv/* | venv/* | .tox/* | .nox/* | mutants/* | node_modules/* | vendor/* | .bats-battery/* | graphify-out/*)
			continue
			;;
		fastapi/*.py)
			if [ -f "fastapi/pyproject.toml" ]; then
				FASTAPI_PY_STAGED+=("${sfile#fastapi/}")
			else
				PY_STAGED+=("${sfile}")
			fi
			;;
		python/*.py)
			if [ -f "python/pyproject.toml" ]; then
				PYTHON_STACK_STAGED+=("${sfile#python/}")
			else
				PY_STAGED+=("${sfile}")
			fi
			;;
		vue3/*.js | vue3/*.ts | vue3/*.vue)
			if [ -f "vue3/package.json" ]; then VUE3_STAGED+=("${sfile#vue3/}"); fi
			;;
		react-frontend/*.js | react-frontend/*.ts | react-frontend/*.tsx)
			if [ -f "react-frontend/package.json" ]; then REACT_STAGED+=("${sfile#react-frontend/}"); fi
			;;
		node-backend/*.js | node-backend/*.ts)
			if [ -f "node-backend/package.json" ]; then NODE_STAGED+=("${sfile#node-backend/}"); fi
			;;
		php/*.php)
			if [ -f "php/composer.json" ]; then PHP_STAGED+=("${sfile#php/}"); fi
			;;
		dotnet/*.cs)
			if compgen -G "dotnet/*.csproj" >/dev/null 2>&1 || compgen -G "dotnet/*.sln" >/dev/null 2>&1; then DOTNET_STAGED+=("${sfile#dotnet/}"); fi
			;;
		java/*.java | java/*.kt)
			if [ -f "java/pom.xml" ] || [ -f "java/build.gradle" ] || [ -f "java/build.gradle.kts" ]; then JAVA_STAGED+=("${sfile#java/}"); fi
			;;
		go/*.go)
			if [ -f "go/go.mod" ]; then GO_STAGED+=("${sfile#go/}"); fi
			;;
		flutter/*.dart)
			if [ -f "flutter/pubspec.yaml" ]; then FLUTTER_STAGED+=("${sfile#flutter/}"); fi
			;;
		rust/*.rs)
			if [ -f "rust/Cargo.toml" ]; then RUST_STAGED+=("${sfile#rust/}"); fi
			;;
		mcp-server/src/*.ts | mcp-server/tests/*.ts)
			MCP_TS_STAGED+=("${sfile#mcp-server/}")
			;;
		node-backend/* | vue3/* | react-frontend/* | php/* | mcp-server/* | mobile-appium/* | dotnet/* | java/* | go/* | flutter/* | rust/*)
			case "${sfile}" in
				*.sh) SH_STAGED+=("${sfile}") ;;
			esac
			;;
		*.py)
			PY_STAGED+=("${sfile}")
			;;
		*.sh | scripts/*.sh.example | tests/e2e/*.sh)
			SH_STAGED+=("${sfile}")
			;;
	esac
done
if [ "${#FASTAPI_PY_STAGED[@]}" -gt 0 ] && [ -f "./fastapi/docker-compose.qa.yml" ]; then
	(cd fastapi && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T --entrypoint bash -u "$(id -u):$(id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache -e UV_PROJECT_ENVIRONMENT=/tmp/qa-venv -e RUFF_CACHE_DIR=/tmp/ruff-cache -e PYTHONDONTWRITEBYTECODE=1 -e QA_OFFLINE="${QA_OFFLINE:-0}" qa-backend \
		-c 'UV_FLAGS=(--all-extras -q); [ -f uv.lock ] && UV_FLAGS+=(--frozen); [ "${QA_OFFLINE:-0}" = "1" ] && UV_FLAGS+=(--offline); uv sync "${UV_FLAGS[@]}" && uv run --no-sync ruff check "$@" && uv run --no-sync ruff format --check "$@" && uv run --no-sync mypy --strict --cache-dir=/tmp/mypy "$@"' _ "${FASTAPI_PY_STAGED[@]}")
fi
if [ "${#PYTHON_STACK_STAGED[@]}" -gt 0 ] && [ -f "./python/docker-compose.qa.yml" ]; then
	(cd python && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T --entrypoint bash -u "$(id -u):$(id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache -e UV_PROJECT_ENVIRONMENT=/tmp/qa-venv -e RUFF_CACHE_DIR=/tmp/ruff-cache -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/app/src -e QA_OFFLINE="${QA_OFFLINE:-0}" qa-backend \
		-c 'UV_FLAGS=(--all-extras -q); [ -f uv.lock ] && UV_FLAGS+=(--frozen); [ "${QA_OFFLINE:-0}" = "1" ] && UV_FLAGS+=(--offline); uv sync "${UV_FLAGS[@]}" && uv run --no-sync ruff check "$@" && uv run --no-sync ruff format --check "$@" && uv run --no-sync mypy --strict --cache-dir=/tmp/mypy "$@"' _ "${PYTHON_STACK_STAGED[@]}")
fi
if [ "${#VUE3_STAGED[@]}" -gt 0 ] && [ -f "./vue3/docker-compose.qa.yml" ]; then
	(cd vue3 && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" -e HOME=/tmp -e pnpm_config_manage_package_manager_versions=false -e QA_OFFLINE="${QA_OFFLINE:-0}" qa-frontend \
		bash -c 'PNPM_FLAGS=(--prefer-offline --silent); [ -f pnpm-lock.yaml ] && PNPM_FLAGS+=(--frozen-lockfile); [ "${QA_OFFLINE:-0}" = "1" ] && PNPM_FLAGS+=(--offline); pnpm install "${PNPM_FLAGS[@]}" && pnpm exec prettier --check "$@" && pnpm exec eslint --max-warnings 0 "$@"' _ "${VUE3_STAGED[@]}")
fi
if [ "${#REACT_STAGED[@]}" -gt 0 ] && [ -f "./react-frontend/docker-compose.qa.yml" ]; then
	(cd react-frontend && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" -e HOME=/tmp -e pnpm_config_manage_package_manager_versions=false -e QA_OFFLINE="${QA_OFFLINE:-0}" qa-frontend \
		bash -c 'PNPM_FLAGS=(--prefer-offline --silent); [ -f pnpm-lock.yaml ] && PNPM_FLAGS+=(--frozen-lockfile); [ "${QA_OFFLINE:-0}" = "1" ] && PNPM_FLAGS+=(--offline); pnpm install "${PNPM_FLAGS[@]}" && pnpm exec prettier --check "$@" && pnpm exec eslint --max-warnings 0 "$@"' _ "${REACT_STAGED[@]}")
fi
if [ "${#NODE_STAGED[@]}" -gt 0 ] && [ -f "./node-backend/docker-compose.qa.yml" ]; then
	(cd node-backend && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" -e HOME=/tmp -e pnpm_config_manage_package_manager_versions=false -e QA_OFFLINE="${QA_OFFLINE:-0}" qa-node-backend \
		bash -c 'PNPM_FLAGS=(--prefer-offline --silent); [ -f pnpm-lock.yaml ] && PNPM_FLAGS+=(--frozen-lockfile); [ "${QA_OFFLINE:-0}" = "1" ] && PNPM_FLAGS+=(--offline); pnpm install "${PNPM_FLAGS[@]}" && pnpm exec prettier --check "$@" && pnpm exec eslint --max-warnings 0 "$@"' _ "${NODE_STAGED[@]}")
fi
if [ "${#PHP_STAGED[@]}" -gt 0 ] && [ -f "./php/docker-compose.qa.yml" ]; then
	(cd php && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-php \
		sh -c 'php -d allow_url_fopen=1 "$(command -v composer)" --quiet run-script qa:lint')
fi
if [ "${#DOTNET_STAGED[@]}" -gt 0 ] && [ -f "./dotnet/docker-compose.qa.yml" ]; then
	(cd dotnet && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-dotnet bash -c 'dotnet format --verify-no-changes')
fi
if [ "${#JAVA_STAGED[@]}" -gt 0 ] && [ -f "./java/docker-compose.qa.yml" ]; then
	(cd java && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-java bash -c 'if [ -f pom.xml ]; then mvn -B -q checkstyle:check pmd:check; else gradle --no-daemon checkstyleMain pmdMain; fi')
fi
if [ "${#GO_STAGED[@]}" -gt 0 ] && [ -f "./go/docker-compose.qa.yml" ]; then
	(cd go && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-go bash -c 'golangci-lint run ./...')
fi
if [ "${#FLUTTER_STAGED[@]}" -gt 0 ] && [ -f "./flutter/docker-compose.qa.yml" ]; then
	(cd flutter && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-flutter bash -c 'dart format --output=none --set-exit-if-changed . && flutter analyze --fatal-infos')
fi
if [ "${#RUST_STAGED[@]}" -gt 0 ] && [ -f "./rust/docker-compose.qa.yml" ]; then
	(cd rust && QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-rust bash -c 'cargo fmt --check && cargo clippy --all-targets -- -D warnings')
fi
if [ "${#MCP_TS_STAGED[@]}" -gt 0 ] && [ -f "./mcp-server/package.json" ]; then
	MCP_PRECOMMIT_VOLS=()
	if [ -d "./mobile-appium" ]; then
		MCP_PRECOMMIT_VOLS+=(-v "$(pwd)/mobile-appium:/mobile-appium:ro")
	fi
	MCP_NET_ARGS=()
	[ "${QA_OFFLINE:-0}" = "1" ] && MCP_NET_ARGS=(--network none)
	docker run --rm --restart=no ${MCP_NET_ARGS[@]+"${MCP_NET_ARGS[@]}"} --cap-drop=ALL --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -e pnpm_config_manage_package_manager_versions=false -e QA_OFFLINE="${QA_OFFLINE:-0}" -v "$(pwd)/mcp-server:/app" ${MCP_PRECOMMIT_VOLS[@]+"${MCP_PRECOMMIT_VOLS[@]}"} -w /app sinfallas/base-node-ionic:26@sha256:3349056a95914ff0d8ea2373ef21f9519d2350c5fbf14cbc99b5b87b1904ccf9 \
		bash -c 'PNPM_FLAGS=(--frozen-lockfile --prefer-offline --trust-lockfile --silent); [ "${QA_OFFLINE:-0}" = "1" ] && PNPM_FLAGS+=(--offline); pnpm install "${PNPM_FLAGS[@]}" && pnpm exec eslint --max-warnings 0 "$@" && pnpm --silent run typecheck' _ "${MCP_TS_STAGED[@]}"
fi
if [ "${#SH_STAGED[@]}" -gt 0 ] && { [ -f "./docker-compose.qa.yml" ] || [ -f "./lefthook.yml" ] || [ -f "./manifest.json" ]; }; then
	docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e _USER=qa -v "$(pwd):/repo:ro" -w /repo "${QA_BASH_IMAGE:-sinfallas/base-bash-qa:latest}" \
		bash -c 'shellcheck -x "$@" && shfmt -i 2 -ci -d "$@"' _ "${SH_STAGED[@]}"
fi
if [ "${#PY_STAGED[@]}" -gt 0 ]; then
	QA_PY_SVC=""
	QA_PY_DEPS=()
	if [ -f "./docker-compose.qa.yml" ] && [ -f "./pyproject.toml" ]; then
		for cand in qa-backend qa-python api; do
			if grep -Eq "^[[:space:]]{2,4}${cand}:([[:space:]]*(#.*)?)?$" "./docker-compose.qa.yml"; then
				QA_PY_SVC="${cand}"
				if [ "${cand}" = "api" ]; then
					QA_PY_DEPS=(--no-deps)
				fi
				break
			fi
		done
	fi
	if [ -n "${QA_PY_SVC}" ]; then
		QA_UID="$(id -u)" QA_GID="$(id -g)" docker compose -f docker-compose.qa.yml run --rm -T ${QA_PY_DEPS[@]+"${QA_PY_DEPS[@]}"} --entrypoint bash -u "$(id -u):$(id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache -e UV_PROJECT_ENVIRONMENT=/tmp/qa-venv -e RUFF_CACHE_DIR=/tmp/ruff-cache -e PYTHONDONTWRITEBYTECODE=1 -e QA_OFFLINE="${QA_OFFLINE:-0}" "${QA_PY_SVC}" \
			-c 'if ! mkdir -p "${UV_CACHE_DIR:-/tmp/uv-cache}" 2>/dev/null || [ ! -w "${UV_CACHE_DIR:-/tmp/uv-cache}" ]; then export UV_CACHE_DIR=/tmp/qa-uv-cache; fi; UV_OFF=(); [ "${QA_OFFLINE:-0}" = "1" ] && UV_OFF=(--offline); if [ -f uv.lock ]; then uv sync --frozen "${UV_OFF[@]}" --all-extras -q && uv run --frozen --no-sync ruff check "$@" && uv run --frozen --no-sync ruff format --check "$@" && uv run --frozen --no-sync mypy --strict --cache-dir=/tmp/mypy "$@"; elif [ -w . ]; then uv sync "${UV_OFF[@]}" --all-extras -q && uv run --no-sync ruff check "$@" && uv run --no-sync ruff format --check "$@" && uv run --no-sync mypy --strict --cache-dir=/tmp/mypy "$@"; else PATH="/tmp/qa-venv/bin:${PATH}" ruff check "$@" && PATH="/tmp/qa-venv/bin:${PATH}" ruff format --check "$@" && PATH="/tmp/qa-venv/bin:${PATH}" mypy --strict --cache-dir=/tmp/mypy "$@"; fi' _ "${PY_STAGED[@]}"
	elif [ -f "./pytest.ini" ] || [ -f "./pyproject.toml" ]; then
		docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e RUFF_CACHE_DIR=/tmp/ruff-cache -e PYTHONDONTWRITEBYTECODE=1 -e MYPYPATH=/app/.agents/scripts:/app/ai-evals:/app/vibe-rescue -v "$(pwd):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
			bash -c 'ruff check --select E,F,W,I,UP,B,C901,FLY --config "lint.mccabe.max-complexity=5" "$@" && mypy --strict --cache-dir=/tmp/mypy "$@"' _ "${PY_STAGED[@]}"
	fi
fi
EOF

backup_hook_if_unmanaged "${HOOKS_DIR}/commit-msg"
cat >"${HOOKS_DIR}/commit-msg" <<'EOF'
#!/usr/bin/env bash
# Managed by QA-11X instalar-hooks.sh
set -euo pipefail
MSG_FILE="${1:-}"
if [ -n "${MSG_FILE}" ] && [ -f "${MSG_FILE}" ]; then
	FIRST_LINE=$(head -n 1 "${MSG_FILE}")
	if [ "${#FIRST_LINE}" -gt 100 ] || {
		! printf '%s\n' "${FIRST_LINE}" | grep -Eq '^(Merge |Revert ")' &&
		! printf '%s\n' "${FIRST_LINE}" | grep -Eq '^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert|security)(\([a-z0-9._/-]+\))?!?: .{1,100}$'
	}; then
		echo "❌ [Conventional Commits] Formato requerido (<= 100 chars): ^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert|security)(\([a-z0-9._/-]+\))?!?: .{1,100}$" >&2
		exit 1
	fi
fi
EOF

backup_hook_if_unmanaged "${HOOKS_DIR}/pre-push"
cat >"${HOOKS_DIR}/pre-push" <<'EOF'
#!/usr/bin/env bash
# Managed by QA-11X instalar-hooks.sh
set -euo pipefail
QA_TIER="standard"
if [ -f "./scripts/generar-manifiesto.py" ] && [ -f "./manifest.json" ]; then
	QA_TIER="enterprise"
elif [ -f "./.qa-11x.json" ]; then
	_parsed_tier="$(sed -nE 's/.*"tier"[[:space:]]*:[[:space:]]*"(starter|standard|enterprise)".*/\1/p' ./.qa-11x.json | head -n 1)"
	[ -n "${_parsed_tier}" ] && QA_TIER="${_parsed_tier}"
fi
if [ -x "./scripts/auditar-infra.sh" ]; then
	if [ "${QA_TIER}" = "starter" ]; then
		echo "ℹ️ [QA-11X | Tier: starter] auditar-infra.sh omitido en pre-push."
	fi
fi
PUSH_BASE=""
if [ "${QA_PRE_PUSH_FULL:-0}" != "1" ]; then
	if git rev-parse --verify '@{u}' >/dev/null 2>&1; then
		PUSH_BASE="@{u}"
	elif git rev-parse --verify origin/main >/dev/null 2>&1; then
		PUSH_BASE="origin/main"
	elif git rev-parse --verify origin/master >/dev/null 2>&1; then
		PUSH_BASE="origin/master"
	fi
fi
CHANGED_FILES=""
if [ -n "${PUSH_BASE}" ]; then
	CHANGED_FILES="$(git -c core.quotePath=false diff --name-only "${PUSH_BASE}...HEAD" 2>/dev/null || true)"
fi
DOCS_ONLY_PUSH=false
MCP_CHANGED=false
AI_CHANGED=false
WORKFLOWS_CHANGED=false
PY_TESTS_CHANGED=false
KARATE_CHANGED=false
BASH_CHANGED=false
if [ "${QA_PRE_PUSH_FULL:-0}" = "1" ] || [ -z "${PUSH_BASE}" ] || [ -z "${CHANGED_FILES}" ]; then
	MCP_CHANGED=true
	AI_CHANGED=true
	WORKFLOWS_CHANGED=true
	PY_TESTS_CHANGED=true
	KARATE_CHANGED=true
	BASH_CHANGED=true
else
	NON_DOC_FILES="$(printf '%s\n' "${CHANGED_FILES}" | grep -Ev '^(docs/.*\.md$|(mcp-server/)?(README|CHANGELOG|TESTING|ROADMAP|RESOURCES|CONTRIBUTING)(\.es)?\.md$)' || true)"
	if [ -z "${NON_DOC_FILES}" ]; then
		DOCS_ONLY_PUSH=true
		echo "ℹ️ [QA-11X | pre-push] Vía rápida DOCS_ONLY (solo documentación frente a ${PUSH_BASE}; omitiendo suites pesadas)."
	else
		if printf '%s\n' "${NON_DOC_FILES}" | grep -Eq '^(mcp-server/|server\.json$|scripts/generar-manifiesto\.py$|mobile-appium/|vibe-rescue/|\.github/|hooks/|\.claude-plugin/|gemini-extension\.json$|GEMINI_EXTENSION\.md$|dotnet/|java/|go/|flutter/|rust/)'; then
			MCP_CHANGED=true
		fi
		if printf '%s\n' "${NON_DOC_FILES}" | grep -Eq '^(ai-evals/|tests/evals/|\.agents/skills/)'; then
			AI_CHANGED=true
		fi
		if printf '%s\n' "${NON_DOC_FILES}" | grep -Eq '^(\.github/workflows/.*\.ya?ml$|\.agents/scripts/lint_workflows\.py$)'; then
			WORKFLOWS_CHANGED=true
		fi
		if printf '%s\n' "${NON_DOC_FILES}" | grep -Eq '^(\.agents/scripts/.*\.py$|scripts/.*\.py$|tests/[^/]+\.unit\.py$|tests/meta_qa/|vibe-rescue/|pyproject\.toml$)'; then
			PY_TESTS_CHANGED=true
		fi
		if printf '%s\n' "${NON_DOC_FILES}" | grep -Eq '^(mcp-server/|server\.json$|scripts/generar-manifiesto\.py$|\.agents/skills/)'; then
			KARATE_CHANGED=true
		fi
		if printf '%s\n' "${NON_DOC_FILES}" | grep -Eq '(^instalar-hooks\.sh$|^scripts/.*\.sh(\.example)?$|^\.agents/scripts/.*\.sh$|^bash-scripts/|^tests/bats/|/limpieza\.sh$|^mcp-server/example/verify-v2\.sh$)'; then
			BASH_CHANGED=true
		fi
	fi
fi
if [ "${DOCS_ONLY_PUSH}" != true ] && [ "${QA_TIER}" != "starter" ] && [ -x "./scripts/auditar-infra.sh" ]; then
	./scripts/auditar-infra.sh
fi
if [ "${MCP_CHANGED}" = true ] && [ -f "./mcp-server/package.json" ]; then
	mkdir -p .agents/.cache/coverage && chmod 0700 .agents/.cache
	MCP_EXTRA_VOLS=()
	if [ -f "./manifest.json" ]; then
		MCP_EXTRA_VOLS+=(-v "$(pwd)/manifest.json:/manifest.json:ro")
	fi
	if [ -f "./lefthook.yml" ]; then
		MCP_EXTRA_VOLS+=(-v "$(pwd)/lefthook.yml:/lefthook.yml:ro")
	fi
	if [ -f "./gemini-extension.json" ]; then
		MCP_EXTRA_VOLS+=(-v "$(pwd)/gemini-extension.json:/gemini-extension.json:ro")
	fi
	if [ -f "./GEMINI_EXTENSION.md" ]; then
		MCP_EXTRA_VOLS+=(-v "$(pwd)/GEMINI_EXTENSION.md:/GEMINI_EXTENSION.md:ro")
	fi
	for dir in mobile-appium vibe-rescue .github architecture .agents hooks .claude-plugin fastapi python node-backend vue3 react-frontend php bash-scripts ai-evals dotnet java go flutter rust; do
		if [ -d "./${dir}" ]; then
			MCP_EXTRA_VOLS+=(-v "$(pwd)/${dir}:/${dir}:ro")
		fi
	done
	MCP_PUSH_NET_ARGS=()
	[ "${QA_OFFLINE:-0}" = "1" ] && MCP_PUSH_NET_ARGS=(--network none)
	docker run --rm --restart=no ${MCP_PUSH_NET_ARGS[@]+"${MCP_PUSH_NET_ARGS[@]}"} --cap-drop=ALL --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -e pnpm_config_manage_package_manager_versions=false -e QA_OFFLINE="${QA_OFFLINE:-0}" \
		-v "$(pwd)/mcp-server:/app" -v "$(pwd)/.agents/.cache/coverage:/cov-out" ${MCP_EXTRA_VOLS[@]+"${MCP_EXTRA_VOLS[@]}"} -w /app sinfallas/base-node-ionic:26@sha256:3349056a95914ff0d8ea2373ef21f9519d2350c5fbf14cbc99b5b87b1904ccf9 \
		bash -c "PNPM_FLAGS=(--frozen-lockfile --prefer-offline --trust-lockfile --silent); [ \"\${QA_OFFLINE:-0}\" = \"1\" ] && PNPM_FLAGS+=(--offline); pnpm install \"\${PNPM_FLAGS[@]}\" && pnpm --silent run lint && pnpm --silent run typecheck && pnpm --silent run test:unit && if [ -f coverage/lcov.info ]; then sed -E 's|^SF:/app/|SF:mcp-server/|; s|^SF:(src/)|SF:mcp-server/\1|' coverage/lcov.info > /cov-out/mcp-server.info; fi && if [ -f /hooks/qa-11x-subagent-guard.test.cjs ]; then node --test --experimental-test-coverage --test-coverage-include='/hooks/qa-11x-subagent-guard.cjs' --test-reporter=lcov --test-reporter-destination=/cov-out/hooks.raw.info /hooks/qa-11x-subagent-guard.test.cjs && sed -E 's|^SF:(\.\./)?/?hooks/|SF:hooks/|' /cov-out/hooks.raw.info > /cov-out/hooks.info && rm -f /cov-out/hooks.raw.info; fi && rm -rf coverage .eslintcache"
	if [ -x "./scripts/probar-mcp-example.sh" ]; then
		./scripts/probar-mcp-example.sh --in-place
	fi
fi
if [ "${AI_CHANGED}" = true ] && [ -f "./ai-evals/rag/test_rag_faithfulness.py" ]; then
	if [ -f "./Makefile" ] && command -v make >/dev/null 2>&1; then
		make test-ai-offline
	else
		mkdir -p .agents/.cache/coverage && chmod 0700 .agents/.cache
		docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
			-e COVERAGE_FILE=/tmp/.coverage -e UV_CACHE_DIR=/tmp/uv-cache -e RUFF_CACHE_DIR=/tmp/ruff-cache -e DEEPEVAL_TELEMETRY_OPT_OUT=YES \
			-v "$(pwd):/app:ro" -v "$(pwd)/.agents/.cache/coverage:/app/.agents/.cache/coverage" -w /app \
			sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
			bash -c "ruff check --select E,F,W,I,UP,B,C901 --config 'lint.mccabe.max-complexity=5' ai-evals tests/evals && MYPYPATH=ai-evals mypy --strict --cache-dir=/tmp/mypy ai-evals/golden_from_traces.py ai-evals/_llm_judge.py ai-evals/rag/test_rag_faithfulness.py ai-evals/voice-realtime/test_voice_websocket_latency.py ai-evals/multimodal-ocr/test_pdf_table_fidelity.py ai-evals/tests/test_golden_from_traces.py tests/evals/test_skill_adherence.py && PYTHONPATH=ai-evals pytest --cov=ai-evals --cov=tests/evals --cov-branch --cov-fail-under=95 --cov-report=xml:/app/.agents/.cache/coverage/ai-evals.xml ai-evals/rag/test_rag_faithfulness.py ai-evals/voice-realtime/test_voice_websocket_latency.py ai-evals/multimodal-ocr/test_pdf_table_fidelity.py ai-evals/tests/test_golden_from_traces.py tests/evals/test_skill_adherence.py -q"
	fi
fi
if [ "${WORKFLOWS_CHANGED}" = true ] && [ -f "./.agents/scripts/lint_workflows.py" ] && [ -d "./.github/workflows" ]; then
	docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(pwd):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 python3 .agents/scripts/lint_workflows.py --workspace /app
fi
if [ -f "./scripts/generar-manifiesto.py" ]; then
	docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -e COVERAGE_FILE=/tmp/.coverage -e UV_CACHE_DIR=/tmp/uv-cache -e RUFF_CACHE_DIR=/tmp/ruff-cache \
		-e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/app/.agents/scripts \
		-u "$(id -u):$(id -g)" -e HOME=/tmp -v "$(pwd):/app:ro" -w /app sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
		bash -c "python3 .agents/scripts/sync_governance.py --check && python3 .agents/scripts/bump_version_11x.py --workspace . --check && python3 .agents/scripts/verify_docs_invariants.py && python3 .agents/scripts/verify_roadmap_consistency.py && python3 .agents/scripts/verify_topological_health.py && python3 .agents/scripts/verify_json_no_duplicate_keys.py"
	# Ejecuta tests/*.unit.py y tests/meta_qa/test_governance_scripts.py (más test_antipattern_linter.py) solo cuando cambian scripts/tests Python
	if [ "${PY_TESTS_CHANGED}" = true ]; then
		if [ -f "./Makefile" ] && command -v make >/dev/null 2>&1; then
			make test-py && make test-meta-qa
		else
			mkdir -p .agents/.cache/coverage && chmod 0700 .agents/.cache
			docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -e COVERAGE_FILE=/tmp/.coverage -e UV_CACHE_DIR=/tmp/uv-cache -e RUFF_CACHE_DIR=/tmp/ruff-cache -e PYTHONDONTWRITEBYTECODE=1 \
				-e PYTHONPATH=/app/.agents/scripts:/app/vibe-rescue:/app -e HOME=/tmp -u "$(id -u):$(id -g)" -v "$(pwd):/app:ro" -v "$(pwd)/.agents/.cache/coverage:/app/.agents/.cache/coverage" -w /app \
				sinfallas/base-python-uv:3.15@sha256:af07117bff4fe45e86f38e474ad16b45c8fd7e20b07952d1ec6d9d8a85b78653 \
				bash -c "ruff check --select E,F,W,I,UP,B,C901,FLY --config 'lint.mccabe.max-complexity=5' .agents/scripts scripts tests vibe-rescue && MYPYPATH=/app/.agents/scripts:ai-evals:vibe-rescue mypy --strict --cache-dir=/tmp/mypy .agents/scripts/*.py scripts/*.py tests/*.unit.py tests/meta_qa/*.py tests/evals/*.py vibe-rescue/*.py vibe-rescue/tests/*.py && pytest --cov=.agents/scripts --cov=scripts --cov=vibe-rescue --cov-fail-under=95 --cov-branch --cov-report=xml:/app/.agents/.cache/coverage/python.xml tests/*.unit.py tests/meta_qa/test_*.py vibe-rescue/tests/*.unit.py -q"
		fi
	fi
fi
if [ "${KARATE_CHANGED}" = true ] && [ -d "./mcp-server/test" ]; then
	if [ "${QA_TIER}" = "starter" ]; then
		echo "ℹ️ [QA-11X | Tier: starter] karate-bdd-contracts omitido en pre-push."
	else
		docker run --rm --network none --restart=no --cap-drop=ALL --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$(pwd)/mcp-server/test:/app/src/test/java/examples/test:ro" -v "$(pwd):/repo:ro" sinfallas/karatelabs:2.1.4@sha256:8b224c40e73342ace55800c91f50a5d325342911997ea99dbf8587bbc2d4bf9a mvn -B -q clean test
	fi
fi
if [ "${BASH_CHANGED}" = true ] && [ -d "./bash-scripts/test" ]; then
	if [ -f "./Makefile" ] && [ -d "./tests/bats" ] && command -v make >/dev/null 2>&1; then
		make shellcheck && make shfmt && make test-bats
	else
		mkdir -p .agents/.cache/coverage && chmod 0700 .agents/.cache
		KCOV_RUNNER_PY=$(cat <<'PYEOF'
import os, pathlib, re, shutil, stat, subprocess, sys
shutil.rmtree("/tmp/kcov-bash", ignore_errors=True)
env_sh = pathlib.Path("/tmp/kcov-env.sh")
env_sh.write_text(
    'if [[ "${KCOV_BASH_XTRACEFD:-}" =~ ^[0-9]+$ ]] && [ -p "/proc/${BASHPID}/fd/${KCOV_BASH_XTRACEFD}" ]; then\n'
    "  PS4='kcov@${BASH_SOURCE}@${LINENO}@'\n"
    '  BASH_XTRACEFD="${KCOV_BASH_XTRACEFD}"\n'
    "  set -x\n"
    "fi\n",
    encoding="utf-8",
)
rb = pathlib.Path("/tmp/run-bats.sh")
rb.write_text(
    "#!/usr/bin/env bash\n"
    "export -n BASH_XTRACEFD 2>/dev/null || unset BASH_XTRACEFD\n"
    "export BASH_ENV=/tmp/kcov-env.sh\n"
    'exec bats "$@"\n',
    encoding="utf-8",
)
rb.chmod(rb.stat().st_mode | stat.S_IXUSR)
suites = ["tests/bats/", "bash-scripts/test/"] if pathlib.Path("/repo/tests/bats").is_dir() else ["bash-scripts/test/"]
p = subprocess.run(
    [
        "kcov",
        "--bash-dont-parse-binary-dir",
        "--include-path=/repo,/tmp",
        "--exclude-pattern=/repo/tests,/repo/bash-scripts/test,/tmp/kcov-bash,/tmp/kcov-env.sh,/tmp/run-bats.sh,.bats.src,/tmp/bats-mock",
        "/tmp/kcov-bash",
        "/tmp/run-bats.sh",
        *suites,
    ],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
)
sys.stdout.write(p.stdout)
if p.returncode != 0:
    if "\nnot ok " not in ("\n" + p.stdout):
        sys.stderr.write("\n".join(p.stderr.splitlines()[-40:]) + "\n")
    sys.exit(p.returncode)
norm_script = pathlib.Path("/repo/.agents/scripts/normalize_kcov_cobertura.py")
if norm_script.is_file():
    subprocess.run(["/usr/bin/python3", str(norm_script), "--repo", "/repo", "--kcov-dir", "/tmp/kcov-bash", "--output", "/cov-out/bash.xml"], check=True)
else:
    xmls = sorted(x for x in pathlib.Path("/tmp/kcov-bash").rglob("cobertura.xml") if not x.parent.is_symlink())
    mxmls = [x for x in xmls if x.parent.name == "kcov-merged"]
    src = (mxmls[0] if mxmls else xmls[0]) if xmls else None
    if src is None:
        sys.exit(1)
    raw = src.read_text(encoding="utf-8")
    san = raw if "<!ENTITY" in raw.upper() else re.sub(r"<!DOCTYPE\s+coverage\s+[^\s[\]<>][^[\]<>]*>\r?\n?", "", raw, flags=re.I)
    out_p = pathlib.Path("/cov-out/bash.xml")
    out_p.write_text(san, encoding="utf-8")
    os.chmod(out_p, 0o600)
PYEOF
)
		export KCOV_RUNNER_PY
		docker run --rm --network none --restart=no --cap-drop=ALL --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e _USER=qa -e KCOV_RUNNER_PY -v "$(pwd):/repo:ro" -v "$(pwd)/.agents/.cache/coverage:/cov-out" -w /repo "${QA_BASH_IMAGE:-sinfallas/base-bash-qa:latest}" \
			bash -c 'shopt -s nullglob; raw=(scripts/*.sh scripts/*.sh.example .agents/scripts/*.sh instalar-hooks.sh */limpieza.sh mcp-server/example/verify-v2.sh bash-scripts/*.sh); if [ "${#raw[@]}" -gt 0 ]; then mapfile -t lint_files < <(printf "%s\n" "${raw[@]}" | sort -u); shellcheck -x "${lint_files[@]}" && shfmt -i 2 -ci -d "${lint_files[@]}"; fi && /usr/bin/python3 -c "${KCOV_RUNNER_PY}"'
	fi
fi
if [ "${DOCS_ONLY_PUSH}" != true ] && [ -x "./.agents/scripts/validate_calm_architecture.sh" ]; then
	./.agents/scripts/validate_calm_architecture.sh
fi
if [ -x "./.agents/scripts/certify_task_completion.sh" ]; then
	./.agents/scripts/certify_task_completion.sh
fi
EOF

chmod +x "${HOOKS_DIR}/pre-commit" "${HOOKS_DIR}/commit-msg" "${HOOKS_DIR}/pre-push"
echo "✅ ¡Barrera Git POSIX activada sin contaminar el host (Rule Zero)!"
exit 0
