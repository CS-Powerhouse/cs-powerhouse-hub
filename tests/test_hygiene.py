"""Tests for hygiene.py -- repo state worth noticing, and the noise left out."""

import tempfile
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hub.scan import hygiene


def iso(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


class HygieneDetectorTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.addCleanup(self._temp.cleanup)

    def detect(self):
        return hygiene.HygieneDetector().detect(self.root) or []

    def script(self, relative):
        target = self.root / "scripts" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("echo hi", encoding="utf-8")

    def test_reports_a_scripts_directory_with_no_index(self):
        self.script("deploy/ship-it.ps1")
        found = self.detect()
        self.assertEqual([f["kind"] for f in found], ["scripts-unindexed"])
        self.assertIn("1 file", found[0]["detail"])

    def test_an_indexed_scripts_directory_is_clean(self):
        self.script("deploy/ship-it.ps1")
        (self.root / "scripts" / "README.md").write_text("| Script |", encoding="utf-8")
        self.assertEqual(self.detect(), [])

    def test_an_empty_scripts_directory_is_not_a_finding(self):
        (self.root / "scripts").mkdir()
        self.assertEqual(self.detect(), [])

    def test_a_project_with_no_scripts_directory_is_not_asked(self):
        self.assertIsNone(hygiene.HygieneDetector().detect(self.root))


class GitFindingTests(unittest.TestCase):
    """The noise gate is the whole design: working looks like a dirty tree."""

    def report(self, git=None, quiet_days=0, hygiene_findings=None, **extra):
        project = {
            "id": "p", "name": "proj", "group": "g", "path": "E:/proj",
            "modified_at": time.time() - quiet_days * 86400,
            "git": git,
            "hygiene": hygiene_findings,
        }
        project.update(extra)
        return hygiene.hygiene_report([project])

    def kinds(self, **kwargs):
        rows = self.report(**kwargs)["rows"]
        return [f["kind"] for row in rows for f in row["findings"]]

    GIT = {"branch": "main", "dirty": 0, "ahead": 0, "remote": "git@github:x/y.git",
           "has_upstream": True}

    def git(self, **overrides):
        record = dict(self.GIT)
        record.update(overrides)
        return record

    # ---- the gate ------------------------------------------------------

    def test_a_dirty_tree_in_an_active_project_is_not_a_finding(self):
        """Mid-session is what working looks like. Reporting it daily is how a
        panel stops being read by Friday."""
        self.assertEqual(self.kinds(git=self.git(dirty=9), quiet_days=1), [])

    def test_a_dirty_tree_in_a_project_nobody_has_touched_is(self):
        found = self.kinds(git=self.git(dirty=9), quiet_days=40)
        self.assertEqual(found, ["uncommitted"])

    def test_recent_unpushed_work_is_not_a_finding(self):
        record = self.git(ahead=13, oldest_ahead_at=iso(1))
        self.assertEqual(self.kinds(git=record, quiet_days=0), [])

    def test_unpushed_work_is_judged_on_its_own_age_not_the_project_s(self):
        """A repo committed to today can still carry something from last month,
        and that is the case worth surfacing."""
        record = self.git(ahead=2, oldest_ahead_at=iso(45))
        found = self.report(git=record, quiet_days=0)["rows"][0]["findings"]
        self.assertEqual([f["kind"] for f in found], ["unpushed"])
        # The age is reported, but not asserted to the day: "45 days ago"
        # truncates to 44 when the clock has moved a fraction of a second
        # between building the timestamp and reading it.
        self.assertRegex(found[0]["detail"], r"oldest 4[45] days old")
        self.assertIn("2 commits unpushed", found[0]["detail"])

    def test_a_feature_branch_in_an_active_project_is_not_a_finding(self):
        self.assertEqual(self.kinds(git=self.git(branch="feat/x"), quiet_days=2), [])

    def test_a_feature_branch_left_behind_is(self):
        self.assertEqual(self.kinds(git=self.git(branch="feat/x"), quiet_days=90), ["off-trunk"])

    def test_a_detached_head_is_named_as_such(self):
        found = self.report(git=self.git(branch="(detached)"), quiet_days=90)["rows"][0]
        self.assertIn("detached HEAD", found["findings"][0]["detail"])

    def test_a_file_edited_yesterday_keeps_a_quiet_folder_active(self):
        # The folder's own mtime moves only when a direct child is added or
        # removed; editing a file deep inside used to read as months untouched.
        self.assertEqual(self.kinds(git=self.git(dirty=3), quiet_days=90,
                                    touched_at=time.time() - 86400), [])

    def test_every_trunk_name_counts_as_the_trunk(self):
        for name in ("main", "master", "develop", "trunk"):
            self.assertEqual(self.kinds(git=self.git(branch=name), quiet_days=90), [], name)

    # ---- the standing property ----------------------------------------

    def test_a_branch_that_tracks_nothing_is_reported(self):
        """site-ops-showcase carried eight unpushed commits and
        reported zero, because `push -u` had never been run and `@{u}` failed.
        Silence in that direction reads as clean."""
        found = self.report(git=self.git(has_upstream=False), quiet_days=0)["rows"][0]
        self.assertEqual([f["kind"] for f in found["findings"]], ["no-upstream"])

    def test_a_repo_with_no_remote_is_not_also_told_it_has_no_upstream(self):
        self.assertEqual(
            self.kinds(git=self.git(remote=None, has_upstream=False)), ["no-remote"])

    def test_no_remote_is_reported_however_active_the_project_is(self):
        """Not a lapse in a moment -- a property of the repo. Every commit
        exists on one machine whether or not anyone touched it today."""
        self.assertEqual(self.kinds(git=self.git(remote=None), quiet_days=0), ["no-remote"])

    # ---- assembly ------------------------------------------------------

    def test_a_project_with_no_git_can_still_have_a_placement_finding(self):
        found = self.kinds(git=None, hygiene_findings=[{"kind": "scripts-unindexed"}])
        self.assertEqual(found, ["scripts-unindexed"])

    def test_a_clean_project_leaves_the_panel(self):
        self.assertEqual(self.report(git=self.git())["rows"], [])

    def test_counts_each_kind_so_the_panel_can_summarise(self):
        report = self.report(git=self.git(remote=None, dirty=3), quiet_days=40)
        self.assertEqual(report["kinds"], {"no-remote": 1, "uncommitted": 1})
        self.assertEqual(report["total"], 2)

    def test_skips_hidden_and_archived_projects(self):
        project = {"id": "p", "name": "p", "path": "p", "archived": True,
                   "modified_at": 0, "git": self.git(remote=None)}
        self.assertEqual(hygiene.hygiene_report([project])["rows"], [])
        project["archived"] = False
        self.assertEqual(hygiene.hygiene_report([project], hidden=["p"])["rows"], [])



class WorktreeIgnoreRuleTests(unittest.TestCase):
    """The .gitignore is read as rules: a comment is not one, `.claude/` is one."""

    def test_rules_that_cover_worktrees(self):
        for text in (".claude/worktrees/\n", "/.claude/worktrees\n", ".claude/\n", ".claude/*\n",
                     "**/.claude/worktrees/**\n", "node_modules/\n.claude\n"):
            self.assertTrue(hygiene._ignores_worktrees(text), text)

    def test_lines_that_do_not(self):
        for text in ("# TODO: add .claude/worktrees/\n", "!.claude/worktrees/\n",
                     "docs/.claude/worktrees-notes.md\n", ""):
            self.assertFalse(hygiene._ignores_worktrees(text), text)


class UnknownDirtyTests(unittest.TestCase):
    """A git status that failed is reported, not read as a clean tree."""

    def test_an_unknown_count_is_a_finding_whatever_the_age(self):
        git = {"branch": "main", "dirty": None, "ahead": 0, "remote": "r"}
        kinds = [f["kind"] for f in hygiene._git_findings({"name": "p", "path": "x", "git": git}, git, 0)]
        self.assertIn("uncommitted", kinds)


if __name__ == "__main__":
    unittest.main()


class WorktreeIgnore(unittest.TestCase):
    """The committed rule that stops `git add -A` committing a gitlink.

    Checked in .gitignore specifically rather than with `git check-ignore`.
    That distinction is the whole finding: on 2 September 2026 five repos
    reported themselves protected and every one of them was relying on
    `.git/info/exclude`, which is never committed. A clone anywhere else had
    the hole. Measuring with check-ignore is what hid it.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        (self.path / ".git").mkdir()

    def switched_on(self):
        patcher = mock.patch.object(hygiene, "FLAGS_MISSING_WORKTREE_IGNORE", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rows(self):
        found = hygiene.HygieneDetector().detect(self.path) or []
        return [row for row in found if row["kind"] == "worktree-ignore-missing"]

    def test_this_edition_does_not_ask_a_stranger_for_the_line(self):
        # given a repository with no .gitignore, as most a stranger scans are
        # when hygiene is read as this edition ships it
        # then nothing is said about worktrees: a stranger has no .claude to protect
        self.assertEqual(self.rows(), [])

    def test_a_repository_with_no_gitignore_is_reported(self):
        self.switched_on()
        self.assertEqual(len(self.rows()), 1)

    def test_a_gitignore_without_the_line_is_reported(self):
        self.switched_on()
        (self.path / ".gitignore").write_text("node_modules\n*.log\n", encoding="utf-8")
        self.assertEqual(len(self.rows()), 1)

    def test_the_committed_line_clears_it(self):
        (self.path / ".gitignore").write_text(".claude/worktrees/\n", encoding="utf-8")
        self.assertEqual(self.rows(), [])

    def test_a_local_exclude_does_not_count(self):
        self.switched_on()
        # info/exclude matches for `git check-ignore` and travels with nothing.
        info = self.path / ".git" / "info"
        info.mkdir()
        (info / "exclude").write_text("**/.claude/worktrees/\n", encoding="utf-8")
        self.assertEqual(len(self.rows()), 1)

    def test_a_directory_that_is_not_a_repository_is_not_reported(self):
        with tempfile.TemporaryDirectory() as plain:
            self.assertEqual(hygiene.HygieneDetector().detect(Path(plain)), None)
