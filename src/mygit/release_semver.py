"""SemVer parsing, collision-free version reservation, and branch helpers (REQ-036, REQ-037)."""

from __future__ import annotations

import re
from pathlib import Path

from mygit.errors import ConfigError
from mygit.git_runner import GitRunOptions, run_git, run_git_checked

SemVer = tuple[int, int, int]

RELEASE_TYPE_SPECS: dict[str, tuple[str, str]] = {
    "major": ("major", "release"),
    "rls": ("major", "release"),
    "minor": ("minor", "release"),
    "feat": ("minor", "release"),
    "patch": ("patch", "bugfix"),
    "fix": ("patch", "bugfix"),
    "hotfix": ("patch", "hotfix"),
}
_RELEASE_BRANCH_PREFIXES = frozenset({"release", "bugfix", "hotfix"})


def resolve_release_spec(release_type: str) -> tuple[str, str]:
    """Map user release type alias to (bump_kind, branch_prefix)."""
    key = release_type.strip().lower()
    spec = RELEASE_TYPE_SPECS.get(key)
    if spec is None:
        valid = ", ".join(sorted(RELEASE_TYPE_SPECS))
        raise ConfigError(
            f"Unsupported release type '{release_type}'.",
            hint=f"Allowed release types: {valid}.",
        )
    return spec


def parse_semver(tag: str, prefix: str = "v") -> SemVer | None:
    """Parse '<prefix>X.Y.Z' into (major, minor, patch), or None if invalid."""
    pattern = rf"^{re.escape(prefix)}(\d+)\.(\d+)\.(\d+)$"
    match = re.match(pattern, tag)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def format_semver(ver: SemVer, prefix: str = "v") -> str:
    """Format a SemVer tuple using the configured tag prefix."""
    return f"{prefix}{ver[0]}.{ver[1]}.{ver[2]}"


def bump_semver(ver: SemVer, bump_kind: str, step: int = 1) -> SemVer:
    """Increment a SemVer tuple by step (>= 1) according to bump_kind."""
    if step < 1:
        raise ConfigError("Release step must be >= 1.")
    major, minor, patch = ver
    candidates: dict[str, SemVer] = {
        "major": (major + step, 0, 0),
        "minor": (major, minor + step, 0),
        "patch": (major, minor, patch + step),
    }
    bumped = candidates.get(bump_kind)
    if bumped is None:
        raise ConfigError(f"Unsupported SemVer bump kind '{bump_kind}'.")
    return bumped


def parse_release_branch(
    branch: str, prefix: str = "v"
) -> tuple[str, SemVer, str] | None:
    """Parse '(release|bugfix|hotfix)/<prefix>X.Y.Z' into (prefix, ver, tag)."""
    parts = branch.split("/", 1)
    if len(parts) != 2 or parts[0] not in _RELEASE_BRANCH_PREFIXES:
        return None
    ver = parse_semver(parts[1], prefix)
    if ver is None:
        return None
    return parts[0], ver, parts[1]


def _extract_remote_branch(refname: str) -> str:
    rest = refname.removeprefix("refs/remotes/")
    parts = rest.split("/", 1)
    return parts[1] if len(parts) == 2 else ""


def _extract_ref_version(refname: str, prefix: str) -> SemVer | None:
    if refname.startswith("refs/tags/"):
        return parse_semver(refname.removeprefix("refs/tags/"), prefix)
    branch = (
        refname.removeprefix("refs/heads/")
        if refname.startswith("refs/heads/")
        else _extract_remote_branch(refname)
    )
    parsed = parse_release_branch(branch, prefix)
    return parsed[1] if parsed is not None else None


