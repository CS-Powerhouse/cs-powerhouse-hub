"""Each repository's latest test run: what failed, and which tests are slowest.

A repository takes part by having its test command write a JUnit XML report to
`<data folder>/test-results/<repository id>/<suite>.xml`, overwriting the last one.
pytest (`--junitxml`), node --test (`--test-reporter=junit`) and PHPUnit
(`--log-junit`) all can. A repository with no report is simply absent, which the page
says, and is never read as passing.
"""

from __future__ import annotations

import logging
import math
import xml.etree.ElementTree as ElementTree  # noqa: S405 - reads reports the person's own test runs wrote
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RESULTS_FOLDER = "test-results"
SHOWN_FAILURES = 10
SHOWN_SLOWEST = 5
#: A report bigger than this is not read; a scan should not stall on one.
MAX_REPORT_BYTES = 20 * 1024 * 1024
_log = logging.getLogger(__name__)


@dataclass
class SuiteResult:
    project: str
    suite: str
    finished_at: float | None
    tests: int = 0
    failures: list[str] = field(default_factory=list)
    skipped: int = 0
    slowest: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_record(self) -> dict[str, Any]:
        return {"project": self.project, "suite": self.suite, "finished_at": self.finished_at,
                "tests": self.tests, "failed": len(self.failures), "failures": self.failures[:SHOWN_FAILURES],
                "skipped": self.skipped, "slowest": self.slowest, "error": self.error}


class TestResults:
    """Reads every report under the data folder's `test-results`."""

    __test__ = False  # a reader of test reports, not a test case

    def __init__(self, data_dir: Path) -> None:
        self._folder = Path(data_dir) / RESULTS_FOLDER

    @property
    def folder(self) -> Path:
        return self._folder

    def report(self, projects: list[dict[str, Any]]) -> dict[str, Any]:
        names = {project.get("id"): project.get("name") for project in projects}
        suites = [self._read(names.get(path.parent.name) or path.parent.name, path)
                  for path in sorted(self._folder.glob("*/*.xml"))]
        records = [suite.to_record() for suite in suites]
        records.sort(key=lambda record: (not (record["failed"] or record["error"]), -record["failed"],
                                         record["project"], record["suite"]))
        return {"folder": str(self._folder), "suites": records,
                "failing": sum(1 for record in records if record["failed"] or record["error"])}

    @staticmethod
    def _read(project: str, path: Path) -> SuiteResult:
        result = SuiteResult(project=project, suite=path.stem, finished_at=None)
        try:
            examined = path.stat()
            result.finished_at = examined.st_mtime
            if examined.st_size > MAX_REPORT_BYTES:
                result.error = "report too large to read"
                return result
            root = ElementTree.parse(path).getroot()  # noqa: S314 - the person's own report, size-capped
        except (OSError, ElementTree.ParseError, LookupError, ValueError) as error:  # the last two: a bad encoding
            result.error = f"could not read the report ({type(error).__name__})"
            _log.info("%s: %s", path, error)
            return result
        cases = list(root.iter("testcase"))
        result.tests = len(cases)
        timed = []
        for case in cases:
            name = ".".join(part for part in (case.get("classname"), case.get("name")) if part)
            if case.find("failure") is not None or case.find("error") is not None:
                result.failures.append(name)
            if case.find("skipped") is not None:
                result.skipped += 1
            timed.append({"name": name, "seconds": _seconds(case.get("time"))})
        result.slowest = sorted(timed, key=lambda case: -case["seconds"])[:SHOWN_SLOWEST]
        return result


def _seconds(text: str | None) -> float:
    try:
        seconds = float(text or 0)
    except ValueError:
        return 0.0
    # "nan" and "inf" parse, and would make the whole page's JSON unreadable in a browser.
    return round(seconds, 3) if math.isfinite(seconds) else 0.0
