"""Tests for issues.py -- open GitHub issue counts, cached off the scan path."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from hub.scan import issues


class SlugParsingTests(unittest.TestCase):
    """The folder name is never the answer; the remote is."""

    def test_reads_an_https_remote(self):
        self.assertEqual(
            issues.slug_from_remote("https://github.com/example-owner/site-manager.git"),
            "example-owner/site-manager")

    def test_reads_an_ssh_remote(self):
        self.assertEqual(
            issues.slug_from_remote("git@github.com:example-owner/site-manager.git"),
            "example-owner/site-manager")

    def test_reads_a_remote_without_the_git_suffix_or_with_a_trailing_slash(self):
        for remote in ("https://github.com/a/b", "https://github.com/a/b/"):
            with self.subTest(remote=remote):
                self.assertEqual(issues.slug_from_remote(remote), "a/b")

    def test_the_folder_name_is_not_assumed_to_be_the_repo_name(self):
        """site-ops-showcase lives at .../site-ops,
        and its own AGENTS.md warns that guessing gets this wrong."""
        self.assertEqual(
            issues.slug_from_remote("https://github.com/example-owner/site-ops.git"),
            "example-owner/site-ops")

    def test_ignores_a_remote_that_is_not_github(self):
        self.assertIsNone(issues.slug_from_remote("git@gitlab.com:a/b.git"))
        self.assertIsNone(issues.slug_from_remote("/srv/git/bare.git"))

    def test_a_project_with_no_remote_has_no_slug(self):
        self.assertIsNone(issues.slug_from_remote(None))
        self.assertIsNone(issues.slug_from_remote(""))


class CacheTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.path = Path(self._temp.name) / "issues.json"
        self.cache = issues.IssueCache(self.path)
        self.addCleanup(self._temp.cleanup)

    def test_an_absent_cache_reads_as_empty_rather_than_failing(self):
        self.assertEqual(self.cache.read(), {})

    def test_a_corrupt_cache_reads_as_empty(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.cache.read(), {})

    def test_everything_unknown_is_stale(self):
        self.assertEqual(self.cache.stale(["a/b", "c/d"]), ["a/b", "c/d"])

    def test_a_fresh_entry_is_not_stale(self):
        self.cache.write({"a/b": {"open": 3, "checked_at": time.time()}})
        self.assertEqual(self.cache.stale(["a/b"]), [])

    def test_an_entry_past_its_budget_is_stale(self):
        old = time.time() - issues.TTL_SECONDS - 1
        self.cache.write({"a/b": {"open": 3, "checked_at": old}})
        self.assertEqual(self.cache.stale(["a/b"]), ["a/b"])


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.cache = issues.IssueCache(Path(self._temp.name) / "issues.json")
        self.addCleanup(self._temp.cleanup)

    def test_a_warm_cache_makes_no_calls_at_all(self):
        """Warm means every field the cache carries, not merely a recent count
        -- see BackfillsNewFields for why the distinction matters."""
        self.cache.write({"a/b": {"open": 2, "prs": 0, "checked_at": time.time(),
                                  "visibility": "PRIVATE", "items_ok": True}})
        with mock.patch.object(issues, "_counts") as counter:
            issues.refresh(["a/b"], self.cache)
        counter.assert_not_called()

    def test_a_refresh_running_beside_another_keeps_the_other_ones_answer(self):
        """The scan and Refresh issues both write this cache.

        Each read the whole file, fetched, then wrote the whole file back, so
        whichever finished last put back the other's stale entries.
        """
        # Given a cache with two repositories
        self.cache.write({"a/b": {"open": 1, "checked_at": 0}, "c/d": {"open": 1, "checked_at": 0}})
        other_job = {"open": 9, "prs": 0, "checked_at": time.time(), "visibility": "PRIVATE", "items_ok": True}

        def counts_while_another_job_lands(slug):
            # When another job records c/d while this one is still fetching a/b
            self.cache.merge({"c/d": other_job})
            return {"open": 5, "prs": 0, "items": None, "error": None}

        with mock.patch.object(issues, "_counts", side_effect=counts_while_another_job_lands), \
                mock.patch.object(issues, "_visibility", return_value="PRIVATE"):
            issues.refresh(["a/b"], self.cache)
        # Then both answers survive
        data = self.cache.read()
        self.assertEqual((data["a/b"]["open"], data["c/d"]["open"]), (5, 9))

    def test_stores_a_fetched_count(self):
        with mock.patch.object(issues, "_counts",
                               return_value={"open": 7, "prs": 2, "items": None, "error": None}):
            data = issues.refresh(["a/b"], self.cache)
        self.assertEqual((data["a/b"]["open"], data["a/b"]["prs"]), (7, 2))

    def test_a_failure_keeps_the_count_it_already_had(self):
        """A rate-limited minute should not blank a panel that was correct."""
        self.cache.write({"a/b": {"open": 4, "prs": 1, "checked_at": 0}})
        with mock.patch.object(issues, "_counts",
                               return_value={"open": None, "prs": None,
                                             "error": "rate limited"}):
            data = issues.refresh(["a/b"], self.cache)
        self.assertEqual((data["a/b"]["open"], data["a/b"]["prs"]), (4, 1))
        self.assertEqual(data["a/b"]["error"], "rate limited")

    def test_a_repo_that_always_fails_is_not_retried_every_scan(self):
        with mock.patch.object(issues, "_counts",
                               return_value={"open": None, "prs": None,
                                             "error": "boom"}) as counter, \
             mock.patch.object(issues, "_visibility", return_value="PRIVATE"):
            issues.refresh(["a/b"], self.cache)
            issues.refresh(["a/b"], self.cache)
        self.assertEqual(counter.call_count, 1)


class QueryShapeTests(unittest.TestCase):
    def test_asks_for_issues_only_never_pull_requests(self):
        """`open_issues_count` from the repo API counts PRs as issues, which is
        the field most code reaches for and it is wrong for this."""
        completed = mock.Mock(returncode=0, stdout='[{"number": 1}]', stderr="")
        with mock.patch.object(issues.subprocess, "run", return_value=completed) as run:
            rows, error = issues._list("a/b", "issue", ("number",))
        self.assertEqual((rows, error), ([{"number": 1}], None))
        argv = run.call_args[0][0]
        self.assertEqual(argv[:5], ["gh", "issue", "list", "--repo", "a/b"])
        self.assertNotIn("open_issues_count", " ".join(argv))

    def test_never_asks_the_search_api(self):
        """The search API is thirty requests a minute, and a whole-portfolio
        refresh asked for nearly twice that -- which is why a third of the
        repos came back rate-limited every pass. Nothing here may go back."""
        completed = mock.Mock(returncode=0, stdout="[]", stderr="")
        with mock.patch.object(issues.subprocess, "run", return_value=completed) as run:
            issues._counts("a/b")
        for call in run.call_args_list:
            argv = " ".join(call[0][0])
            self.assertNotIn("search/issues", argv)
            self.assertNotIn("is:open", argv)

    def test_a_missing_gh_is_reported_rather_than_raised(self):
        with mock.patch.object(issues.subprocess, "run", side_effect=OSError):
            self.assertEqual(issues._list("a/b", "issue", ("number",)),
                             (None, "gh unavailable"))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.cache = issues.IssueCache(Path(self._temp.name) / "issues.json")
        self.addCleanup(self._temp.cleanup)

    def project(self, name, remote, **extra):
        record = {"id": name, "name": name,
                  "git": {"remote": remote} if remote else None}
        record.update(extra)
        return record

    def test_gives_the_card_a_count_and_a_link(self):
        self.cache.write({"a/b": {"open": 3, "checked_at": time.time()}})
        report = issues.issues_report([self.project("p", "https://github.com/a/b.git")], self.cache)
        row = report["projects"]["p"]
        self.assertEqual(row["open"], 3)
        self.assertEqual(row["url"], "https://github.com/a/b/issues")
        self.assertEqual(report["total"], 3)

    def test_a_project_with_no_github_remote_is_absent_rather_than_zero(self):
        report = issues.issues_report([self.project("p", None)], self.cache)
        self.assertEqual(report["projects"], {})

    def test_an_uncounted_repo_is_present_with_no_number(self):
        """Present, so the link still renders; without a number, so it cannot
        be mistaken for a repo with zero open issues."""
        report = issues.issues_report([self.project("p", "git@github.com:a/b.git")], self.cache)
        self.assertIsNone(report["projects"]["p"]["open"])
        self.assertEqual(report["total"], 0)

    def test_skips_hidden_and_archived_projects(self):
        visible = self.project("p", "https://github.com/a/b.git")
        archived = self.project("q", "https://github.com/c/d.git", archived=True)
        report = issues.issues_report([visible, archived], self.cache, hidden=["p"])
        self.assertEqual(report["projects"], {})

    def test_a_repo_is_grouped_as_the_project_list_groups_it(self):
        """The Issues view shares the project list's group pills, so a declared
        kind has to name the group here too, or choosing the
        Tools pill would empty the Issues view."""
        declared = self.project("p", "https://github.com/a/b.git", group="Code", kind_group="Tools")
        folder = self.project("q", "https://github.com/c/d.git", group="Code", kind_group="Code")
        old_snapshot = self.project("r", "https://github.com/e/f.git", group="Sites")
        report = issues.issues_report([declared, folder, old_snapshot], self.cache)
        self.assertEqual({row["project"]: row["group"] for row in report["repos_list"]},
                         {"p": "Tools", "q": "Code", "r": "Sites"})

    def test_slugs_are_de_duplicated_so_a_shared_remote_is_asked_once(self):
        two = [self.project("p", "https://github.com/a/b.git"),
               self.project("q", "git@github.com:a/b.git")]
        self.assertEqual(issues.slugs_for(two), ["a/b"])


class BackfillsNewFields(unittest.TestCase):
    """A field added later must not wait for the count's TTL to expire."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.cache = issues.IssueCache(Path(self._temp.name) / "issues.json")
        self.addCleanup(self._temp.cleanup)

    def test_a_warm_entry_missing_visibility_is_still_fetched(self):
        self.cache.write({"a/b": {"open": 2, "prs": 0, "checked_at": time.time()}})
        with mock.patch.object(issues, "_counts",
                               return_value={"open": 2, "prs": 0, "items": None, "error": None}), \
             mock.patch.object(issues, "_visibility", return_value="PUBLIC") as vis:
            data = issues.refresh(["a/b"], self.cache)
        vis.assert_called_once()
        self.assertEqual(data["a/b"]["visibility"], "PUBLIC")

    def test_a_warm_entry_that_has_visibility_is_left_alone(self):
        self.cache.write({"a/b": {"open": 2, "prs": 0, "checked_at": time.time(),
                                  "visibility": "PRIVATE", "items_ok": True}})
        with mock.patch.object(issues, "_counts") as counter:
            issues.refresh(["a/b"], self.cache)
        counter.assert_not_called()

    def test_a_failed_visibility_lookup_keeps_the_last_known_answer(self):
        self.cache.write({"a/b": {"open": 1, "prs": 0, "checked_at": 0,
                                  "visibility": "PUBLIC"}})
        with mock.patch.object(issues, "_counts",
                               return_value={"open": 1, "prs": 0, "items": None, "error": None}), \
             mock.patch.object(issues, "_visibility", return_value=None):
            data = issues.refresh(["a/b"], self.cache)
        self.assertEqual(data["a/b"]["visibility"], "PUBLIC")


