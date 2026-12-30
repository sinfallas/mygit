#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-2.0-only
# Functional and negative BATS tests for all mygit shell scripts, launcher, and hooks (REQ-053, kcov >= 75%).
# Note: keep failing/negative invocations in separate @test blocks so kcov PS4 tracing stays active per test.

setup() {
  TEST_TMP="$(mktemp -d)"
  REPO_ROOT="$(pwd)"
  MOCK_BIN="$TEST_TMP/mock-bin"
  mkdir -p "$MOCK_BIN"
}

teardown() {
  rm -rf "$TEST_TMP"
}

create_mock_docker() {
  local mode="${1:-ok}"
  cat >"$MOCK_BIN/docker" <<EOF
#!/usr/bin/env bash
set -euo pipefail
echo "MOCK_DOCKER: \$*" >>"$TEST_TMP/docker.log"
case "$mode" in
  fail)
    echo "simulated docker failure" >&2
    exit 1
    ;;
  fail_fs)
    for arg in "\$@"; do
      if [ "\$arg" = "fs" ]; then
        echo "HIGH CVE-2026-0001 simulated" >&2
        exit 1
      fi
    done
    exit 0
    ;;
  sbom)
    for arg in "\$@"; do
      if [ "\$arg" = "fs" ]; then
        mkdir -p "$TEST_TMP/sbomrepo"
        printf '{"bomFormat":"CycloneDX","specVersion":"1.5"}\n' >"$TEST_TMP/sbomrepo/sbom.cyclonedx.json"
        exit 0
      fi
    done
    printf '0000000000000000000000000000000000000000000000000000000000000000  sbom.cyclonedx.json\n' >"$TEST_TMP/sbomrepo/sbom.cyclonedx.json.sha256"
    printf '1111111111111111111111111111111111111111111111111111111111111111  sbom.cyclonedx.json\n' >"$TEST_TMP/sbomrepo/sbom.cyclonedx.json.hmac"
    exit 0
    ;;
  *)
    exit 0
    ;;
esac
EOF
  chmod +x "$MOCK_BIN/docker"
}

# ---------------------------------------------------------------------------
# Launcher ./mygit
# ---------------------------------------------------------------------------

@test "mygit launcher resolves symlinks, injects PYTHONPATH, and passes syntax check" {
  run sh -n "$REPO_ROOT/mygit"
  [ "$status" -eq 0 ]
  cat >"$MOCK_BIN/python3" <<'EOF'
#!/bin/sh
echo "PY_ARGS:$*"
echo "PY_PATH:${PYTHONPATH:-}"
EOF
  chmod +x "$MOCK_BIN/python3"
  ln -s "$REPO_ROOT/mygit" "$TEST_TMP/mygit-link"
  export PATH="$MOCK_BIN:$PATH"
  run sh "$TEST_TMP/mygit-link" --version
  [ "$status" -eq 0 ]
  [[ "$output" == *"PY_ARGS:-m mygit --version"* ]]
  [[ "$output" == *"/src"* ]]
}

# ---------------------------------------------------------------------------
# scripts/verificar-secretos.sh
# ---------------------------------------------------------------------------

@test "verificar-secretos.sh --help, -- separator, abs path, directory expansion, and non-git scan" {
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" --help
  [ "$status" -eq 0 ]
  [[ "$output" == *"Uso:"* ]]

  pushd "$TEST_TMP" >/dev/null
  mkdir -p "$TEST_TMP/sub"
  printf 'x = 1\n' >"$TEST_TMP/ok.py"
  printf 'ok = 1\n' >"$TEST_TMP/sub/clean.py"
  printf 'bin' >"$TEST_TMP/sub/icon.png"

  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" -- ok.py
  [ "$status" -eq 0 ]
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" "$TEST_TMP/ok.py"
  [ "$status" -eq 0 ]
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" sub
  [ "$status" -eq 0 ]
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh"
  [ "$status" -eq 0 ]
  popd >/dev/null
}

