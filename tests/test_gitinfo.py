"""Tests for reading a working tree's branch, told apart from a broken one.

Real git in a temp folder: what is under test is how git's own answers are
read, and a faked subprocess would only restate the assumption.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from hub.scan.gitinfo import DETACHED, UNREADABLE, GitReader  # noqa: E402
from hub.scan.gitrun import COULD_NOT_RUN  # noqa: E402
from hub.scan.hygiene import _git_findings  # noqa: E402
from repo_templates import RepoTemplates  # noqa: E402

TEMPLATES = RepoTemplates()


def tearDownModule():
    TEMPLATES.cleanup()


class BranchReading(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def git(self, *args):
        subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                       cwd=self.root, check=True, capture_output=True)

    def test_a_new_repository_names_its_unborn_branch(self):
        self.git("init", "-q", "-b", "main")
        info = GitReader().read(self.root)
        self.assertEqual(info["branch"], "main")
        self.assertNotIn("unreadable", info)

    def test_a_detached_head_is_detached(self):
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "one")
        self.git("checkout", "-q", "--detach")
        self.assertEqual(GitReader().read(self.root)["branch"], DETACHED)

    def test_a_subject_the_windows_code_page_cannot_decode_is_read_as_utf8(self):
        # 0x9D, the last byte of a closing curly quote, has no cp1252 character:
        # decoded that way the read thread died and the project lost its git row.
        subject = "Fix the “quoted” bit — done"
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", subject)
        self.assertEqual(GitReader().read(self.root)["subject"], subject)

    def test_a_repository_git_cannot_open_is_unreadable_not_detached(self):
        # A .git pointer to nowhere: git exits 128, the same way it does for a
        # tree it refuses on ownership after a drive move.
        (self.root / ".git").write_text("gitdir: " + str(self.root / "gone"), encoding="utf-8")
        info = GitReader().read(self.root)
        self.assertEqual(info["branch"], UNREADABLE)
        self.assertTrue(info["unreadable"])

    def test_a_status_that_timed_out_once_is_retried_not_blanked(self):
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "one")
        reader = GitReader()
        real, calls = reader._git, []

        def slow_once(path, args):
            calls.append(args)
            if len(calls) == 1:
                return subprocess.CompletedProcess(args, COULD_NOT_RUN, "", "timed out after 10s")
            return real(path, args)

        reader._git = slow_once
        info = reader.read(self.root)
        self.assertEqual(info["branch"], "main")
        self.assertEqual(info["subject"], "one")
        self.assertEqual(len(calls), 2)

    def test_an_unreadable_repository_is_one_finding_not_a_false_no_remote(self):
        findings = list(_git_findings({}, {"unreadable": "fatal: not a git repository",
                                           "remote": None}, quiet=None))
        self.assertEqual([f["kind"] for f in findings], ["unreadable"])


class TrackingReading(unittest.TestCase):
    """Ahead, behind, the remote and the dirty count, against a real remote."""

    def setUp(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        TEMPLATES.copy("work", self._build_work, base)
        self.remote = base / "remote.git"
        self.root = base / "work"

    @classmethod
    def _build_work(cls, base: Path) -> None:
        """`work` on `main` with one commit, its origin an empty bare `remote.git`."""
        remote, work = base / "remote.git", base / "work"
        work.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)],
                       check=True, capture_output=True)
        cls.git_in(work, "init", "-q", "-b", "main")
        cls.git_in(work, "remote", "add", "origin", str(remote))
        cls.git_in(work, "commit", "-q", "--allow-empty", "-m", "one")

    @staticmethod
    def git_in(cwd: Path, *args):
        subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                       cwd=cwd, check=True, capture_output=True)

    def git(self, *args):
        self.git_in(self.root, *args)

    def test_a_tracked_branch_counts_ahead_and_behind_its_upstream(self):
        self.git("commit", "-q", "--allow-empty", "-m", "two")
        self.git("push", "-q", "-u", "origin", "main")
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.git("commit", "-q", "--allow-empty", "-m", "three")
        self.git("commit", "-q", "--allow-empty", "-m", "four")
        info = GitReader().read(self.root)
        self.assertEqual((info["ahead"], info["behind"]), (2, 1))
        self.assertTrue(info["has_upstream"])
        self.assertEqual(info["compared_to"], "@{u}")
        self.assertTrue(info["oldest_ahead_at"])
        self.assertEqual(info["remote"], str(self.remote))
        self.assertEqual(info["subject"], "four")

    def test_an_untracked_branch_is_measured_against_its_namesake_on_origin(self):
        self.git("push", "-q", "origin", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "two")
        info = GitReader().read(self.root)
        self.assertEqual((info["ahead"], info["behind"]), (1, 0))
        self.assertFalse(info["has_upstream"])
        self.assertEqual(info["compared_to"], "origin/main")

    def test_a_branch_with_nothing_to_compare_against_reports_nothing(self):
        info = GitReader().read(self.root)
        self.assertEqual((info["ahead"], info["behind"], info["has_upstream"]), (0, 0, False))
        self.assertNotIn("compared_to", info)

    def test_a_tracked_clean_branch_costs_three_git_processes(self):
        """Each one is ~120 ms to start on Windows; seven in a row was most of a scan."""
        self.git("push", "-q", "-u", "origin", "main")
        reader = GitReader()
        spawned = []
        spawn = reader._command.spawn
        reader._command.spawn = lambda path, args: spawned.append(args) or spawn(path, args)
        reader.read(self.root)
        self.assertEqual(len(spawned), 3, spawned)

    def test_changed_and_untracked_files_are_counted(self):
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "add a")
        (self.root / "a.txt").write_text("changed", encoding="utf-8")
        (self.root / "b.txt").write_text("new", encoding="utf-8")
        self.assertEqual(GitReader().read(self.root)["dirty"], 2)
        self.git("checkout", "-q", "--", "a.txt")
        (self.root / "b.txt").unlink()
        self.assertEqual(GitReader().read(self.root)["dirty"], 0)


class SinceCommitIsValidated(unittest.TestCase):
    """The since-commit comes from the estate table; `--output=<path>` spliced
    into a range made git write a file (public-readiness review 1.J)."""

    def setUp(self):
        self.reader = GitReader()
        self.calls = []
        self.reader._command = type("Recorder", (), {
            "output": lambda _self, path, args, strip=True: self.calls.append(args) or "3"})()

    def test_an_option_shaped_value_never_reaches_git(self):
        hostile = "--output=C:/Users/x/pwned"
        self.assertEqual(self.reader.recent_commits("E:/repo", hostile), [])
        self.assertEqual(self.reader.diff_summary("E:/repo", hostile), "")
        self.assertIsNone(self.reader.commits_since("E:/repo", hostile))
        self.assertEqual(self.calls, [])

    def test_a_real_commit_id_is_still_used(self):
        self.assertEqual(self.reader.commits_since("E:/repo", "a1b2c3d"), 3)
        self.assertEqual(self.calls, [["rev-list", "--count", "--no-merges", "a1b2c3d..HEAD"]])


if __name__ == "__main__":
    unittest.main()
