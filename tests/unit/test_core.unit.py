"""Pruebas unitarias del núcleo: config, errores, locking, git, safety, reporting y context."""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from helpers import git, init_bare_repo, init_local_repo, write_secure_config

from mygit.config import (
    ProviderConfig,
    SafetyConfig,
    build_ssh_url,
    default_config_path,
    load_config,
    resolve_token,
)
from mygit.context import MAX_CONTEXT_BYTES, collect_capabilities, collect_repo_context
from mygit.errors import (
    AuthNetworkError,
    ConfigError,
    ExitCode,
    GuardrailError,
    LockError,
    MyGitError,
    redact_secrets,
)
from mygit.git_runner import (
    GitRunOptions,
    build_git_env,
    classify_git_error,
    is_git_repo,
    list_remotes,
    ls_remote_refs,
    parse_ls_remote_refs,
    run_git,
    run_git_checked,
)
from mygit.locking import acquire_lock, resolve_lock_dir
from mygit.reporting import (
    CommandOutcome,
    emit_outcome,
    format_json_envelope,
    outcome_from_error,
    style,
    use_color,
)
from mygit.safety import (
    enforce_pre_commit_safety,
    ensure_branch_not_protected,
    ensure_confirmed,
    ensure_writable,
    scan_working_tree,
)

VALID_TOML = """
[defaults]
cache_dir = "~/tmp-cache"
workers = 2
git_timeout_sec = 200
http_timeout_sec = 20

[safety]
read_only = false
protected_branches = ["main", "master"]
max_file_size_mb = 5
block_secret_files = true

[providers.gitlab_home]
type = "gitlab"
base_url = "https://git.local.example"
git_host = "git.local.example"
ssh_port = 2222
namespace = "team/core"
token_env = "MYGIT_GL_HOME"

[providers.github]
type = "github"
base_url = "https://api.github.com"
git_host = "github.com"
username = "sinfallas"
token_env = "MYGIT_GH"

[[mirrors]]
name = "home-to-github"
source = "gitlab_home"
targets = ["github"]
include_private = true
exclude = ["tmp-*"]
create_missing = true
prune = false
"""


def test_req_001_loads_valid_agnostic_config(tmp_path: Path) -> None:
    """REQ-001: Carga proveedores arbitrarios (self-hosted -> cloud) con permisos 0600."""
    cfg_file = write_secure_config(tmp_path / "config.toml", VALID_TOML)
    cfg = load_config(cfg_file)
    assert cfg.defaults.workers == 2
    assert cfg.providers["gitlab_home"].ssh_port == 2222
    assert cfg.mirrors[0].source == "gitlab_home"
    assert cfg.mirrors[0].targets == ("github",)
    assert (
        build_ssh_url(cfg.providers["gitlab_home"], "mygit")
        == "ssh://git@git.local.example:2222/team/core/mygit.git"
    )
    assert (
        build_ssh_url(cfg.providers["github"], "mygit")
        == "git@github.com:sinfallas/mygit.git"
    )


def test_req_001_rejects_insecure_permissions_and_bad_toml(tmp_path: Path) -> None:
    """REQ-001: Rechaza config con permisos accesibles a grupo/otros o sintaxis inválida."""
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(VALID_TOML, encoding="utf-8")
    os.chmod(cfg_file, 0o644)
    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_file)
    assert exc_info.value.code == ExitCode.USAGE_OR_CONFIG

    bad_toml = write_secure_config(tmp_path / "bad.toml", "[broken")
    with pytest.raises(ConfigError):
        load_config(bad_toml)

    missing = tmp_path / "missing.toml"
    with pytest.raises(ConfigError):
        load_config(missing, require_exists=True)
    fallback = load_config(missing, require_exists=False)
    assert fallback.providers == {}