@test "verificar-secretos.sh reports audited secret-scan-ignore suppression count" {
  local p_pypi="pypi"
  local b_pypi="AgEIcHlwaS5vcmcCJDEyMzQ1Njc4OTA="
  local marker="secret-scan-ignore"
  printf 'token = "%s-%s" # %s\n' "$p_pypi" "$b_pypi" "$marker" >"$TEST_TMP/suppressed.py"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" suppressed.py
  popd >/dev/null
  [ "$status" -eq 0 ]
  [[ "$output" == *"1 supresiones secret-scan-ignore"* ]]
}

@test "verificar-secretos.sh detects pypi token even with mock substring" {
  local p_pypi="pypi"
  local b_pypi="AgEIcHlwaS5vcmcCJG1vY2sxMjM0NTY3ODkw"
  printf 'token = "%s-%s"\n' "$p_pypi" "$b_pypi" >"$TEST_TMP/leak.py"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" leak.py
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"leak.py"* ]]
}

@test "verificar-secretos.sh detects ghr_ 20+ char token" {
  local p_ghr="ghr"
  local b_ghr="1234567890abcdefghij"
  printf 'tok = "%s_%s"\n' "$p_ghr" "$b_ghr" >"$TEST_TMP/ghr.py"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" ghr.py
  popd >/dev/null
  [ "$status" -eq 1 ]
}

@test "verificar-secretos.sh blocks unknown option" {
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" --unknown-flag
  [ "$status" -eq 1 ]
}

@test "verificar-secretos.sh blocks path traversal" {
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" ../escape.py
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"traversal"* ]]
}

@test "verificar-secretos.sh blocks outside-repo absolute path" {
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" /etc/passwd
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"fuera del repositorio"* ]]
}

@test "verificar-secretos.sh blocks missing explicit target" {
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" nonexistent.py
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"inexistente"* ]]
}

@test "verificar-secretos.sh blocks .env inside target directory" {
  mkdir -p "$TEST_TMP/sub"
  printf 'FOO=bar\n' >"$TEST_TMP/sub/.env.prod"
  pushd "$TEST_TMP" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh" sub
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"Archivo sensible"* ]]
}

@test "verificar-secretos.sh allows 0600 local .env* in clean tracked git repo" {
  mkdir -p "$TEST_TMP/envok"
  printf '.env.*\n' >"$TEST_TMP/envok/.gitignore"
  printf 'hello\n' >"$TEST_TMP/envok/README.md"
  printf 'KEY=val\n' >"$TEST_TMP/envok/.env.secret"
  chmod 0600 "$TEST_TMP/envok/.env.secret"
  git -C "$TEST_TMP/envok" init -q
  git -C "$TEST_TMP/envok" config user.name "Test"
  git -C "$TEST_TMP/envok" config user.email "t@example.com"
  git -C "$TEST_TMP/envok" add .gitignore README.md
  git -C "$TEST_TMP/envok" commit -q -m "init"
  pushd "$TEST_TMP/envok" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh"
  popd >/dev/null
  [ "$status" -eq 0 ]
}

@test "verificar-secretos.sh rejects 0644 local .env* (SEG-01)" {
  mkdir -p "$TEST_TMP/envperm"
  printf '.env.*\n' >"$TEST_TMP/envperm/.gitignore"
  printf 'hello\n' >"$TEST_TMP/envperm/README.md"
  printf 'KEY=val\n' >"$TEST_TMP/envperm/.env.secret"
  chmod 0644 "$TEST_TMP/envperm/.env.secret"
  git -C "$TEST_TMP/envperm" init -q
  git -C "$TEST_TMP/envperm" add .gitignore README.md
  pushd "$TEST_TMP/envperm" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh"
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"permisos inseguros"* ]]
}

@test "verificar-secretos.sh blocks tracked .env in git index" {
  mkdir -p "$TEST_TMP/envtracked"
  printf 'KEY=val\n' >"$TEST_TMP/envtracked/.env.secret"
  chmod 0600 "$TEST_TMP/envtracked/.env.secret"
  git -C "$TEST_TMP/envtracked" init -q
  git -C "$TEST_TMP/envtracked" add -f .env.secret
  pushd "$TEST_TMP/envtracked" >/dev/null
  run bash "$REPO_ROOT/scripts/verificar-secretos.sh"
  popd >/dev/null
  [ "$status" -eq 1 ]
  [[ "$output" == *"trackeado en Git"* ]]
}

