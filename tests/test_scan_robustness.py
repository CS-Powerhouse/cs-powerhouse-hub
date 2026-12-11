"""A malformed file in one repository costs that repository's row, never the whole scan.

A stranger's scan folder holds repositories this app has never seen. Before 11/29/2026 a
launch manifest whose `env` was a list, or a `pyproject.toml` whose `project` was a
string, raised out of the scan; the folder was already saved, so every later scan
failed the same way until the person found and removed it.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from hub.checks.pins import PinReader
from hub.checks.testresults import TestResults
from hub.scan.hygiene import HygieneDetector
from hub.scan.inventory import Inventory
from hub.services.manifest import LaunchManifest, ServiceDeclaration
from tests.test_scan import FakeGit, make_repo


class ManifestShapeTests(unittest.TestCase):
    def test_an_entry_with_env_that_is_not_an_object_is_skipped(self) -> None:
        # Given an env written as a list, when it is read, then the entry is not a service
        self.assertIsNone(ServiceDeclaration.from_entry({"name": "web", "runtimeExecutable": "node", "env": ["A=1"]}))

    def test_runtime_args_written_as_one_string_are_refused_not_split_into_letters(self) -> None:
        declaration = ServiceDeclaration.from_entry({"name": "web", "runtimeExecutable": "npm", "runtimeArgs": "run dev"})
        self.assertIsNone(declaration)

    def test_a_port_given_as_true_is_no_port(self) -> None:
        declaration = ServiceDeclaration.from_entry({"name": "web", "runtimeExecutable": "node", "port": True})
        self.assertIsNotNone(declaration)
        self.assertIsNone(declaration.port)


class PinShapeTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)

    def test_a_pyproject_whose_project_is_a_string_has_no_pins(self) -> None:
        (self.repo / "pyproject.toml").write_text('project = "x"\n', encoding="utf-8")
        self.assertEqual(PinReader().read(self.repo), [])

    def test_a_pyproject_dependency_that_is_not_text_is_skipped(self) -> None:
        (self.repo / "pyproject.toml").write_text('[project]\ndependencies = [1, "requests==2.0"]\n', encoding="utf-8")
        self.assertEqual([pin["name"] for pin in PinReader().read(self.repo)], ["requests"])

    def test_a_package_json_that_is_a_list_has_no_pins(self) -> None:
        (self.repo / "package.json").write_text("[]", encoding="utf-8")
        self.assertEqual(PinReader().read(self.repo), [])

    def test_a_package_json_section_that_is_a_string_is_skipped(self) -> None:
        (self.repo / "package.json").write_text(json.dumps({"dependencies": "x", "devDependencies": {"vite": "^5"}}),
                                                encoding="utf-8")
        self.assertEqual([pin["name"] for pin in PinReader().read(self.repo)], ["vite"])


class BrokenManifest(LaunchManifest):
    """A manifest reader that fails the way an unforeseen file would."""

    def declarations(self, repository: Path) -> list:
        if repository.name == "broken":
            raise TypeError("unforeseen shape")
        return super().declarations(repository)


class InventoryIsolationTests(unittest.TestCase):
    def test_one_repository_that_cannot_be_read_is_reported_and_the_rest_are_scanned(self) -> None:
        # Given two repositories, one whose files break a reader
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            make_repo(root / "broken")
            make_repo(root / "fine")
            # When the folder is scanned
            snapshot = Inventory(FakeGit(), BrokenManifest(), HygieneDetector()).scan([root])
        # Then both are listed, and the broken one says why
        rows = {project["name"]: project for project in snapshot["projects"]}
        self.assertEqual(sorted(rows), ["broken", "fine"])
        self.assertIn("could not be read", rows["broken"]["scan_error"])
        self.assertIsNone(rows["fine"]["scan_error"])


class TestReportRaceTests(unittest.TestCase):
    def test_a_report_that_cannot_be_examined_is_an_error_row_not_a_crash(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            results = TestResults(Path(folder))
            report = results.folder / "app" / "unit.xml"
            report.parent.mkdir(parents=True)
            report.write_text("<testsuite/>", encoding="utf-8")
            # When the file goes away between listing and reading
            original = Path.stat
            def vanished(path: Path, *args, **kwargs):  # noqa: ANN202 - a stand-in for Path.stat
                if path == report:
                    raise FileNotFoundError(path)
                return original(path, *args, **kwargs)
            with mock.patch.object(Path, "stat", vanished):
                suites = results.report([])["suites"]
        self.assertEqual(len(suites), 1)
        self.assertIn("could not read", suites[0]["error"])


if __name__ == "__main__":
    unittest.main()
