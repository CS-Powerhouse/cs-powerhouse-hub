"""Tests for drift.py -- docs that have stopped describing reality."""

import os
import tempfile
import time
import unittest
from pathlib import Path

from hub.scan import drift


class DriftDetectorTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.addCleanup(self._temp.cleanup)

    def write(self, text, age_days=0):
        document = self.root / "MISSION.md"
        document.write_text(text, encoding="utf-8")
        if age_days:
            stamp = time.time() - age_days * 86400
            os.utime(document, (stamp, stamp))
        return drift.DriftDetector().detect(self.root, {"MISSION": "MISSION.md"}) or []

    def test_reports_a_link_with_nothing_behind_it(self):
        found = self.write("[the script](scripts/gone.py)")
        self.assertEqual([f["kind"] for f in found], ["broken-link"])
        self.assertEqual(found[0]["detail"], "scripts/gone.py")

    def test_accepts_a_link_that_resolves(self):
        (self.root / "sub").mkdir()
        (self.root / "sub" / "there.md").write_text("ok", encoding="utf-8")
        self.assertEqual(self.write("[there](sub/there.md)"), [])

    def test_a_site_route_is_a_page_not_a_missing_file(self):
        """Every site's DESIGN_SYSTEM.md links /design-system, its live page."""
        (self.root / "src" / "pages" / "design-system").mkdir(parents=True)
        self.assertEqual(self.write("[live](/design-system)"), [])

    def test_a_site_route_with_no_page_is_still_broken(self):
        (self.root / "src" / "pages").mkdir(parents=True)
        found = self.write("[live](/nowhere)")
        self.assertEqual([f["detail"] for f in found], ["/nowhere"])

    def test_ignores_links_that_are_not_this_project_s_files(self):
        """A URL, an anchor and a mail link are not claims about this repo."""
        text = "[a](https://x.test/y.py) [b](#section) [c](mailto:a@b.c)"
        self.assertEqual(self.write(text), [])

    def test_a_backticked_path_is_prose_not_a_claim(self):
        """Docs name files in other repos constantly -- "its `app/main.py`".

        An earlier version flagged these and produced twenty findings across
        seven projects, every one of them a false positive.
        """
        text = "another-app has `app/services/wordpress/staging.py` for this."
        self.assertEqual(self.write(text), [])

    def test_a_promise_is_only_drift_once_it_has_aged(self):
        fresh = self.write("The panel is not yet built.", age_days=1)
        self.assertEqual(fresh, [])
        aged = self.write("The panel is not yet built.", age_days=90)
        self.assertEqual([f["kind"] for f in aged], ["aged-promise"])

    def test_status_words_in_an_interfaces_block_are_not_promises(self):
        """A status value is a declaration, not a claim that has gone stale."""
        text = "status: planned" + chr(10) + "status: designed-unused"
        self.assertEqual(self.write(text, age_days=365), [])


class DriftReportTests(unittest.TestCase):
    def test_hidden_and_archived_projects_are_left_out(self):
        projects = [
            {"id": "a", "name": "a", "drift": [{"kind": "broken-link"}]},
            {"id": "b", "name": "b", "drift": [{"kind": "broken-link"}], "archived": True},
            {"id": "c", "name": "c", "drift": [{"kind": "broken-link"}]},
        ]
        report = drift.drift_report(projects, hidden={"c"})
        self.assertEqual([row["id"] for row in report["rows"]], ["a"])
        self.assertEqual(report["total"], 1)

    def test_a_project_with_nothing_wrong_does_not_appear(self):
        report = drift.drift_report([{"id": "a", "name": "a", "drift": None}])
        self.assertEqual(report["rows"], [])
        self.assertEqual(report["total"], 0)

    def test_worst_first(self):
        projects = [
            {"id": "a", "name": "a", "drift": [{"kind": "x"}]},
            {"id": "b", "name": "b", "drift": [{"kind": "x"}, {"kind": "y"}]},
        ]
        self.assertEqual([r["id"] for r in drift.drift_report(projects)["rows"]], ["b", "a"])



class LinkCaseTests(unittest.TestCase):
    """A link must match a file's case as written: GitHub matches case, Windows does not."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "docs").mkdir()
        (self.root / "docs" / "MISSION.md").write_text("x", encoding="utf-8")

    def test_the_exact_case_exists(self):
        self.assertTrue(drift.DriftDetector._exists_as_written(self.root, "docs/MISSION.md"))
        self.assertTrue(drift.DriftDetector._exists_as_written(self.root / "docs", "../docs/MISSION.md"))

    def test_another_case_does_not(self):
        self.assertFalse(drift.DriftDetector._exists_as_written(self.root, "docs/mission.md"))
        self.assertFalse(drift.DriftDetector._exists_as_written(self.root, "Docs/MISSION.md"))


if __name__ == "__main__":
    unittest.main()
