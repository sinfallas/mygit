#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
export LC_ALL=C
set -Eeuo pipefail
shopt -s inherit_errexit

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

TARGET_SCRIPT=".agents/scripts/audit_pagespeed_insights.py"

if [ ! -f "${TARGET_SCRIPT}" ]; then
  echo "❌ [PSI-11X] No se encontró ${TARGET_SCRIPT} en ${REPO_ROOT}." >&2
  exit 1
fi

for psi_arg in "$@"; do
  case "${psi_arg}" in
    --api-key | --api-key=*)
      echo "❌ [PSI-11X] Pasa PAGESPEED_API_KEY por variable de entorno, nunca por CLI argv." >&2
      exit 1
      ;;
  esac
done

if [ -f "${QA11X_DOCKERENV_PATH:-/.dockerenv}" ] && ! command -v docker >/dev/null 2>&1; then
  exec python3 "${TARGET_SCRIPT}" "$@"
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "❌ [PSI-11X] Se requiere Docker para ejecutar auditar-pagespeed.sh bajo Regla Cero." >&2
  exit 1
fi

prev_is_output=0
for psi_arg in "$@"; do
  out_val=""
  if [ "${prev_is_output}" -eq 1 ]; then
    out_val="${psi_arg}"
    prev_is_output=0
  else
    case "${psi_arg}" in
      --output | -o)
        prev_is_output=1
        ;;
      --output=* | -o=*)
        out_val="${psi_arg#*=}"
        ;;
      -o?*)
        out_val="${psi_arg#-o}"
        ;;
    esac
  fi
  if [[ "${out_val}" == /* ]]; then
    echo "❌ [PSI-11X] --output ${out_val} usa ruta absoluta fuera del workspace; usa ruta relativa al workspace." >&2
    exit 1
  fi
done

PY_DOCKER_IMAGE="${QA_PYTHON_IMAGE:-sinfallas/base-python-uv:3.15@sha256:b7b2fe03853e3e26229d3f61bb0a92ccfae3251b450eb402cd5f9c57e0e530f7}"

exec docker run --rm --restart=no \
  --cap-drop=ALL \
  --cpus=1.0 --memory=512m --pids-limit=128 \
  --security-opt=no-new-privileges:true \
  -u "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e PAGESPEED_API_KEY \
  -e PSI_URL \
  -v "${REPO_ROOT}:/app" \
  -w /app \
  "${PY_DOCKER_IMAGE}" \
  python3 "${TARGET_SCRIPT}" "$@"