@pytest.mark.parametrize(
    "toml_body",
    [
        "[defaults]\nworkers = 0\n",
        "[safety]\nmax_file_size_mb = 0\n",
        '[safety]\nprotected_branches = "not-a-list"\n',
        'providers = "bad"\n',
        "[providers]\nbad = 123\n",
        '[providers.x]\ntype = "svn"\ngit_host = "a"\nnamespace = "b"\n',
        '[providers.x]\ntype = "github"\ngit_host = ""\nnamespace = "b"\n',
        '[providers.x]\ntype = "github"\ngit_host = "g"\nnamespace = "u"\nssh_port = 70000\n',
        '[providers.x]\ntype = "github"\ngit_host = "g"\nnamespace = "u"\nbase_url = "http://insecure.example"\n',
        'mirrors = "bad"\n',
        '[[mirrors]]\nname = ""\nsource = "a"\ntargets = ["b"]\n',
        '[providers.a]\ntype = "github"\ngit_host = "g"\nnamespace = "u"\n[[mirrors]]\nname = "m"\nsource = "missing"\ntargets = ["a"]\n',
        '[providers.a]\ntype = "github"\ngit_host = "g"\nnamespace = "u"\n[[mirrors]]\nname = "m"\nsource = "a"\ntargets = ["a"]\n',
        '[providers.a]\ntype = "github"\ngit_host = "g"\nnamespace = "u"\n[providers.b]\ntype = "gitlab"\ngit_host = "l"\nnamespace = "u"\n[[mirrors]]\nname = "dup"\nsource = "a"\ntargets = ["b"]\n[[mirrors]]\nname = "dup"\nsource = "a"\ntargets = ["b"]\n',
    ],
)
def test_req_001_validation_errors(tmp_path: Path, toml_body: str) -> None:
    """REQ-001: Valida errores estructurales de proveedores y pipelines."""
    cfg_file = write_secure_config(tmp_path / "invalid.toml", toml_body)
    with pytest.raises(ConfigError):
        load_config(cfg_file)


def test_req_001_default_config_path_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """REQ-001: Respeta MYGIT_CONFIG y XDG_CONFIG_HOME."""
    custom = tmp_path / "custom.toml"
    monkeypatch.setenv("MYGIT_CONFIG", str(custom))
    assert default_config_path() == custom
    monkeypatch.delenv("MYGIT_CONFIG")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert default_config_path() == tmp_path / "xdg" / "mygit" / "config.toml"


def test_req_002_token_resolution_and_secret_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-002: Lee token desde env var, falla con código 4 sin exponer secretos."""
    prov = ProviderConfig(
        name="github",
        provider_type="github",
        git_host="github.com",
        namespace="sinfallas",
        token_env="MYGIT_TEST_TOKEN",
    )
    monkeypatch.delenv("MYGIT_TEST_TOKEN", raising=False)
    with pytest.raises(AuthNetworkError) as missing_exc:
        resolve_token(prov)
    assert missing_exc.value.code == ExitCode.AUTH_OR_NETWORK
    assert "MYGIT_TEST_TOKEN" in missing_exc.value.message

    no_env_prov = ProviderConfig(
        name="gh", provider_type="github", git_host="github.com", namespace="u"
    )
    with pytest.raises(AuthNetworkError):
        resolve_token(no_env_prov)

    fake_token = "ghp" + "_" + "1234567890abcdefghij1234567890"
    fake_gl = "glpat" + "-" + "abcdefghijklmnop1234"
    monkeypatch.setenv("MYGIT_TEST_TOKEN", fake_token)
    assert resolve_token(prov) == fake_token

    raw = (
        f"Authorization: Bearer {fake_token} "
        f"PRIVATE-TOKEN: {fake_gl} "
        "https://user:supersecret@git.example/repo.git customtok123"
    )
    redacted = redact_secrets(raw, extra_secrets=("customtok123",))
    assert fake_token not in redacted
    assert fake_gl not in redacted
    assert "supersecret" not in redacted
    assert "customtok123" not in redacted
    assert "***REDACTED***" in redacted


def test_req_003_flock_blocks_concurrent_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-003: Adquiere flock no bloqueante y rechaza instancias solapadas con código 3."""
    lock_dir = tmp_path / "locks"
    with acquire_lock("repo-a", lock_dir=lock_dir) as lock_path:
        assert lock_path.is_file()
        assert (lock_dir.stat().st_mode & 0o777) == 0o700
        with pytest.raises(LockError) as exc_info:
            with acquire_lock("repo-a", lock_dir=lock_dir):
                pass
        assert exc_info.value.code == ExitCode.LOCKED
    # Tras liberar, permite re-adquirir
    with acquire_lock("repo-a", lock_dir=lock_dir):
        pass

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert resolve_lock_dir() == tmp_path / "mygit"


