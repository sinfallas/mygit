"""Declarative TOML configuration loading and validation (REQ-001, REQ-002, REQ-023)."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mygit.config_models import (
    DEFAULT_PROTECTED_BRANCHES,
    DEFAULT_RELEASE_BASE_BRANCHES,
    DEFAULT_SECRET_GLOBS,
    VALID_PROVIDER_TYPES,
    AppConfig,
    DefaultsConfig,
    MirrorPipelineConfig,
    NotificationsConfig,
    ProviderConfig,
    ReleaseConfig,
    SafetyConfig,
    WorktreeConfig,
)
from mygit.config_sections import (
    as_str_tuple as _as_str_tuple,
)
from mygit.config_sections import (
    parse_mirrors as _parse_mirrors,
)
from mygit.config_sections import (
    parse_notifications as _parse_notifications,
)
from mygit.config_sections import (
    parse_release as _parse_release,
)
from mygit.config_sections import (
    parse_worktree as _parse_worktree,
)
from mygit.config_sections import (
    require_table as _require_table,
)
from mygit.config_validation import (
    as_strict_bool as _as_strict_bool,
)
from mygit.config_validation import (
    as_strict_int as _as_strict_int,
)
from mygit.config_validation import (
    as_strict_str as _as_strict_str,
)
from mygit.config_validation import (
    build_ssh_url,
    validate_allowed_keys,
    validate_repo_path,
    validate_repo_slug,
)
from mygit.config_validation import (
    validate_safe_identifier as _validate_safe_identifier,
)
from mygit.errors import ConfigError
from mygit.fs_safety import TRUTHY_ENV as _TRUTHY_ENV
from mygit.fs_safety import read_regular_nofollow, validate_workers
from mygit.http_client import redact_url
from mygit.tokens import resolve_provider_token

_TOP_LEVEL_KEYS = frozenset(
    {
        "defaults",
        "safety",
        "providers",
        "mirrors",
        "notifications",
        "worktree",
        "release",
    }
)
_DEFAULTS_KEYS = frozenset(
    {"cache_dir", "workers", "git_timeout_sec", "http_timeout_sec"}
)
_SAFETY_KEYS = frozenset(
    {
        "read_only",
        "protected_branches",
        "max_file_size_mb",
        "block_secret_files",
        "secret_path_globs",
    }
)
_LOCAL_PROVIDER_KEYS = frozenset({"type", "path", "namespace"})
_PROVIDER_KEYS = frozenset(
    {
        "type",
        "base_url",
        "git_host",
        "namespace",
        "username",
        "token_env",
        "token_file",
        "token_cmd",
        "ssh_port",
        "verify_tls",
        "allow_insecure_http",
        "allow_private_network",
        "ssh_user",
        "auth_username",
        "project_key",
    }
)


def default_config_path() -> Path:
    """Resolve default path for config.toml."""
    override = os.environ.get("MYGIT_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "mygit" / "config.toml"


def _parse_defaults(raw: Any) -> DefaultsConfig:
    table = _require_table("defaults", raw)
    validate_allowed_keys("[defaults]", table, _DEFAULTS_KEYS)
    cache_val = _as_strict_str("defaults.cache_dir", table.get("cache_dir"))
    workers = _as_strict_int("defaults.workers", table.get("workers"), 4)
    git_timeout = _as_strict_int(
        "defaults.git_timeout_sec", table.get("git_timeout_sec"), 300
    )
    http_timeout = _as_strict_int(
        "defaults.http_timeout_sec", table.get("http_timeout_sec"), 30
    )
    validate_workers(workers, label="defaults.workers")
    if git_timeout < 1 or http_timeout < 1:
        raise ConfigError("workers and timeouts in [defaults] must be >= 1.")
    return DefaultsConfig(
        cache_dir=Path(cache_val) if cache_val else None,
        workers=workers,
        git_timeout_sec=git_timeout,
        http_timeout_sec=http_timeout,
    )


def _env_read_only() -> bool:
    return os.environ.get("MYGIT_READ_ONLY", "").strip().lower() in _TRUTHY_ENV


def _parse_safety(raw: Any) -> SafetyConfig:
    table = _require_table("safety", raw)
    validate_allowed_keys("[safety]", table, _SAFETY_KEYS)
    max_mb = _as_strict_int(
        "safety.max_file_size_mb", table.get("max_file_size_mb"), 10
    )
    if max_mb < 1:
        raise ConfigError("safety.max_file_size_mb must be >= 1.")
    read_only = _as_strict_bool("safety.read_only", table.get("read_only"), False)
    block_secrets = _as_strict_bool(
        "safety.block_secret_files", table.get("block_secret_files"), True
    )
    return SafetyConfig(
        read_only=read_only or _env_read_only(),
        protected_branches=_as_str_tuple(
            table.get("protected_branches"), DEFAULT_PROTECTED_BRANCHES
        ),
        max_file_size_mb=max_mb,
        block_secret_files=block_secrets,
        secret_path_globs=_as_str_tuple(
            table.get("secret_path_globs"), DEFAULT_SECRET_GLOBS
        ),
    )


def _split_base_url(name: str, base_url: str) -> Any:
    try:
        return urlsplit(base_url)
    except ValueError as exc:
        raise ConfigError(
            f"Provider '{name}': invalid base_url ({redact_url(base_url)})."
        ) from exc


def _validate_base_url(name: str, base_url: str, allow_insecure_http: bool) -> None:
    if not base_url:
        return
    parsed = _split_base_url(name, base_url)
    allowed = ("https", "http") if allow_insecure_http else ("https",)
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ConfigError(
            f"'{name}': invalid URL port ({redact_url(base_url)})."
        ) from exc
    if parsed.scheme not in allowed or not parsed.hostname:
        raise ConfigError(
            f"'{name}': invalid or insecure URL ({redact_url(base_url)}).",
            hint="Use https:// or explicitly set allow_insecure_http = true for local labs.",
        )


def _validate_provider_fields(
    name: str, ptype: str, git_host: str, namespace: str
) -> None:
    if ptype not in VALID_PROVIDER_TYPES:
        raise ConfigError(
            f"Provider '{name}': invalid type '{ptype}'.",
            hint=f"Valid types: {', '.join(sorted(VALID_PROVIDER_TYPES))}.",
        )
    if not git_host or not namespace:
        raise ConfigError(
            f"Provider '{name}': git_host and namespace/username are required."
        )
    _validate_safe_identifier(git_host, f"provider '{name}' git_host")
    _validate_safe_identifier(namespace, f"provider '{name}' namespace")
    validate_repo_path(namespace.strip("/"), label=f"provider '{name}' namespace")


def _parse_ssh_port(name: str, raw: Mapping[str, Any]) -> int:
    ssh_port = _as_strict_int(f"providers.{name}.ssh_port", raw.get("ssh_port"), 22)
    if not 1 <= ssh_port <= 65535:
        raise ConfigError(f"Provider '{name}': ssh_port out of range (1..65535).")
    return ssh_port


def _parse_token_sources(
    name: str, raw: Mapping[str, Any]
) -> tuple[str, Path | None, tuple[str, ...]]:
    token_env = _as_strict_str(f"providers.{name}.token_env", raw.get("token_env"))
    token_file_raw = _as_strict_str(
        f"providers.{name}.token_file", raw.get("token_file")
    )
    token_file = Path(token_file_raw) if token_file_raw else None
    token_cmd = _as_str_tuple(raw.get("token_cmd"), ())
    return token_env, token_file, token_cmd


def _parse_local_provider(name: str, raw: Mapping[str, Any]) -> ProviderConfig:
    validate_allowed_keys(f"[providers.{name}]", raw, _LOCAL_PROVIDER_KEYS)
    raw_path = _as_strict_str(f"providers.{name}.path", raw.get("path"))
    if not raw_path:
        raise ConfigError(f"Local provider '{name}': 'path' directory is required.")
    return ProviderConfig(
        name=name,
        provider_type="local",
        git_host="local",
        namespace=_as_strict_str(f"providers.{name}.namespace", raw.get("namespace")),
        local_path=Path(raw_path).expanduser(),
    )


def _parse_provider_namespace(name: str, raw: Mapping[str, Any]) -> str:
    ns = _as_strict_str(f"providers.{name}.namespace", raw.get("namespace"))
    if ns:
        return ns
    return _as_strict_str(f"providers.{name}.username", raw.get("username"))


def _parse_provider(name: str, raw: Mapping[str, Any]) -> ProviderConfig:
    ptype = _as_strict_str(f"providers.{name}.type", raw.get("type"))
    if ptype == "local":
        return _parse_local_provider(name, raw)
    validate_allowed_keys(f"[providers.{name}]", raw, _PROVIDER_KEYS)
    git_host = _as_strict_str(f"providers.{name}.git_host", raw.get("git_host"))
    namespace = _parse_provider_namespace(name, raw)
    _validate_provider_fields(name, ptype, git_host, namespace)
    namespace = namespace.strip("/")
    base_url = _as_strict_str(f"providers.{name}.base_url", raw.get("base_url")).rstrip(
        "/"
    )
    allow_http = _as_strict_bool(
        f"providers.{name}.allow_insecure_http", raw.get("allow_insecure_http"), False
    )
    _validate_base_url(name, base_url, allow_http)
    token_env, token_file, token_cmd = _parse_token_sources(name, raw)
    ssh_user = _as_strict_str(f"providers.{name}.ssh_user", raw.get("ssh_user"), "git")
    ssh_user = ssh_user or "git"
    _validate_safe_identifier(
        ssh_user, f"provider '{name}' ssh_user", forbid_colon=True
    )
    return ProviderConfig(
        name=name,
        provider_type=ptype,
        git_host=git_host,
        namespace=namespace,
        base_url=base_url,
        token_env=token_env,
        token_file=token_file,
        token_cmd=token_cmd,
        ssh_port=_parse_ssh_port(name, raw),
        verify_tls=_as_strict_bool(
            f"providers.{name}.verify_tls", raw.get("verify_tls"), True
        ),
        allow_insecure_http=allow_http,
        allow_private_network=_as_strict_bool(
            f"providers.{name}.allow_private_network",
            raw.get("allow_private_network"),
            False,
        ),
        ssh_user=ssh_user,
        auth_username=_as_strict_str(
            f"providers.{name}.auth_username", raw.get("auth_username")
        ),
        project_key=_as_strict_str(
            f"providers.{name}.project_key", raw.get("project_key")
        ),
    )


def _parse_providers(raw: Any) -> dict[str, ProviderConfig]:
    if not isinstance(raw, Mapping):
        raise ConfigError("The [providers] section must be a TOML table.")
    result: dict[str, ProviderConfig] = {}
    for name, value in raw.items():
        if not isinstance(value, Mapping):
            raise ConfigError(f"Provider '{name}' must be a TOML table.")
        result[str(name)] = _parse_provider(str(name), value)
    return result


def _read_config_toml(cfg_path: Path) -> dict[str, Any]:
    try:
        raw_text, _ = read_regular_nofollow(cfg_path, reject_mode_mask=0o077)
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Failed to read {cfg_path}: {exc}") from exc
    try:
        return tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Failed to read {cfg_path}: {exc}") from exc


def load_config(path: Path | None = None, *, require_exists: bool = True) -> AppConfig:
    """Load and validate config.toml or return default baseline config (REQ-001)."""
    cfg_path = (path or default_config_path()).expanduser()
    if not cfg_path.exists() and not cfg_path.is_symlink():
        if require_exists:
            raise ConfigError(
                f"Configuration file not found: {cfg_path}",
                hint="Run 'mygit init' to generate a secure (0600) template.",
            )
        return AppConfig(
            config_path=cfg_path, safety=SafetyConfig(read_only=_env_read_only())
        )
    data = _read_config_toml(cfg_path)
    validate_allowed_keys("config.toml", data, _TOP_LEVEL_KEYS)
    providers = _parse_providers(data.get("providers", {}))
    mirrors = _parse_mirrors(data.get("mirrors", []), providers)
    return AppConfig(
        config_path=cfg_path,
        defaults=_parse_defaults(data.get("defaults", {})),
        safety=_parse_safety(data.get("safety", {})),
        providers=providers,
        mirrors=mirrors,
        notifications=_parse_notifications(
            data.get("notifications", {}), _validate_base_url
        ),
        worktree=_parse_worktree(data.get("worktree", {})),
        release=_parse_release(data.get("release", {})),
    )


def configured_token_envs(config: AppConfig) -> tuple[str, ...]:
    """Return all configured provider and notification token_env variable names."""
    names = [p.token_env for p in config.providers.values() if p.token_env]
    if config.notifications.token_env:
        names.append(config.notifications.token_env)
    return tuple(sorted(set(names)))


def resolve_token(provider: ProviderConfig) -> str:
    """Resolve API token across env -> file (0600) -> cmd (REQ-002, REQ-023)."""
    return resolve_provider_token(provider)


__all__ = [
    "DEFAULT_PROTECTED_BRANCHES",
    "DEFAULT_RELEASE_BASE_BRANCHES",
    "DEFAULT_SECRET_GLOBS",
    "VALID_PROVIDER_TYPES",
    "AppConfig",
    "DefaultsConfig",
    "MirrorPipelineConfig",
    "NotificationsConfig",
    "ProviderConfig",
    "ReleaseConfig",
    "SafetyConfig",
    "WorktreeConfig",
    "build_ssh_url",
    "configured_token_envs",
    "default_config_path",
    "load_config",
    "resolve_token",
    "validate_repo_path",
    "validate_repo_slug",
]
