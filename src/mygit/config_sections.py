"""Secondary TOML section parsers (notifications, worktree, release, mirrors)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from mygit.config_models import (
    DEFAULT_RELEASE_BASE_BRANCHES,
    MirrorPipelineConfig,
    NotificationsConfig,
    ProviderConfig,
    ReleaseConfig,
    WorktreeConfig,
)
from mygit.config_validation import (
    as_strict_bool,
    as_strict_int,
    as_strict_str,
    validate_allowed_keys,
    validate_repo_slug,
    validate_safe_identifier,
)
from mygit.errors import ConfigError

_NOTIFICATION_KEYS = frozenset(
    {
        "heartbeat_url",
        "failure_url",
        "webhook_url",
        "ntfy_url",
        "on_failure_only",
        "timeout_sec",
        "allow_insecure_http",
        "allow_private_network",
        "verify_tls",
        "token_env",
    }
)
_WORKTREE_KEYS = frozenset({"copy_files"})
_RELEASE_KEYS = frozenset({"base_branches", "remote", "tag_prefix"})
_MIRROR_KEYS = frozenset(
    {
        "name",
        "source",
        "targets",
        "include_private",
        "include_forks",
        "include_archived",
        "include",
        "exclude",
        "create_missing",
        "prune",
        "force_push",
        "rename",
    }
)


def require_table(section: str, raw: Any) -> Mapping[str, Any]:
    """Ensure a TOML config section is a mapping table."""
    if not isinstance(raw, Mapping):
        raise ConfigError(f"The [{section}] section must be a TOML table.")
    return raw


def as_str_tuple(raw: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    """Parse an optional list of strings into a tuple."""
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
    validate_repo_slug(clean_dst, label="mirror.rename target")
    return clean_src, clean_dst


def _as_rename_pairs(raw: Any) -> tuple[tuple[str, str], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, Mapping):
        raise ConfigError("mirror.rename must be a TOML table of string mappings.")
    return tuple(_parse_rename_pair(src, dst) for src, dst in raw.items())


def _extract_notification_urls(
    raw: Mapping[str, Any],
    allow_http: bool,
    url_validator: Callable[[str, str, bool], None],
) -> dict[str, str]:
    urls: dict[str, str] = {}
    for key in ("heartbeat_url", "failure_url", "webhook_url", "ntfy_url"):
        val = as_strict_str(f"notifications.{key}", raw.get(key))
        url_validator(f"notifications.{key}", val, allow_http)
        urls[key] = val
    return urls


def parse_notifications(
    raw: Any, url_validator: Callable[[str, str, bool], None]
) -> NotificationsConfig:
    """Parse and validate optional [notifications] TOML section."""
    if raw is None:
        return NotificationsConfig()
    table = require_table("notifications", raw)
    validate_allowed_keys("[notifications]", table, _NOTIFICATION_KEYS)
    timeout_sec = as_strict_int(
        "notifications.timeout_sec", table.get("timeout_sec"), 10
    )
    if timeout_sec < 1:
        raise ConfigError("notifications.timeout_sec must be >= 1.")
    allow_http = as_strict_bool(
        "notifications.allow_insecure_http", table.get("allow_insecure_http"), False
    )
    urls = _extract_notification_urls(table, allow_http, url_validator)
    return NotificationsConfig(
        heartbeat_url=urls["heartbeat_url"],
        failure_url=urls["failure_url"],
        webhook_url=urls["webhook_url"],
        ntfy_url=urls["ntfy_url"],
        on_failure_only=as_strict_bool(
            "notifications.on_failure_only", table.get("on_failure_only"), False
        ),
        timeout_sec=timeout_sec,
        allow_insecure_http=allow_http,
        allow_private_network=as_strict_bool(
            "notifications.allow_private_network",
            table.get("allow_private_network"),
            False,
        ),
        verify_tls=as_strict_bool(
            "notifications.verify_tls", table.get("verify_tls"), True
        ),
        token_env=as_strict_str("notifications.token_env", table.get("token_env")),
    )


def parse_worktree(raw: Any) -> WorktreeConfig:
    """Parse and validate optional [worktree] TOML section."""
    if raw is None:
        return WorktreeConfig()
    table = require_table("worktree", raw)
    validate_allowed_keys("[worktree]", table, _WORKTREE_KEYS)
    return WorktreeConfig(copy_files=as_str_tuple(table.get("copy_files"), ()))


def _validate_release_branches(branches: tuple[str, ...]) -> None:
    if not branches or any(not item.strip() for item in branches):
        raise ConfigError("release.base_branches must contain non-empty branch names.")


def parse_release(raw: Any) -> ReleaseConfig:
    """Parse and validate optional [release] TOML section."""
    if raw is None:
        return ReleaseConfig()
    table = require_table("release", raw)
    validate_allowed_keys("[release]", table, _RELEASE_KEYS)
    branches = as_str_tuple(table.get("base_branches"), DEFAULT_RELEASE_BASE_BRANCHES)
    remote = as_strict_str("release.remote", table.get("remote"), "origin")
    tag_prefix = as_strict_str("release.tag_prefix", table.get("tag_prefix"), "v")
    _validate_release_branches(branches)
    if not remote or not tag_prefix:
        raise ConfigError(
            "release.base_branches, release.remote, and release.tag_prefix must be non-empty."
        )
    validate_safe_identifier(remote, "release.remote")
    validate_safe_identifier(tag_prefix, "release.tag_prefix")
    return ReleaseConfig(base_branches=branches, remote=remote, tag_prefix=tag_prefix)


def _check_single_target(
    name: str, source: str, target: str, providers: Mapping[str, ProviderConfig]
) -> None:
    if target not in providers or target == source:
        raise ConfigError(
            f"Mirror '{name}': target '{target}' is invalid or equals source."
        )


def _validate_mirror_refs(
    name: str,
    source: str,
    targets: tuple[str, ...],
    providers: Mapping[str, ProviderConfig],
) -> None:
    if source not in providers:
        raise ConfigError(f"Mirror '{name}': source '{source}' not found in providers.")
    if len(set(targets)) != len(targets):
        raise ConfigError(f"Mirror '{name}': duplicate entries in targets.")
    for target in targets:
        _check_single_target(name, source, target, providers)


def _parse_mirror(
    raw: Mapping[str, Any], providers: Mapping[str, ProviderConfig]
) -> MirrorPipelineConfig:
    validate_allowed_keys("[[mirrors]]", raw, _MIRROR_KEYS)
    name = as_strict_str("mirrors.name", raw.get("name"))
    source = as_strict_str("mirrors.source", raw.get("source"))
    targets = as_str_tuple(raw.get("targets"), ())
    if not all((name, source, targets)):
        raise ConfigError(
            "Each [[mirrors]] entry requires non-empty name, source, and targets."
        )
    _validate_mirror_refs(name, source, targets, providers)
    return MirrorPipelineConfig(
        name=name,
        source=source,
        targets=targets,
        include_private=as_strict_bool(
            f"mirrors.{name}.include_private", raw.get("include_private"), True
        ),
        include_forks=as_strict_bool(
            f"mirrors.{name}.include_forks", raw.get("include_forks"), False
        ),
        include_archived=as_strict_bool(
            f"mirrors.{name}.include_archived", raw.get("include_archived"), False
        ),
        include=as_str_tuple(raw.get("include"), ()),
        exclude=as_str_tuple(raw.get("exclude"), ()),
        create_missing=as_strict_bool(
            f"mirrors.{name}.create_missing", raw.get("create_missing"), True
        ),
        prune=as_strict_bool(f"mirrors.{name}.prune", raw.get("prune"), False),
        force_push=as_strict_bool(
            f"mirrors.{name}.force_push", raw.get("force_push"), False
        ),
        rename=_as_rename_pairs(raw.get("rename")),
    )


def parse_mirrors(
    raw: Any, providers: Mapping[str, ProviderConfig]
) -> tuple[MirrorPipelineConfig, ...]:
    """Parse and validate [[mirrors]] array of pipeline tables."""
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
