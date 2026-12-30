"""Read-only drift audit between mirror source and targets (REQ-009, REQ-024)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mygit.config import (
    AppConfig,
    MirrorPipelineConfig,
    ProviderConfig,
    build_ssh_url,
)
from mygit.errors import ConfigError, ExitCode, MyGitError
from mygit.git_runner import ls_remote_refs
from mygit.providers import (
    ProviderClient,
    RepoInfo,
    create_provider_client,
    filter_repos,
    normalize_target_slug,
)

ClientFactory = Callable[[ProviderConfig, int], ProviderClient]
RefsFetcher = Callable[[str, int], dict[str, str]]


@dataclass(frozen=True)
class MirrorStatusOptions:
    """Options for read-only mirror drift audit (REQ-009)."""

    pipeline_name: str | None = None
    repo_filter: str | None = None


@dataclass(frozen=True)
class _AuditContext:
    pipeline: MirrorPipelineConfig
    refs_fetcher: RefsFetcher
    git_timeout: int


def select_pipelines(
    config: AppConfig, pipeline_name: str | None
) -> list[MirrorPipelineConfig]:
    """Select one or all configured mirror pipelines."""
    if not config.mirrors:
        raise ConfigError(
            "No [[mirrors]] pipelines defined in config.toml.",
            hint="Define at least one [[mirrors]] block or run 'mygit init'.",
        )
    if not pipeline_name:
        return list(config.mirrors)
    by_name = {pipe.name: pipe for pipe in config.mirrors}
    selected = by_name.get(pipeline_name)
    if selected is None:
        raise ConfigError(f"Mirror pipeline not found: '{pipeline_name}'.")
    return [selected]


def _build_direct_ssh_repo(config: ProviderConfig, repo_filter: str) -> RepoInfo:
    clean = repo_filter.strip("/").removesuffix(".git")
    ns = config.namespace.strip("/")
    full_path = f"{ns}/{clean}" if ns else clean
    return RepoInfo(
        name=clean,
        full_path=full_path,
        ssh_url=build_ssh_url(config, clean),
        private=True,
    )


def _filter_by_repo_name(
    repos: list[RepoInfo], repo_filter: str | None
) -> list[RepoInfo]:
    if not repo_filter:
        return repos
    return [repo for repo in repos if repo.name == repo_filter]


def discover_source_repos(
    source_client: ProviderClient,
    pipeline: MirrorPipelineConfig,
    repo_filter: str | None,
) -> list[RepoInfo]:
    """List and filter repositories from the source provider (REQ-008, REQ-027)."""
    if not source_client.supports_api and repo_filter:
        direct = _build_direct_ssh_repo(source_client.config, repo_filter)
        return filter_repos([direct], pipeline)
    filtered = filter_repos(source_client.list_repos(), pipeline)
    return _filter_by_repo_name(filtered, repo_filter)


def _diff_refs(
    source_refs: dict[str, str], target_refs: dict[str, str]
) -> tuple[list[str], list[str]]:
    missing = sorted(set(source_refs) - set(target_refs))
    common = set(source_refs) & set(target_refs)
    diverged = sorted(ref for ref in common if source_refs[ref] != target_refs[ref])
    return missing[:20], diverged[:20]


def _compare_target_refs(
    source_refs: dict[str, str],
    target_repo: RepoInfo,
    ctx: _AuditContext,
) -> tuple[str, dict[str, Any]]:
    target_refs = ctx.refs_fetcher(target_repo.ssh_url, ctx.git_timeout)
    if source_refs == target_refs:
        return "IN_SYNC", {
            "refs": len(source_refs),
            "target_private": target_repo.private,
        }
    missing, diverged = _diff_refs(source_refs, target_refs)
    return "OUT_OF_DATE", {
        "missing_refs": missing,
        "diverged_refs": diverged,
        "source_refs": len(source_refs),
        "target_refs": len(target_refs),
        "target_private": target_repo.private,
    }


def _classify_target_status(
    repo: RepoInfo,
    source_refs: dict[str, str],
    target_repo: RepoInfo | None,
    ctx: _AuditContext,
) -> tuple[str, dict[str, Any]]:
    if not source_refs:
        return "EMPTY_SOURCE", {"source_refs": 0}
    if target_repo is None:
        return "MISSING_IN_TARGET", {"source_refs": len(source_refs)}
    if repo.private and not target_repo.private:
        return "ERROR", {
            "target_private": False,
            "visibility_mismatch": True,
            "error": (
                f"Private source repository '{repo.name}' cannot mirror to "
                "public target repository."
            ),
        }
    return _compare_target_refs(source_refs, target_repo, ctx)


def _inspect_repo_against_target(
    repo: RepoInfo,
    source_refs: dict[str, str],
    target_client: ProviderClient,
    ctx: _AuditContext,
) -> dict[str, Any]:
    target_slug = normalize_target_slug(
        repo.name, target_client.config.provider_type, ctx.pipeline.rename_map()
    )
    try:
        target_repo = target_client.get_repo(target_slug)
        status, details = _classify_target_status(repo, source_refs, target_repo, ctx)
        row: dict[str, Any] = {
            "repo": repo.name,
            "target": target_client.config.name,
            "status": status,
            "private": repo.private,
            **details,
        }
        if target_slug != repo.name:
            row["target_repo"] = target_slug
        return row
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
    ctx: _AuditContext,
) -> list[dict[str, Any]]:
    try:
        source_refs = (
            {} if repo.empty else ctx.refs_fetcher(repo.ssh_url, ctx.git_timeout)
        )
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
    source_client = client_factory(config.providers[pipeline.source], timeout)
    target_clients = [
        client_factory(config.providers[name], timeout) for name in pipeline.targets
    ]
    repos = discover_source_repos(source_client, pipeline, options.repo_filter)
    audit_ctx = _AuditContext(
        pipeline=pipeline,
        refs_fetcher=refs_fetcher,
        git_timeout=config.defaults.git_timeout_sec,
    )
    entries: list[dict[str, Any]] = []
    for repo in repos:
        entries.extend(_audit_single_repo(repo, target_clients, audit_ctx))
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
    """Run read-only drift audit between source and targets (REQ-009)."""
    pipelines = select_pipelines(config, options.pipeline_name)
    reports = [
        _audit_pipeline(config, pipe, options, (client_factory, refs_fetcher))
        for pipe in pipelines
    ]
    errors = _count_report_errors(reports)
    code = ExitCode.PARTIAL_FAILURE if errors else ExitCode.OK
    return {"pipelines": reports, "errors": errors, "exit_code": int(code)}


_SYNC_STATUS_BUCKETS: dict[str, str] = {
    "SYNCED": "synced",
    "CREATED_AND_SYNCED": "synced",
    "SKIPPED": "skipped",
    "WOULD_SYNC": "skipped",
    "WOULD_CREATE": "skipped",
    "DIVERGED": "diverged",
    "FAILED": "failed",
}


def tally_sync_results(items: list[dict[str, Any]]) -> dict[str, int]:
    """Aggregate per-target mirror sync outcomes into summary counters."""
    counts = {"synced": 0, "created": 0, "skipped": 0, "diverged": 0, "failed": 0}
    for item in items:
        bucket = _SYNC_STATUS_BUCKETS.get(str(item["status"]))
        if bucket is not None:
            counts[bucket] += 1
        if item.get("created") or item["status"] == "WOULD_CREATE":
            counts["created"] += 1
    return counts


def resolve_sync_exit_code(items: list[dict[str, Any]]) -> ExitCode:
    """Resolve semantic exit code across mirror sync results."""
    error_codes = [
        i.get("exit_code") for i in items if i["status"] in {"FAILED", "DIVERGED"}
    ]
    if not error_codes:
        return ExitCode.OK
    if set(error_codes) == {int(ExitCode.GUARDRAIL_BLOCKED)}:
        return ExitCode.GUARDRAIL_BLOCKED
    return ExitCode.PARTIAL_FAILURE
