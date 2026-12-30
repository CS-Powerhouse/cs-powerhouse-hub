"""The long fuzz run: every seeded fuzz test with many more cases, over as many seeds as asked.

The commit gate runs the same tests briefly with a fixed seed. This is the run for hunting:

    python scripts/quality/fuzz.py                              2000 cases per test, seed 1
    python scripts/quality/fuzz.py --seed random --cases 5000   a new seed, printed first
    python scripts/quality/fuzz.py --seed 7 --seeds 5           seeds 7 to 11

A failure prints the one command that replays exactly that case.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", type=int, default=2000, help="cases per test")
    parser.add_argument("--seed", default="1", help="a number, or 'random'")
    parser.add_argument("--seeds", type=int, default=1, help="how many runs; a numbered seed counts up")
    args = parser.parse_args()
    seeds = [args.seed if args.seed == "random" else str(int(args.seed) + step) for step in range(args.seeds)]
    command = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_fuzz_*.py"]
    failed = 0
    for seed in seeds:
        environment = {**os.environ, "FUZZ_SEED": seed, "FUZZ_CASES": str(args.cases)}
        failed += bool(subprocess.run(command, cwd=ROOT, env=environment, check=False).returncode)  # noqa: S603
    if failed:
        print(f"FAILED in {failed} of {len(seeds)} runs")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