# ---------------------------------------------------------------------------
# scripts/auditar-infra.sh
# ---------------------------------------------------------------------------

@test "auditar-infra.sh --help and --static-only pass on clean repo" {
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --help
  [ "$status" -eq 0 ]
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 0 ]
  [[ "$output" == *"QA-DOCKER-LOOP-01"* ]]
}

@test "auditar-infra.sh rejects invalid option" {
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --bad-flag
  [ "$status" -eq 1 ]
}

@test "auditar-infra.sh catches QA-CI-ESCAPE-01 in GitHub workflows" {
  local bad_wf="$TEST_TMP/bad-wf"
  mkdir -p "$bad_wf/.github/workflows"
  printf 'jobs:\n  t:\n    steps:\n      - run: echo $${FOO}\n' >"$bad_wf/.github/workflows/ci.yml"
  export QA11X_REPO_ROOT="$bad_wf"
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"QA-CI-ESCAPE-01"* ]]
}

@test "auditar-infra.sh catches QA-MAKE-CURDIR-01 in sub-Makefile" {
  local bad_mk="$TEST_TMP/bad-mk"
  mkdir -p "$bad_mk/sub"
  printf 'all:\n\techo $(PWD)\n' >"$bad_mk/sub/Makefile"
  export QA11X_REPO_ROOT="$bad_mk"
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"QA-MAKE-CURDIR-01"* ]]
}

@test "auditar-infra.sh catches QA-DOCKER-LOOP-01 restart:always in compose" {
  local bad_cmp="$TEST_TMP/bad-cmp"
  mkdir -p "$bad_cmp"
  printf 'services:\n  qa:\n    restart: always\n' >"$bad_cmp/docker-compose.qa.yml"
  export QA11X_REPO_ROOT="$bad_cmp"
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"QA-DOCKER-LOOP-01"* ]]
}

@test "auditar-infra.sh catches QA-DOCKER-LOOP-01 up --wait without --wait-timeout" {
  local bad_sh="$TEST_TMP/bad-sh"
  mkdir -p "$bad_sh"
  printf 'all:\n\tdocker compose up --wait\n' >"$bad_sh/Makefile"
  export QA11X_REPO_ROOT="$bad_sh"
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"--wait-timeout"* ]]
}

@test "auditar-infra.sh runs full Trivy config + fs scan and hits SHA-256 cache on second run" {
  local clean_repo="$TEST_TMP/clean-iac"
  mkdir -p "$clean_repo/.agents/.cache"
  printf 'services:\n  qa:\n    restart: "no"\n' >"$clean_repo/docker-compose.qa.yml"
  printf 'severity:\n  - HIGH\n' >"$clean_repo/.trivy.yaml"
  printf '{"statements":[]}\n' >"$clean_repo/.openvex.json"
  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$clean_repo"
  export QA11X_TRIVY_CACHE_DIR="$TEST_TMP/trivy-cache"

  run bash "$REPO_ROOT/scripts/auditar-infra.sh"
  [ "$status" -eq 0 ]
  [[ "$output" == *"verificados sin hallazgos"* ]]
  grep -q -- '--config' "$TEST_TMP/docker.log"
  grep -q -- '.openvex.json' "$TEST_TMP/docker.log"
  grep -q -- ':ro' "$TEST_TMP/docker.log"
  local first_calls
  first_calls="$(wc -l <"$TEST_TMP/docker.log")"
  [ "$first_calls" -ge 2 ]

  run bash "$REPO_ROOT/scripts/auditar-infra.sh"
  [ "$status" -eq 0 ]
  [[ "$output" == *"caché SHA-256"* ]]
  local second_calls
  second_calls="$(wc -l <"$TEST_TMP/docker.log")"
  [ "$second_calls" -eq "$first_calls" ]
}

