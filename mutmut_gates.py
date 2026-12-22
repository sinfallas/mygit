# SPDX-License-Identifier: GPL-2.0-only
"""Blocking mutmut mutation testing gate (MSI >= 80%) for mygit core security modules."""

from __future__ import annotations

import os
import subprocess  # nosec B404
import sys

MIN_MSI = 80.0


def main() -> int:
    mutmut_bin = os.environ.get("MUTMUT_BIN", "mutmut")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(  # noqa: S603  # nosec B603
        [mutmut_bin, "run", "--max-children", "2"],
        env=env,
        check=False,
    )
    res = subprocess.run(  # noqa: S603  # nosec B603
        [mutmut_bin, "results", "--all", "true"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    killed = sum(1 for line in lines if ": killed" in line)
    survived = sum(1 for line in lines if ": survived" in line)
    timed_out = sum(1 for line in lines if ": timeout" in line)
    not_checked = sum(1 for line in lines if ": not checked" in line)
    total = killed + survived + timed_out + not_checked
    if total == 0:
        print(
            f"ERROR: mutmut produced 0 scored mutants (run rc={proc.returncode}).",
            file=sys.stderr,
        )
        return 1
    msi = (killed / total) * 100.0
    print(
        f"[mutmut-gate] killed={killed} survived={survived} timeout={timed_out} "
        f"not_checked={not_checked} total={total} MSI={msi:.2f}% (min={MIN_MSI:.1f}%)"
    )
    if msi < MIN_MSI or timed_out > 0:
        print(f"ERROR: MSI {msi:.2f}% < {MIN_MSI:.1f}% or timeouts={timed_out}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
