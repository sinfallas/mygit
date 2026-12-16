"""Motor de sincronización de espejos multi-proveedor (REQ-010..REQ-012)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import AppConfig, MirrorPipelineConfig
from mygit.errors import ExitCode, MyGitError
from mygit.git_runner import (
    MIRROR_REFSPECS,
    GitRunOptions,
    ls_remote_refs,
    parse_ls_remote_refs,
    run_git,
    run_git_checked,
)
from mygit.locking import acquire_lock
from mygit.mirror_audit import (
    ClientFactory,
    MirrorStatusOptions,
    RefsFetcher,
    discover_source_repos,
    mirror_status,
    select_pipelines,
)
from mygit.providers import ProviderClient, RepoInfo, create_provider_client
from mygit.safety import ensure_branch_not_protected, ensure_writable


@dataclass(frozen=True)
class MirrorSyncOptions:
    """Opciones de sincronización de espejos (REQ-010..REQ-012)."""

    pipeline_name: str | None = None
    repo_filter: str | None = None
    dry_run: bool = False
    prune: bool = False
    allow_protected: bool = False
    workers: int | None = None
    lock_dir: Path | None = None


@dataclass(frozen=True)
class _MirrorContext:
    config: AppConfig
    pipeline: MirrorPipelineConfig
    options: MirrorSyncOptions
    client_factory: ClientFactory
    refs_fetcher: RefsFetcher


@dataclass(frozen=True)
class _RepoSyncJob:
    repo: RepoInfo
    cache_path: Path
    source_refs: dict[str, str]


def _update_bare_cache(
    cache_path: Path, source_url: str, timeout_sec: int
) -> dict[str, str]:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if not cache_path.exists():
        run_git_checked(
            ["clone", "--bare", source_url, str(cache_path)],
            GitRunOptions(timeout_sec=timeout_sec),
        )
    else:
        opts = GitRunOptions(cwd=cache_path, timeout_sec=timeout_sec)
        run_git_checked(["remote", "set-url", "origin", source_url], opts)
        run_git_checked(["fetch", "--prune", "origin", *MIRROR_REFSPECS], opts)
    refs_res = run_git(["show-ref"], GitRunOptions(cwd=cache_path))
    if refs_res.returncode != 0:
        return {}
    return parse_ls_remote_refs(refs_res.stdout)


def _ensure_target_repo(
    repo: RepoInfo,
    target_client: ProviderClient,
    *,
    create_missing: bool,
    dry_run: bool,
) -> tuple[RepoInfo | None, str]:
    existing = target_client.get_repo(repo.name)
    if existing is not None or not target_client.supports_api:
        return existing, "existing"
    if not create_missing:
        return None, "missing_skipped"
    if dry_run:
        return None, "would_create"
    created = target_client.create_repo(
        repo.name, private=repo.private, description=repo.description
    )
    return created, "created"


def _check_prune_safety(
    source_refs: dict[str, str], target_url: str, ctx: _MirrorContext
) -> None:
    target_refs = ctx.refs_fetcher(target_url, ctx.config.defaults.git_timeout_sec)
    extra_refs = sorted(set(target_refs) - set(source_refs))
    for ref in extra_refs:
        if ref.startswith("refs/heads/"):
            ensure_branch_not_protected(
                ref, ctx.config.safety, allow_protected=ctx.options.allow_protected
            )


def _push_cache_to_target(
    cache_path: Path,
    source_refs: dict[str, str],
    target_url: str,
    ctx: _MirrorContext,
) -> None:
    effective_prune = ctx.options.prune or ctx.pipeline.prune
    if effective_prune:
        _check_prune_safety(source_refs, target_url, ctx)
    cmd = ["push"]
    if effective_prune:
        cmd.append("--prune")
    cmd.extend([target_url, *MIRROR_REFSPECS])
    run_git_checked(
        cmd,
        GitRunOptions(cwd=cache_path, timeout_sec=ctx.config.defaults.git_timeout_sec),
    )


def _pending_state_row(base_row: dict[str, Any], state: str) -> dict[str, Any]:
    if state == "would_create":
        return {**base_row, "status": "WOULD_CREATE"}
    return {**base_row, "status": "SKIPPED", "reason": "MISSING_IN_TARGET"}


def _sync_target_result(
    job: _RepoSyncJob,
    target_client: ProviderClient,
    ctx: _MirrorContext,
) -> dict[str, Any]:
    target_repo, state = _ensure_target_repo(
        job.repo,
        target_client,
        create_missing=ctx.pipeline.create_missing,
        dry_run=ctx.options.dry_run,
    )
    base_row: dict[str, Any] = {
        "repo": job.repo.name,
        "target": target_client.config.name,
    }
    if state in {"missing_skipped", "would_create"}:
        return _pending_state_row(base_row, state)
    if ctx.options.dry_run or target_repo is None:
        return {**base_row, "status": "WOULD_SYNC"}
    _push_cache_to_target(job.cache_path, job.source_refs, target_repo.ssh_url, ctx)
    created = state == "created"
    status = "CREATED_AND_SYNCED" if created else "SYNCED"
    return {**base_row, "status": status, "created": created}


def _sync_target_for_repo(
    job: _RepoSyncJob, target_client: ProviderClient, ctx: _MirrorContext
) -> dict[str, Any]:
    try:
        return _sync_target_result(job, target_client, ctx)
    except MyGitError as exc:
        return {
            "repo": job.repo.name,
            "target": target_client.config.name,
            "status": "FAILED",
            "error": exc.message,
            "exit_code": int(exc.code),
        }


def _target_rows(
    repo_name: str,
    target_clients: list[ProviderClient],
    status: str,
    extra: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        {"repo": repo_name, "target": client.config.name, "status": status, **extra}
        for client in target_clients
    ]


def _execute_locked_sync(
    repo: RepoInfo,
    cache_path: Path,
    target_clients: list[ProviderClient],
    ctx: _MirrorContext,
) -> list[dict[str, Any]]:
    scope = f"mirror:{ctx.pipeline.source}:{repo.name}"
    try:
        with acquire_lock(scope, lock_dir=ctx.options.lock_dir):
            source_refs = _update_bare_cache(
                cache_path, repo.ssh_url, ctx.config.defaults.git_timeout_sec
            )
            if not source_refs:
                return _target_rows(
                    repo.name, target_clients, "SKIPPED", {"reason": "EMPTY_SOURCE"}
                )
            job = _RepoSyncJob(
                repo=repo, cache_path=cache_path, source_refs=source_refs
            )
            return [_sync_target_for_repo(job, t, ctx) for t in target_clients]
    except MyGitError as exc:
        return _target_rows(
            repo.name,
            target_clients,
            "FAILED",
            {"error": exc.message, "exit_code": int(exc.code)},
        )


def _sync_single_repo(
    repo: RepoInfo, target_clients: list[ProviderClient], ctx: _MirrorContext
) -> list[dict[str, Any]]:
    if repo.empty:
        return _target_rows(
            repo.name, target_clients, "SKIPPED", {"reason": "EMPTY_SOURCE"}
        )
    cache_path = (
        ctx.config.defaults.resolved_cache_dir()
        / ctx.pipeline.source
        / f"{repo.name}.git"
    )
    if ctx.options.dry_run:
        job = _RepoSyncJob(repo=repo, cache_path=cache_path, source_refs={})
        return [_sync_target_for_repo(job, t, ctx) for t in target_clients]
    return _execute_locked_sync(repo, cache_path, target_clients, ctx)


def _run_repos_parallel(
    repos: list[RepoInfo],
    target_clients: list[ProviderClient],
    ctx: _MirrorContext,
    workers: int,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_sync_single_repo, repo, target_clients, ctx) for repo in repos
        ]
        for fut in futures:
            results.extend(fut.result())
    return results


def _run_repos_batch(
    repos: list[RepoInfo],
    target_clients: list[ProviderClient],
    ctx: _MirrorContext,
    workers: int,
) -> list[dict[str, Any]]:
    if workers > 1 and len(repos) > 1:
        return _run_repos_parallel(repos, target_clients, ctx, workers)
    results: list[dict[str, Any]] = []
    for repo in repos:
        results.extend(_sync_single_repo(repo, target_clients, ctx))
    return results


def _sync_pipeline(ctx: _MirrorContext) -> list[dict[str, Any]]:
    timeout = ctx.config.defaults.http_timeout_sec
    source_client = ctx.client_factory(
        ctx.config.providers[ctx.pipeline.source], timeout
    )
    target_clients = [
        ctx.client_factory(ctx.config.providers[name], timeout)
        for name in ctx.pipeline.targets
    ]
    repos = discover_source_repos(source_client, ctx.pipeline, ctx.options.repo_filter)
    workers = max(1, ctx.options.workers or ctx.config.defaults.workers)
    return _run_repos_batch(repos, target_clients, ctx, workers)


_STATUS_BUCKETS: dict[str, str] = {
    "SYNCED": "synced",
    "CREATED_AND_SYNCED": "synced",
    "SKIPPED": "skipped",
    "WOULD_SYNC": "skipped",
    "WOULD_CREATE": "skipped",
    "FAILED": "failed",
}


def _tally_results(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"synced": 0, "created": 0, "skipped": 0, "failed": 0}
    for item in items:
        bucket = _STATUS_BUCKETS.get(str(item["status"]))
        if bucket is not None:
            counts[bucket] += 1
        if item.get("created") or item["status"] == "WOULD_CREATE":
            counts["created"] += 1
    return counts


def _extract_failed_codes(items: list[dict[str, Any]]) -> list[Any]:
    return [i.get("exit_code") for i in items if i["status"] == "FAILED"]


def _resolve_sync_exit_code(items: list[dict[str, Any]]) -> ExitCode:
    failed_codes = _extract_failed_codes(items)
    if not failed_codes:
        return ExitCode.OK
    guardrail = int(ExitCode.GUARDRAIL_BLOCKED)
    if set(failed_codes) == {guardrail}:
        return ExitCode.GUARDRAIL_BLOCKED
    return ExitCode.PARTIAL_FAILURE


def mirror_sync(
    config: AppConfig,
    options: MirrorSyncOptions,
    *,
    client_factory: ClientFactory = create_provider_client,
    refs_fetcher: RefsFetcher = ls_remote_refs,
) -> dict[str, Any]:
    """Sincroniza uno o más pipelines de mirroring con aislamiento de fallos (REQ-010..012)."""
    if not options.dry_run:
        ensure_writable(config.safety, "mirror sync")
    pipelines = select_pipelines(config, options.pipeline_name)
    all_items: list[dict[str, Any]] = []
    for pipeline in pipelines:
        ctx = _MirrorContext(
            config=config,
            pipeline=pipeline,
            options=options,
            client_factory=client_factory,
            refs_fetcher=refs_fetcher,
        )
        all_items.extend(_sync_pipeline(ctx))
    return {
        "results": all_items,
        "summary": _tally_results(all_items),
        "exit_code": int(_resolve_sync_exit_code(all_items)),
    }


__all__ = [
    "ClientFactory",
    "MirrorStatusOptions",
    "MirrorSyncOptions",
    "RefsFetcher",
    "mirror_status",
    "mirror_sync",
]