@test "auditar-infra.sh surfaces Trivy IaC config failures with --force" {
  local clean_repo="$TEST_TMP/fail-iac"
  mkdir -p "$clean_repo"
  printf 'services:\n  qa:\n    restart: "no"\n' >"$clean_repo/docker-compose.qa.yml"
  create_mock_docker fail
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$clean_repo"
  export QA11X_TRIVY_CACHE_DIR="$TEST_TMP/trivy-cache"
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --force
  [ "$status" -eq 1 ]
  [[ "$output" == *"Trivy IaC"* ]]
}

@test "auditar-infra.sh surfaces Trivy FS vulnerability failures with --force" {
  local clean_repo="$TEST_TMP/fail-fs"
  mkdir -p "$clean_repo"
  printf 'services:\n  qa:\n    restart: "no"\n' >"$clean_repo/docker-compose.qa.yml"
  create_mock_docker fail_fs
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$clean_repo"
  export QA11X_TRIVY_CACHE_DIR="$TEST_TMP/trivy-cache"
  run bash "$REPO_ROOT/scripts/auditar-infra.sh" --force
  [ "$status" -eq 1 ]
  [[ "$output" == *"Trivy FS"* ]]
}

# ---------------------------------------------------------------------------
# scripts/limpieza.sh
# ---------------------------------------------------------------------------

@test "limpieza.sh --help and L1/L2/L3 cleanup with mock docker and local hooks" {
  run bash "$REPO_ROOT/scripts/limpieza.sh" --help
  [ "$status" -eq 0 ]

  local clean_ws="$TEST_TMP/clean-ws"
  mkdir -p "$clean_ws/.pytest_cache" "$clean_ws/.ruff_cache" "$clean_ws/src/__pycache__" "$clean_ws/graphify-out/cache" "$clean_ws/.agents" "$clean_ws/target/site/jacoco" "$clean_ws/bin" "$clean_ws/obj"
  touch "$clean_ws/.coverage" "$clean_ws/coverage.xml" "$clean_ws/src/__pycache__/a.pyc" "$clean_ws/graphify-out/graph.json" "$clean_ws/graphify-out/cache/tmp"
  printf 'services:\n  qa:\n    restart: "no"\n' >"$clean_ws/docker-compose.qa.yml"
  printf 'echo local_hook_ok\n' >"$clean_ws/.agents/limpieza.local.sh"
  chmod 0700 "$clean_ws/.agents/limpieza.local.sh"

  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$clean_ws"

  run bash "$REPO_ROOT/scripts/limpieza.sh"
  [ "$status" -eq 0 ]
  [[ "$output" == *"local_hook_ok"* ]]
  [ ! -e "$clean_ws/.pytest_cache" ]
  [ ! -e "$clean_ws/.coverage" ]
  [ ! -e "$clean_ws/src/__pycache__" ]
  [ ! -e "$clean_ws/obj" ]
  [ ! -e "$clean_ws/bin" ]
  [ -f "$clean_ws/coverage.xml" ]
  [ -f "$clean_ws/graphify-out/graph.json" ]
  [ ! -e "$clean_ws/graphify-out/cache" ]

  chmod 0777 "$clean_ws/.agents/limpieza.local.sh"
  run bash "$REPO_ROOT/scripts/limpieza.sh" --include-reports --quiet
  [ "$status" -eq 0 ]
  [[ "$output" != *"local_hook_ok"* ]]
  [ ! -e "$clean_ws/coverage.xml" ]
  rm -f "$clean_ws/.agents/limpieza.local.sh"

  mkdir -p "$clean_ws/dist" "$clean_ws/.agents/backups"
  run bash "$REPO_ROOT/scripts/limpieza.sh" --docker-prune --yes --quiet
  [ "$status" -eq 0 ]
  [ ! -e "$clean_ws/dist" ]
  [ ! -e "$clean_ws/.agents/backups" ]
}

@test "limpieza.sh rejects unknown option" {
  run bash "$REPO_ROOT/scripts/limpieza.sh" --bad-opt
  [ "$status" -eq 1 ]
}

@test "limpieza.sh rejects --docker-prune without --yes" {
  run bash "$REPO_ROOT/scripts/limpieza.sh" --docker-prune
  [ "$status" -eq 1 ]
  [[ "$output" == *"--yes"* ]]
}

