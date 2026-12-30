"""Lock-free multi-provider mirroring engine with safe fast-forward default (REQ-010..012, REQ-022)."""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import AppConfig, MirrorPipelineConfig
from mygit.config_validation import safe_repo_child_path, validate_repo_slug
from mygit.errors import ExitCode, GuardrailError, MyGitError
from mygit.fs_safety import ensure_private_dir, locked_cache_path, validate_workers
from mygit.git_runner import (
    MIRROR_REFSPECS,
    SAFE_MIRROR_PUSH_REFSPECS,
    GitRunOptions,
    classify_git_error,
    is_non_fast_forward_error,
    ls_remote_refs,
    parse_ls_remote_refs,
    run_git,
    run_git_checked,
    validate_git_url,
)
from mygit.mirror_audit import (
    ClientFactory,
    MirrorStatusOptions,
    RefsFetcher,
    discover_source_repos,
    mirror_status,
    resolve_sync_exit_code,
    select_pipelines,
    tally_sync_results,
)
from mygit.notifications import dispatch_mirror_notifications
from mygit.providers import (
    ProviderClient,
    RepoInfo,
    create_provider_client,
    normalize_target_slug,
)
from mygit.safety import ensure_branch_not_protected, ensure_writable


@dataclass(frozen=True)
class MirrorSyncOptions:
    """Options for mirror synchronization (REQ-010..REQ-012, REQ-022)."""

    pipeline_name: str | None = None
    repo_filter: str | None = None
    dry_run: bool = False
    force: bool = False
    prune: bool = False
    allow_protected: bool = False
    workers: int | None = None
    cache_dir: Path | None = None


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
    bare_path: Path
    source_refs: dict[str, str]


def _ref_error_detail(stderr: str, stdout: str) -> str:
    return stderr or stdout.strip() or "show-ref failed"


def _read_bare_refs(bare_path: Path, timeout_sec: int = 300) -> dict[str, str]:
    refs_res = run_git(
        ["show-ref"], GitRunOptions(cwd=bare_path, timeout_sec=timeout_sec)
    )
    if refs_res.returncode == 0:
        return parse_ls_remote_refs(refs_res.stdout)
    stderr = refs_res.stderr.strip()
    if refs_res.returncode == 1 and not stderr:
        return {}
    detail = _ref_error_detail(stderr, refs_res.stdout)
    raise MyGitError(f"git show-ref failed: {detail}", code=classify_git_error(detail))


def _update_bare_clone(
    bare_path: Path, source_url: str, timeout_sec: int
) -> dict[str, str]:
    safe_url = validate_git_url(source_url)
    ensure_private_dir(bare_path.parent)
    if not bare_path.exists():
        run_git_checked(
            ["clone", "--bare", "--", safe_url, str(bare_path)],
            GitRunOptions(timeout_sec=timeout_sec),
        )
    else:
        opts = GitRunOptions(cwd=bare_path, timeout_sec=timeout_sec)
        run_git_checked(["remote", "set-url", "--", "origin", safe_url], opts)
        run_git_checked(["fetch", "--prune", "origin", *MIRROR_REFSPECS], opts)
    return _read_bare_refs(bare_path, timeout_sec)


@contextmanager
def _bare_workdir(ctx: _MirrorContext, repo_name: str) -> Iterator[Path]:
    """Provide isolated temp bare dir by default or locked 0700 persistent cache."""
    persistent_root = ctx.options.cache_dir or ctx.config.defaults.resolved_cache_dir()
    if persistent_root is not None:
        safe_source = validate_repo_slug(ctx.pipeline.source, label="provider name")
        parent = persistent_root.expanduser() / safe_source
        target = safe_repo_child_path(parent, repo_name, suffix=".git")
        with locked_cache_path(parent, validate_repo_slug(repo_name), target) as locked:
            yield locked
        return
    with tempfile.TemporaryDirectory(prefix="mygit-mirror-") as tmp_dir:
        yield safe_repo_child_path(Path(tmp_dir), repo_name, suffix=".git")


