"""Holds the tree to no worse than its recorded baseline, and the baseline only goes down.

Two measures, both from the code standard's banned list
(the code standard this repo was started under, "Banned in new or changed code"):

- ruff's strict rule set (pyproject.toml, [tool.ruff.lint]), counted per file and per rule;
- files past the size limit (600 lines), counted in lines.

The modules shared byte-for-byte with another edition carry findings they cannot fix alone
(a fix lands in both editions at once), so turning the rules on outright would have stopped every
commit. Instead a file may not gain a finding of any rule, a new file starts clean, and a file
already past the limit may not grow. When debt is paid
down the baseline must follow in the same commit (`--tighten`); a baseline looser than the tree
fails too, or the room freed would quietly fill up again.

A renamed file reads as a new one: carry its entry over to the new name in the baseline by hand,
where the review sees it.

Usage (Windows, from the repo root):
    python scripts\\quality\\code_quality_ratchet.py            # check; exit 1 on any regression
    python scripts\\quality\\code_quality_ratchet.py --tighten  # record the lower counts now there
    python scripts\\quality\\code_quality_ratchet.py --init     # first baseline only
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BASELINE_FILE = ROOT / "scripts" / "quality" / "code_quality_baseline.json"
LINT_PATHS = ("hub", "scripts", "tests", "server.py")
SIZE_LIMIT = 600
#: Hand-written sources checked for size, by folder. Build outputs (.min.js, compiled CSS) are not.
SIZED_SOURCES = {
    "hub": ("*.py",),
    "scripts": ("*.py",),
    "tests": ("*.py",),
    "static": ("*.js", "*.css", "*.html"),
}
SKIPPED_DIRS = {"__pycache__", "node_modules", "vendor"}
SYNTAX_ERROR = "syntax-error"


class RatchetError(Exception):
    """The check could not run, which is not the same as passing."""


@dataclass(frozen=True)
class Snapshot:
    """What the tree carries: findings per file and rule, and the line count of each oversized file."""

    lint: dict[str, dict[str, int]] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)

    @property
    def finding_count(self) -> int:
        return sum(sum(rules.values()) for rules in self.lint.values())

    def to_json(self) -> dict[str, Any]:
        return {
            "_description": "The most each file may carry; lowered by --tighten, never raised to let a change pass. "
                            "See scripts/quality/code_quality_ratchet.py.",
            "size_limit": SIZE_LIMIT,
            "lint": {path: dict(sorted(rules.items())) for path, rules in sorted(self.lint.items())},
            "oversized_files": dict(sorted(self.sizes.items())),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Snapshot:
        return cls(lint=data.get("lint", {}), sizes=data.get("oversized_files", {}))


@dataclass(frozen=True)
class Comparison:
    """Where the tree is worse than the baseline, and where it is better."""

    regressions: list[str]
    improvements: list[str]


class TreeReader:
    """Reads the tree's current findings and oversized files."""

    def __init__(self, root: Path, python: str) -> None:
        self._root = root
        self._python = python

    def snapshot(self) -> Snapshot:
        return Snapshot(lint=self._lint(), sizes=self._sizes())

    def _lint(self) -> dict[str, dict[str, int]]:
        command = [self._python, "-m", "ruff", "check", *LINT_PATHS, "--output-format", "json", "--exit-zero"]
        # A fixed command: this interpreter, ruff and the repo's own folders; nothing from outside reaches it.
        result = subprocess.run(command, cwd=self._root, capture_output=True, text=True, encoding="utf-8")  # noqa: S603
        if result.returncode != 0:
            raise RatchetError(f"ruff did not run (exit {result.returncode}): {result.stderr.strip()}")
        counts: dict[str, Counter[str]] = {}
        for finding in json.loads(result.stdout or "[]"):
            path = Path(finding["filename"]).resolve().relative_to(self._root).as_posix()
            counts.setdefault(path, Counter())[finding.get("code") or SYNTAX_ERROR] += 1
        return {path: dict(rules) for path, rules in counts.items()}

    def _sizes(self) -> dict[str, int]:
        sizes = {path.relative_to(self._root).as_posix(): _line_count(path) for path in self._sources()}
        return {path: lines for path, lines in sizes.items() if lines >= SIZE_LIMIT}

    def _sources(self) -> Iterator[Path]:
        for folder, patterns in SIZED_SOURCES.items():
            for pattern in patterns:
                yield from (path for path in (self._root / folder).rglob(pattern) if _is_source(path))