# ---------------------------------------------------------------------------
# scripts/generar-sbom-cyclonedx.sh
# ---------------------------------------------------------------------------

@test "generar-sbom-cyclonedx.sh --help and full SBOM generation with mock docker" {
  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" --help
  [ "$status" -eq 0 ]

  local sbom_repo="$TEST_TMP/sbomrepo"
  mkdir -p "$sbom_repo"
  printf 'severity:\n  - HIGH\n' >"$sbom_repo/.trivy.yaml"
  create_mock_docker sbom
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$sbom_repo"
  export QA11X_TRIVY_CACHE_DIR="$TEST_TMP/trivy-cache"
  export QA11X_ATTESTATION_KEY="test-key"

  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh"
  [ "$status" -eq 0 ]
  [[ "$output" == *"Generado exitosamente"* ]]
  [ -f "$sbom_repo/sbom.cyclonedx.json.sha256" ]
  [ -f "$sbom_repo/sbom.cyclonedx.json.hmac" ]
  grep -q -- '-e QA11X_ATTESTATION_KEY' "$TEST_TMP/docker.log"

  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" sbom.cyclonedx.json
  [ "$status" -eq 0 ]
}

@test "generar-sbom-cyclonedx.sh rejects invalid flag" {
  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" --invalid-opt
  [ "$status" -eq 1 ]
}

@test "generar-sbom-cyclonedx.sh rejects too many arguments" {
  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" a.json b.json
  [ "$status" -eq 1 ]
}

@test "generar-sbom-cyclonedx.sh rejects path traversal and absolute path" {
  export QA11X_REPO_ROOT="$TEST_TMP"
  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" ../escape.json
  [ "$status" -eq 1 ]
  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" /tmp/abs-sbom.json
  [ "$status" -eq 1 ]
}

@test "generar-sbom-cyclonedx.sh blocks symlink escape" {
  local sbom_repo="$TEST_TMP/sbomsym"
  mkdir -p "$sbom_repo"
  ln -s /tmp "$sbom_repo/symout"
  export QA11X_REPO_ROOT="$sbom_repo"
  run bash "$REPO_ROOT/scripts/generar-sbom-cyclonedx.sh" symout/out.json
  [ "$status" -eq 1 ]
  [[ "$output" == *"enlace simbólico"* ]]
}

# ---------------------------------------------------------------------------
# scripts/actualizar-grafos-graphify.sh
# ---------------------------------------------------------------------------

@test "actualizar-grafos-graphify.sh --help, --force --json, incremental skip, and target stack" {
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --help
  [ "$status" -eq 0 ]
  [[ "$output" == *"Graphify"* ]]

  local grepo="$TEST_TMP/grepo"
  mkdir -p "$grepo/src" "$grepo/scripts" "$grepo/python"
  printf 'x = 1\n' >"$grepo/src/app.py"
  printf 'y = 2\n' >"$grepo/python/mod.py"
  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$grepo"

  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force --json
  [ "$status" -eq 0 ]
  [[ "$output" == *'"ok":true'* ]]

  mkdir -p "$grepo/graphify-out" "$grepo/python/graphify-out"
  printf '{}\n' >"$grepo/graphify-out/graph.json"
  printf '{}\n' >"$grepo/python/graphify-out/graph.json"
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --quiet
  [ "$status" -eq 0 ]
  [[ "$output" == *"PASS graphify"* ]]

  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force --quiet src
  [ "$status" -eq 0 ]
  [[ "$output" == *"PASS graphify"* ]]

  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force --json src
  [ "$status" -eq 0 ]
  [[ "$output" == *'"updated":["src"]'* ]]

  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force src
  [ "$status" -eq 0 ]
}

@test "actualizar-grafos-graphify.sh emits structured JSON failure log on docker error" {
  local grepo="$TEST_TMP/grepo-fail-json"
  mkdir -p "$grepo/scripts"
  create_mock_docker fail
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$grepo"
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force --json --tail 10
  [ "$status" -eq 1 ]
  [[ "$output" == *'"ok":false'* ]]
  [ -f "$grepo/.agents/.cache/logs/graphify-root.log" ]
}

