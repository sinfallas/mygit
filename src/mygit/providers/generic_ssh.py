"""Generic SSH-only provider without a REST API (e.g., Launchpad or custom SSH host)."""

from __future__ import annotations

from typing import Any

from mygit.config import build_ssh_url
from mygit.errors import ConfigError
from mygit.providers.base import ProviderClient, RepoInfo


class GenericSSHProvider(ProviderClient):
    """Pure SSH transport provider without REST catalog operations."""

    @property
    def supports_api(self) -> bool:
        """No REST API available."""
        return False

    def check_auth(self) -> dict[str, Any]:
        """Report skipped API check for generic-ssh."""
        return {"status": "SKIPPED", "provider": self.config.name}

    def list_repos(self) -> list[RepoInfo]:
        """Reject API listing for SSH-only provider."""
        raise ConfigError(
            f"Provider '{self.config.name}' (generic-ssh) does not support API listing."
        )

    def get_repo(self, name: str) -> RepoInfo | None:
        """Return deterministic SSH descriptor for a repository."""
        return RepoInfo(
            name=name,
            full_path=f"{self.config.namespace}/{name}",
            ssh_url=build_ssh_url(self.config, name),
            private=True,
        )

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Reject automatic creation for SSH-only provider."""
        raise ConfigError(
            f"Provider '{self.config.name}' (generic-ssh) does not support API creation."
        )
