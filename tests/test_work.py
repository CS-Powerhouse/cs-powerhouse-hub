"""Tasks and ideas on disk: what may be kept, what survives, and what an import does to what is there."""

from __future__ import annotations

import json
import os
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path

from hub.work.database import FILE_NAME, SCHEMA_VERSION, WorkDatabase, WorkUnavailable
from hub.work.rules import TEXT_MAX, UnknownItem, WorkRefused
from hub.work.transfer import MAX_FILE_BYTES
from hub.work.worklist import WorkList
from tests.fuzz_case import FuzzCase, junk, mutate

SHOP = {"id": "shop", "name": "shop", "path": "C:\\code\\shop"}
ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self) -> None:
        self.seconds = 1_700_000_000.0

    def __call__(self) -> float:
        self.seconds += 1
        return self.seconds


class WorkCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.projects = [dict(SHOP)]
        self.work = self.work_in(self.folder)

    def work_in(self, folder: Path) -> WorkList:
        folder.mkdir(exist_ok=True)
        return WorkList(WorkDatabase(folder), lambda: self.projects, Clock())

    def view(self, work: WorkList | None = None) -> dict:
        return (work or self.work).view(self.projects)

    def only_task(self) -> dict:
        [task] = self.view()["tasks"]
        return task


class Tasks(WorkCase):
    def test_a_new_app_has_no_tasks_or_ideas(self):
        self.assertEqual(self.view(), {"tasks": [], "ideas": [], "work_error": None})

    def test_a_task_keeps_its_words_repository_due_day_and_checklist_after_a_restart(self):
        self.work.add_task("  Ship   the\nfix ", "shop", "2027-03-05")
        task_id = self.only_task()["id"]
        self.work.add_step(task_id, "write the test")
        self.work.add_step(task_id, "read the log")
        self.work.set_step(task_id, self.only_task()["steps"][0]["id"], True)
        # When the app is started again over the same folder
        [task] = self.view(self.work_in(self.folder))["tasks"]
        # Then everything is as it was left
        self.assertEqual((task["title"], task["state"], task["due"], task["project_id"], task["repository"]),
                         ("Ship the fix", "open", "2027-03-05", "shop", "shop"))
        self.assertEqual([(step["text"], step["done"]) for step in task["steps"]],
                         [("write the test", True), ("read the log", False)])

    def test_each_state_is_kept_and_no_other_is_taken(self):
        self.work.add_task("Ship")
        task_id = self.only_task()["id"]
        for state in ("waiting", "on_hold", "done", "open"):
            self.work.update_task(task_id, {"state": state})
            self.assertEqual(self.only_task()["state"], state)
        with self.assertRaisesRegex(WorkRefused, "open, waiting, on_hold or done"):
            self.work.update_task(task_id, {"state": "urgent"})

    def test_a_change_leaves_what_it_does_not_name(self):
        self.work.add_task("Ship", "shop", "2027-03-05")
        self.work.update_task(self.only_task()["id"], {"title": "Ship it"})
        task = self.only_task()
        self.assertEqual((task["title"], task["due"], task["project_id"]), ("Ship it", "2027-03-05", "shop"))
        self.work.update_task(task["id"], {"due": "", "project": ""})
        task = self.only_task()
        self.assertEqual((task["due"], task["project_id"], task["repository"]), (None, None, None))

    def test_a_repository_that_leaves_the_scan_keeps_its_tasks_and_takes_them_back(self):
        self.work.add_task("Ship", "shop")
        # When the scan no longer finds it
        self.projects = []
        task = self.only_task()
        # Then the task stays, names the repository and is tied to no row
        self.assertEqual((task["title"], task["repository"], task["repository_path"], task["project_id"]),
                         ("Ship", "shop", SHOP["path"], None))
        # And when the same folder is found again, under another id and spelling
        spelled = "c:/code/SHOP" if os.name == "nt" else SHOP["path"]
        self.projects = [{"id": "client/shop", "name": "shop", "path": spelled}]
        self.assertEqual(self.only_task()["project_id"], "client/shop")

    def test_text_that_cannot_be_kept_is_refused_and_nothing_is_saved(self):
        for text in ("", "   ", "x" * (TEXT_MAX + 1), "a\x00b", "a\ud800b", 7, None):
            with self.subTest(text=ascii(text)[:40]), self.assertRaises(WorkRefused):
                self.work.add_task(text)
        for due in ("tomorrow", "2027-02-30", "20270305", "2027-03-05T10:00", 20270305):
            with self.subTest(due=due), self.assertRaises(WorkRefused):
                self.work.add_task("Ship", None, due)
        with self.assertRaisesRegex(WorkRefused, "not in the last scan"):
            self.work.add_task("Ship", "gone")
        self.assertEqual(self.view()["tasks"], [])

    def test_a_checklist_stops_at_its_limit(self):
        self.work.add_task("Ship")
        task_id = self.only_task()["id"]
        for number in range(100):
            self.work.add_step(task_id, f"step {number}")
        with self.assertRaisesRegex(WorkRefused, "at most 100"):
            self.work.add_step(task_id, "one more")

    def test_removing_a_task_takes_its_checklist_and_a_second_removal_is_refused(self):
        self.work.add_task("Ship")
        task_id = self.only_task()["id"]
        self.work.add_step(task_id, "test")
        self.work.remove_task(task_id)
        with sqlite3.connect(self.folder / FILE_NAME) as connection:
            left = connection.execute("SELECT COUNT(*) FROM steps").fetchone()[0]
        connection.close()
        self.assertEqual((self.view()["tasks"], left), ([], 0))
        for again in (self.work.remove_task, lambda uid: self.work.add_step(uid, "x"),
                      lambda uid: self.work.update_task(uid, {"state": "done"})):
            with self.assertRaises(UnknownItem):
                again(task_id)

    def test_a_step_of_another_task_cannot_be_ticked(self):
        self.work.add_task("Ship")
        self.work.add_task("Sell")
        first, second = (task["id"] for task in self.view()["tasks"])
        self.work.add_step(first, "test")
        step = self.view()["tasks"][0]["steps"][0]["id"]
        with self.assertRaises(UnknownItem):
            self.work.set_step(second, step, True)
        with self.assertRaises(WorkRefused):
            self.work.set_step(first, str(step), True)


