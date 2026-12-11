"""The cross-repository checks: which docs are read, pins that disagree, contested ports, test reports."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hub.checks.docs import MAX_DOCUMENTS, DocumentFinder
from hub.scan.gitinfo import GitReader
from hub.scan.hygiene import HygieneDetector
from hub.scan.inventory import Inventory
from hub.services.manifest import LaunchManifest
from hub.checks.freshness import last_checked
from hub.checks.pins import PinReader, package_drift
from hub.checks.ports import contested_ports
from hub.checks.testresults import TestResults

JUNIT = """<?xml version="1.0"?>
<testsuite tests="3">
  <testcase classname="app.tests" name="test_fast" time="0.01"/>
  <testcase classname="app.tests" name="test_slow" time="2.5"><failure message="boom"/></testcase>
  <testcase classname="app.tests" name="test_skip" time="0"><skipped/></testcase>
</testsuite>
"""


class FolderCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class DocumentFinderTests(FolderCase):
    def test_top_level_docs_and_docs_two_folders_deep_are_read(self) -> None:
        for name in ("README.md", "docs/MISSION.md", "docs/guide/start.md", "docs/a/b/too-deep.md", "app/notes.md"):
            self.write(name, "# x")
        self.assertEqual(sorted(DocumentFinder().doc_paths(self.root)),
                         ["README.md", "docs/MISSION.md", "docs/guide/start.md"])

    def test_a_dependency_folder_under_docs_is_not_read(self) -> None:
        self.write("docs/node_modules/pkg/README.md", "# x")
        self.assertEqual(DocumentFinder().doc_paths(self.root), {})

    def test_a_build_output_under_docs_is_not_read_either(self) -> None:
        # The scan and this check skip one list: __pycache__ was skipped by one of them only.
        self.write("docs/__pycache__/notes.md", "# x")
        self.assertEqual(DocumentFinder().doc_paths(self.root), {})

    def test_documents_past_the_limit_are_counted_and_said_not_read(self) -> None:
        for number in range(MAX_DOCUMENTS + 3):
            self.write(f"docs/note-{number:03}.md", "# x")
        documents = DocumentFinder().find(self.root)
        self.assertEqual((len(documents.paths), documents.unread), (MAX_DOCUMENTS, 3))
        [finding] = documents.unread_findings()
        self.assertEqual((finding["kind"], finding["doc"]), ("not-read", "3 more documents"))

    def test_a_scan_shows_the_unread_documents_as_a_drift_row(self) -> None:
        for number in range(MAX_DOCUMENTS + 1):
            self.write(f"repo/docs/note-{number:03}.md", "# x")
        (self.root / "repo" / ".git").mkdir()
        inventory = Inventory(GitReader(), LaunchManifest(), HygieneDetector())
        [project] = inventory.scan([self.root])["projects"]
        self.assertEqual([finding["kind"] for finding in project["drift"]], ["not-read"])

    def test_every_document_read_leaves_no_unread_finding(self) -> None:
        self.write("README.md", "# x")
        self.assertEqual(DocumentFinder().find(self.root).unread_findings(), [])


class PinTests(FolderCase):
    def project(self, name: str, files: dict[str, str]) -> dict:
        for relative, text in files.items():
            self.write(f"{name}/{relative}", text)
        return {"name": name, "pins": PinReader().read(self.root / name)}

    def test_python_pins_are_read_from_requirements_and_pyproject(self) -> None:
        project = self.project("a", {
            "requirements.txt": "# comment\nrequests==2.31.0  # why\n-r other.txt\nsturdykit @ git+https://x/y@v0.1.0\n",
            "pyproject.toml": '[project]\ndependencies = ["Flask>=3; python_version>\'3\'"]\n'})
        self.assertEqual({(pin["name"], pin["spec"]) for pin in project["pins"]},
                         {("requests", "==2.31.0"), ("sturdykit", "@git+https://x/y@v0.1.0"), ("Flask", ">=3")})

    def test_one_python_package_pinned_two_ways_is_a_failure(self) -> None:
        # Given two repositories pinning one package (spelled differently) at two versions
        drift = package_drift([self.project("a", {"requirements.txt": "Requests==2.31.0\n"}),
                               self.project("b", {"requirements.txt": "requests==2.32.0\n"})])
        # Then it is one failing row naming both pins
        self.assertEqual([(row["name"], row["severity"], len(row["pins"])) for row in drift["rows"]],
                         [("Requests", "failure", 2)])

    def test_javascript_specs_one_version_satisfies_are_not_drift(self) -> None:
        drift = package_drift([self.project("a", {"package.json": json.dumps({"dependencies": {"x": "0.8.4"}})}),
                               self.project("b", {"package.json": json.dumps({"devDependencies": {"x": "^0.8.4"}})})])
        self.assertEqual(drift["rows"], [])

    def test_javascript_specs_that_cannot_agree_are_a_notice(self) -> None:
        drift = package_drift([self.project("a", {"package.json": json.dumps({"dependencies": {"x": "^1.0.0"}})}),
                               self.project("b", {"package.json": json.dumps({"dependencies": {"x": "^2.0.0"}})})])
        self.assertEqual([row["severity"] for row in drift["rows"]], ["notice"])

    def test_two_pins_in_one_repository_are_not_drift_between_repositories(self) -> None:
        project = self.project("a", {"requirements.txt": "x==1\n", "requirements-dev.txt": "x==2\n"})
        self.assertEqual(package_drift([project])["rows"], [])

    def test_a_broken_manifest_is_skipped_not_fatal(self) -> None:
        self.assertEqual(self.project("a", {"package.json": "{nope", "pyproject.toml": "[[["})["pins"], [])


class ContestedPortTests(unittest.TestCase):
    def test_a_port_two_services_declare_is_contested(self) -> None:
        projects = [{"name": "a", "services": [{"name": "web", "port": 8000}, {"name": "api", "port": 8001}]},
                    {"name": "b", "services": [{"name": "site", "port": 8000}]}]
        self.assertEqual(contested_ports(projects)["rows"],
                         [{"port": 8000, "claims": [{"project": "a", "service": "web"},
                                                    {"project": "b", "service": "site"}]}])

    def test_a_service_with_no_port_contests_nothing(self) -> None:
        projects = [{"name": "a", "services": [{"name": "x", "port": None}, {"name": "y", "port": None}]}]
        self.assertEqual(contested_ports(projects)["total"], 0)


class TestResultsTests(FolderCase):
    def test_a_report_gives_failures_skips_and_the_slowest_test(self) -> None:
        self.write("test-results/app/unit.xml", JUNIT)
        suite = TestResults(self.root).report([{"id": "app", "name": "App"}])["suites"][0]
        self.assertEqual((suite["project"], suite["suite"], suite["tests"], suite["failed"], suite["skipped"]),
                         ("App", "unit", 3, 1, 1))
        self.assertEqual(suite["failures"], ["app.tests.test_slow"])
        self.assertEqual(suite["slowest"][0]["name"], "app.tests.test_slow")

    def test_an_unreadable_report_is_shown_as_failing_not_as_passing(self) -> None:
        self.write("test-results/app/unit.xml", "<testsuite")
        report = TestResults(self.root).report([])
        self.assertIsNotNone(report["suites"][0]["error"])
        self.assertEqual(report["failing"], 1)

    def test_no_reports_means_no_suites(self) -> None:
        self.assertEqual(TestResults(self.root).report([])["suites"], [])


class LastCheckedTests(unittest.TestCase):
    def test_each_source_says_when_it_was_last_read_and_never_is_none(self) -> None:
        state = {"generated_at": 30.0, "scanned_at": 20.0, "test_results": {"suites": []}}
        rows = {row["source"]: row["at"] for row in last_checked(state, {"o/r": {"checked_at": 10.0}, "x/y": {}})}
        self.assertEqual(rows, {"This machine": 30.0, "Scan": 20.0, "GitHub": 10.0, "Test reports": None})


if __name__ == "__main__":
    unittest.main()
