#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Script universal de limpieza y saneamiento de espacio de trabajo (Estándar QA 11X)
# Erradica restos de pruebas, basura de SO/editores y bloqueos de permisos Docker (UID 0 / 10001) sin sudo.

export LC_ALL=C
set -Eeuo pipefail
shopt -s inherit_errexit

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${QA11X_REPO_ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
cd "${REPO_ROOT}"

QUIET=false
INCLUDE_REPORTS=false
DEEP_CLEAN=false
DOCKER_PRUNE=false
PRUNE_YES=false
for arg in "$@"; do
  case "${arg}" in
    -h | --help)
      echo "Uso: ./scripts/limpieza.sh [-q|--quiet] [--include-reports] [--deep] [--docker-prune] [-y|--yes]"
      echo "  Limpia cachés técnicas (Nivel 1), reportes humanos con --include-reports (Nivel 2) y estado persistente con --deep (Nivel 3)."
      exit 0
      ;;
    -q | --quiet) QUIET=true ;;
    --include-reports) INCLUDE_REPORTS=true ;;
    --deep)
      DEEP_CLEAN=true
      INCLUDE_REPORTS=true
      ;;
    --docker-prune) DOCKER_PRUNE=true ;;
    --yes | -y) PRUNE_YES=true ;;
    *)
      echo "❌ ERROR: Opción no reconocida en limpieza.sh: ${arg}" >&2
      exit 1
      ;;
  esac
done

if [ "${DOCKER_PRUNE}" = true ]; then
  if [ "${PRUNE_YES}" != true ]; then
    echo "❌ [Clean 11X] --docker-prune rechazado: añade --yes para confirmar la poda Docker acotada al proyecto." >&2
    exit 1
  fi
  DEEP_CLEAN=true
  INCLUDE_REPORTS=true
fi

