"""The documents in the data folder, hand-edited into the wrong shape: each reads as what is usable, never raises."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hub.data.store import Store


class WrongShapes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def store_with(self, name: str, content) -> Store:
        (self.dir / name).write_text(json.dumps(content), encoding="utf-8")
        return Store(self.dir)

    def test_supervised_keeps_well_formed_records_and_drops_the_rest(self):
        good = {"pid": 42, "port": 8000}
        store = self.store_with("supervised.json", {
            "running": {"ok": good, "str": "x", "list": [1], "badpid": {"pid": "x"}, "nopid": {}},
            "crashed": {"ok": {"crashed_at": 5}, "str": "x", "stamp": {"crashed_at": "x"}},
            "last_exit": {"ok": {"count": 2}, "str": "x"},
            "held": {"ok": 1.5, "str": "x", "list": [1]},
        })
        data = store.supervised.read()
        self.assertEqual(data["running"], {"ok": good})
        self.assertEqual(data["crashed"], {"ok": {"crashed_at": 5}})
        self.assertEqual(data["last_exit"], {"ok": {"count": 2}})
        self.assertEqual(data["held"], {"ok": 1.5})

    def test_supervised_sections_of_the_wrong_kind_read_as_empty(self):
        store = self.store_with("supervised.json", {"running": [], "crashed": "x", "last_exit": None, "held": 3})
        data = store.supervised.read()
        self.assertEqual((data["running"], data["crashed"], data["last_exit"], data["held"]), ({}, {}, {}, {}))

    def test_a_snapshot_keeps_only_projects_the_page_can_draw(self):
        project = {"id": "a", "name": "a", "path": "C:/a", "git": {"branch": "main"}, "services": [{"id": "a/web"}]}
        store = self.store_with("snapshot.json", {"projects": [
            project, 1, "x", None, {"id": 1}, {"id": "b"},
            {"id": "c", "name": "c", "path": "C:/c", "git": "y", "services": [3, {"id": "c/web"}, {"name": "no id"}]},
        ]})
        projects = store.snapshot.read()["projects"]
        self.assertEqual([item["id"] for item in projects], ["a", "c"])
        self.assertEqual(projects[0], project)
        self.assertIsNone(projects[1]["git"])
        self.assertEqual(projects[1]["services"], [{"id": "c/web"}])

    def test_the_previous_snapshot_is_cleaned_the_same_way(self):
        store = self.store_with("snapshot.previous.json", {"projects": "x"})
        self.assertEqual(store.previous_snapshot.read()["projects"], [])

    def test_the_issue_cache_drops_entries_it_cannot_age(self):
        store = self.store_with("issues.json", {
            "o/ok": {"open": 2, "checked_at": 10.0}, "o/str": "x", "o/list": [1], "o/null": None,
            "o/stamp": {"open": 1, "checked_at": "x"}, "o/open": {"open": "many", "checked_at": 3},
        })
        data = store.issues.read()
        self.assertEqual(data["o/ok"], {"open": 2, "checked_at": 10.0})
        self.assertEqual(sorted(data), ["o/ok", "o/open", "o/stamp"])
        self.assertEqual(data["o/stamp"]["checked_at"], 0)
        self.assertIsNone(data["o/open"]["open"])

    def test_a_cleaned_document_still_updates_in_place(self):
        store = self.store_with("supervised.json", {"running": {"ok": {"pid": 1}, "bad": "x"}})
        store.supervised.update(lambda data: {**data, "held": {"ok": 2.0}})
        on_disk = json.loads((self.dir / "supervised.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["running"], {"ok": {"pid": 1}})
        self.assertEqual(on_disk["held"], {"ok": 2.0})


if __name__ == "__main__":
    unittest.main()
