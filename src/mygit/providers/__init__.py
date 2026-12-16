"""Fábrica de conectores de proveedores Git (GitHub, GitLab y generic-ssh)."""

from __future__ import annotations

from mygit.config import ProviderConfig
from mygit.errors import ConfigError
from mygit.providers.base import ProviderClient, RepoInfo, filter_repos
from mygit.providers.generic_ssh import GenericSSHProvider
from mygit.providers.github import GitHubProvider
from mygit.providers.gitlab import GitLabProvider


def create_provider_client(
    config: ProviderConfig, timeout_sec: int = 30
) -> ProviderClient:
    """Instancia el cliente concreto correspondiente al tipo de proveedor."""
    if config.provider_type == "github":
        return GitHubProvider(config, timeout_sec=timeout_sec)
    if config.provider_type == "gitlab":
        return GitLabProvider(config, timeout_sec=timeout_sec)
    if config.provider_type == "generic-ssh":
        return GenericSSHProvider(config, timeout_sec=timeout_sec)
    raise ConfigError(f"Tipo de proveedor no soportado: {config.provider_type}")


__all__ = [
    "GenericSSHProvider",
    "GitHubProvider",
    "GitLabProvider",
    "ProviderClient",
    "RepoInfo",
    "create_provider_client",
    "filter_repos",
]
