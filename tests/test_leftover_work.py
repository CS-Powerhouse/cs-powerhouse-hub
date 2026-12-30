"""Merged branches, forgotten stashes and folder links, in real repositories, as the page is told of them."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from live_hub import LiveHub, git, make_repository

DAY_SECONDS = 24 * 3600


def days_ago(days: int) -> mock._patch_dict:
    """Git commands inside this are dated `days` ago."""
    stamp = f"{int(time.time()) - days * DAY_SECONDS} +0000"
    return mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})


class ScanCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.work = self.base / "work"

    def scan(self) -> dict:
        hub = LiveHub(self.base / "data")
        self.addCleanup(hub.close)
        return hub.expect("/api/roots/add", {"path": str(self.work)})


class LeftoverWorkTests(ScanCase):
    def setUp(self) -> None:
        super().setUp()
        with days_ago(60):
            self.shop = make_repository(self.work / "shop", {"till.txt": "till"})

    def commit_on(self, branch: str, days: int) -> None:
        with days_ago(days):
            git(self.shop, "checkout", "-q", "-b", branch, "main")
            git(self.shop, "commit", "-q", "--allow-empty", "-m", branch)
            git(self.shop, "checkout", "-q", "main")

    def stash(self, days: int) -> None:
        (self.shop / "till.txt").write_text(f"half done, {days} days ago", encoding="utf-8")
        with days_ago(days):
            git(self.shop, "stash", "push", "-q", "-m", f"from {days} days ago")

    def details(self, *about: str) -> list[str]:
        """The shop's hygiene findings that speak of `about`."""
        return [finding["detail"] for row in self.scan()["hygiene"]["rows"] for finding in row["findings"]
                if any(word in finding["detail"] for word in about)]

    def test_a_merged_branch_nobody_deleted_is_named_and_unmerged_new_or_open_ones_are_not(self) -> None:
        # Given one branch merged long ago, one never merged, one merged this week and one open in a second folder
        for branch, days in (("old-receipts", 40), ("half-idea", 40), ("this-week", 2), ("open-elsewhere", 40)):
            self.commit_on(branch, days)
        for branch in ("old-receipts", "this-week", "open-elsewhere"):
            git(self.shop, "merge", "-q", "--no-ff", "-m", f"merge {branch}", branch)
        git(self.shop, "worktree", "add", "-q", str(self.base / "second"), "open-elsewhere")
        # When the folder is scanned, then only the first is named
        [detail] = self.details("merged")
        self.assertIn("old-receipts", detail)
        for other in ("half-idea", "this-week", "open-elsewhere"):
            self.assertNotIn(other, detail)

    def test_a_stash_older_than_two_weeks_is_named_with_its_age_and_a_new_one_is_not(self) -> None:
        self.stash(days=30)
        self.stash(days=1)
        [detail] = self.details("stash")
        self.assertRegex(detail, r"^1 stash\b.*\b30 days")

    def test_a_repository_with_neither_has_no_such_finding(self) -> None:
        self.assertEqual(self.details("merged", "stash"), [])


@unittest.skipUnless(sys.platform == "win32", "a junction is a Windows folder link")
class FolderLinkTests(ScanCase):
    def test_a_linked_folder_neither_repeats_a_repository_nor_brings_in_one_from_outside(self) -> None:
        # Given a link to a repository already here, and one to a folder outside the scan folder
        make_repository(self.work / "shop", {"till.txt": "till"})
        make_repository(self.base / "outside" / "private", {"diary.txt": "mine"})
        links = {self.work / "again": self.work / "shop", self.work / "elsewhere": self.base / "outside"}
        for link, target in links.items():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],  # noqa: S603, S607 - this test's folders
                           check=True, capture_output=True)
        # When the folder is scanned, then only its own repository is listed, once
        self.assertEqual([project["name"] for project in self.scan()["projects"]], ["shop"])


if __name__ == "__main__":
    unittest.main()