def _guard_target_visibility(
    repo: RepoInfo, existing: RepoInfo, target_name: str, target_slug: str
) -> None:
    if repo.private and not existing.private:
        raise GuardrailError(
            f"Refusing to mirror private repo '{repo.name}' into public target "
            f"'{target_name}/{target_slug}'."
        )


def _pending_create_state(ctx: _MirrorContext) -> str | None:
    if not ctx.pipeline.create_missing:
        return "missing_skipped"
    if ctx.options.dry_run:
        return "would_create"
    return None


def _ensure_target_repo(
    repo: RepoInfo,
    target_slug: str,
    target_client: ProviderClient,
    ctx: _MirrorContext,
) -> tuple[RepoInfo | None, str]:
    existing = target_client.get_repo(target_slug)
    if existing is not None:
        _guard_target_visibility(repo, existing, target_client.config.name, target_slug)
        return existing, "existing"
    if not target_client.supports_api:
        return None, "existing"
    pending = _pending_create_state(ctx)
    if pending is not None:
        return None, pending
    created = target_client.create_repo(
        target_slug, private=repo.private, description=repo.description
    )
    return created, "created"


def _guard_protected_branches(refs: list[str], ctx: _MirrorContext) -> None:
    for ref in refs:
        if ref.startswith("refs/heads/"):
            ensure_branch_not_protected(
                ref, ctx.config.safety, allow_protected=ctx.options.allow_protected
            )


def _changed_common_refs(
    source_refs: dict[str, str], target_refs: dict[str, str]
) -> list[str]:
    common = set(target_refs) & set(source_refs)
    return sorted(ref for ref in common if target_refs[ref] != source_refs[ref])


def _check_destructive_guards(
    source_refs: dict[str, str],
    target_url: str,
    ctx: _MirrorContext,
    flags: tuple[bool, bool],
) -> None:
    effective_prune, effective_force = flags
    if not any(flags):
        return
    target_refs = ctx.refs_fetcher(target_url, ctx.config.defaults.git_timeout_sec)
    if effective_prune:
        _guard_protected_branches(sorted(set(target_refs) - set(source_refs)), ctx)
    if effective_force:
        _guard_protected_branches(_changed_common_refs(source_refs, target_refs), ctx)


def _handle_push_failure(detail: str, *, effective_force: bool) -> str:
    if not effective_force and is_non_fast_forward_error(detail):
        return detail
    raise MyGitError(f"git push failed: {detail}", code=classify_git_error(detail))


def _build_mirror_push_cmd(target_url: str, *, prune: bool, force: bool) -> list[str]:
    safe_url = validate_git_url(target_url)
    refspecs = MIRROR_REFSPECS if force else SAFE_MIRROR_PUSH_REFSPECS
    cmd = ["push", "--prune"] if prune else ["push"]
    cmd.extend(["--", safe_url, *refspecs])
    return cmd


def _effective_push_flags(ctx: _MirrorContext) -> tuple[bool, bool]:
    prune = bool(ctx.options.prune or ctx.pipeline.prune)
    force = bool(ctx.options.force or ctx.pipeline.force_push)
    return prune, force


def _extract_push_detail(res: Any) -> str:
    text = str(res.stderr).strip()
    if text:
        return text
    alt = str(res.stdout).strip()
    return alt if alt else "push failed"


def _push_bare_to_target(
    job: _RepoSyncJob,
    target_url: str,
    ctx: _MirrorContext,
) -> str | None:
    prune, force = _effective_push_flags(ctx)
    _check_destructive_guards(job.source_refs, target_url, ctx, (prune, force))
    cmd = _build_mirror_push_cmd(target_url, prune=prune, force=force)
    res = run_git(
        cmd,
        GitRunOptions(
            cwd=job.bare_path, timeout_sec=ctx.config.defaults.git_timeout_sec
        ),
    )
    if res.returncode == 0:
        return None
    return _handle_push_failure(_extract_push_detail(res), effective_force=force)