clean_scope_dir() {
  local dir="$1"
  local preserve_dist="${2:-false}"

  # Nivel 1: cachés técnicas efímeras (seguras para purgar sin perder logs ni reportes humanos)
  rm -f \
    "${dir}/.coverage" "${dir}"/.coverage.* \
    "${dir}/.phpunit.result.cache" "${dir}/.php-cs-fixer.cache" "${dir}/.php-cs-fixer.dist.cache" \
    "${dir}/dependency-reduced-pom.xml" "${dir}/.Python" \
    "${dir}/.pnp" "${dir}/.pnp.js" "${dir}/.pnp.cjs" "${dir}/.pnp.loader.mjs" \
    "${dir}/.task_scratchpad.md" "${dir}"/.agents/*.scratchpad.md \
    "${dir}"/.agents/.cache/.session_checkpoint.*.tmp "${dir}"/.agents/.active_task.*.tmp \
    "${dir}"/*.tsbuildinfo "${dir}"/sinfallas-mcp-qa-11x-*.tgz "${dir}/karate.jar" "${dir}"/karate-*.jar 2>/dev/null || true

  if [ -n "${dir}" ] && [ -d "${dir}/bin" ] && [ ! -L "${dir}/bin" ]; then
    if [ -d "${dir}/obj" ] || compgen -G "${dir}/*.csproj" >/dev/null 2>&1 || compgen -G "${dir}/*.sln" >/dev/null 2>&1; then
      rm -rf "${dir:?}/bin" 2>/dev/null || true
    fi
  fi

  rm -rf \
    "${dir}/.pnpm-store" "${dir}/.turbo" "${dir}/.pytest_cache" "${dir}/.mypy_cache" "${dir}/.ruff_cache" \
    "${dir}/.hypothesis" "${dir}/.schemathesis" "${dir}/.tox" "${dir}/.nox" "${dir}/.uv" "${dir}/.eggs" \
    "${dir}/.benchmarks" "${dir}/.pdm-build" "${dir}/pip-wheel-metadata" \
    "${dir}/.phpunit.cache" "${dir}/.psalm" "${dir}/.bats-battery" \
    "${dir}/mutants" "${dir}/.mutmut-cache" "${dir}/.trivycache" \
    "${dir}/.deepeval" "${dir}/.promptfoo" \
    "${dir}/.agents/tmp" "${dir}/.agents/.cache/tmp" "${dir}/dist-ssr" "${dir}/.nuxt" "${dir}/.next" "${dir}/.output" "${dir}/.svelte-kit" "${dir}/.angular" \
    "${dir}/.vite" "${dir}/.vite-ssg-temp" "${dir}/.parcel-cache" "${dir}/.storybook-static" \
    "${dir}/.nyc_output" "${dir}/.stryker-tmp" "${dir}/.clinic" \
    "${dir}/playwright/.cache" "${dir}/.lighthouseci" "${dir}/.lhcache" \
    "${dir}/.eslintcache" "${dir}/.stylelintcache" \
    "${dir}/.dart_tool" "${dir}/.pub-cache" "${dir}/.gradle" \
    "${dir}/obj" "${dir}/StrykerOutput" "${dir}/mutants.out" \
    "${dir}/.gocache" "${dir}/.golangci-cache" 2>/dev/null || true

  if [ -d "${dir}/target" ] && [ ! -L "${dir}/target" ]; then
    find "${dir}/target" -mindepth 1 -maxdepth 1 \
      ! -name 'site' ! -name 'pit-reports' ! -name 'karate-reports' \
      -exec rm -rf {} + 2>/dev/null || true
    if [ -d "${dir}/target/site" ] && [ ! -L "${dir}/target/site" ]; then
      find "${dir}/target/site" -mindepth 1 -maxdepth 1 ! -name 'jacoco' -exec rm -rf {} + 2>/dev/null || true
      rmdir "${dir}/target/site" 2>/dev/null || true
    fi
    rmdir "${dir}/target" 2>/dev/null || true
  fi

  # Nivel 2: logs y reportes legibles por humanos (preservados por defecto; solo con --include-reports o --deep)
  if [ "${INCLUDE_REPORTS}" = true ]; then
    rm -f \
      "${dir}/coverage.xml" "${dir}/junit.xml" \
      "${dir}"/trivy-results* "${dir}/sbom.cyclonedx.json" "${dir}/sbom.cyclonedx.json.sha256" "${dir}/sbom.cyclonedx.json.hmac" "${dir}"/sbom-*.cdx.json "${dir}"/sbom-*.cdx.json.sha256 "${dir}"/sbom-*.cdx.json.hmac \
      "${dir}/cbom.cyclonedx.json" "${dir}"/cbom-*.cdx.json \
      "${dir}/mutmut-stats.json" "${dir}"/mutmut-*.json \
      "${dir}/infection.log" "${dir}/infection-summary.log" "${dir}/infection-report.json" \
      "${dir}/zap-report.html" "${dir}/zap-report.json" "${dir}/zap-report.xml" "${dir}/zap-report.md" \
      "${dir}/chaos-report.html" "${dir}/chaos-report.json" \
      "${dir}/k6-summary.json" "${dir}/k6-results.json" "${dir}/locust-report.html" "${dir}/psi-report.json" \
      "${dir}/release-readiness.json" "${dir}/release-readiness.md" \
      "${dir}/promptfoo-output.json" "${dir}/promptfoo-output.html" \
      "${dir}/deepeval-results.json" "${dir}/qa-11x-last-failure.json" "${dir}/profile.svg" \
      "${dir}"/*.clinic-*.html "${dir}"/*.log \
      "${dir}"/npm-debug.log* "${dir}"/yarn-debug.log* "${dir}"/yarn-error.log* "${dir}"/pnpm-debug.log* \
      "${dir}"/hs_err_pid*.log "${dir}"/*.heapsnapshot "${dir}"/*.cpuprofile 2>/dev/null || true

    rm -rf \
      "${dir}/htmlcov" "${dir}/coverage_report" "${dir}/coverage" \
      "${dir}/target" "${dir}/test/target" \
      "${dir}/TestResults" "${dir}/build/reports" "${dir}/mutation-report" \
      "${dir}/allure-results" "${dir}/allure-report" "${dir}/.allure" \
      "${dir}/.agents/artifacts" "${dir}/test-results" "${dir}/playwright-report" "${dir}/blob-report" \
      "${dir}/cypress/videos" "${dir}/cypress/screenshots" "${dir}/nginx-logs" "${dir}/reports" \
      "${dir}/wdio-logs" "${dir}/errorShots" "${dir}/lhci-reports" "${dir}/psi-reports" 2>/dev/null || true
  fi

  if [ "${DEEP_CLEAN}" = true ]; then
    rm -rf "${dir}/prometheus_data" 2>/dev/null || true
    if [ "${preserve_dist}" != "true" ]; then
      rm -rf "${dir}/dist" 2>/dev/null || true
    fi
  fi

  if [ -d "${dir}/graphify-out" ]; then
    find "${dir}/graphify-out" -mindepth 1 -maxdepth 1 \
      ! -name 'GRAPH_REPORT.md' ! -name 'graph.html' ! -name 'graph.json' ! -name 'manifest.json' \
      -exec rm -rf {} + 2>/dev/null || true
  fi
}

# 1. Detener contenedores efímeros, perfiles Compose y huérfanos clean-room (excluyendo fixtures semilla de example/)
if command -v docker >/dev/null 2>&1; then
  compose_down_flags=(--remove-orphans)
  if [ "${DEEP_CLEAN}" = true ]; then
    compose_down_flags+=(-v)
  fi
  find . -maxdepth 3 -name "docker-compose*.yml" \
    -not -path "*/.git/*" \
    -not -path "*/node_modules/*" \
    -not -path "./docs/examples/*" \
    -not -path "./mcp-server/example/*" | while IFS= read -r compose_file; do
      compose_dir="$(dirname "${compose_file}")"
      compose_name="${compose_file##*/}"
      (
        cd "${compose_dir}" && (
          docker compose --profile "*" -f "${compose_name}" down "${compose_down_flags[@]}" >/dev/null 2>&1 ||
            docker compose -f "${compose_name}" down "${compose_down_flags[@]}" >/dev/null 2>&1 ||
            true
        )
      )
    done

  mapfile -t cleanup_cids < <(docker ps -aq --filter status=restarting --filter status=exited --filter status=created --filter status=dead 2>/dev/null || true)
  for cid in "${cleanup_cids[@]}"; do
    [ -n "${cid}" ] || continue
    meta="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}|{{index .Config.Labels "com.docker.compose.project"}}|{{.State.Status}}' "${cid}" 2>/dev/null || true)"
    IFS='|' read -r wdir proj cstatus <<EOF