class Ideas(WorkCase):
    def test_ideas_are_listed_newest_first_and_one_becomes_an_open_task(self):
        self.work.add_idea("a gift card page")
        self.work.add_idea("dark mode")
        newest, oldest = self.view()["ideas"]
        self.assertEqual((newest["text"], oldest["text"]), ("dark mode", "a gift card page"))
        # When the older one is made into a task
        self.work.promote_idea(oldest["id"])
        # Then it is an open task and no longer an idea
        self.assertEqual([(task["title"], task["state"], task["project_id"]) for task in self.view()["tasks"]],
                         [("a gift card page", "open", None)])
        self.assertEqual([idea["text"] for idea in self.view()["ideas"]], ["dark mode"])
        with self.assertRaises(UnknownItem):
            self.work.promote_idea(oldest["id"])

    def test_the_longest_idea_becomes_a_task_in_full(self):
        self.work.add_idea("x" * TEXT_MAX)
        self.work.promote_idea(self.view()["ideas"][0]["id"])
        self.assertEqual(len(self.only_task()["title"]), TEXT_MAX)


class Transfer(WorkCase):
    def filled(self) -> dict:
        self.work.add_task("Ship <b>it</b>", "shop", "2027-03-05")
        task_id = self.only_task()["id"]
        self.work.add_step(task_id, "test")
        self.work.set_step(task_id, self.only_task()["steps"][0]["id"], True)
        self.work.update_task(task_id, {"state": "waiting"})
        self.work.add_idea("dark mode")
        return json.loads(json.dumps(self.work.transfer.export()))

    def test_an_export_imported_into_an_empty_app_is_the_same_tasks_and_ideas(self):
        exported = self.filled()
        other = self.work_in(self.folder / "other")
        counts = other.transfer.import_file(exported)
        self.assertEqual(counts, {"tasks_added": 1, "ideas_added": 1, "already_here": 0, "kept_yours": 0})
        self.assertEqual(other.transfer.export(), exported)
        self.assertEqual(self.view(other)["tasks"][0]["project_id"], "shop")

    def test_importing_the_same_file_again_adds_nothing(self):
        exported = self.filled()
        counts = self.work.transfer.import_file(exported)
        self.assertEqual(counts, {"tasks_added": 0, "ideas_added": 0, "already_here": 2, "kept_yours": 0})
        self.assertEqual(self.work.transfer.export(), exported)

    def test_an_import_never_overwrites_what_was_changed_here(self):
        exported = self.filled()
        task_id = self.only_task()["id"]
        self.work.update_task(task_id, {"title": "Ship on Monday"})
        counts = self.work.transfer.import_file(exported)
        self.assertEqual(counts, {"tasks_added": 0, "ideas_added": 0, "already_here": 1, "kept_yours": 1})
        self.assertEqual(self.only_task()["title"], "Ship on Monday")

    def test_an_old_file_does_not_bring_back_an_idea_since_made_into_a_task(self):
        exported = self.filled()
        self.work.promote_idea(self.view()["ideas"][0]["id"])
        self.work.transfer.import_file(exported)
        self.assertEqual(self.view()["ideas"], [])

    def test_a_file_with_one_bad_entry_is_refused_whole(self):
        exported = self.filled()
        other = self.work_in(self.folder / "other")
        bad = {**exported, "ideas": [*exported["ideas"], {"id": "x", "text": "no uid"}]}
        with self.assertRaisesRegex(WorkRefused, "nothing was imported: ideas entry 2"):
            other.transfer.import_file(bad)
        self.assertEqual(self.view(other), {"tasks": [], "ideas": [], "work_error": None})

    def test_what_is_not_an_export_of_this_version_is_refused(self):
        exported = self.filled()
        doubled = {**exported, "ideas": [exported["ideas"][0], exported["ideas"][0]]}
        for document, reason in (([], "not a tasks and ideas file"), ({"format": "other"}, "not a tasks and ideas file"),
                                 ({**exported, "version": 2}, "different version"),
                                 ({**exported, "tasks": None}, "no list of tasks"), (doubled, "same id twice")):
            with self.subTest(reason=reason), self.assertRaisesRegex(WorkRefused, reason):
                self.work.transfer.import_file(document)