@test "actualizar-grafos-graphify.sh emits --quiet failure summary on docker error" {
  local grepo="$TEST_TMP/grepo-fail-quiet"
  mkdir -p "$grepo/scripts"
  create_mock_docker fail
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$grepo"
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force --quiet --tail 5
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL graphify"* ]]
}

@test "actualizar-grafos-graphify.sh emits verbose failure on docker error" {
  local grepo="$TEST_TMP/grepo-fail-verb"
  mkdir -p "$grepo/scripts"
  create_mock_docker fail
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$grepo"
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --force
  [ "$status" -eq 1 ]
}

@test "actualizar-grafos-graphify.sh rejects invalid --tail and traversal stack" {
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --tail 0
  [ "$status" -eq 2 ]
}

@test "actualizar-grafos-graphify.sh rejects unknown option" {
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" --unknown
  [ "$status" -eq 1 ]
}

@test "actualizar-grafos-graphify.sh rejects traversal stack" {
  local grepo="$TEST_TMP/grepo-trav"
  mkdir -p "$grepo"
  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$grepo"
  run bash "$REPO_ROOT/scripts/actualizar-grafos-graphify.sh" ../outside
  [ "$status" -eq 1 ]
}

# ---------------------------------------------------------------------------
# scripts/publish-pypi.sh
# ---------------------------------------------------------------------------

@test "publish-pypi.sh --help, --build-only, --test-pypi, and --pypi with 0600 token file" {
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --help
  [ "$status" -eq 0 ]

  local pubrepo="$TEST_TMP/pubrepo"
  mkdir -p "$pubrepo"
  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$pubrepo"
  export UV_PUBLISH_TOKEN=""

  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --build-only
  [ "$status" -eq 0 ]
  [[ "$output" == *"--build-only requested"* ]]
  grep -q -- '--network none' "$TEST_TMP/docker.log"
  grep -q -- '--read-only' "$TEST_TMP/docker.log"

  local tok_var="UV_PUBLISH_TOKEN"
  local tok_val="synth-tok-1234"
  printf '%s="%s"\n' "$tok_var" "$tok_val" >"$pubrepo/.env.publish"
  chmod 0600 "$pubrepo/.env.publish"

  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --test-pypi
  [ "$status" -eq 0 ]
  [[ "$output" == *"Published mygit-cli to TestPyPI"* ]]
  grep -q -- 'https://test.pypi.org/legacy/' "$TEST_TMP/docker.log"
  grep -q -- '-e UV_PUBLISH_TOKEN' "$TEST_TMP/docker.log"

  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --env-file "$pubrepo/.env.publish" --pypi
  [ "$status" -eq 0 ]
  [[ "$output" == *"Published mygit-cli to PyPI"* ]]
  grep -q -- 'uv publish "\$@" /app/dist/\*' "$TEST_TMP/docker.log"
}

@test "publish-pypi.sh rejects placeholder token in .env.publish" {
  local pubrepo="$TEST_TMP/pub-placeholder"
  mkdir -p "$pubrepo"
  create_mock_docker ok
  printf 'UV_PUBLISH_TOKEN="<your-pypi-api-token>"\n' >"$pubrepo/.env.publish"
  chmod 0600 "$pubrepo/.env.publish"
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$pubrepo"
  export UV_PUBLISH_TOKEN=""
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --test-pypi
  [ "$status" -eq 4 ]
}

@test "publish-pypi.sh rejects unknown flag" {
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --unknown
  [ "$status" -eq 2 ]
}

@test "publish-pypi.sh rejects --env-file without path" {
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --env-file
  [ "$status" -eq 2 ]
}

@test "publish-pypi.sh rejects missing UV_PUBLISH_TOKEN" {
  local pubrepo="$TEST_TMP/pub-notok"
  mkdir -p "$pubrepo"
  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$pubrepo"
  export UV_PUBLISH_TOKEN=""
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --test-pypi
  [ "$status" -eq 4 ]
}

