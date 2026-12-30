"""Bulk provider workspace cloning with parallel execution (REQ-034)."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mygit.config import AppConfig, MirrorPipelineConfig, ProviderConfig
from mygit.config_validation import safe_repo_child_path
from mygit.errors import ConfigError, ExitCode, MyGitError, redact_secrets
from mygit.fs_safety import validate_workers
from mygit.git_runner import GitResult, GitRunOptions, run_git, validate_git_url
from mygit.providers import (
    ProviderClient,
    RepoInfo,
    create_provider_client,
    filter_repos,
)
from mygit.safety import ensure_writable

ClientFactory = Callable[[ProviderConfig, int], ProviderClient]

_STATUS_BUCKETS: dict[str, str] = {
    "CLONED": "cloned",
    "SKIPPED_EXISTS": "skipped",
    "WOULD_CLONE": "would_clone",
    "FAILED": "failed",
}


@dataclass(frozen=True)
class WorkspaceCloneOptions:
    """Options for cloning all matching repositories of a provider (REQ-034)."""

    provider_name: str
    target_dir: Path
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    include_private: bool = True
    include_forks: bool = False
    include_archived: bool = False
    workers: int = 4
    dry_run: bool = False


def _validate_workspace_provider(
    config: AppConfig, options: WorkspaceCloneOptions
) -> ProviderConfig:
    validate_workers(options.workers, label="Workspace clone workers")
    provider = config.providers.get(options.provider_name)
    if provider is None:
        raise ConfigError(
            f"Provider '{options.provider_name}' not found in configuration."
        )
    return provider


def _resolve_client(
    config: AppConfig,
    options: WorkspaceCloneOptions,
    client_factory: ClientFactory | None,
) -> ProviderClient:
    provider = _validate_workspace_provider(config, options)
    factory = client_factory if client_factory is not None else create_provider_client
    client = factory(provider, config.defaults.http_timeout_sec)
    if not client.supports_api:
        raise ConfigError(
            f"Provider '{options.provider_name}' does not support repository listing."
        )
    return client


def _discover_workspace_repos(
    client: ProviderClient, options: WorkspaceCloneOptions
) -> list[RepoInfo]:
    synth_pipeline = MirrorPipelineConfig(
        name="workspace",
        source=options.provider_name,
        targets=(options.provider_name,),
        include_private=options.include_private,
        include_forks=options.include_forks,
        include_archived=options.include_archived,
        include=options.include,
        exclude=options.exclude,
    )
    filtered = filter_repos(client.list_repos(), synth_pipeline)
    return sorted(filtered, key=lambda repo: repo.name)


def _extract_clone_detail(res: GitResult) -> str:
    raw = res.stderr.strip() or res.stdout.strip() or "git clone failed"
    return redact_secrets(raw)


def _execute_git_clone(repo: RepoInfo, dest: Path, timeout_sec: int) -> dict[str, Any]:
    try:
        safe_url = validate_git_url(repo.ssh_url)
        res = run_git(
            ["clone", "--", safe_url, str(dest)],
            GitRunOptions(timeout_sec=timeout_sec),
        )
    except MyGitError as exc:
        return {
            "repo": repo.name,
            "path": str(dest),
            "status": "FAILED",
            "detail": redact_secrets(exc.message),
        }
    if res.returncode == 0:
        return {"repo": repo.name, "path": str(dest), "status": "CLONED"}
    return {
        "repo": repo.name,
        "path": str(dest),
        "status": "FAILED",
        "detail": _extract_clone_detail(res),
    }


def _resolve_clone_dest(target_dir: Path, repo_name: str) -> Path:
    raw_dest = target_dir / repo_name
    if raw_dest.is_symlink():
        raise ConfigError(f"Refusing to clone into symlink path: {raw_dest}")
    return safe_repo_child_path(target_dir, repo_name)


def _clone_single_repo(
    repo: RepoInfo,
    target_dir: Path,
    options: WorkspaceCloneOptions,
    timeout_sec: int,
) -> dict[str, Any]:
    try:
        dest = _resolve_clone_dest(target_dir, repo.name)
    except MyGitError as exc:
        return {
            "repo": repo.name,
            "path": "",
            "status": "FAILED",
            "detail": redact_secrets(exc.message),
        }
    if dest.exists():
        return {"repo": repo.name, "path": str(dest), "status": "SKIPPED_EXISTS"}
    if options.dry_run:
        return {"repo": repo.name, "path": str(dest), "status": "WOULD_CLONE"}
    return _execute_git_clone(repo, dest, timeout_sec)


def _run_clone_parallel(
    repos: list[RepoInfo],
    target_dir: Path,
    options: WorkspaceCloneOptions,
    timeout_sec: int,
) -> list[dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=options.workers) as pool:
        futures = [
            pool.submit(_clone_single_repo, repo, target_dir, options, timeout_sec)
            for repo in repos
        ]
        return [fut.result() for fut in futures]


def _run_clone_batch(
    repos: list[RepoInfo],
    target_dir: Path,
    options: WorkspaceCloneOptions,
    timeout_sec: int,
) -> list[dict[str, Any]]:
    if options.workers > 1 and len(repos) > 1:
        return _run_clone_parallel(repos, target_dir, options, timeout_sec)
    return [
        _clone_single_repo(repo, target_dir, options, timeout_sec) for repo in repos
    ]


def _tally_clone_results(results: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"cloned": 0, "skipped": 0, "would_clone": 0, "failed": 0}
    for item in results:
        counts[_STATUS_BUCKETS[str(item["status"])]] += 1
    return counts


def clone_provider_workspace(
    config: AppConfig,
    options: WorkspaceCloneOptions,
    *,
    client_factory: ClientFactory | None = None,
) -> dict[str, Any]:
    """Clone all matching repositories from a provider into target_dir (REQ-034)."""
    if not options.dry_run:
        ensure_writable(config.safety, "workspace clone")
    client = _resolve_client(config, options, client_factory)
    repos = _discover_workspace_repos(client, options)
    target_dir = options.target_dir.expanduser()
    if not options.dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)
    results = _run_clone_batch(
        repos, target_dir, options, config.defaults.git_timeout_sec
    )
    summary = _tally_clone_results(results)
    exit_code = (
        int(ExitCode.PARTIAL_FAILURE) if summary["failed"] > 0 else int(ExitCode.OK)
    )
    return {
        "provider": options.provider_name,
        "target_dir": str(target_dir),
        "summary": summary,
        "results": results,
        "exit_code": exit_code,
    }


__all__ = [
    "ClientFactory",
    "WorkspaceCloneOptions",
    "clone_provider_workspace",
]