${meta}
EOF
    case "${wdir}" in
      "" | "<no value>") continue ;;
      "${REPO_ROOT}" | "${REPO_ROOT}/"* | "${HOME}/.cache/qa_mcp_cleanroom_"* | /tmp/qa_mcp_cleanroom_* | "${TMPDIR:-/tmp}/qa_mcp_cleanroom_"* | /tmp/qa-11x-* | "${TMPDIR:-/tmp}/qa-11x-"* | /tmp/qa11x-* | "${TMPDIR:-/tmp}/qa11x-"*)
        if [ "${cstatus}" = "restarting" ]; then
          docker update --restart=no "${cid}" >/dev/null 2>&1 || true
        fi
        docker rm -fv "${cid}" >/dev/null 2>&1 || true
        if [ -n "${proj}" ] && [ "${proj}" != "<no value>" ]; then
          docker network rm "${proj}_default" >/dev/null 2>&1 || true
          mapfile -t proj_nets < <(docker network ls -q --filter "label=com.docker.compose.project=${proj}" 2>/dev/null || true)
          for net_id in "${proj_nets[@]}"; do
            [ -n "${net_id}" ] || continue
            docker network rm "${net_id}" >/dev/null 2>&1 || true
          done
        fi
        ;;
    esac
  done
fi