@test "publish-pypi.sh rejects nonexistent --env-file" {
  local pubrepo="$TEST_TMP/pub-nofile"
  mkdir -p "$pubrepo"
  create_mock_docker ok
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$pubrepo"
  export UV_PUBLISH_TOKEN=""
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --env-file "$pubrepo/missing.env" --pypi
  [ "$status" -eq 2 ]
}

@test "publish-pypi.sh rejects insecure 0644 token file" {
  local pubrepo="$TEST_TMP/pub-perm"
  mkdir -p "$pubrepo"
  create_mock_docker ok
  local tok_var="UV_PUBLISH_TOKEN"
  local tok_val="synth-tok-1234"
  printf '%s="%s"\n' "$tok_var" "$tok_val" >"$pubrepo/.env.publish"
  chmod 0644 "$pubrepo/.env.publish"
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$pubrepo"
  export UV_PUBLISH_TOKEN=""
  run bash "$REPO_ROOT/scripts/publish-pypi.sh" --env-file "$pubrepo/.env.publish" --test-pypi
  [ "$status" -eq 2 ]
  [[ "$output" == *"Insecure permissions"* ]]
}

# ---------------------------------------------------------------------------
# instalar-hooks.sh
# ---------------------------------------------------------------------------

@test "instalar-hooks.sh --help, installs POSIX hooks, backs up unmanaged hooks, and commit-msg validates" {
  run bash "$REPO_ROOT/instalar-hooks.sh" --help
  [ "$status" -eq 0 ]

  mkdir -p "$TEST_TMP/hookrepo"
  git -C "$TEST_TMP/hookrepo" init -q
  printf '#!/bin/sh\necho custom\n' >"$TEST_TMP/hookrepo/.git/hooks/pre-commit"
  chmod +x "$TEST_TMP/hookrepo/.git/hooks/pre-commit"

  export QA11X_FORCE_POSIX_HOOKS=1
  export QA11X_REPO_ROOT="$TEST_TMP/hookrepo"
  run bash "$REPO_ROOT/instalar-hooks.sh"
  [ "$status" -eq 0 ]
  [ -x "$TEST_TMP/hookrepo/.git/hooks/pre-commit" ]
  [ -x "$TEST_TMP/hookrepo/.git/hooks/commit-msg" ]
  [ -x "$TEST_TMP/hookrepo/.git/hooks/pre-push" ]
  ls "$TEST_TMP/hookrepo/.git/hooks/pre-commit.bak."* >/dev/null

  printf 'feat(cli): add real hook test\n' >"$TEST_TMP/good_msg.txt"
  run bash "$TEST_TMP/hookrepo/.git/hooks/commit-msg" "$TEST_TMP/good_msg.txt"
  [ "$status" -eq 0 ]

  printf 'bad commit message without type\n' >"$TEST_TMP/bad_msg.txt"
  run bash "$TEST_TMP/hookrepo/.git/hooks/commit-msg" "$TEST_TMP/bad_msg.txt"
  [ "$status" -eq 1 ]

  # Generated pre-commit hook fails closed when scripts/verificar-secretos.sh is missing
  git -C "$TEST_TMP/hookrepo" config user.email "t@e.com"
  git -C "$TEST_TMP/hookrepo" config user.name "T"
  printf 'clean\n' >"$TEST_TMP/hookrepo/a.txt"
  git -C "$TEST_TMP/hookrepo" add a.txt
  run bash -c "cd '$TEST_TMP/hookrepo' && ./.git/hooks/pre-commit"
  [ "$status" -eq 1 ]

  # With executable verificar-secretos.sh stub, pre-commit passes and pre-push runs make targets
  mkdir -p "$TEST_TMP/hookrepo/scripts"
  printf '#!/usr/bin/env bash\nexit 0\n' >"$TEST_TMP/hookrepo/scripts/verificar-secretos.sh"
  chmod +x "$TEST_TMP/hookrepo/scripts/verificar-secretos.sh"
  run bash -c "cd '$TEST_TMP/hookrepo' && ./.git/hooks/pre-commit"
  [ "$status" -eq 0 ]

  touch "$TEST_TMP/hookrepo/Makefile"
  cat >"$MOCK_BIN/make" <<'EOF'
#!/usr/bin/env bash
echo "MAKE:$*" >>"$TEST_TMP/make.log"
exit 0
EOF
  chmod +x "$MOCK_BIN/make"
  export PATH="$MOCK_BIN:$PATH"
  export TEST_TMP
  run bash -c "cd '$TEST_TMP/hookrepo' && ./.git/hooks/pre-push"
  [ "$status" -eq 0 ]
  grep -q 'MAKE:qa-bats' "$TEST_TMP/make.log"
  grep -q 'MAKE:qa-unit' "$TEST_TMP/make.log"
}