def _pending_state_row(base_row: dict[str, Any], state: str) -> dict[str, Any]:
    if state == "would_create":
        return {**base_row, "status": "WOULD_CREATE"}
    return {**base_row, "status": "SKIPPED", "reason": "MISSING_IN_TARGET"}


def _base_target_row(
    repo_name: str, target_name: str, target_slug: str
) -> dict[str, Any]:
    row: dict[str, Any] = {"repo": repo_name, "target": target_name}
    if target_slug != repo_name:
        row["target_repo"] = target_slug
    return row


def _finalize_push_row(
    base_row: dict[str, Any], diverged_detail: str | None, state: str
) -> dict[str, Any]:
    if diverged_detail is not None:
        return {
            **base_row,
            "status": "DIVERGED",
            "error": diverged_detail,
            "exit_code": int(ExitCode.PARTIAL_FAILURE),
        }
    created = state == "created"
    status = "CREATED_AND_SYNCED" if created else "SYNCED"
    return {**base_row, "status": status, "created": created}


def _sync_target_result(
    job: _RepoSyncJob,
    target_client: ProviderClient,
    ctx: _MirrorContext,
) -> dict[str, Any]:
    target_slug = normalize_target_slug(
        job.repo.name, target_client.config.provider_type, ctx.pipeline.rename_map()
    )
    target_repo, state = _ensure_target_repo(job.repo, target_slug, target_client, ctx)
    base_row = _base_target_row(job.repo.name, target_client.config.name, target_slug)
    if state in {"missing_skipped", "would_create"}:
        return _pending_state_row(base_row, state)
    if ctx.options.dry_run:
        return {**base_row, "status": "WOULD_SYNC"}
    if target_repo is None:
        return {**base_row, "status": "SKIPPED", "reason": "NO_TARGET_URL"}
    diverged = _push_bare_to_target(job, target_repo.ssh_url, ctx)
    return _finalize_push_row(base_row, diverged, state)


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


def _execute_isolated_sync(
    repo: RepoInfo,
    target_clients: list[ProviderClient],
    ctx: _MirrorContext,
) -> list[dict[str, Any]]:
    try:
        with _bare_workdir(ctx, repo.name) as bare_path:
            source_refs = _update_bare_clone(
                bare_path, repo.ssh_url, ctx.config.defaults.git_timeout_sec
            )
            if not source_refs:
                return _target_rows(
                    repo.name, target_clients, "SKIPPED", {"reason": "EMPTY_SOURCE"}
                )
            job = _RepoSyncJob(repo=repo, bare_path=bare_path, source_refs=source_refs)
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
    if ctx.options.dry_run:
        job = _RepoSyncJob(repo=repo, bare_path=Path("."), source_refs={})
        return [_sync_target_for_repo(job, t, ctx) for t in target_clients]
    return _execute_isolated_sync(repo, target_clients, ctx)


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
    raw_workers = (
        ctx.config.defaults.workers
        if ctx.options.workers is None
        else ctx.options.workers
    )
    workers = validate_workers(raw_workers)
    return _run_repos_batch(repos, target_clients, ctx, workers)


def mirror_sync(
    config: AppConfig,
    options: MirrorSyncOptions,
    *,
    client_factory: ClientFactory = create_provider_client,
    refs_fetcher: RefsFetcher = ls_remote_refs,
) -> dict[str, Any]:
    """Synchronize mirror pipelines with safe fast-forward default (REQ-010..012, REQ-022)."""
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
    report: dict[str, Any] = {
        "results": all_items,
        "summary": tally_sync_results(all_items),
        "exit_code": int(resolve_sync_exit_code(all_items)),
    }
    notifs = dispatch_mirror_notifications(
        config.notifications, report, dry_run=options.dry_run
    )
    if notifs:
        report["notifications"] = notifs
    return report


__all__ = [
    "ClientFactory",
    "MirrorStatusOptions",
    "MirrorSyncOptions",
    "RefsFetcher",
    "mirror_status",
    "mirror_sync",
]