# 2. Purga determinista de restos efímeros en caché del usuario y directorios temporales
tmp_base="${TMPDIR:-/tmp}"
rm -rf \
  "${HOME}/.cache/qa_mcp_cleanroom_"* \
  "${tmp_base}/qa_mcp_cleanroom_"* /tmp/qa_mcp_cleanroom_* \
  "${tmp_base}/qa-11x-last-failure.json" /tmp/qa-11x-last-failure.json \
  "${tmp_base}/qa11x-certify."* /tmp/qa11x-certify.* \
  "${tmp_base}/qa-11x-mcp-example-e2e-"* /tmp/qa-11x-mcp-example-e2e-* \
  "${tmp_base}/qa-11x-"* /tmp/qa-11x-* \
  "${tmp_base}/qa11x-"* /tmp/qa11x-* \
  "${tmp_base}/qa11x_"* /tmp/qa11x_* \
  "${tmp_base}/qa_install_skill_test_"* /tmp/qa_install_skill_test_* \
  "${tmp_base}/qa_blueprint_test_"* /tmp/qa_blueprint_test_* \
  "${tmp_base}/qa-t14-resilience-"* /tmp/qa-t14-resilience-* \
  "${tmp_base}/qa-prompt-guard-e2e-"* /tmp/qa-prompt-guard-e2e-* \
  "${tmp_base}/qa-inspect-test-"* /tmp/qa-inspect-test-* \
  "${tmp_base}/qa-reconcile-agents-test-"* /tmp/qa-reconcile-agents-test-* \
  "${tmp_base}/qa-init-agents-test-"* /tmp/qa-init-agents-test-* \
  "${tmp_base}/qa-tools-test-"* /tmp/qa-tools-test-* \
  "${tmp_base}/qa-fetcher-test-"* /tmp/qa-fetcher-test-* \
  "${tmp_base}/qa-18-test-"* /tmp/qa-18-test-* \
  "${tmp_base}/qa-evolution-test-"* /tmp/qa-evolution-test-* \
  "${tmp_base}/qa-merger-test-"* /tmp/qa-merger-test-* \
  "${tmp_base}/qa-calm-"* /tmp/qa-calm-* \
  "${tmp_base}/mcp-edge-tests-"* /tmp/mcp-edge-tests-* \
  "${tmp_base}/mcp-sec-test-"* /tmp/mcp-sec-test-* \
  "${tmp_base}/mcp-gate-test-"* /tmp/mcp-gate-test-* \
  "${tmp_base}/mcp-runner-test-"* /tmp/mcp-runner-test-* \
  "${tmp_base}/smoke_fastapi_"* /tmp/smoke_fastapi_* \
  "${tmp_base}/smoke_vue3_"* /tmp/smoke_vue3_* \
  "${tmp_base}/smoke_react-frontend_"* /tmp/smoke_react-frontend_* \
  "${tmp_base}/smoke_node-backend_"* /tmp/smoke_node-backend_* \
  "${tmp_base}/smoke_python_"* /tmp/smoke_python_* \
  "${tmp_base}/smoke_php_"* /tmp/smoke_php_* \
  "${tmp_base}/smoke_bash-scripts_"* /tmp/smoke_bash-scripts_* \
  "${tmp_base}/graphify_ast."*".log" /tmp/graphify_ast.*.log \
  "${tmp_base}/graphify_ast_"*.log /tmp/graphify_ast_*.log 2>/dev/null || true

# 3. Purga en raíz y subcarpetas (monorepos, stacks y arnés example/)
# Nota: Se preservan mcp-server/dist, .qa-11x-version, .agents/ACTIVE_TASK.md, .agents/.cache/{session_checkpoint,certify_state}.json y graphify-out/{graph.json,GRAPH_REPORT.md,graph.html,manifest.json}
rm -f ./ACTIVE_TASK.md 2>/dev/null || true
clean_scope_dir "." "false"

for sub in backend frontend fastapi vue3 react-frontend node-backend python php bash-scripts ai-evals mobile-appium vibe-rescue dotnet java go flutter rust mcp-server mcp-server/example mcp-server/example/backend mcp-server/example/frontend; do
  if [ -d "${sub}" ]; then
    if [ "${sub}" = "mcp-server" ]; then
      clean_scope_dir "${sub}" "true"
    else
      clean_scope_dir "${sub}" "false"
    fi
  fi
done