@test "limpieza.sh does not delete sibling repository containers (mygit vs mygit-lab)" {
  local base_ws="$TEST_TMP/mygit"
  local sibling_ws="$TEST_TMP/mygit-lab"
  mkdir -p "$base_ws" "$sibling_ws"
  cat >"$MOCK_BIN/docker" <<EOF
#!/usr/bin/env bash
echo "MOCK_DOCKER: \$*" >>"$TEST_TMP/docker.log"
case "\$1" in
  ps) echo "cid_sibling" ;;
  inspect) echo "${sibling_ws}|mygit-lab|exited" ;;
  *) exit 0 ;;
esac
EOF
  chmod +x "$MOCK_BIN/docker"
  export PATH="$MOCK_BIN:$PATH"
  export QA11X_REPO_ROOT="$base_ws"
  run bash "$REPO_ROOT/scripts/limpieza.sh" --quiet
  [ "$status" -eq 0 ]
  ! grep -q 'rm -fv cid_sibling' "$TEST_TMP/docker.log"
}

@test "debian/preinst removes unmanaged legacy script and preserves dpkg-owned or non-install actions" {
  local fake_root="$TEST_TMP/dpkg-root"
  local legacy="$fake_root/usr/bin/mygit.sh"
  mkdir -p "$fake_root/usr/bin"
  printf '#!/bin/sh\necho legacy\n' >"$legacy"
  cat >"$MOCK_BIN/dpkg" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$TEST_TMP/dpkg.log"
exit "\${MOCK_DPKG_RC:-1}"
EOF
  chmod +x "$MOCK_BIN/dpkg"
  export PATH="$MOCK_BIN:$PATH"
  export DPKG_ROOT="$fake_root"

  # Non-install/upgrade action must preserve file without calling dpkg
  MOCK_DPKG_RC=1 run sh "$REPO_ROOT/debian/preinst" abort-upgrade
  [ "$status" -eq 0 ]
  [ -e "$legacy" ]
  [ ! -e "$TEST_TMP/dpkg.log" ]

  # dpkg-owned file must be preserved on install/upgrade and pass --root
  MOCK_DPKG_RC=0 run sh "$REPO_ROOT/debian/preinst" upgrade
  [ "$status" -eq 0 ]
  [ -e "$legacy" ]
  grep -q -- "--root=$fake_root -S /usr/bin/mygit.sh" "$TEST_TMP/dpkg.log"

  # Unmanaged legacy file must be removed on install
  MOCK_DPKG_RC=1 run sh "$REPO_ROOT/debian/preinst" install
  [ "$status" -eq 0 ]
  [ ! -e "$legacy" ]
}

@test "instalar-hooks.sh rejects non-git directory" {
  mkdir -p "$TEST_TMP/not-a-repo"
  export QA11X_REPO_ROOT="$TEST_TMP/not-a-repo"
  run bash "$REPO_ROOT/instalar-hooks.sh"
  [ "$status" -eq 1 ]
}

@test "all project shell scripts pass syntax checks and dead web scripts stay absent" {
  [ ! -e "$REPO_ROOT/scripts/audit-edge.sh" ]
  [ ! -e "$REPO_ROOT/scripts/auditar-pagespeed.sh" ]
  for script in "$REPO_ROOT"/scripts/*.sh "$REPO_ROOT/instalar-hooks.sh"; do
    bash -n "$script"
  done
  sh -n "$REPO_ROOT/mygit"
  sh -n "$REPO_ROOT/debian/preinst"
}
