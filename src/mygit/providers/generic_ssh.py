"""Proveedor genérico SSH sin API REST (p. ej. Launchpad o servidor SSH propio)."""

from __future__ import annotations

from typing import Any

from mygit.config import build_ssh_url
from mygit.errors import ConfigError
from mygit.providers.base import ProviderClient, RepoInfo


class GenericSSHProvider(ProviderClient):
    """Proveedor de transporte SSH puro sin catálogo API."""

    @property
    def supports_api(self) -> bool:
        """No dispone de API REST."""
        return False

    def check_auth(self) -> dict[str, Any]:
        """Informa que el proveedor no usa API REST."""
        return {"status": "SKIPPED", "provider": self.config.name}

    def list_repos(self) -> list[RepoInfo]:
        """Rechaza listado API porque el proveedor es solo SSH."""
        raise ConfigError(
            f"Proveedor '{self.config.name}' (generic-ssh) no soporta listado API."
        )

    def get_repo(self, name: str) -> RepoInfo | None:
        """Devuelve descriptor SSH determinista para un repositorio."""
        return RepoInfo(
            name=name,
            full_path=f"{self.config.namespace}/{name}",
            ssh_url=build_ssh_url(self.config, name),
            private=True,
        )

    def create_repo(
        self, name: str, *, private: bool, description: str = ""
    ) -> RepoInfo:
        """Rechaza creación automática porque el proveedor es solo SSH."""
        raise ConfigError(
            f"Proveedor '{self.config.name}' (generic-ssh) no soporta creación API."
        )