class ParallelVisibilityTests(unittest.TestCase):
    """Visibility is asked in the worker pool, not one repository at a time after it."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.cache = issues.IssueCache(Path(self._temp.name) / "issues.json")
        self.addCleanup(self._temp.cleanup)

    def test_two_repositories_are_asked_at_once(self):
        import threading
        both = threading.Barrier(2, timeout=5)

        def visibility(slug):
            both.wait()  # breaks, and the test fails, if the calls run one after another
            return "PUBLIC"
        with mock.patch.object(issues, "_counts",
                               return_value={"open": 0, "prs": 0, "items": None, "error": None}),              mock.patch.object(issues, "_visibility", side_effect=visibility):
            data = issues.refresh(["a/one", "a/two"], self.cache)
        self.assertEqual({data[s]["visibility"] for s in ("a/one", "a/two")}, {"PUBLIC"})


if __name__ == "__main__":
    unittest.main()


class PullRequestCounts(unittest.TestCase):
    """Open PRs, counted separately and cached beside the issue count.

    The trap this class exists for: a successful refresh used to rebuild the
    whole cache entry from the count it had just fetched, so every other field
    had to be rescued by hand across it. That worked exactly as long as someone
    remembered to add the next field to the rescue -- and `prs` would have been
    silently wiped every hour.
    """

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.cache = issues.IssueCache(Path(self._temp.name) / "issues.json")
        self.addCleanup(self._temp.cleanup)

    def test_issues_and_pull_requests_are_asked_for_separately(self):
        completed = mock.Mock(returncode=0, stdout='[{"number": 1}, {"number": 2}]',
                              stderr="")
        with mock.patch.object(issues.subprocess, "run", return_value=completed) as run:
            result = issues._counts("a/b")
        self.assertEqual(result["open"], 2)
        self.assertEqual(result["prs"], 2)
        self.assertIsNone(result["error"])
        commands = [call[0][0][1] for call in run.call_args_list]
        self.assertIn("issue", commands)
        self.assertIn("pr", commands)

    def test_the_count_is_the_length_of_the_list_it_sits_above(self):
        """The dashboard showed `1` above thirty-four listed issues, because the
        count and the list were separate queries and only one of them was
        rate-limited. They are now one answer read two ways."""
        items = [{"number": n, "title": "", "labels": [], "updated_at": "", "url": ""}
                 for n in range(7)]
        with mock.patch.object(issues, "_items", return_value=(items, None)), \
             mock.patch.object(issues, "_list", return_value=([], None)):
            result = issues._counts("a/b")
        self.assertEqual(result["open"], len(result["items"]))
        self.assertEqual(result["open"], 7)

    def test_a_failed_pr_query_keeps_the_issue_count(self):
        # Half an answer beats none: the issue count is the older, more used
        # number and must not be discarded because a second query failed.
        with mock.patch.object(issues, "_items", return_value=([], None)), \
             mock.patch.object(issues, "_list", return_value=(None, "rate limited")):
            result = issues._counts("a/b")
        self.assertEqual(result, {"open": 0, "prs": None, "items": [],
                                  "error": "rate limited"})

    def test_a_refresh_keeps_every_field_it_did_not_fetch(self):
        self.cache.write({"a/b": {"open": 1, "prs": 9, "checked_at": 0,
                                  "visibility": "PRIVATE"}})
        with mock.patch.object(issues, "_counts",
                               return_value={"open": 5, "prs": None, "items": None, "error": None}), \
             mock.patch.object(issues, "_visibility", return_value=None):
            data = issues.refresh(["a/b"], self.cache)
        self.assertEqual(data["a/b"]["open"], 5)
        self.assertEqual(data["a/b"]["prs"], 9)
        self.assertEqual(data["a/b"]["visibility"], "PRIVATE")

    def test_an_entry_missing_only_prs_is_due(self):
        # How a newly added field reaches a repo whose count has not expired.
        self.cache.write({"a/b": {"open": 2, "checked_at": time.time(),
                                  "visibility": "PUBLIC"}})
        with mock.patch.object(issues, "_counts",
                               return_value={"open": 2, "prs": 6, "items": None, "error": None}) as counter, \
             mock.patch.object(issues, "_visibility", return_value="PUBLIC"):
            data = issues.refresh(["a/b"], self.cache)
        counter.assert_called_once()
        self.assertEqual(data["a/b"]["prs"], 6)

    def test_the_report_carries_the_pr_count(self):
        self.cache.write({"o/r": {"open": 2, "prs": 1, "checked_at": 0}})
        report = issues.issues_report(
            [{"id": "p", "name": "p", "git": {"remote": "git@github.com:o/r.git"}}],
            self.cache)
        self.assertEqual(report["projects"]["p"]["prs"], 1)


class SubIssueParents(unittest.TestCase):
    """A sub-issue carries its parent's number so the list can nest it."""

    def _items_with(self, parent):
        row = {"number": 7, "title": "child", "labels": [], "updatedAt": "",
               "url": "https://github.com/o/r/issues/7", "parent": parent}
        with mock.patch.object(issues, "_list", return_value=([row], None)) as lister:
            items, error = issues._items("o/r")
        self.assertIsNone(error)
        self.assertIn("parent", lister.call_args[0][2])
        return items[0]["parent"]

    def test_an_open_parent_in_the_same_repo_is_kept(self):
        self.assertEqual(self._items_with(
            {"number": 5, "state": "OPEN", "url": "https://github.com/o/r/issues/5"}), 5)

    def test_a_closed_parent_leaves_the_child_top_level(self):
        # The list shows open issues only, so nesting under a closed parent
        # would hang the child under a row that is not there.
        self.assertIsNone(self._items_with(
            {"number": 5, "state": "CLOSED", "url": "https://github.com/o/r/issues/5"}))

    def test_a_parent_in_another_repo_leaves_the_child_top_level(self):
        self.assertIsNone(self._items_with(
            {"number": 5, "state": "OPEN", "url": "https://github.com/o/other/issues/5"}))

    def test_no_parent_is_none(self):
        self.assertIsNone(self._items_with(None))


class IssueCreationDate(unittest.TestCase):
    """Each listed issue carries when it was opened, so a list can say how long it has waited."""

    def test_each_listed_issue_carries_its_creation_date(self):
        # Given gh answers one issue with its createdAt
        row = {"number": 90, "title": "Walk the test", "labels": [{"name": "needs-review"}],
               "createdAt": "2026-11-29T15:00:00Z", "updatedAt": "", "url": "u"}
        with mock.patch.object(issues, "_list", return_value=([row], None)) as lister:
            # When the issues are listed
            items, _error = issues._items("o/r")
        # Then the field is asked for and kept
        self.assertIn("createdAt", lister.call_args[0][2])
        self.assertEqual(items[0]["created_at"], "2026-11-29T15:00:00Z")
