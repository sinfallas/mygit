# SPDX-License-Identifier: GPL-2.0-only
"""Blocking mutmut mutation testing gate (MSI >= 80%) for mygit core modules."""

from __future__ import annotations

import os
import subprocess  # nosec B404
import sys

MIN_MSI = 80.0
_STATUS_KEYS: tuple[tuple[str, str], ...] = (
    (": killed", "killed"),
    (": survived", "survived"),
    (": timeout", "timeout"),
    (": no tests", "no_tests"),
    (": not checked", "not_checked"),
    (": suspicious", "suspicious"),
    (": segfault", "segfault"),
    (": interrupted", "interrupted"),
    (": typecheck failed", "typecheck_failed"),
    (": skipped", "skipped"),
)
_SCORED_KEYS = (
    "killed",
    "survived",
    "timeout",
    "no_tests",
    "not_checked",
    "suspicious",
    "segfault",
    "interrupted",
)
_FATAL_KEYS = ("timeout", "segfault", "interrupted")


def _classify_status(line: str) -> str | None:
    for suffix, key in _STATUS_KEYS:
        if line.endswith(suffix) or f"{suffix} " in line:
            return key
    return None


def parse_mutmut_results(stdout: str) -> dict[str, int]:
    """Parse `mutmut results --all true` lines into status counters."""
    counts = {key: 0 for _, key in _STATUS_KEYS}
    for raw in stdout.splitlines():
        key = _classify_status(raw.strip())
        if key is not None:
            counts[key] += 1
    return counts


def _sum_keys(counts: dict[str, int], keys: tuple[str, ...]) -> int:
    total = 0
    for key in keys:
        total += counts.get(key, 0)
    return total


def _format_summary(
    counts: dict[str, int], total: int, msi: float, min_msi: float
) -> str:
    return (
        f"[mutmut-gate] killed={counts.get('killed', 0)} "
        f"survived={counts.get('survived', 0)} "
        f"timeout={counts.get('timeout', 0)} "
        f"no_tests={counts.get('no_tests', 0)} "
        f"not_checked={counts.get('not_checked', 0)} "
        f"suspicious={counts.get('suspicious', 0)} "
        f"segfault={counts.get('segfault', 0)} "
        f"interrupted={counts.get('interrupted', 0)} total={total} "
        f"MSI={msi:.2f}% (min={min_msi:.1f}%)"
    )


def evaluate_gate(
    counts: dict[str, int], *, min_msi: float = MIN_MSI
) -> tuple[bool, float, str]:
    """Compute MSI and determine whether the blocking mutation gate passes."""
    total = _sum_keys(counts, _SCORED_KEYS)
    if total == 0:
        return False, 0.0, "mutmut produced 0 scored mutants"
    msi = (counts.get("killed", 0) / total) * 100.0
    fatal_total = _sum_keys(counts, _FATAL_KEYS)
    summary = _format_summary(counts, total, msi, min_msi)
    passed = msi >= min_msi and fatal_total == 0
    return passed, msi, summary


def _run_mutmut_cmd(
    mutmut_bin: str, args: list[str], env: dict[str, str], *, capture: bool
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # nosec B603
        [mutmut_bin, *args],
        env=env,
        capture_output=capture,
        text=True,
        check=False,
    )


def _clean_mutmut_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    return env


def run_gate(mutmut_bin: str | None = None, *, min_msi: float = MIN_MSI) -> int:
    """Run mutmut and enforce the blocking MSI threshold."""
    binary = mutmut_bin or os.environ.get("MUTMUT_BIN", "mutmut")
    max_children = os.environ.get("MUTMUT_MAX_CHILDREN", "2")
    env = _clean_mutmut_env()
    proc = _run_mutmut_cmd(
        binary, ["run", "--max-children", max_children], env, capture=False
    )
    res = _run_mutmut_cmd(binary, ["results", "--all", "true"], env, capture=True)
    if res.returncode != 0:
        print(
            f"ERROR: mutmut results failed (rc={res.returncode}): {res.stderr.strip()}",
            file=sys.stderr,
        )
        return 1
    counts = parse_mutmut_results(res.stdout)
    passed, msi, summary = evaluate_gate(counts, min_msi=min_msi)
    print(summary)
    if not passed:
        print(
            f"ERROR: mutation gate failed (run_rc={proc.returncode}, MSI={msi:.2f}%).",
            file=sys.stderr,
        )
        return 1
    return 0


def main() -> int:
    """CLI entrypoint for blocking mutmut mutation gate."""
    return run_gate()


if __name__ == "__main__":
    raise SystemExit(main())
