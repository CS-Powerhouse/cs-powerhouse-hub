"""Tests for sectionrefs.py -- pointers to a section a file no longer has."""

import tempfile
import unittest
from pathlib import Path

from hub.scan import drift
from hub.scan.sectionrefs import HeadingAnchors, SectionPointerCheck

TARGET = """# Practices

## Script placement

Scripts go in scripts/.

## Launching processes

Moved whole to WINDOWS.md.

**Doc-only commits may bypass a failing hook.** Text about the rule.
"""


class SectionPointerCheckTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.standards = self.root / "standards"
        self.standards.mkdir()
        (self.standards / "PRACTICES.md").write_text(TARGET, encoding="utf-8")
        self.check = SectionPointerCheck((self.standards,))

    def broken(self, text):
        document = self.root / "project" / "AGENTS.md"
        document.parent.mkdir(exist_ok=True)
        return [(p.target, p.section) for p in self.check.broken(document, text)]

    def test_reports_a_quoted_section_the_file_does_not_have(self):
        self.assertEqual(self.broken('(`PRACTICES.md`, "Issue tracking for large work")'),
                         [("PRACTICES.md", "Issue tracking for large work")])

    def test_reports_a_backticked_heading_the_file_does_not_have(self):
        self.assertEqual(self.broken("see `## Doc health check` in PRACTICES.md"),
                         [("PRACTICES.md", "Doc health check")])
        self.assertEqual(self.broken("PRACTICES.md's `## Session retros`"),
                         [("PRACTICES.md", "Session retros")])

    def test_a_path_before_the_file_name_is_kept(self):
        """`gcp/README.md` is the one under gcp/, not the README beside the doc."""
        (self.root / "project" / "gcp").mkdir(parents=True)
        (self.root / "project" / "README.md").write_text("# Root\n", encoding="utf-8")
        (self.root / "project" / "gcp" / "README.md").write_text(
            "# gcp\n\n## Why not Terraform\n", encoding="utf-8")
        self.assertEqual(self.broken("see `gcp/README.md`'s \"Why not Terraform\""), [])

    def test_an_em_dash_and_a_double_hyphen_name_the_same_heading(self):
        (self.standards / "PRACTICES.md").write_text(
            TARGET + "\n## Versioning — why not yet\n", encoding="utf-8")
        self.assertEqual(self.broken('PRACTICES.md, "Versioning -- why not yet"'), [])

    def test_accepts_a_heading_that_is_there_in_any_case(self):
        self.assertEqual(self.broken('(PRACTICES.md, "script placement")'), [])

    def test_a_moved_to_stub_still_counts_as_the_section(self):
        """The stub costs one hop, which is what it is there for."""
        self.assertEqual(self.broken('PRACTICES.md, "Launching processes"'), [])

    def test_accepts_a_bold_lead_or_a_quoted_sentence(self):
        self.assertEqual(self.broken('PRACTICES.md, "Doc-only commits"'), [])
        self.assertEqual(self.broken('PRACTICES.md: "Scripts go in scripts/"'), [])

    def test_a_heading_pointer_must_match_a_heading_not_body_text(self):
        self.assertEqual(self.broken("`## Scripts go in scripts/` in PRACTICES.md"),
                         [("PRACTICES.md", "Scripts go in scripts/")])

    def test_a_heading_does_not_pair_with_a_later_file_in_the_sentence(self):
        """The heading belongs to the file named before it, not the one after."""
        self.assertEqual(self.broken(
            "the threshold its own `## Missing` rule sets; `PRACTICES.md` holds"), [])

    def test_skips_a_target_it_cannot_find(self):
        self.assertEqual(self.broken('NOWHERE.md, "Anything at all"'), [])

    def test_the_pointing_document_s_own_folder_wins(self):
        (self.root / "project").mkdir(exist_ok=True)
        (self.root / "project" / "PRACTICES.md").write_text("## Local only\n", encoding="utf-8")
        self.assertEqual(self.broken('PRACTICES.md, "Local only"'), [])

    def test_prose_mentioning_a_file_is_not_a_pointer(self):
        self.assertEqual(self.broken("PRACTICES.md is long and worth reading."), [])


class DriftReportsMovedSectionsTests(unittest.TestCase):
    def test_drift_detector_reports_the_pointer_as_moved_section(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "PRACTICES.md").write_text(TARGET, encoding="utf-8")
            (root / "MISSION.md").write_text('See PRACTICES.md, "Gone section".', encoding="utf-8")
            found = drift.DriftDetector().detect(root, {"MISSION": "MISSION.md"}) or []
        self.assertEqual([f["kind"] for f in found], ["moved-section"])
        self.assertIn("Gone section", found[0]["detail"])


class HeadingAnchorTests(unittest.TestCase):
    """The anchors must be GitHub's own, or a good link is reported as lost."""

    def anchors(self, text: str) -> set[str]:
        return HeadingAnchors(text).all()

    def test_punctuation_goes_and_each_space_is_a_hyphen(self):
        found = self.anchors("## What's new? (v1.2, beta)\n## Read & write -- both\n## Über_uns\n")
        self.assertLessEqual({"whats-new-v12-beta", "read--write----both", "über_uns"}, found)

    def test_a_repeated_heading_is_numbered(self):
        found = self.anchors("## Setup\n## Setup\n## Setup 1\n")
        self.assertEqual(found, {"setup", "setup-1", "setup-1-1"})

    def test_markup_is_dropped_and_code_is_kept(self):
        found = self.anchors("## The [plan](p.md) is **here** ##\n## `__init__` and _more_\n")
        self.assertEqual(found, {"the-plan-is-here", "__init__-and-more"})

    def test_underlined_and_html_anchors_count(self):
        found = self.anchors('Printing\n--------\n\n<a name="Old-Name"></a>\n')
        self.assertEqual(found, {"printing", "old-name"})

    def test_a_heading_inside_code_is_not_one(self):
        self.assertEqual(self.anchors("```\n## Not a heading\n```\n"), set())


if __name__ == "__main__":
    unittest.main()
