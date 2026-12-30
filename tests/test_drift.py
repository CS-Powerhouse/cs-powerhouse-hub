"""Tests for drift.py -- docs that have stopped describing reality."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from live_hub import git, make_repository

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

    def test_a_case_described_or_words_quoted_are_not_promises(self):
        """Each is a shape a real doc held for months, saying nothing about its own project."""
        for text in ("If a block needs a name that does not exist yet, add it.",
                     "A plugin whose repo does not exist yet takes `-Create`.",
                     "Several messages report that\n   something is not built yet.",
                     '"Coming soon" wording stays off every page.',
                     "A single \u201ccoming soon\u201d page."):
            with self.subTest(text=text):
                self.assertEqual(self.write(text, age_days=90), [])

    def test_a_case_described_does_not_hide_a_promise_beside_it(self):
        found = self.write("Add a name that does not exist yet.\n\nThe panel is not built yet.", age_days=90)
        self.assertEqual([f["detail"] for f in found], ["not built yet"])

    def test_status_words_in_an_interfaces_block_are_not_promises(self):
        """A status value is a declaration, not a claim that has gone stale."""
        text = "status: planned" + chr(10) + "status: designed-unused"
        self.assertEqual(self.write(text, age_days=365), [])


class PromiseAgeFromHistoryTests(unittest.TestCase):
    """A clone or a checkout dates every file now, so the age of a claim comes from git."""

    OLD = "# Plan\n\nThe panel is not yet built.\n"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "repo"

    def committed_long_ago(self, text):
        stamp = f"{int(time.time() - 90 * 86400)} +0000"
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}):
            make_repository(self.root, {"MISSION.md": text})

    def promises(self):
        found = drift.DriftDetector().detect(self.root, {"MISSION": "MISSION.md"}) or []
        return [(finding["detail"], finding["why"]) for finding in found]

    def test_a_fresh_copy_does_not_start_the_month_again(self):
        self.committed_long_ago(self.OLD)
        copy = self.root.parent / "copy"
        git(self.root.parent, "clone", "-q", str(self.root), copy.name)
        self.root = copy
        self.assertEqual(self.promises(), [("not yet built", "still says this after 90 days")])

    def test_a_claim_written_today_in_an_old_file_is_not_aged(self):
        self.committed_long_ago("# Plan\n")
        document = self.root / "MISSION.md"
        document.write_text(self.OLD, encoding="utf-8")
        long_ago = time.time() - 90 * 86400
        os.utime(document, (long_ago, long_ago))
        self.assertEqual(self.promises(), [])

    def test_a_newer_claim_higher_up_does_not_hide_the_old_one(self):
        self.committed_long_ago(self.OLD)
        (self.root / "MISSION.md").write_text("Export: coming soon.\n" + self.OLD, encoding="utf-8")
        self.assertEqual(self.promises(), [("not yet built", "still says this after 90 days")])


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
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "MISSION.md").write_text("x", encoding="utf-8")

    def test_the_exact_case_exists(self):
        self.assertTrue(drift.DriftDetector._exists_as_written(self.root, "docs/MISSION.md"))
        self.assertTrue(drift.DriftDetector._exists_as_written(self.root / "docs", "../docs/MISSION.md"))

    def test_another_case_does_not(self):
        self.assertFalse(drift.DriftDetector._exists_as_written(self.root, "docs/mission.md"))
        self.assertFalse(drift.DriftDetector._exists_as_written(self.root, "Docs/MISSION.md"))


class LinkFragmentTests(unittest.TestCase):
    """A Markdown link to `file#section` is judged against the headings GitHub would offer."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "notes.md").write_text("## Saving\n## Saving\n## Print, then fold\n", encoding="utf-8")
        self.detector = drift.DriftDetector()

    def found(self, text):
        (self.root / "guide.md").write_text(text, encoding="utf-8")
        found = self.detector.detect(self.root, {"guide": "guide.md"}) or []
        return [(finding["kind"], finding["detail"]) for finding in found]

    def test_a_section_the_file_does_not_have_is_named_with_its_line(self):
        self.assertEqual(self.found("One.\n\n[p](notes.md#printing)\n"),
                         [("moved-section", "notes.md#printing (line 3)")])

    def test_every_way_of_writing_a_good_link_is_accepted(self):
        self.assertEqual(self.found(
            "[a](notes.md#saving) [b](notes.md#saving-1) [c](notes.md#print-then-fold) "
            "[d](notes.md#Saving) [e](notes.md?plain=1#L3) [f](notes.md#)"), [])

    def test_a_missing_file_is_named_once_whatever_section_is_asked_for(self):
        self.assertEqual(self.found("[a](gone.md#prices) [b](gone.md) [c](gone.md#tax)"),
                         [("broken-link", "gone.md")])

    def test_an_example_inside_code_is_not_a_link_to_check(self):
        self.assertEqual(self.found("`[a](notes.md#part)`\n\n```\n[b](gone.md#part)\n```\n"), [])

    def test_a_heading_put_back_clears_the_finding_without_a_restart(self):
        self.assertEqual(len(self.found("[p](notes.md#printing)")), 1)
        (self.root / "notes.md").write_text("## Printing\n", encoding="utf-8")
        self.assertEqual(self.found("[p](notes.md#printing)"), [])


if __name__ == "__main__":
    unittest.main()
