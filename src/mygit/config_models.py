"""Immutable configuration dataclasses and defaults for mygit."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

VALID_PROVIDER_TYPES = frozenset(
    {"github", "gitlab", "forgejo", "bitbucket", "generic-ssh", "local"}
)
DEFAULT_SECRET_GLOBS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa",
    "id_ed25519",
)
DEFAULT_PROTECTED_BRANCHES: tuple[str, ...] = ("main", "master", "production")
DEFAULT_RELEASE_BASE_BRANCHES: tuple[str, ...] = ("main", "master", "staging")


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
    """Git forge, SSH, or local bare backup provider profile."""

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
    allow_private_network: bool = False
    ssh_user: str = "git"
    local_path: Path | None = None
    auth_username: str = ""
    project_key: str = ""


@dataclass(frozen=True)
class NotificationsConfig:
    """Optional post-mirror webhook/heartbeat notification targets (REQ-030)."""

    heartbeat_url: str = ""
    failure_url: str = ""
    webhook_url: str = ""
    ntfy_url: str = ""
    on_failure_only: bool = False
    timeout_sec: int = 10
    allow_insecure_http: bool = False
    allow_private_network: bool = False
    verify_tls: bool = True
    token_env: str = ""


@dataclass(frozen=True)
class WorktreeConfig:
    """Optional opt-in worktree seeding configuration (REQ-029)."""

    copy_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReleaseConfig:
    """SemVer release workflow configuration (REQ-036, REQ-037)."""

    base_branches: tuple[str, ...] = DEFAULT_RELEASE_BASE_BRANCHES
    remote: str = "origin"
    tag_prefix: str = "v"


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
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)
    worktree: WorktreeConfig = field(default_factory=WorktreeConfig)
    release: ReleaseConfig = field(default_factory=ReleaseConfig)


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
]