def test_req_015_git_runner_non_tty_refs_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-011, REQ-015: Entorno no-TTY fail-fast, filtro de refspecs y manejo de errores."""
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    env = build_git_env(GitRunOptions(non_interactive=True, env_extra={"X_TEST": "1"}))
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "BatchMode=yes" in env["GIT_SSH_COMMAND"]
    assert env["X_TEST"] == "1"

    assert (
        classify_git_error("Permission denied (publickey).") == ExitCode.AUTH_OR_NETWORK
    )
    assert classify_git_error("not a git repository") == ExitCode.GENERIC_ERROR

    sample = "\n".join(
        [
            "aaa111\trefs/heads/main",
            "bbb222\trefs/tags/v1.0",
            "ccc333\trefs/tags/v1.0^{}",
            "ddd444\trefs/pull/12/head",
            "eee555\trefs/merge-requests/4/head",
        ]
    )
    refs = parse_ls_remote_refs(sample)
    assert refs == {"refs/heads/main": "aaa111", "refs/tags/v1.0": "bbb222"}

    bare = init_bare_repo(tmp_path / "bare.git")
    work = init_local_repo(tmp_path / "work", origin=bare)
    assert is_git_repo(work) is True
    assert is_git_repo(tmp_path / "missing") is False
    assert list_remotes(work)["origin"] == str(bare)
    assert "refs/heads/main" in ls_remote_refs(str(bare))

    with pytest.raises(MyGitError):
        run_git_checked(
            ["rev-parse", "--verify", "no-such-ref"], GitRunOptions(cwd=work)
        )

    with patch(
        "mygit.git_runner.subprocess.run",
        side_effect=subprocess.TimeoutExpired(["git"], 1),
    ):
        with pytest.raises(AuthNetworkError):
            run_git(["status"], GitRunOptions(cwd=work, timeout_sec=1))

    with patch("mygit.git_runner.shutil.which", return_value=None):
        with pytest.raises(MyGitError):
            run_git(["--version"])


def test_req_017_safety_guardrails_and_confirmation(tmp_path: Path) -> None:
    """REQ-015, REQ-017: Bloquea read_only, sin TTY, ramas protegidas, secretos y archivos grandes."""
    ro_safety = SafetyConfig(read_only=True)
    with pytest.raises(GuardrailError) as exc_ro:
        ensure_writable(ro_safety, "push")
    assert exc_ro.value.code == ExitCode.GUARDRAIL_BLOCKED

    ensure_confirmed("ok?", yes=True, interactive=False)
    with pytest.raises(GuardrailError) as exc_tty:
        ensure_confirmed("confirmar?", yes=False, interactive=False)
    assert exc_tty.value.code == ExitCode.GUARDRAIL_BLOCKED

    with patch("builtins.input", return_value="s"):
        ensure_confirmed("confirmar?", yes=False, interactive=True)
    with patch("builtins.input", return_value="n"):
        with pytest.raises(GuardrailError):
            ensure_confirmed("confirmar?", yes=False, interactive=True)

    safety = SafetyConfig(max_file_size_mb=1)
    ensure_branch_not_protected("feature/x", safety, allow_protected=False)
    ensure_branch_not_protected("refs/heads/main", safety, allow_protected=True)
    with pytest.raises(GuardrailError):
        ensure_branch_not_protected("refs/heads/main", safety, allow_protected=False)

    repo = init_local_repo(tmp_path / "repo")
    (repo / ".env").write_text("APP=1\n", encoding="utf-8")
    secret_val = "ghp" + "_" + "secretvalue1234567890abcdef"
    (repo / "leak.txt").write_text(f"TOKEN={secret_val}\n", encoding="utf-8")
    (repo / "huge.bin").write_bytes(b"\x00" * (1024 * 1024 + 10))

    findings = scan_working_tree(repo, safety)
    reasons = {(f.path, f.reason) for f in findings}
    assert (".env", "secret_path_glob") in reasons
    assert ("leak.txt", "secret_pattern:token_github") in reasons
    assert ("huge.bin", "exceeds_max_file_size_mb(1)") in reasons

    with pytest.raises(GuardrailError) as exc_pre:
        enforce_pre_commit_safety(repo, safety, allow_risky=False)
    assert secret_val not in exc_pre.value.message
    enforce_pre_commit_safety(repo, safety, allow_risky=True)


def test_req_014_req_015_reporting_json_and_no_color(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-014, REQ-015: Respeta NO_COLOR y produce envelope JSON estable."""
    monkeypatch.setenv("NO_COLOR", "1")
    out = io.StringIO()
    err = io.StringIO()
    assert use_color(out) is False
    assert style("hola", "ok", color=False) == "hola"
    assert "\033[" in style("hola", "ok", color=True)

    outcome = CommandOutcome(
        command="doctor",
        exit_code=ExitCode.OK,
        data={"checks": []},
        human_lines=["ok"],
        hints=["listo"],
    )
    raw_json = format_json_envelope(outcome)
    parsed = json.loads(raw_json)
    assert parsed["schema_version"] == "1.0"
    assert parsed["ok"] is True
    assert parsed["exit_code"] == 0

    assert emit_outcome(outcome, as_json=True, out=out, err_out=err) == 0
    assert json.loads(out.getvalue())["command"] == "doctor"

    fake_err_tok = "ghp" + "_" + "1234567890abcdefghij"
    err_outcome = outcome_from_error(
        "push", AuthNetworkError(f"fallo {fake_err_tok}", hint="revisa token")
    )
    out2, err2 = io.StringIO(), io.StringIO()
    assert emit_outcome(err_outcome, as_json=False, out=out2, err_out=err2) == 4
    assert fake_err_tok not in err2.getvalue()
    assert "Sugerencia:" in out2.getvalue()