if [ -d "mcp-server/example" ]; then
  rm -rf \
    mcp-server/example/node_modules \
    mcp-server/example/frontend/node_modules \
    mcp-server/example/backend/.venv \
    mcp-server/example/backend/venv \
    mcp-server/example/.qa-11x-version \
    mcp-server/example/.agents/.qa-evidence.json \
    mcp-server/example/.agents/backups \
    mcp-server/example/.agents/proposals \
    mcp-server/example/.agents/.cache \
    mcp-server/example/.agents/artifacts 2>/dev/null || true
fi

# 4. Barrido recursivo de cachés Python, basura del SO, editores y conflictos mal ubicados
find . \
  \( -name ".git" -o -name "node_modules" -o -name ".venv" -o -name "venv" -o -name "vendor" \) -prune \
  -o -type d \( -name "__pycache__" -o -name "*.egg-info" \) -prune -exec rm -rf {} + 2>/dev/null || true

find . \
  \( -name ".git" -o -name "node_modules" -o -name ".venv" -o -name "venv" -o -name "vendor" \) -prune \
  -o -type f \( \
  -name "*.py[cod]" -o -name "*\$py.class" -o \
  -name ".DS_Store" -o -name "._*" -o -name "Thumbs.db" -o -name "ehthumbs.db" -o -name "Desktop.ini" -o \
  -name "*.swp" -o -name "*.swo" -o -name "*.swn" -o -name "*~" -o -name ".#*" -o -name "#*#" -o \
  -name "*.orig" -o -name "*.rej" \
  \) -exec rm -f {} + 2>/dev/null || true

