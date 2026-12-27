#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Extracción y actualización canónica e incremental de grafos semánticos AST (Graphify)
# para los stacks presentes en el proyecto (FastAPI, Python, Node, Vue 3, React, PHP, MCP, Backend, Frontend o Raíz).
# Cumple estrictamente con la Regla Cero (ejecución en contenedor Docker efímero) y salida Pass-Quiet (1 línea).

set -euo pipefail

SECONDS=0
REPO_ROOT="${QA11X_REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)}"
IMAGE_NAME="${QA_GRAPHIFY_IMAGE:-sinfallas/remote-graphify@sha256:25519c837d7a772de97928565ea9765ad3b87230a7c2d5160dc3f87e6065692c}"
FORCE_ALL=false
QUIET=false
JSON_OUT=false
TAIL_LINES=40
TARGET_STACK=""

usage() {
  echo "Uso: ./scripts/actualizar-grafos-graphify.sh [--all|--force] [-q|--quiet] [--json] [--tail N] [stack]"
  echo "  Actualiza incrementalmente los grafos AST Graphify en Docker efímero (Regla Cero)."
  echo "  -q, --quiet   Modo Pass-Quiet / Fail-Verbose (1 línea en PASS; log en .agents/.cache/logs/)."
  echo "  --json        Implica --quiet; emite JSON minificado (<=2KB PASS, <=8KB FAIL, 0 ANSI)."
  echo "  --tail N      Líneas finales mostradas en caso de fallo (por defecto: 40)."
}

while [ $# -gt 0 ]; do
  case "$1" in
    --all | --force)
      FORCE_ALL=true
      shift
      ;;
    -q | --quiet)
      QUIET=true
      shift
      ;;
    --json)
      QUIET=true
      JSON_OUT=true
      shift
      ;;
    --tail)
      if [ $# -lt 2 ] || ! [[ "$2" =~ ^[1-9][0-9]*$ ]]; then
        echo "❌ Error: --tail requiere un entero positivo." >&2
        exit 2
      fi
      TAIL_LINES="$2"
      shift 2
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    -*)
      echo "❌ Error: Opción no reconocida: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      if [ -n "${TARGET_STACK}" ]; then
        echo "❌ Error: Demasiados argumentos posicionales: $1" >&2
        exit 1
      fi
      TARGET_STACK="$1"
      shift
      ;;
  esac
done

byte_len() {
  local LC_ALL=C
  printf '%d' "${#1}"
}

