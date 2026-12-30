#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Inicializar la barrera de entrada Git (Lefthook o hooks POSIX puros) para mygit (Rule Zero).

export LC_ALL=C
set -Eeuo pipefail
shopt -s inherit_errexit

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  echo "Uso: ./instalar-hooks.sh"
  echo "  Configura hooks Git (Lefthook si está disponible, o hooks POSIX Rule Zero)."
  exit 0
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${QA11X_REPO_ROOT:-${SCRIPT_DIR}}"
cd "${REPO_ROOT}"

echo "🛡️ Configurando Barrera de Entrada Corporativa (Estándar QA 11X)..."

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "❌ Error: No se encontró un repositorio Git válido en $(pwd)." >&2
  exit 1
fi

if [ "${QA11X_FORCE_POSIX_HOOKS:-0}" != "1" ] && command -v lefthook >/dev/null 2>&1; then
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

if [ "${#STAGED_FILES[@]}" -gt 0 ]; then
  if [ ! -x "./scripts/verificar-secretos.sh" ]; then
    echo "❌ Error: ./scripts/verificar-secretos.sh ausente o sin permisos de ejecución." >&2
    exit 1
  fi
  ./scripts/verificar-secretos.sh -- "${STAGED_FILES[@]}"
fi

PY_STAGED=()
SH_STAGED=()
for sfile in "${STAGED_FILES[@]+"${STAGED_FILES[@]}"}"; do
  [ -f "${sfile}" ] || continue
  case "${sfile}" in
    .venv/* | venv/* | mutants/* | graphify-out/*) continue ;;
    *.py) PY_STAGED+=("${sfile}") ;;
    *.sh | mygit | debian/preinst) SH_STAGED+=("${sfile}") ;;
  esac
done

if [ "${#SH_STAGED[@]}" -gt 0 ]; then
  docker run --rm --network none --restart=no --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges:true --memory=512m --pids-limit=128 \
    --tmpfs /tmp:size=32M,noexec,nosuid,nodev \
    -u "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$(pwd):/repo:ro" -w /repo \
    "${QA_BASH_IMAGE:-sinfallas/base-bash-qa:latest@sha256:9aa9aff39303b33268917378585f1706cfec079a02aaabc6bf29c8df2cd5059d}" \
    bash -c 'shellcheck -x -S warning "$@" && shfmt -i 2 -ci -d "$@"' _ "${SH_STAGED[@]}"
fi

if [ "${#PY_STAGED[@]}" -gt 0 ] && [ -f "./docker-compose.qa.yml" ]; then
  QA_UID="$(id -u)" QA_GID="$(id -g)" QA_OFFLINE=1 \
    docker compose -f docker-compose.qa.yml run --rm -T -u "$(id -u):$(id -g)" qa-backend \
    bash -euo pipefail -c 'ruff check "$@" && ruff format --check "$@" && mypy --strict --cache-dir=/tmp/mypy-cache src/ mutmut_gates.py' _ "${PY_STAGED[@]}"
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
      ! printf '%s\n' "${FIRST_LINE}" | grep -Eq '^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert|security)(\([a-z0-9._/,-]+\))?!?: .{1,100}$'
  }; then
    echo "❌ [Conventional Commits] Formato requerido (<= 100 chars)." >&2
    exit 1
  fi
fi
EOF

backup_hook_if_unmanaged "${HOOKS_DIR}/pre-push"
cat >"${HOOKS_DIR}/pre-push" <<'EOF'
#!/usr/bin/env bash
# Managed by QA-11X instalar-hooks.sh
set -euo pipefail

if [ -x "./scripts/auditar-infra.sh" ]; then
  ./scripts/auditar-infra.sh
fi
if [ -f "./Makefile" ] && command -v make >/dev/null 2>&1; then
  make qa-bats
  make qa-unit
fi
EOF

chmod +x "${HOOKS_DIR}/pre-commit" "${HOOKS_DIR}/commit-msg" "${HOOKS_DIR}/pre-push"
echo "✅ ¡Barrera Git POSIX activada sin contaminar el host (Rule Zero)!"
exit 0
