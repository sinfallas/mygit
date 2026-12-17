"""Git forge, SSH, and local bare provider client factory."""

from __future__ import annotations

from mygit.config import ProviderConfig
from mygit.errors import ConfigError
from mygit.providers.base import (
    ProviderClient,
    RepoInfo,
    filter_repos,
    normalize_target_slug,
)
from mygit.providers.bitbucket import BitbucketProvider, normalize_bitbucket_slug
from mygit.providers.forgejo import ForgejoProvider
from mygit.providers.generic_ssh import GenericSSHProvider
from mygit.providers.github import GitHubProvider
from mygit.providers.gitlab import GitLabProvider
from mygit.providers.local_bare import LocalBareProvider

_PROVIDER_REGISTRY: dict[str, type[ProviderClient]] = {
    "github": GitHubProvider,
    "gitlab": GitLabProvider,
    "forgejo": ForgejoProvider,
    "bitbucket": BitbucketProvider,
    "generic-ssh": GenericSSHProvider,
    "local": LocalBareProvider,
}


def create_provider_client(
    config: ProviderConfig, timeout_sec: int = 30
) -> ProviderClient:
    """Instantiate the concrete provider client for the given provider type."""
    cls = _PROVIDER_REGISTRY.get(config.provider_type)
    if cls is None:
        raise ConfigError(f"Unsupported provider type: {config.provider_type}")
    return cls(config, timeout_sec=timeout_sec)


__all__ = [
    "BitbucketProvider",
    "ForgejoProvider",
    "GenericSSHProvider",
    "GitHubProvider",
    "GitLabProvider",
    "LocalBareProvider",
    "ProviderClient",
    "RepoInfo",
    "create_provider_client",
    "filter_repos",
    "normalize_bitbucket_slug",
    "normalize_target_slug",
]