# 5. Fallback con contenedor efímero Alpine para archivos creados por UID 0 (root) o UID 10001 (base-node-ionic) y normalización UID:GID
CURRENT_UID="$(id -u)"
CURRENT_GID="$(id -g)"
if command -v docker >/dev/null 2>&1; then
  docker run --rm --network none --restart=no --security-opt=no-new-privileges:true \
    --cap-drop=ALL --cap-add=CHOWN --cap-add=FOWNER --cap-add=DAC_OVERRIDE \
    --cpus=1.0 --memory=256m --pids-limit=64 \
    -v "${REPO_ROOT}:/workspace" alpine:3.21@sha256:bc21487101ae47172509130ee1092cc273a831968d64b617776d1f69c81e42ab sh -c '
    rm -rf /workspace/.coverage /workspace/.coverage.* /workspace/.pnpm-store /workspace/.turbo \
           /workspace/*/.pnpm-store /workspace/*/.turbo /workspace/mcp-server/example/.pnpm-store \
           /workspace/mobile-appium/.pnpm-store \
           /workspace/mcp-server/example/node_modules /workspace/mcp-server/example/frontend/node_modules \
           /workspace/mcp-server/example/backend/.venv /workspace/mcp-server/example/backend/venv \
           /workspace/.pytest_cache /workspace/.mypy_cache /workspace/.ruff_cache \
           /workspace/.hypothesis /workspace/.schemathesis /workspace/.tox /workspace/.nox /workspace/.uv /workspace/.eggs \
           /workspace/.phpunit.cache /workspace/.psalm /workspace/.bats-battery \
           /workspace/mutants /workspace/.mutmut-cache \
           /workspace/karate.jar /workspace/karate-*.jar /workspace/.trivycache \
           /workspace/.deepeval /workspace/.promptfoo /workspace/.nyc_output \
           /workspace/.nuxt /workspace/.next /workspace/.output /workspace/.svelte-kit /workspace/.angular \
           /workspace/.agents/.cache/tmp /workspace/*/.agents/.cache/tmp \
           /workspace/vibe-rescue/.pytest_cache /workspace/vibe-rescue/.mypy_cache /workspace/vibe-rescue/.ruff_cache \
           /workspace/backend/.pytest_cache /workspace/backend/.mypy_cache /workspace/backend/.ruff_cache \
           /workspace/frontend/.vite /workspace/frontend/.nuxt /workspace/frontend/.next /workspace/frontend/.output /workspace/frontend/.svelte-kit /workspace/frontend/.angular \
           /workspace/fastapi/.pytest_cache /workspace/fastapi/.mypy_cache /workspace/fastapi/.ruff_cache \
           /workspace/vue3/.vite /workspace/vue3/.nuxt /workspace/vue3/.output \
           /workspace/react-frontend/.vite /workspace/react-frontend/.next /workspace/react-frontend/.svelte-kit /workspace/react-frontend/.angular \
           /workspace/node-backend/.clinic \
           /workspace/python/.pytest_cache /workspace/python/.mypy_cache /workspace/python/.ruff_cache \
           /workspace/php/.phpunit.cache /workspace/php/.psalm \
           /workspace/bash-scripts/.bats-battery \
           /workspace/dotnet/obj /workspace/dotnet/StrykerOutput /workspace/java/.gradle \
           /workspace/go/.gocache /workspace/go/.golangci-cache \
           /workspace/flutter/.dart_tool /workspace/flutter/.pub-cache \
           /workspace/rust/mutants.out 2>/dev/null || true
    for tdir in /workspace/target /workspace/java/target /workspace/rust/target; do
      if [ -d "${tdir}" ] && [ ! -L "${tdir}" ]; then
        find "${tdir}" -mindepth 1 -maxdepth 1 ! -name "site" ! -name "pit-reports" ! -name "karate-reports" -exec rm -rf {} + 2>/dev/null || true
        if [ -d "${tdir}/site" ] && [ ! -L "${tdir}/site" ]; then
          find "${tdir}/site" -mindepth 1 -maxdepth 1 ! -name "jacoco" -exec rm -rf {} + 2>/dev/null || true
          rmdir "${tdir}/site" 2>/dev/null || true
        fi
        rmdir "${tdir}" 2>/dev/null || true
      fi
    done
    if [ "$3" = "true" ]; then
      rm -rf /workspace/htmlcov /workspace/coverage_report /workspace/coverage \
             /workspace/target /workspace/test/target /workspace/TestResults /workspace/build/reports /workspace/mutation-report \
             /workspace/allure-results /workspace/allure-report /workspace/.allure \
             /workspace/.agents/artifacts /workspace/*/.agents/artifacts \
             /workspace/reports /workspace/*/reports \
             /workspace/test-results /workspace/playwright-report /workspace/blob-report \
             /workspace/mcp-server/coverage /workspace/mcp-server/test/target \
             /workspace/mobile-appium/wdio-logs /workspace/mobile-appium/errorShots /workspace/mobile-appium/coverage \
             /workspace/backend/htmlcov /workspace/frontend/coverage /workspace/fastapi/htmlcov \
             /workspace/vue3/coverage /workspace/react-frontend/coverage /workspace/node-backend/coverage \
             /workspace/python/htmlcov /workspace/php/htmlcov /workspace/php/target /workspace/php/test/target \
             /workspace/bash-scripts/coverage_report /workspace/bash-scripts/target /workspace/bash-scripts/test/target \
             /workspace/dotnet/TestResults /workspace/dotnet/target /workspace/java/target /workspace/java/build/reports \
             /workspace/go/coverage /workspace/go/target /workspace/flutter/coverage /workspace/flutter/mutation-report \
             /workspace/rust/coverage /workspace/rust/target 2>/dev/null || true
    fi
    if [ "$4" = "true" ]; then
      rm -rf /workspace/prometheus_data /workspace/*/prometheus_data \
             /workspace/frontend/dist /workspace/vue3/dist /workspace/react-frontend/dist \
             /workspace/node-backend/dist /workspace/python/dist 2>/dev/null || true
    fi
    find /workspace \( -name ".git" -o -name "node_modules" -o -name ".venv" -o -name "venv" -o -name "vendor" \) -prune -o -type d \( -name "__pycache__" -o -name "*.egg-info" \) -prune -exec rm -rf {} + 2>/dev/null || true
    find /workspace \( -name ".git" -o -name "node_modules" -o -name ".venv" -o -name "venv" -o -name "vendor" \) -prune -o -type f \( -name "*.py[cod]" -o -name ".DS_Store" -o -name "Thumbs.db" -o -name "*.swp" -o -name "*.swo" -o -name "*~" -o -name "*.orig" -o -name "*.rej" \) -exec rm -f {} + 2>/dev/null || true
    chown -hR "$1:$2" /workspace/src /workspace/tests /workspace/test /workspace/scripts /workspace/docs /workspace/mcp-server /workspace/.agents /workspace/graphify-out /workspace/*/graphify-out 2>/dev/null || true
    find /workspace \( -name ".git" -o -name "node_modules" \) -prune -o \( -user 0 -o -user 10001 \) -exec chown -h "$1:$2" {} + 2>/dev/null || true
  ' _ "${CURRENT_UID}" "${CURRENT_GID}" "${INCLUDE_REPORTS}" "${DEEP_CLEAN}" >/dev/null 2>&1 || true
fi

if [ "${DEEP_CLEAN}" = true ]; then
  rm -rf .agents/backups .agents/proposals .agents/.qa-evidence.json \
    .agents/.cache/coverage .agents/.cache/tmp .agents/.cache/sarif .agents/artifacts \
    ./*/.agents/backups ./*/.agents/proposals ./*/.agents/.qa-evidence.json \
    ./*/.agents/.cache/coverage ./*/.agents/.cache/tmp ./*/.agents/.cache/sarif \
    "${HOME}/.cache/qa-11x-blueprints" "${tmp_base}/.qa11x_trivy_cache_"* /tmp/.qa11x_trivy_cache_* 2>/dev/null || true
  find . \
    \( -name ".git" -o -name "node_modules" -o -name ".venv" -o -name "venv" -o -name "vendor" \) -prune \
    -o -type f \( -name "*.11x-backup" -o -name "*.11x-incoming" \) \
    -exec rm -f {} + 2>/dev/null || true
  for bak_dir in .agents scripts ./*/.agents; do
    if [ -d "${bak_dir}" ] && [ ! -L "${bak_dir}" ]; then
      find "${bak_dir}" -type f -name "*.bak" -exec rm -f {} + 2>/dev/null || true
    fi
  done