def _is_source(path: Path) -> bool:
    return not SKIPPED_DIRS.intersection(path.parts) and not path.name.endswith(".min.js")


def _line_count(path: Path) -> int:
    with path.open("rb") as handle:
        return sum(1 for _ in handle)


def compare(baseline: Snapshot, current: Snapshot) -> Comparison:
    """Every count that rose or appeared is a regression; every one that fell or went is an improvement."""
    regressions: list[str] = []
    improvements: list[str] = []
    for path in sorted(set(baseline.lint) | set(current.lint)):
        _compare_counts(path, baseline.lint.get(path, {}), current.lint.get(path, {}), regressions, improvements)
    for path in sorted(set(baseline.sizes) | set(current.sizes)):
        _compare_size(path, baseline.sizes.get(path), current.sizes.get(path), regressions, improvements)
    return Comparison(regressions, improvements)


def _compare_counts(
    path: str, allowed: dict[str, int], found: dict[str, int], regressions: list[str], improvements: list[str]
) -> None:
    for rule in sorted(set(allowed) | set(found)):
        was, now = allowed.get(rule, 0), found.get(rule, 0)
        if now > was:
            regressions.append(f"{path}: {rule} {was} -> {now}")
        elif now < was:
            improvements.append(f"{path}: {rule} {was} -> {now}")


def _compare_size(
    path: str, allowed: int | None, lines: int | None, regressions: list[str], improvements: list[str]
) -> None:
    if lines is not None and (allowed is None or lines > allowed):
        limit = f"the {SIZE_LIMIT}-line limit" if allowed is None else f"its recorded {allowed} lines"
        regressions.append(f"{path}: {lines} lines, past {limit}; split it before adding to it")
    elif allowed is not None and (lines is None or lines < allowed):
        improvements.append(f"{path}: {allowed} -> {lines or f'under {SIZE_LIMIT}'} lines")


class Ratchet:
    """Checks the tree against the baseline file, or rewrites the file from the tree."""

    def __init__(self, reader: TreeReader, baseline_file: Path) -> None:
        self._reader = reader
        self._baseline_file = baseline_file

    def check(self) -> int:
        comparison = compare(self._baseline(), self._reader.snapshot())
        if comparison.regressions:
            _report("Worse than the baseline (fix these; never raise the baseline to pass):", comparison.regressions)
            print("Run `python -m ruff check <file>` to see each finding.", file=sys.stderr)
            return 1
        if comparison.improvements:
            _report("Better than the baseline, which has to follow (run with --tighten and commit it):",
                    comparison.improvements)
            return 1
        print("Code quality ratchet: no file is worse than its baseline.")
        return 0

    def tighten(self) -> int:
        current = self._reader.snapshot()
        comparison = compare(self._baseline(), current)
        if comparison.regressions:
            _report("Not tightened: these are worse than the baseline:", comparison.regressions)
            return 1
        self._write(current)
        print(f"Baseline lowered: {len(comparison.improvements)} count(s) went down.")
        return 0

    def init(self) -> int:
        if self._baseline_file.exists():
            print(f"{self._baseline_file.name} exists already; use --tighten.", file=sys.stderr)
            return 1
        current = self._reader.snapshot()
        self._write(current)
        print(f"Baseline written: {current.finding_count} findings, {len(current.sizes)} oversized file(s).")
        return 0

    def _baseline(self) -> Snapshot:
        if not self._baseline_file.exists():
            raise RatchetError(f"No baseline at {self._baseline_file}; create the first with --init.")
        return Snapshot.from_json(json.loads(self._baseline_file.read_text(encoding="utf-8")))

    def _write(self, snapshot: Snapshot) -> None:
        self._baseline_file.write_text(json.dumps(snapshot.to_json(), indent=1) + "\n", encoding="utf-8")


def _report(heading: str, lines: list[str]) -> None:
    print(heading, file=sys.stderr)
    for line in lines:
        print(f"  {line}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tighten", action="store_true", help="lower the baseline to the tree's counts")
    mode.add_argument("--init", action="store_true", help="write the first baseline")
    args = parser.parse_args()
    ratchet = Ratchet(TreeReader(ROOT, sys.executable), BASELINE_FILE)
    try:
        if args.init:
            return ratchet.init()
        return ratchet.tighten() if args.tighten else ratchet.check()
    except RatchetError as exc:
        print(f"Code quality ratchet did not run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