def test_req_016_context_compact_and_capabilities(tmp_path: Path) -> None:
    """REQ-016: Snapshot compacto <= 4096 bytes y autodescubrimiento capabilities."""
    bare = init_bare_repo(tmp_path / "origin.git")
    repo = init_local_repo(tmp_path / "repo", origin=bare)
    (repo / "new.txt").write_text("hi\n", encoding="utf-8")
    (repo / ".git" / "index.lock").write_text("", encoding="utf-8")

    ctx = collect_repo_context(repo)
    encoded = json.dumps(ctx, ensure_ascii=False).encode("utf-8")
    assert len(encoded) <= MAX_CONTEXT_BYTES
    assert ctx["branch"] == "main"
    assert ctx["dirty"] is True
    assert ctx["counts"]["untracked"] == 1
    assert ".git/index.lock" in ctx["git_locks"]

    # Verifica rechazo en carpeta no-git
    with pytest.raises(ConfigError):
        collect_repo_context(tmp_path / "not-a-repo")

    cfg = load_config(tmp_path / "none.toml", require_exists=False)
    caps = collect_capabilities(cfg)
    assert caps["version"] == "2.0.0"
    assert "exit_codes" in caps
    assert any(c["name"] == "mirror sync" for c in caps["commands"])

    # Verifica ahead/behind con commit local sin empujar
    (repo / ".git" / "index.lock").unlink()
    git(repo, "add", "new.txt")
    git(repo, "commit", "-m", "ahead commit")
    ctx2 = collect_repo_context(repo)
    assert ctx2["ahead"] == 1
    assert ctx2["dirty"] is False