fi

if [ "${DOCKER_PRUNE}" = true ] && [ "${PRUNE_YES}" = true ] && command -v docker >/dev/null 2>&1; then
  find . -maxdepth 3 -name "docker-compose*.yml" \
    -not -path "*/.git/*" \
    -not -path "*/node_modules/*" \
    -not -path "./docs/examples/*" \
    -not -path "./mcp-server/example/*" | while IFS= read -r compose_file; do
      compose_dir="$(dirname "${compose_file}")"
      compose_name="${compose_file##*/}"
      (
        cd "${compose_dir}" && (
          docker compose --profile "*" -f "${compose_name}" down -v --rmi local --remove-orphans >/dev/null 2>&1 ||
            docker compose -f "${compose_name}" down -v --rmi local --remove-orphans >/dev/null 2>&1 ||
            true
        )
      )
    done
fi

LOCAL_CLEAN_HOOK="${REPO_ROOT}/.agents/limpieza.local.sh"
if [ -f "${LOCAL_CLEAN_HOOK}" ] && [ ! -L "${LOCAL_CLEAN_HOOK}" ] && [ -O "${LOCAL_CLEAN_HOOK}" ]; then
  local_mode="$(stat -c '%a' "${LOCAL_CLEAN_HOOK}" 2>/dev/null || stat -f '%Lp' "${LOCAL_CLEAN_HOOK}" 2>/dev/null || echo '777')"
  if [ $((8#${local_mode} & 8#022)) -eq 0 ]; then
    # shellcheck source=/dev/null
    . "${LOCAL_CLEAN_HOOK}"
  else
    echo "⚠️ [Clean 11X] Omitiendo limpieza.local.sh por permisos inseguros (${local_mode})." >&2
  fi
fi

if [ "${QUIET}" = false ]; then
  echo "✔ [Clean 11X] Contenedores, cachés, basura de SO/editores y permisos saneados (UID ${CURRENT_UID}:${CURRENT_GID})."
fi
exit 0
