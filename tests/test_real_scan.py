"""Scanning real repositories, and what the page is then told about each, through the app's own API.

The work folder is made once for the class, with real git: a repository with work that is not
committed, not pushed and not pulled; one left on a detached HEAD a month ago; and two that disagree
about a package and want one port. Expected values are what was done to each repository here.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from live_hub import LiveHub, git, make_repository

OVER_A_MONTH_SECONDS = 40 * 24 * 3600
REPORT = """<testsuite name="unit" tests="3" time="2.5">
  <testcase classname="till" name="adds up" time="0.5"/>
  <testcase classname="till" name="gives change" time="2.0"><failure message="5 is not 4"/></testcase>
  <testcase classname="till" name="prints" time="0"><skipped/></testcase>
</testsuite>"""


def service_file(name: str, port: int) -> str:
    entry = {"name": name, "runtimeExecutable": "node", "runtimeArgs": [f"{name}.js"], "port": port}
    return json.dumps({"version": "0.0.1", "configurations": [entry]})


class WorkFolder:
    """The customer's folder of repositories."""

    def __init__(self, base: Path) -> None:
        self.path = base / "work"
        self.shared = base / "shared"
        self.site = self.path / "clients" / "bakery-site"
        self.old = self.path / "old-tool"
        self._diverged_site()
        self._abandoned_tool()
        make_repository(self.path / "till", {
            "requirements.txt": "requests==2.31.0\n", ".claude/launch.json": service_file("till", 4100)})
        make_repository(self.path / "stock", {
            "requirements.txt": "requests==2.32.0\n", ".claude/launch.json": service_file("stock", 4100)})
        # Deeper than the scan promises to look, and inside a folder of installed packages
        make_repository(self.path / "clients" / "archive" / "too-deep", {"a.txt": "a"})
        make_repository(self.path / "node_modules" / "somebody-elses", {"a.txt": "a"})

    def _diverged_site(self) -> None:
        """Two commits its remote lacks, one it lacks, and two files not committed."""
        make_repository(self.shared, {"README.md": "# Bakery\n\nSee [the plan](docs/plan.md).\n"})
        self.site.parent.mkdir(parents=True)
        git(self.site.parent, "clone", "-q", str(self.shared), self.site.name)
        git(self.shared, "commit", "-q", "--allow-empty", "-m", "theirs")
        for message in ("ours one", "ours two"):
            git(self.site, "commit", "-q", "--allow-empty", "-m", message)
        git(self.site, "fetch", "-q")
        (self.site / "README.md").write_text("# Bakery, open late\n\nSee [the plan](docs/plan.md).\n", encoding="utf-8")
        (self.site / "new.txt").write_text("new", encoding="utf-8")

    def _abandoned_tool(self) -> None:
        """Left on a detached HEAD over a month ago, with a guide that was true then."""
        then = time.time() - OVER_A_MONTH_SECONDS
        stamp = f"{int(then)} +0000"
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}):
            make_repository(self.old, {
                "guide.md": "# Guide\n\nThe export is not built yet. See `NOTES.md`, \"Printing\".\n",
                "NOTES.md": "# Notes\n\n## Saving\n\nPress save.\n"})
            git(self.old, "checkout", "-q", "--detach")
        for path in [self.old, *self.old.rglob("*")]:
            os.utime(path, (then, then))

    def contents(self) -> dict[str, str]:
        """Every file under the folder, git's own included, with what it holds."""
        return {str(path.relative_to(self.path)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in self.path.rglob("*") if path.is_file()}


class RealScanTests(unittest.TestCase):
    hub: LiveHub
    work: WorkFolder

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        cls.work = WorkFolder(base)
        cls.data = base / "data"
        cls.before = cls.work.contents()
        cls.hub = LiveHub(cls.data)
        cls.addClassCleanup(cls.hub.close)
        cls.first = cls.hub.expect("/api/roots/add", {"path": str(cls.work.path)})
        cls.after = cls.work.contents()

    def project(self, name: str) -> dict:
        [found] = [project for project in self.first["projects"] if project["name"] == name]
        return found

    def drift(self, name: str) -> list[tuple[str, str]]:
        [row] = [row for row in self.first["drift"]["rows"] if row["name"] == name]
        return [(finding["doc_path"], finding["detail"]) for finding in row["findings"]]

    def test_repositories_two_folders_down_are_found_and_deeper_or_installed_ones_are_not(self) -> None:
        self.assertEqual([project["name"] for project in self.first["projects"]],
                         ["bakery-site", "old-tool", "stock", "till"])

    def test_a_row_says_its_branch_its_uncommitted_files_and_how_far_it_is_from_its_remote(self) -> None:
        site = self.project("bakery-site")["git"]
        self.assertEqual({key: site[key] for key in ("branch", "dirty", "ahead", "behind")},
                         {"branch": "main", "dirty": 2, "ahead": 2, "behind": 1})
        till = self.project("till")["git"]
        self.assertEqual((till["branch"], till["dirty"], till["remote"]), ("main", 0, None))

    def test_scanning_writes_nothing_in_the_repositories(self) -> None:
        self.assertEqual(self.after, self.before)

    def test_a_month_on_a_detached_head_is_a_hygiene_finding(self) -> None:
        [row] = [row for row in self.first["hygiene"]["rows"] if row["name"] == "old-tool"]
        self.assertTrue(any("detached HEAD" in finding["detail"] for finding in row["findings"]), row["findings"])

    def test_a_document_linking_to_a_missing_file_is_named_with_the_link(self) -> None:
        self.assertEqual(self.drift("bakery-site"), [("README.md", "docs/plan.md")])
        self.assertEqual({row["name"] for row in self.first["drift"]["rows"]}, {"bakery-site", "old-tool"})

    def test_a_section_another_document_lost_and_a_promise_over_a_month_old_are_named(self) -> None:
        self.assertCountEqual(self.drift("old-tool"), [
            ("guide.md", "not built yet"), ("guide.md", 'NOTES.md, "Printing" (line 3)')])

    def test_two_repositories_pinning_one_package_differently_are_named_together(self) -> None:
        [row] = self.first["package_drift"]["rows"]
        self.assertEqual((row["name"], [(pin["project"], pin["spec"]) for pin in row["pins"]]),
                         ("requests", [("stock", "==2.32.0"), ("till", "==2.31.0")]))

    def test_two_services_wanting_one_port_are_named_together(self) -> None:
        [row] = self.first["contested_ports"]["rows"]
        self.assertEqual((row["port"], [claim["project"] for claim in row["claims"]]), (4100, ["stock", "till"]))

    def test_a_test_report_left_in_the_data_folder_shows_what_failed(self) -> None:
        # Given till's own test run writes its report where the README says
        report = self.data / "test-results" / "till" / "unit.xml"
        report.parent.mkdir(parents=True)
        report.write_text(REPORT, encoding="utf-8")
        # When the page refreshes, then the failure is named and nothing else counts as one
        results = self.hub.expect("/api/state")["test_results"]
        [suite] = results["suites"]
        self.assertEqual((suite["project"], suite["suite"], suite["tests"], suite["failed"], suite["skipped"]),
                         ("till", "unit", 3, 1, 1))
        self.assertIn("gives change", json.dumps(suite["failures"]))
        self.assertEqual(results["failing"], 1)


class ChangesBetweenScansTests(unittest.TestCase):
    def test_what_was_committed_added_and_removed_since_the_last_scan_is_listed(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            base = Path(folder).resolve()
            work = base / "work"
            busy = make_repository(work / "busy", {"a.txt": "a"})
            make_repository(work / "quiet", {"a.txt": "a"})
            leaving = make_repository(work / "leaving", {"a.txt": "a"})
            hub = LiveHub(base / "data")
            self.addCleanup(hub.close)
            hub.expect("/api/roots/add", {"path": str(work)})
            # When one gets a commit, one arrives and one is moved away, and the person scans again
            git(busy, "commit", "-q", "--allow-empty", "-m", "second")
            make_repository(work / "arriving", {"a.txt": "a"})
            leaving.rename(base / "elsewhere")
            changes = hub.expect("/api/scan", {})["changes"]
            # Then each is listed once and the quiet one is not
            self.assertEqual((changes["added"], changes["removed"]), (["arriving"], ["leaving"]))
            [updated] = changes["updated"]
            self.assertEqual(updated["name"], "busy")
            self.assertIn(git(busy, "rev-parse", "HEAD")[:7], json.dumps(updated))


class RemovingAFolderTests(unittest.TestCase):
    def test_its_repositories_leave_the_page_and_nothing_on_disk_is_touched(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            base = Path(folder).resolve()
            kept = make_repository(base / "work" / "kept", {"a.txt": "a"}).parent
            dropped = make_repository(base / "old" / "dropped", {"b.txt": "b"}).parent
            hub = LiveHub(base / "data")
            self.addCleanup(hub.close)
            for each in (kept, dropped):
                hub.expect("/api/roots/add", {"path": str(each)})
            self.assertEqual({row["name"] for row in hub.expect("/api/state")["projects"]}, {"kept", "dropped"})
            # When the person removes one folder from the list
            hub.expect("/api/roots/remove", {"path": str(dropped)})
            # Then only its repository is gone from the page, and its files are still there
            self.assertEqual([row["name"] for row in hub.expect("/api/state")["projects"]], ["kept"])
            self.assertEqual((dropped / "dropped" / "b.txt").read_text(encoding="utf-8"), "b")


class LostSectionTests(unittest.TestCase):
    def test_a_link_to_a_section_or_file_that_is_gone_is_named_however_the_file_is_called(self) -> None:
        # Given a guide whose ordinary Markdown links point at a section, and at a file, that are not there
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            base = Path(folder).resolve()
            make_repository(base / "work" / "shop", {
                "guide.md": "[printing](notes.md#printing) and [saving](notes.md#saving), or [prices](gone.md#prices)\n",
                "notes.md": "# Notes\n\n## Saving\n\nPress save.\n"})
            hub = LiveHub(base / "data")
            self.addCleanup(hub.close)
            # When the folder is scanned, then both are named and the good link is not
            [row] = hub.expect("/api/roots/add", {"path": str(base / "work")})["drift"]["rows"]
            named = " ".join(finding["detail"] for finding in row["findings"]).lower()
            self.assertRegex(named, r"notes\.md\W+printing")
            self.assertIn("gone.md", named)
            self.assertNotIn("saving", named)


if __name__ == "__main__":
    unittest.main()