slice_tail_half_utf8() {
  local LC_ALL=C.UTF-8
  local s="$1"
  local half=$((${#s} / 2))
  if [ "${half}" -le 0 ]; then
    return 0
  fi
  printf '%s' "${s:${half}}"
}

json_escape() {
  local s="$1"
  s="$(printf '%s' "${s}" | LC_ALL=C tr -d '\000-\010\013\014\016-\037')"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\t'/\\t}"
  s="${s//$'\n'/\\n}"
  printf '%s' "${s}"
}

sanitize_log_tail() {
  local file="$1"
  local max_lines="$2"
  LC_ALL=C sed -E $'s/\x1B\\][^\x07\x1B]*(\x07|\x1B\\\\)//g; s/\x1B\\[[0-?]*[ -/]*[@-~]//g; s/\r//g' "${file}" |
    LC_ALL=C tr -d '\000-\010\013\014\016-\037' |
    awk 'NF {print}' |
    tail -n "${max_lines}"
}

json_string_array() {
  local out=""
  local item
  for item in "$@"; do
    if [ -n "${out}" ]; then
      out="${out},"
    fi
    out="${out}\"$(json_escape "${item}")\""
  done
  printf '[%s]' "${out}"
}

persist_failure_log() {
  local src_log="$1"
  local label="$2"
  local safe_label="${label//[^A-Za-z0-9._-]/_}"
  local cache_root="${REPO_ROOT}/.agents/.cache"
  local logs_dir="${cache_root}/logs"
  if [ -L "${REPO_ROOT}/.agents" ] || [ -L "${cache_root}" ] || [ -L "${logs_dir}" ]; then
    printf '%s' "${src_log}"
    return 0
  fi
  mkdir -p "${logs_dir}"
  chmod 0700 "${cache_root}" "${logs_dir}" 2>/dev/null || true
  local dst_log="${logs_dir}/graphify-${safe_label}.log"
  if [ -L "${dst_log}" ]; then
    rm -f "${dst_log}"
  fi
  cp "${src_log}" "${dst_log}"
  chmod 0600 "${dst_log}" 2>/dev/null || true
  printf '%s' "${dst_log}"
}

emit_failure_and_exit() {
  local failed_label="$1"
  local rc="$2"
  local raw_log="$3"
  local saved_log
  saved_log="$(persist_failure_log "${raw_log}" "${failed_label}")"
  if [ "${saved_log}" != "${raw_log}" ]; then
    rm -f "${raw_log}"
  fi
  local total_lines
  total_lines="$(awk 'END {print NR}' "${saved_log}")"
  local raw_tail
  raw_tail="$(sanitize_log_tail "${saved_log}" "${TAIL_LINES}")"
  local remaining=0
  local truncated="false"
  if [ "${total_lines}" -gt "${TAIL_LINES}" ]; then
    remaining=$((total_lines - TAIL_LINES))
    truncated="true"
  fi
  if [ "${JSON_OUT}" = true ]; then
    local prefix suffix max_tail_bytes escaped_tail esc_bytes iter=0
    prefix="{\"ok\":false,\"failed_stack\":\"$(json_escape "${failed_label}")\",\"exit_code\":${rc},\"duration_s\":${SECONDS},\"log_path\":\"$(json_escape "${saved_log}")\",\"truncated\":true,\"remaining\":${remaining},\"tail\":\""
    suffix="\"}"
    max_tail_bytes=$((8192 - $(byte_len "${prefix}${suffix}")))
    escaped_tail="$(json_escape "${raw_tail}")"
    esc_bytes="$(byte_len "${escaped_tail}")"
    while [ "${esc_bytes}" -gt "${max_tail_bytes}" ] && [ "${iter}" -lt 16 ]; do
      truncated="true"
      raw_tail="$(slice_tail_half_utf8 "${raw_tail}")"
      if [ -z "${raw_tail}" ]; then
        escaped_tail=""
        break
      fi
      if [[ "${raw_tail}" == *$'\n'* ]]; then
        raw_tail="${raw_tail#*$'\n'}"
      fi
      escaped_tail="$(json_escape "${raw_tail}")"
      esc_bytes="$(byte_len "${escaped_tail}")"
      iter=$((iter + 1))
    done
    printf '{"ok":false,"failed_stack":"%s","exit_code":%d,"duration_s":%d,"log_path":"%s","truncated":%s,"remaining":%d,"tail":"%s"}\n' \
      "$(json_escape "${failed_label}")" "${rc}" "${SECONDS}" "$(json_escape "${saved_log}")" "${truncated}" "${remaining}" "${escaped_tail}"
  elif [ "${QUIET}" = true ]; then
    printf 'FAIL graphify stack=%s (exit=%d, duration=%ds, log=%s, showing last %d of %s lines)\n' \
      "${failed_label}" "${rc}" "${SECONDS}" "${saved_log}" "${TAIL_LINES}" "${total_lines}" >&2
    printf '%s\n' "${raw_tail}" >&2
  else
    echo "❌ [Graphify AST] Error al extraer el grafo en '${failed_label}' (log=${saved_log}):" >&2
    cat "${saved_log}" >&2
  fi
  exit "${rc}"
}

if ! command -v docker &>/dev/null; then
  echo "❌ Error: Docker no está instalado o no se encuentra en el PATH." >&2
  exit 1
fi

if ! docker image inspect "${IMAGE_NAME}" >/dev/null 2>&1; then
  docker pull -q "${IMAGE_NAME}" >/dev/null 2>&1 || true
fi

extract_graph_in_dir() {
  local target_dir="$1"
  local label="${2:-${target_dir}}"
  local log_file=""
  local rc=0
  log_file="$(mktemp /tmp/graphify_ast.XXXXXX.log)"
  trap 'rm -f "${log_file}"' RETURN
  set +e
  docker run --rm --restart=no --network none --cap-drop=ALL \
    --security-opt=no-new-privileges:true \
    -u "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -e NO_COLOR=1 \
    -e TERM=dumb \
    -e OLLAMA_BASE_URL="" \
    -v "${target_dir}:/app" \
    -w /app \
    "${IMAGE_NAME}" \
    sh -c "graphify extract . --code-only --allow-dedup-shrink && graphify cluster-only ." >"${log_file}" 2>&1
  rc=$?
  set -e
  if [ "${rc}" -ne 0 ]; then
    emit_failure_and_exit "${label}" "${rc}" "${log_file}"
  fi
  docker run --rm --restart=no --network none --cap-drop=ALL \
    --security-opt=no-new-privileges:true \
    -u "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -e NO_COLOR=1 \
    -e TERM=dumb \
    -v "${target_dir}:/work" \
    "${IMAGE_NAME}" \
    sh -c "rm -rf /work/graphify-out/cache /work/graphify-out/20* /work/graphify-out/.graphify_* /work/graphify-out/.cloud-cta-shown 2>/dev/null || true" >/dev/null 2>&1 || true
}

stack_needs_update() {
  local target_dir="$1"
  local rel_name="$2"
  local graph_file="${target_dir}/graphify-out/graph.json"

  if [ "${FORCE_ALL}" = true ] || [ ! -f "${graph_file}" ]; then
    return 0
  fi

  # 1. Revisar si existen archivos de código más recientes que graph.json
  local newer_files
  newer_files=$(find "${target_dir}" -maxdepth 7 \
    \( -name node_modules -o -name .git -o -name dist -o -name coverage -o -name graphify-out -o -name .venv -o -name vendor -o -name .next -o -name .nuxt -o -name .astro -o -name .react-router -o -name .tanstack -o -name .svelte-kit -o -name .angular -o -name .terraform \) -prune \
    -o -type f \( -name '*.ts' -o -name '*.tsx' -o -name '*.js' -o -name '*.mjs' -o -name '*.cjs' -o -name '*.jsx' -o -name '*.py' -o -name '*.vue' -o -name '*.svelte' -o -name '*.astro' -o -name '*.php' -o -name '*.sh' -o -name '*.cs' -o -name '*.razor' -o -name '*.cshtml' -o -name '*.java' -o -name '*.kt' -o -name '*.go' -o -name '*.dart' -o -name '*.rs' -o -name '*.tf' -o -name '*.tofu' -o -name '*.hcl' \) \
    -newer "${graph_file}" -print -quit 2>/dev/null || true)
  if [ -n "${newer_files}" ]; then
    return 0
  fi

  # 2. Revisar git status para cambios de código (excluyendo *.md y graphify-out)
  if command -v git &>/dev/null && [ -e "${REPO_ROOT}/.git" ]; then
    local git_code_changes
    git_code_changes=$(git -c core.quotePath=false -C "${REPO_ROOT}" status --porcelain --untracked-files=all "${rel_name}" 2>/dev/null |
      grep -vE '(\.md$|(^|[ /])(graphify-out|\.next|\.nuxt|\.astro|\.react-router|\.tanstack|\.svelte-kit|\.angular|node_modules|dist|coverage|\.venv|vendor)/)' || true)
    if [ -n "${git_code_changes}" ]; then
      return 0
    fi
  fi

  # 3. Verificar frescura del commit registrado en GRAPH_REPORT.md frente a HEAD
  local report_file="${target_dir}/graphify-out/GRAPH_REPORT.md"
  if [ -f "${report_file}" ] && command -v git &>/dev/null && [ -e "${REPO_ROOT}/.git" ]; then
    local built_sha head_sha
    built_sha=$(sed -n 's/^- Built from commit: [^0-9a-f]*\([0-9a-f][0-9a-f]*\).*$/\1/p' "${report_file}" | head -n 1)
    head_sha=$(git -C "${REPO_ROOT}" rev-parse HEAD 2>/dev/null || true)
    if [ -n "${built_sha}" ] && [ -n "${head_sha}" ] && [[ "${head_sha}" != "${built_sha}"* ]]; then
      return 0
    fi
  fi

  return 1
}

if [ -n "${TARGET_STACK}" ]; then
  case "${TARGET_STACK}" in
    /* | .. | ../* | */../* | */..)
      echo "❌ Error: TARGET_STACK inválido o fuera de REPO_ROOT: ${TARGET_STACK}" >&2
      exit 1
      ;;
  esac
  if [ ! -d "${REPO_ROOT}/${TARGET_STACK}" ]; then
    echo "❌ Error: Directorio de stack inexistente: ${TARGET_STACK}" >&2
    exit 1
  fi
  RESOLVED_STACK="$(cd "${REPO_ROOT}/${TARGET_STACK}" 2>/dev/null && pwd -P)" || {
    echo "❌ Error: No se pudo resolver TARGET_STACK: ${TARGET_STACK}" >&2
    exit 1
  }
  case "${RESOLVED_STACK}" in
    "${REPO_ROOT}" | "${REPO_ROOT}/"*)
      :
      ;;
    *)
      echo "❌ Error: Ruta TARGET_STACK escapa de REPO_ROOT: ${TARGET_STACK}" >&2
      exit 1
      ;;
  esac
  extract_graph_in_dir "${RESOLVED_STACK}" "${TARGET_STACK}"
  if [ "${JSON_OUT}" = true ]; then
    printf '{"ok":true,"updated_count":1,"skipped_count":0,"duration_s":%d,"updated":["%s"],"skipped":[]}\n' \
      "${SECONDS}" "$(json_escape "${TARGET_STACK}")"
  elif [ "${QUIET}" = true ]; then
    printf 'PASS graphify updated=1 skipped=0 (%ds) target=%s\n' "${SECONDS}" "${TARGET_STACK}"
  else
    echo "✔ [Graphify AST] Grafo semántico actualizado para '${TARGET_STACK}' -> ${TARGET_STACK}/graphify-out/graph.json."
  fi
  exit 0