class Schema(WorkCase):
    def version(self) -> int:
        connection = sqlite3.connect(self.folder / FILE_NAME)
        try:
            return connection.execute("PRAGMA user_version").fetchone()[0]
        finally:
            connection.close()

    def test_the_file_carries_its_version_and_the_columns_the_app_uses(self):
        self.view()
        connection = sqlite3.connect(self.folder / FILE_NAME)
        try:
            columns = {table: [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
                       for table in ("tasks", "steps", "ideas")}
        finally:
            connection.close()
        self.assertEqual(self.version(), SCHEMA_VERSION)
        self.assertEqual(columns, {
            "tasks": ["uid", "title", "state", "due", "repo_path", "repo_name", "created_at", "updated_at"],
            "steps": ["id", "task_uid", "text", "done"], "ideas": ["uid", "text", "created_at"]})

    def test_a_file_from_a_newer_version_is_reported_and_left_alone(self):
        connection = sqlite3.connect(self.folder / FILE_NAME)
        connection.execute("PRAGMA user_version = 99")
        connection.close()
        before = (self.folder / FILE_NAME).read_bytes()
        shown = self.view()
        self.assertIn("newer version", shown["work_error"])
        self.assertEqual(shown["tasks"], [])
        with self.assertRaises(WorkUnavailable):
            self.work.add_task("Ship")
        self.assertEqual((self.folder / FILE_NAME).read_bytes(), before)

    def test_a_damaged_file_is_reported_and_left_alone(self):
        (self.folder / FILE_NAME).write_bytes(b"this is not a database" * 200)
        self.assertIn(FILE_NAME, self.view()["work_error"])
        with self.assertRaises(WorkUnavailable):
            self.work.add_idea("dark mode")
        self.assertEqual((self.folder / FILE_NAME).read_bytes(), b"this is not a database" * 200)


class PageLimits(unittest.TestCase):
    def test_the_page_stops_at_the_same_limits_as_the_server(self):
        static = ROOT / "static"
        self.assertIn(f"TEXT_MAX = {TEXT_MAX};", (static / "work-render.js").read_text(encoding="utf-8"))
        self.assertIn("MAX_IMPORT_BYTES = 5 * 1024 * 1024;", (static / "work.js").read_text(encoding="utf-8"))
        self.assertEqual(MAX_FILE_BYTES, 5 * 1024 * 1024)
        page = (static / "index.html").read_text(encoding="utf-8")
        self.assertEqual(page.count(f'maxlength="{TEXT_MAX}"'), 2)


GOOD = {"title": "Ship", "state": "open", "due": "2027-03-05", "project": "shop", "text": "test", "step": 1, "done": True}


class HostileWork(FuzzCase, WorkCase):
    """Any value in any field, and any mangled file, is refused with a reason or kept: never another error."""

    def test_any_value_is_refused_or_kept(self):
        self.work.add_task("Ship")
        task_id = self.only_task()["id"]

        def make(rng: random.Random) -> tuple:
            values = mutate(rng, GOOD) if rng.random() < 0.7 else junk(rng)
            return rng.choice((task_id, junk(rng))), values if isinstance(values, dict) else {"title": values, "text": values}

        def check(case: tuple) -> None:
            uid, values = case
            for call in (lambda: self.work.add_task(values.get("title"), values.get("project"), values.get("due")),
                         lambda: self.work.update_task(uid, values),
                         lambda: self.work.add_step(uid, values.get("text")),
                         lambda: self.work.set_step(uid, values.get("step"), values.get("done")),
                         lambda: self.work.remove_step(uid, values.get("step")),
                         lambda: self.work.add_idea(values.get("text")),
                         lambda: self.work.promote_idea(uid)):
                try:
                    call()
                except WorkRefused:
                    pass
            self.assertIsNone(self.view()["work_error"])

        self.fuzz(150, make, check)

    def test_any_mangled_file_is_refused_whole_or_taken(self):
        self.work.add_task("Ship", "shop")
        self.work.add_step(self.only_task()["id"], "test")
        self.work.add_idea("dark mode")
        exported = self.work.transfer.export()

        def check(document: object) -> None:
            other = self.work_in(self.folder / "other")
            (self.folder / "other" / FILE_NAME).unlink(missing_ok=True)
            try:
                other.transfer.import_file(document)
            except WorkRefused:
                self.assertEqual(self.view(other)["tasks"] + self.view(other)["ideas"], [])
            else:
                json.dumps(other.transfer.export(), allow_nan=False)

        self.fuzz(150, lambda rng: mutate(rng, exported), check)


if __name__ == "__main__":
    unittest.main()
