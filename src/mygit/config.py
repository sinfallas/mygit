"""Declarative TOML configuration loading and validation (REQ-001, REQ-002, REQ-023)."""

from __future__ import annotations

import os
import stat
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mygit.errors import ConfigError
from mygit.tokens import resolve_provider_token

VALID_PROVIDER_TYPES = frozenset({"github", "gitlab", "generic-ssh"})
DEFAULT_SECRET_GLOBS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa",
    "id_ed25519",
)
DEFAULT_PROTECTED_BRANCHES: tuple[str, ...] = ("main", "master", "production")
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class DefaultsConfig:
    """Global default settings."""

    cache_dir: Path | None = None
    workers: int = 4
    git_timeout_sec: int = 300
    http_timeout_sec: int = 30

    def resolved_cache_dir(self) -> Path | None:
        """Return expanded optional persistent cache directory."""
        return self.cache_dir.expanduser() if self.cache_dir is not None else None


@dataclass(frozen=True)
class SafetyConfig:
    """Pre-commit and execution safety guardrail policy (REQ-017)."""

    read_only: bool = False
    protected_branches: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES
    max_file_size_mb: int = 10
    block_secret_files: bool = True
    secret_path_globs: tuple[str, ...] = DEFAULT_SECRET_GLOBS


@dataclass(frozen=True)
class ProviderConfig:
    """Git forge or SSH provider profile (cloud or self-hosted)."""

    name: str
    provider_type: str
    git_host: str
    namespace: str
    base_url: str = ""
    token_env: str = ""
    token_file: Path | None = None
    token_cmd: tuple[str, ...] = ()
    ssh_port: int = 22
    verify_tls: bool = True
    allow_insecure_http: bool = False
    ssh_user: str = "git"


@dataclass(frozen=True)
class MirrorPipelineConfig:
    """Directional mirroring rule (source -> targets)."""

    name: str
    source: str
    targets: tuple[str, ...]
    include_private: bool = True
    include_forks: bool = False
    include_archived: bool = False
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    create_missing: bool = True
    prune: bool = False
    force_push: bool = False
    rename: tuple[tuple[str, str], ...] = ()

    def rename_map(self) -> dict[str, str]:
        """Return explicit source -> target repository rename mapping."""
        return dict(self.rename)


@dataclass(frozen=True)
class AppConfig:
    """Validated root configuration for mygit."""

    config_path: Path
    defaults: DefaultsConfig = field(default_factory=DefaultsConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    mirrors: tuple[MirrorPipelineConfig, ...] = ()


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
    mode = stat.S_IMODE(path.stat().st_mode)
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
    workers = int(raw.get("workers", 4))
    git_timeout = int(raw.get("git_timeout_sec", 300))
    http_timeout = int(raw.get("http_timeout_sec", 30))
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
    max_mb = int(raw.get("max_file_size_mb", 10))
    if max_mb < 1:
        raise ConfigError("safety.max_file_size_mb must be >= 1.")
    return SafetyConfig(
        read_only=bool(raw.get("read_only", False)) or _env_read_only(),
        protected_branches=_as_str_tuple(
            raw.get("protected_branches"), DEFAULT_PROTECTED_BRANCHES
        ),
        max_file_size_mb=max_mb,
        block_secret_files=bool(raw.get("block_secret_files", True)),
        secret_path_globs=_as_str_tuple(
            raw.get("secret_path_globs"), DEFAULT_SECRET_GLOBS
        ),
    )


def _validate_base_url(name: str, base_url: str, allow_insecure_http: bool) -> None:
    if not base_url:
        return
    parsed = urlsplit(base_url)
    allowed = ("https", "http") if allow_insecure_http else ("https",)
    if parsed.scheme not in allowed or not parsed.netloc:
        raise ConfigError(
            f"Provider '{name}': invalid or insecure base_url ({base_url}).",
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


def _parse_ssh_port(name: str, raw: Mapping[str, Any]) -> int:
    ssh_port = int(raw.get("ssh_port", 22))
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


def _parse_provider(name: str, raw: Mapping[str, Any]) -> ProviderConfig:
    ptype = str(raw.get("type", "")).strip()
    git_host = str(raw.get("git_host", "")).strip()
    raw_ns = raw.get("namespace") if raw.get("namespace") else raw.get("username", "")
    namespace = str(raw_ns).strip()
    _validate_provider_fields(name, ptype, git_host, namespace)
    base_url = str(raw.get("base_url", "")).strip().rstrip("/")
    allow_http = bool(raw.get("allow_insecure_http", False))
    _validate_base_url(name, base_url, allow_http)
    token_env, token_file, token_cmd = _parse_token_sources(raw)
    ssh_user = str(raw.get("ssh_user", "git")).strip()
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
        verify_tls=bool(raw.get("verify_tls", True)),
        allow_insecure_http=allow_http,
        ssh_user=ssh_user if ssh_user else "git",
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
        include_private=bool(raw.get("include_private", True)),
        include_forks=bool(raw.get("include_forks", False)),
        include_archived=bool(raw.get("include_archived", False)),
        include=_as_str_tuple(raw.get("include"), ()),
        exclude=_as_str_tuple(raw.get("exclude"), ()),
        create_missing=bool(raw.get("create_missing", True)),
        prune=bool(raw.get("prune", False)),
        force_push=bool(raw.get("force_push", False)),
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
    check_config_permissions(cfg_path)
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Failed to read {cfg_path}: {exc}") from exc
    providers = _parse_providers(data.get("providers", {}))
    mirrors = _parse_mirrors(data.get("mirrors", []), providers)
    return AppConfig(
        config_path=cfg_path,
        defaults=_parse_defaults(data.get("defaults", {})),
        safety=_parse_safety(data.get("safety", {})),
        providers=providers,
        mirrors=mirrors,
    )


def resolve_token(provider: ProviderConfig) -> str:
    """Resolve API token across env -> file (0600) -> cmd (REQ-002, REQ-023)."""
    return resolve_provider_token(provider)


def build_ssh_url(provider: ProviderConfig, repo_slug: str) -> str:
    """Build SSH repository URL for a provider (REQ-002, REQ-007)."""
    clean_slug = repo_slug.strip("/").removesuffix(".git")
    namespace = provider.namespace.strip("/")
    full_path = f"{namespace}/{clean_slug}" if "/" not in clean_slug else clean_slug
    if provider.ssh_port != 22:
        return (
            f"ssh://{provider.ssh_user}@{provider.git_host}:{provider.ssh_port}"
            f"/{full_path}.git"
        )
    return f"{provider.ssh_user}@{provider.git_host}:{full_path}.git"
