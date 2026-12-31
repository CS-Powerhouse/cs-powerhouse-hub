"""Tests for the two limits on the document checks: what they cost, and where they may look.

The failures these exist against: a 196 KB README of repeated `<!--` took the
section check 34 seconds, and a link written `/\\\\host\\share\\x` made the link
check contact that host to see whether the file was there.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from hub.scan.drift import _LINK, DriftDetector
from hub.scan.sectionrefs import HeadingAnchors, SectionPointerCheck, without_code

SIZE = 200_000
#: Each case takes a fraction of a second; the patterns they replaced took from 8 seconds to minutes.
ALLOWED_SECONDS = 6


def filled(unit: str) -> str:
    return unit * (SIZE // len(unit))


class NoGit:
    def output(self, *args, **kwargs):
        return None


class MatchingTimeTest(unittest.TestCase):

    def test_text_built_to_make_a_pattern_retry_is_read_in_one_pass(self):
        # given documents of openers that nothing closes
        cases = {
            "comments": filled("<!--"), "brackets": filled("["), "empty links": filled("[]("),
            "images": filled("![]("), "paths": filled("a/"), "heading spaces": "# a" + " " * SIZE + "x",
            "spaces after a name": "PRACTICES.md" + " " * SIZE, "underscores": "# " + filled("_a "),
            "backticks": filled("` `` "),
        }
        for name, text in cases.items():
            with self.subTest(name):
                started = time.perf_counter()
                # when every check reads them
                without_code(text)
                HeadingAnchors(text).all()
                SectionPointerCheck.pointers(text)
                list(_LINK.finditer(text))
                # then each finishes in time proportional to its size
                self.assertLess(time.perf_counter() - started, ALLOWED_SECONDS)

    def test_code_and_comments_are_still_blanked_in_place(self):
        # given each kind of text a reader sees as written, and the unclosed forms
        text = "a `b` <!-- c\nd --> e\n```\nf\n```\ng ``h ` i`` <!-- j\n```\nk"
        # then each is blanked, positions and lines kept, and an unclosed comment is left as text
        self.assertEqual(without_code(text),
                         "a     " + "      \n     " + " e\n   \n \n   \ng " + " " * 9 + " <!-- j\n   \n ")

    def test_a_project_out_of_time_says_what_was_not_read(self):
        # given two documents and a clock that runs out during the first
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "A.md").write_text("[gone](missing.md)", encoding="utf-8")
            (root / "B.md").write_text("[gone](other.md)", encoding="utf-8")
            ticks = iter([0.0, 1.0, 1.0])
            detector = DriftDetector(git=NoGit(), budget=10, clock=lambda: next(ticks, 100.0))
            # when the project is checked
            found = detector.detect(root, {"A": "A.md", "B": "B.md"})
        # then both are named as not read, never passed over as clean
        unread = [finding["doc"] for finding in found if finding["kind"] == "not-read"]
        self.assertEqual(unread, ["A", "B"])


class LinksStayHomeTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.root.mkdir()

    def detect(self, markdown: str) -> tuple[list[dict], list[str]]:
        (self.root / "README.md").write_text(markdown, encoding="utf-8")
        asked: list[str] = []

        def watch(real):
            def looked(path, *args, **kwargs):
                asked.append(os.fspath(path))
                return real(path, *args, **kwargs)
            return looked

        with mock.patch("os.listdir", watch(os.listdir)), mock.patch("os.stat", watch(os.stat)):
            found = DriftDetector(git=NoGit()).detect(self.root, {"README": "README.md"})
        return found or [], asked

    def test_a_link_naming_another_machine_is_never_looked_up(self):
        # given links that Windows reads as a path on another computer or drive
        for target in (r"/\\host\share\x", r"\\host\share\x", "%5C%5Chost%5Cshare%5Cx",
                       r"/\\host\x.md#part", "Z%3A/x", "%2F%2Fhost/share/x"):
            with self.subTest(target):
                # when the document is checked
                _, asked = self.detect(f"[a]({target})")
                # then nothing outside the repository was asked about
                self.assertEqual([path for path in asked if not path.startswith(str(self.root))], [])

    def test_a_link_above_the_repository_is_not_followed_or_reported(self):
        # given a link to a neighbor of the repository
        found, asked = self.detect("[a](../elsewhere/x.md)")
        # then it is left alone
        self.assertEqual(found, [])
        self.assertEqual([path for path in asked if "elsewhere" in path], [])

    def test_a_backslash_link_is_reported_without_being_opened(self):
        # given a link written with a backslash, which works for no reader online
        found, _ = self.detect(r"[a](docs\x.md)")
        # then it is a broken link
        self.assertEqual([finding["kind"] for finding in found], ["broken-link"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
