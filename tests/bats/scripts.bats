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

@test "auditar-infra.sh --static-only passes" {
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
