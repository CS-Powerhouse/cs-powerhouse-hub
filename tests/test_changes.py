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

    def test_a_commit_a_branch_switch_and_unsaved_work_are_each_named(self) -> None:
        # given a repository that was clean on main
        before = snapshot(git={"hash": "aaa1111", "branch": "main", "dirty": 0}, modified_at=1.0)
        # when it has a new commit on another branch and two files being worked on
        after = snapshot(git={"hash": "bbb2222", "branch": "search", "dirty": 2}, modified_at=2.0)
        # then each move is said once, and "files touched" adds nothing to them
        self.assertEqual(ChangeSet.between(before, after)["updated"][0]["reasons"],
                         ["new commit bbb2222", "branch -> search", "working tree 0 -> 2 changed files"])

    def test_a_status_git_could_not_give_is_not_reported_as_a_change(self) -> None:
        known = snapshot(git={"hash": "aaa1111", "branch": "main", "dirty": 3})
        unknown = snapshot(git={"hash": "aaa1111", "branch": "main", "dirty": None})
        for before, after in ((known, unknown), (unknown, known)):
            self.assertEqual(ChangeSet.between(before, after)["updated"], [])

    def test_the_first_scan_ever_has_nothing_to_compare_with(self) -> None:
        changes = ChangeSet.between(None, None)
        self.assertEqual((changes["added"], changes["removed"], changes["updated"]), ([], [], []))


if __name__ == "__main__":
    unittest.main()
