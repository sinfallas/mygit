"""Auditoría de desfase de solo lectura entre origen y destinos (REQ-009)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mygit.config import AppConfig, MirrorPipelineConfig, ProviderConfig
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.git_runner import ls_remote_refs
from mygit.providers import (
    ProviderClient,
    RepoInfo,
    create_provider_client,
    filter_repos,
)

ClientFactory = Callable[[ProviderConfig, int], ProviderClient]
RefsFetcher = Callable[[str, int], dict[str, str]]


@dataclass(frozen=True)
class MirrorStatusOptions:
    """Opciones de auditoría de solo lectura (REQ-009)."""

    pipeline_name: str | None = None
    repo_filter: str | None = None


def select_pipelines(
    config: AppConfig, pipeline_name: str | None
) -> list[MirrorPipelineConfig]:
    """Selecciona uno o todos los pipelines definidos en config.toml."""
    if not config.mirrors:
        raise ConfigError(
            "No hay pipelines [[mirrors]] definidos en config.toml.",
            hint="Define al menos un bloque [[mirrors]] o ejecuta 'mygit init'.",
        )
    if not pipeline_name:
        return list(config.mirrors)
    by_name = {pipe.name: pipe for pipe in config.mirrors}
    selected = by_name.get(pipeline_name)
    if selected is None:
        raise ConfigError(f"Pipeline de mirror no encontrado: '{pipeline_name}'.")
    return [selected]


def discover_source_repos(
    source_client: ProviderClient,
    pipeline: MirrorPipelineConfig,
    repo_filter: str | None,
) -> list[RepoInfo]:
    """Obtiene y filtra repositorios del proveedor origen."""
    filtered = filter_repos(source_client.list_repos(), pipeline)
    if not repo_filter:
        return filtered
    return [repo for repo in filtered if repo.name == repo_filter]


def _diff_refs(
    source_refs: dict[str, str], target_refs: dict[str, str]
) -> tuple[list[str], list[str]]:
    missing = sorted(set(source_refs) - set(target_refs))
    common = set(source_refs) & set(target_refs)
    diverged = sorted(ref for ref in common if source_refs[ref] != target_refs[ref])
    return missing[:20], diverged[:20]


def _classify_target_status(
    source_refs: dict[str, str],
    target_repo: RepoInfo | None,
    refs_fetcher: RefsFetcher,
    timeout_sec: int,
) -> tuple[str, dict[str, Any]]:
    if not source_refs:
        return "EMPTY_SOURCE", {"source_refs": 0}
    if target_repo is None:
        return "MISSING_IN_TARGET", {"source_refs": len(source_refs)}
    target_refs = refs_fetcher(target_repo.ssh_url, timeout_sec)
    if source_refs == target_refs:
        return "IN_SYNC", {"refs": len(source_refs)}
    missing, diverged = _diff_refs(source_refs, target_refs)
    return "OUT_OF_DATE", {
        "missing_refs": missing,
        "diverged_refs": diverged,
        "source_refs": len(source_refs),
        "target_refs": len(target_refs),
    }


def _inspect_repo_against_target(
    repo: RepoInfo,
    source_refs: dict[str, str],
    target_client: ProviderClient,
    ctx: tuple[RefsFetcher, int],
) -> dict[str, Any]:
    refs_fetcher, timeout_sec = ctx
    try:
        target_repo = target_client.get_repo(repo.name)
        status, details = _classify_target_status(
            source_refs, target_repo, refs_fetcher, timeout_sec
        )
        return {
            "repo": repo.name,
            "target": target_client.config.name,
            "status": status,
            "private": repo.private,
            **details,
        }
    except MyGitError as exc:
        return {
            "repo": repo.name,
            "target": target_client.config.name,
            "status": "ERROR",
            "error": exc.message,
        }


def _audit_single_repo(
    repo: RepoInfo,
    target_clients: list[ProviderClient],
    ctx: tuple[RefsFetcher, int],
) -> list[dict[str, Any]]:
    refs_fetcher, git_timeout = ctx
    try:
        source_refs = {} if repo.empty else refs_fetcher(repo.ssh_url, git_timeout)
    except MyGitError as exc:
        return [
            {
                "repo": repo.name,
                "target": client.config.name,
                "status": "ERROR",
                "error": exc.message,
            }
            for client in target_clients
        ]
    return [
        _inspect_repo_against_target(repo, source_refs, client, ctx)
        for client in target_clients
    ]


def _audit_pipeline(
    config: AppConfig,
    pipeline: MirrorPipelineConfig,
    options: MirrorStatusOptions,
    deps: tuple[ClientFactory, RefsFetcher],
) -> dict[str, Any]:
    client_factory, refs_fetcher = deps
    timeout = config.defaults.http_timeout_sec
    git_timeout = config.defaults.git_timeout_sec
    source_client = client_factory(config.providers[pipeline.source], timeout)
    target_clients = [
        client_factory(config.providers[name], timeout) for name in pipeline.targets
    ]
    repos = discover_source_repos(source_client, pipeline, options.repo_filter)
    entries: list[dict[str, Any]] = []
    for repo in repos:
        entries.extend(
            _audit_single_repo(repo, target_clients, (refs_fetcher, git_timeout))
        )
    return {
        "pipeline": pipeline.name,
        "source": pipeline.source,
        "targets": list(pipeline.targets),
        "entries": entries,
    }


def _count_report_errors(reports: list[dict[str, Any]]) -> int:
    total = 0
    for report in reports:
        for item in report["entries"]:
            if item["status"] == "ERROR":
                total += 1
    return total


def mirror_status(
    config: AppConfig,
    options: MirrorStatusOptions,
    *,
    client_factory: ClientFactory = create_provider_client,
    refs_fetcher: RefsFetcher = ls_remote_refs,
) -> dict[str, Any]:
    """Ejecuta auditoría de solo lectura entre origen y destinos (REQ-009)."""
    pipelines = select_pipelines(config, options.pipeline_name)
    reports = [
        _audit_pipeline(config, pipe, options, (client_factory, refs_fetcher))
        for pipe in pipelines
    ]
    errors = _count_report_errors(reports)
    code = ExitCode.PARTIAL_FAILURE if errors else ExitCode.OK
    return {"pipelines": reports, "errors": errors, "exit_code": int(code)}
