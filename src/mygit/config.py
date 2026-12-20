"""Declarative TOML configuration loading and validation (REQ-001, REQ-002, REQ-023)."""

from __future__ import annotations

import os
import stat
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
from mygit.config_validation import (
    as_strict_bool as _as_strict_bool,
)
from mygit.config_validation import (
    as_strict_int as _as_strict_int,
)
from mygit.config_validation import (
    build_ssh_url,
    validate_repo_path,
    validate_repo_slug,
)
from mygit.config_validation import (
    validate_safe_identifier as _validate_safe_identifier,
)
from mygit.errors import ConfigError
from mygit.fs_safety import TRUTHY_ENV as _TRUTHY_ENV
from mygit.fs_safety import read_regular_nofollow
from mygit.http_client import redact_url
from mygit.tokens import resolve_provider_token


def default_config_path() -> Path:
    """Resolve default path for config.toml."""
    override = os.environ.get("MYGIT_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "mygit" / "config.toml"


def check_config_permissions(path: Path) -> None:
    """Reject config.toml readable or writable by group/others (REQ-001)."""
    mode = stat.S_IMODE(path.lstat().st_mode)
    if stat.S_ISLNK(path.lstat().st_mode):
        raise ConfigError(f"Refusing symlink config path: {path}")
    if mode & 0o077:
        raise ConfigError(
            f"Insecure permissions on {path} ({oct(mode)}): expected 0600.",
            hint=f"Run: chmod 600 {path}",
        )


def _as_str_tuple(raw: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if raw is None:
        return fallback
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ConfigError("Expected a list of strings in configuration.")
    return tuple(raw)


def _parse_rename_pair(src: Any, dst: Any) -> tuple[str, str]:
    if not isinstance(src, str) or not isinstance(dst, str):
        raise ConfigError("mirror.rename entries must map non-empty strings.")
    clean_src, clean_dst = src.strip(), dst.strip()
    if not clean_src or not clean_dst:
        raise ConfigError("mirror.rename entries must map non-empty strings.")
    return clean_src, clean_dst


def _as_rename_pairs(raw: Any) -> tuple[tuple[str, str], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, Mapping):
        raise ConfigError("mirror.rename must be a TOML table of string mappings.")
    return tuple(_parse_rename_pair(src, dst) for src, dst in raw.items())


def _parse_defaults(raw: Mapping[str, Any]) -> DefaultsConfig:
    cache_val = str(raw.get("cache_dir", "")).strip()
    workers = _as_strict_int("defaults.workers", raw.get("workers"), 4)
    git_timeout = _as_strict_int(
        "defaults.git_timeout_sec", raw.get("git_timeout_sec"), 300
    )
    http_timeout = _as_strict_int(
        "defaults.http_timeout_sec", raw.get("http_timeout_sec"), 30
    )
    if workers < 1 or git_timeout < 1 or http_timeout < 1:
        raise ConfigError("workers and timeouts in [defaults] must be >= 1.")
    return DefaultsConfig(
        cache_dir=Path(cache_val) if cache_val else None,
        workers=workers,
        git_timeout_sec=git_timeout,
        http_timeout_sec=http_timeout,
    )


def _env_read_only() -> bool:
    return os.environ.get("MYGIT_READ_ONLY", "").strip().lower() in _TRUTHY_ENV


def _parse_safety(raw: Mapping[str, Any]) -> SafetyConfig:
    max_mb = _as_strict_int("safety.max_file_size_mb", raw.get("max_file_size_mb"), 10)
    if max_mb < 1:
        raise ConfigError("safety.max_file_size_mb must be >= 1.")
    read_only = _as_strict_bool("safety.read_only", raw.get("read_only"), False)
    block_secrets = _as_strict_bool(
        "safety.block_secret_files", raw.get("block_secret_files"), True
    )
    return SafetyConfig(
        read_only=read_only or _env_read_only(),
        protected_branches=_as_str_tuple(
            raw.get("protected_branches"), DEFAULT_PROTECTED_BRANCHES
        ),
        max_file_size_mb=max_mb,
        block_secret_files=block_secrets,
        secret_path_globs=_as_str_tuple(
            raw.get("secret_path_globs"), DEFAULT_SECRET_GLOBS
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
    if parsed.scheme not in allowed or not parsed.netloc:
        raise ConfigError(
            f"Provider '{name}': invalid or insecure base_url ({redact_url(base_url)}).",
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


def _parse_ssh_port(name: str, raw: Mapping[str, Any]) -> int:
    ssh_port = _as_strict_int(f"providers.{name}.ssh_port", raw.get("ssh_port"), 22)
    if not 1 <= ssh_port <= 65535:
        raise ConfigError(f"Provider '{name}': ssh_port out of range (1..65535).")
    return ssh_port


def _parse_token_sources(
    raw: Mapping[str, Any],
) -> tuple[str, Path | None, tuple[str, ...]]:
    token_env = str(raw.get("token_env", "")).strip()
    token_file_raw = str(raw.get("token_file", "")).strip()
    token_file = Path(token_file_raw) if token_file_raw else None
    token_cmd = _as_str_tuple(raw.get("token_cmd"), ())
    return token_env, token_file, token_cmd


def _parse_local_provider(name: str, raw: Mapping[str, Any]) -> ProviderConfig:
    raw_path = str(raw.get("path", "")).strip()
    if not raw_path:
        raise ConfigError(f"Local provider '{name}': 'path' directory is required.")
    return ProviderConfig(
        name=name,
        provider_type="local",
        git_host="local",
        namespace=str(raw.get("namespace", "")).strip(),
        local_path=Path(raw_path).expanduser(),
    )


def _parse_provider(name: str, raw: Mapping[str, Any]) -> ProviderConfig:
    ptype = str(raw.get("type", "")).strip()
    if ptype == "local":
        return _parse_local_provider(name, raw)
    git_host = str(raw.get("git_host", "")).strip()
    raw_ns = raw.get("namespace") if raw.get("namespace") else raw.get("username", "")
    namespace = str(raw_ns).strip()
    _validate_provider_fields(name, ptype, git_host, namespace)
    base_url = str(raw.get("base_url", "")).strip().rstrip("/")
    allow_http = _as_strict_bool(
        f"providers.{name}.allow_insecure_http", raw.get("allow_insecure_http"), False
    )
    _validate_base_url(name, base_url, allow_http)
    token_env, token_file, token_cmd = _parse_token_sources(raw)
    ssh_user = str(raw.get("ssh_user", "git")).strip() or "git"
    _validate_safe_identifier(
        ssh_user, f"provider '{name}' ssh_user", forbid_colon=True
    )
    verify_tls = _as_strict_bool(
        f"providers.{name}.verify_tls", raw.get("verify_tls"), True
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
        verify_tls=verify_tls,
        allow_insecure_http=allow_http,
        ssh_user=ssh_user,
        auth_username=str(raw.get("auth_username", "")).strip(),
    )


def _extract_notification_urls(
    raw: Mapping[str, Any], allow_http: bool
) -> dict[str, str]:
    urls: dict[str, str] = {}
    for key in ("heartbeat_url", "failure_url", "webhook_url", "ntfy_url"):
        val = str(raw.get(key, "")).strip()
        _validate_base_url(f"notifications.{key}", val, allow_http)
        urls[key] = val
    return urls


def _parse_notifications(raw: Any) -> NotificationsConfig:
    if not raw:
        return NotificationsConfig()
    if not isinstance(raw, Mapping):
        raise ConfigError("The [notifications] section must be a TOML table.")
    timeout_sec = _as_strict_int(
        "notifications.timeout_sec", raw.get("timeout_sec"), 10
    )
    if timeout_sec < 1:
        raise ConfigError("notifications.timeout_sec must be >= 1.")
    allow_http = _as_strict_bool(
        "notifications.allow_insecure_http", raw.get("allow_insecure_http"), False
    )
    urls = _extract_notification_urls(raw, allow_http)
    return NotificationsConfig(
        heartbeat_url=urls["heartbeat_url"],
        failure_url=urls["failure_url"],
        webhook_url=urls["webhook_url"],
        ntfy_url=urls["ntfy_url"],
        on_failure_only=_as_strict_bool(
            "notifications.on_failure_only", raw.get("on_failure_only"), False
        ),
        timeout_sec=timeout_sec,
        allow_insecure_http=allow_http,
    )


def _parse_worktree(raw: Any) -> WorktreeConfig:
    if not raw:
        return WorktreeConfig()
    if not isinstance(raw, Mapping):
        raise ConfigError("The [worktree] section must be a TOML table.")
    return WorktreeConfig(copy_files=_as_str_tuple(raw.get("copy_files"), ()))


def _parse_release(raw: Any) -> ReleaseConfig:
    if not raw:
        return ReleaseConfig()
    if not isinstance(raw, Mapping):
        raise ConfigError("The [release] section must be a TOML table.")
    branches = _as_str_tuple(raw.get("base_branches"), DEFAULT_RELEASE_BASE_BRANCHES)
    remote = str(raw.get("remote", "origin")).strip()
    tag_prefix = str(raw.get("tag_prefix", "v")).strip()
    if not all((branches, remote, tag_prefix)):
        raise ConfigError(
            "release.base_branches, release.remote, and release.tag_prefix must be non-empty."
        )
    return ReleaseConfig(base_branches=branches, remote=remote, tag_prefix=tag_prefix)


def _parse_providers(raw: Any) -> dict[str, ProviderConfig]:
    if not isinstance(raw, Mapping):
        raise ConfigError("The [providers] section must be a TOML table.")
    result: dict[str, ProviderConfig] = {}
    for name, value in raw.items():
        if not isinstance(value, Mapping):
            raise ConfigError(f"Provider '{name}' must be a TOML table.")
        result[str(name)] = _parse_provider(str(name), value)
    return result


def _validate_mirror_refs(
    name: str,
    source: str,
    targets: tuple[str, ...],
    providers: Mapping[str, ProviderConfig],
) -> None:
    if source not in providers:
        raise ConfigError(f"Mirror '{name}': source '{source}' not found in providers.")
    for target in targets:
        if target not in providers or target == source:
            raise ConfigError(
                f"Mirror '{name}': target '{target}' is invalid or equals source."
            )


def _parse_mirror(
    raw: Mapping[str, Any], providers: Mapping[str, ProviderConfig]
) -> MirrorPipelineConfig:
    name = str(raw.get("name", "")).strip()
    source = str(raw.get("source", "")).strip()
    targets = _as_str_tuple(raw.get("targets"), ())
    if not all((name, source, targets)):
        raise ConfigError(
            "Each [[mirrors]] entry requires non-empty name, source, and targets."
        )
    _validate_mirror_refs(name, source, targets, providers)
    return MirrorPipelineConfig(
        name=name,
        source=source,
        targets=targets,
        include_private=_as_strict_bool(
            f"mirrors.{name}.include_private", raw.get("include_private"), True
        ),
        include_forks=_as_strict_bool(
            f"mirrors.{name}.include_forks", raw.get("include_forks"), False
        ),
        include_archived=_as_strict_bool(
            f"mirrors.{name}.include_archived", raw.get("include_archived"), False
        ),
        include=_as_str_tuple(raw.get("include"), ()),
        exclude=_as_str_tuple(raw.get("exclude"), ()),
        create_missing=_as_strict_bool(
            f"mirrors.{name}.create_missing", raw.get("create_missing"), True
        ),
        prune=_as_strict_bool(f"mirrors.{name}.prune", raw.get("prune"), False),
        force_push=_as_strict_bool(
            f"mirrors.{name}.force_push", raw.get("force_push"), False
        ),
        rename=_as_rename_pairs(raw.get("rename")),
    )


def _parse_mirrors(
    raw: Any, providers: Mapping[str, ProviderConfig]
) -> tuple[MirrorPipelineConfig, ...]:
    if not isinstance(raw, list):
        raise ConfigError("[[mirrors]] must be an array of TOML tables.")
    seen: set[str] = set()
    items: list[MirrorPipelineConfig] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise ConfigError("Each [[mirrors]] item must be a TOML table.")
        pipeline = _parse_mirror(entry, providers)
        if pipeline.name in seen:
            raise ConfigError(f"Duplicate mirror pipeline name: '{pipeline.name}'.")
        seen.add(pipeline.name)
        items.append(pipeline)
    return tuple(items)


def _read_config_toml(cfg_path: Path) -> dict[str, Any]:
    try:
        raw_text, mode = read_regular_nofollow(cfg_path)
    except OSError as exc:
        raise ConfigError(f"Failed to read {cfg_path}: {exc}") from exc
    if mode & 0o077:
        raise ConfigError(
            f"Insecure permissions on {cfg_path} ({oct(mode)}): expected 0600.",
            hint=f"Run: chmod 600 {cfg_path}",
        )
    try:
        return tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Failed to read {cfg_path}: {exc}") from exc


def load_config(path: Path | None = None, *, require_exists: bool = True) -> AppConfig:
    """Load and validate config.toml or return default baseline config (REQ-001)."""
    cfg_path = (path or default_config_path()).expanduser()
    if not cfg_path.exists():
        if require_exists:
            raise ConfigError(
                f"Configuration file not found: {cfg_path}",
                hint="Run 'mygit init' to generate a secure (0600) template.",
            )
        return AppConfig(
            config_path=cfg_path, safety=SafetyConfig(read_only=_env_read_only())
        )
    data = _read_config_toml(cfg_path)
    providers = _parse_providers(data.get("providers", {}))
    mirrors = _parse_mirrors(data.get("mirrors", []), providers)
    return AppConfig(
        config_path=cfg_path,
        defaults=_parse_defaults(data.get("defaults", {})),
        safety=_parse_safety(data.get("safety", {})),
        providers=providers,
        mirrors=mirrors,
        notifications=_parse_notifications(data.get("notifications", {})),
        worktree=_parse_worktree(data.get("worktree", {})),
        release=_parse_release(data.get("release", {})),
    )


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
    "check_config_permissions",
    "default_config_path",
    "load_config",
    "resolve_token",
    "validate_repo_path",
    "validate_repo_slug",
]
