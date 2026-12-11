"""What changed between two scans, including a repository git could not give a modified time for."""

from __future__ import annotations

import unittest

from hub.scan.changes import ChangeSet


def snapshot(**project: object) -> dict:
    return {"projects": [{"id": "app", "name": "app", "path": "C:/code/app", "git": None, **project}]}


class ChangeSetTests(unittest.TestCase):
    def test_a_repository_with_no_modified_time_in_either_scan_is_not_a_change_and_does_not_break_the_page(self) -> None:
        # given a repository whose .git holds no index or HEAD to date it by, in two scans
        before, after = snapshot(modified_at=None), snapshot(modified_at=None)
        # when the scans are compared
        changes = ChangeSet.between(before, after)
        # then nothing is reported and nothing raises
        self.assertEqual(changes["updated"], [])

    def test_a_newer_modified_time_is_reported_as_files_touched(self) -> None:
        changes = ChangeSet.between(snapshot(modified_at=1.0), snapshot(modified_at=2.0))
        self.assertEqual([item["reasons"] for item in changes["updated"]], [["files touched"]])


if __name__ == "__main__":
    unittest.main()