def list_semver_tags(
    repo: Path, prefix: str = "v", *, timeout_sec: int = 300
) -> list[tuple[SemVer, str]]:
    """Return all SemVer tags in repo sorted ascending by version."""
    res = run_git_checked(
        ["tag", "--list"], GitRunOptions(cwd=repo, timeout_sec=timeout_sec)
    )
    tags: list[tuple[SemVer, str]] = []
    for raw in res.stdout.splitlines():
        name = raw.strip()
        ver = parse_semver(name, prefix)
        if ver is not None:
            tags.append((ver, name))
    return sorted(tags, key=lambda item: item[0])


def list_reserved_versions(
    repo: Path, prefix: str = "v", *, timeout_sec: int = 300
) -> set[SemVer]:
    """Collect versions reserved across tags, local branches, and remote branches."""
    res = run_git_checked(
        [
            "for-each-ref",
            "--format=%(refname)",
            "refs/tags",
            "refs/heads",
            "refs/remotes",
        ],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    reserved: set[SemVer] = set()
    for raw in res.stdout.splitlines():
        ver = _extract_ref_version(raw.strip(), prefix)
        if ver is not None:
            reserved.add(ver)
    return reserved


def _parse_ls_remote_semver_lines(
    stdout: str, prefix: str
) -> tuple[list[tuple[SemVer, str]], set[SemVer]]:
    tags: dict[SemVer, str] = {}
    reserved: set[SemVer] = set()
    for raw in stdout.splitlines():
        parts = raw.strip().split("\t", 1)
        if len(parts) != 2 or parts[1].endswith("^{}"):
            continue
        ref = parts[1]
        ver = _extract_ref_version(ref, prefix)
        if ver is None:
            continue
        reserved.add(ver)
        if ref.startswith("refs/tags/"):
            tags[ver] = ref.removeprefix("refs/tags/")
    return sorted(tags.items(), key=lambda item: item[0]), reserved


def list_remote_semver_refs(
    repo: Path, remote: str, prefix: str = "v", *, timeout_sec: int = 300
) -> tuple[list[tuple[SemVer, str]], set[SemVer], list[str]]:
    """Inspect remote SemVer tags and reserved branches read-only via git ls-remote."""
    res = run_git(
        ["ls-remote", "--heads", "--tags", "--", remote],
        GitRunOptions(cwd=repo, timeout_sec=timeout_sec),
    )
    if res.returncode != 0:
        return [], set(), [f"Could not fetch from '{remote}'; using local refs."]
    tags, reserved = _parse_ls_remote_semver_lines(res.stdout, prefix)
    return tags, reserved, []


def list_remote_reserved_versions(
    repo: Path, remote: str, prefix: str = "v", *, timeout_sec: int = 300
) -> tuple[set[SemVer], list[str]]:
    """Inspect remote tags and release branches read-only via git ls-remote."""
    _, reserved, warnings = list_remote_semver_refs(
        repo, remote, prefix, timeout_sec=timeout_sec
    )
    return reserved, warnings


def find_next_available_version(
    from_ver: SemVer, bump_kind: str, step: int, reserved: set[SemVer]
) -> tuple[SemVer, list[SemVer]]:
    """Advance version by step, skipping any versions already reserved."""
    candidate = bump_semver(from_ver, bump_kind, step)
    skipped: list[SemVer] = []
    while candidate in reserved:
        skipped.append(candidate)
        candidate = bump_semver(candidate, bump_kind, 1)
    return candidate, skipped


def find_previous_semver_tag(
    tags: list[tuple[SemVer, str]], target: SemVer
) -> str | None:
    """Return the highest SemVer tag strictly lower than target, or None."""
    lower = [item for item in tags if item[0] < target]
    return max(lower, key=lambda item: item[0])[1] if lower else None


__all__ = [
    "RELEASE_TYPE_SPECS",
    "SemVer",
    "bump_semver",
    "find_next_available_version",
    "find_previous_semver_tag",
    "format_semver",
    "list_remote_reserved_versions",
    "list_remote_semver_refs",
    "list_reserved_versions",
    "list_semver_tags",
    "parse_release_branch",
    "parse_semver",
    "resolve_release_spec",
]
