#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-2.0-only
# BATS tests for mygit shell scripts and hooks (QA-04, SEG-11, ARQ-06, ARQ-08).

setup() {
  TEST_TMP="$(mktemp -d)"
  REPO_ROOT="$(pwd)"
}

teardown() {
  rm -rf "$TEST_TMP"
}

@test "auditar-infra.sh --static-only passes including docker-compose.docs.yml" {
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 0 ]
  [[ "$output" == *"QA-DOCKER-LOOP-01"* ]]
}

@test "verificar-secretos.sh detects pypi token even when containing mock substring" {
  local prefix="pypi"
  local body="AgEIcHlwaS5vcmcCJG1vY2sxMjM0NTY3ODkw"
  printf 'token = "%s-%s"\n' "$prefix" "$body" > "$TEST_TMP/leak.py"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" leak.py
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"leak.py"* ]]
}

@test "verificar-secretos.sh reports audited suppression count" {
  local prefix="pypi"
  local body="AgEIcHlwaS5vcmcCJDEyMzQ1Njc4OTA="
  local marker="secret-scan-ignore"
  printf 'token = "%s-%s" # %s\n' "$prefix" "$body" "$marker" > "$TEST_TMP/suppressed.py"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" suppressed.py
  popd >/dev/null
  [ "$status" -eq 0 ]
  [[ "$output" == *"1 supresiones secret-scan-ignore"* ]]
}

@test "verificar-secretos.sh blocks .env file target" {
  printf 'FOO=bar\n' > "$TEST_TMP/.env.prod"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" .env.prod
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"Archivo sensible"* ]]
}

@test "verificar-secretos.sh detects ghr_ tokens of 20+ chars" {
  local prefix="ghr"
  local body="1234567890abcdefghij"
  printf 'tok = "%s_%s"\n' "$prefix" "$body" > "$TEST_TMP/ghr.py"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" ghr.py
  popd >/dev/null
  [ "$status" -eq 1 ]
}

@test "deploy-cloudflare.sh rejects --env with insecure permissions" {
  printf 'CLOUDFLARE_API_TOKEN=abc\n' > "$TEST_TMP/bad.env"
  chmod 0644 "$TEST_TMP/bad.env"
  run bash "$REPO_ROOT/scripts/deploy-cloudflare.sh" --dry-run --env "$TEST_TMP/bad.env"
  [ "$status" -eq 2 ]
}

@test "deploy-cloudflare.sh --help documents usage" {
  run bash "$REPO_ROOT/scripts/deploy-cloudflare.sh" --help
  [ "$status" -eq 0 ]
  [[ "$output" == *"--dry-run"* ]]
}

@test "deploy-cloudflare.sh load_cf_env_file strips CRLF and inline comments" {
  local env_file="$TEST_TMP/cf.env"
  printf 'CLOUDFLARE_API_TOKEN=tok123 # inline comment\r\nCLOUDFLARE_ACCOUNT_ID="acct456"\r\n' > "$env_file"
  chmod 0600 "$env_file"
  run bash -c '
    set -euo pipefail
    eval "$(sed -n "/^check_env_permissions()/,/^}/p" "'"$REPO_ROOT"'/scripts/deploy-cloudflare.sh")"
    eval "$(sed -n "/^strip_env_value()/,/^}/p" "'"$REPO_ROOT"'/scripts/deploy-cloudflare.sh")"
    eval "$(sed -n "/^load_cf_env_file()/,/^}/p" "'"$REPO_ROOT"'/scripts/deploy-cloudflare.sh")"
    load_cf_env_file "'"$env_file"'"
    printf "%s|%s" "$CLOUDFLARE_API_TOKEN" "$CLOUDFLARE_ACCOUNT_ID"
  '
  [ "$status" -eq 0 ]
  [ "$output" = "tok123|acct456" ]
}

@test "publish-pypi.sh --help exits 0 and prints usage" {
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --help
  [ "$status" -eq 0 ]
}

@test "instalar-hooks.sh syntax is valid bash" {
  run bash -n "$REPO_ROOT/instalar-hooks.sh"
  [ "$status" -eq 0 ]
}

@test "all project shell scripts pass bash -n syntax check" {
  for script in "$REPO_ROOT"/scripts/*.sh; do
    bash -n "$script"
  done
}