fi

is_active_code_stack() {
  local dir="$1"
  [ -d "${dir}" ] || return 1
  if [ -f "${dir}/package.json" ] || [ -f "${dir}/pyproject.toml" ] || [ -f "${dir}/composer.json" ]; then
    return 0
  fi
  if [ -d "${dir}/src" ] || [ -d "${dir}/app" ]; then
    return 0
  fi
  if [ -n "$(find "${dir}" -maxdepth 2 -type f \( -name '*.py' -o -name '*.ts' -o -name '*.sh' -o -name '*.tf' -o -name '*.tofu' \) -print -quit 2>/dev/null)" ]; then
    return 0
  fi
  return 1
}

STACKS=()
for s in fastapi python node-backend vue3 react-frontend php mcp-server ai-evals mobile-appium vibe-rescue bash-scripts dotnet java go flutter rust iac backend frontend; do
  if is_active_code_stack "${REPO_ROOT}/${s}"; then
    STACKS+=("${s}")
  fi
done

UPDATED=()
SKIPPED=()

# Si existen scripts o validadores en la raíz (.agents/scripts o scripts), mantener también el grafo raíz al día
if [ -d "${REPO_ROOT}/scripts" ] || [ -d "${REPO_ROOT}/.agents/scripts" ] || [ ${#STACKS[@]} -eq 0 ]; then
  if stack_needs_update "${REPO_ROOT}" "."; then
    extract_graph_in_dir "${REPO_ROOT}" "root"
    UPDATED+=("root")
  else
    SKIPPED+=("root")
  fi
fi

for s in "${STACKS[@]}"; do
  if stack_needs_update "${REPO_ROOT}/${s}" "${s}"; then
    extract_graph_in_dir "${REPO_ROOT}/${s}" "${s}"
    UPDATED+=("${s}")
  else
    SKIPPED+=("${s}")
  fi
done

if [ "${JSON_OUT}" = true ]; then
  updated_json="$(json_string_array "${UPDATED[@]+"${UPDATED[@]}"}")"
  skipped_json="$(json_string_array "${SKIPPED[@]+"${SKIPPED[@]}"}")"
  printf '{"ok":true,"updated_count":%d,"skipped_count":%d,"duration_s":%d,"updated":%s,"skipped":%s}\n' \
    "${#UPDATED[@]}" "${#SKIPPED[@]}" "${SECONDS}" "${updated_json}" "${skipped_json}"
elif [ "${QUIET}" = true ]; then
  printf 'PASS graphify updated=%d skipped=%d (%ds)\n' "${#UPDATED[@]}" "${#SKIPPED[@]}" "${SECONDS}"
else
  echo "✔ [Graphify AST] Actualizados: ${#UPDATED[@]} (${UPDATED[*]:-ninguno}) | Omitidos sin cambios de código: ${#SKIPPED[@]} (${SKIPPED[*]:-ninguno})."
fi
