"""Tasks and ideas asked for over HTTP, as the page asks, against a whole running app."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from hub.http.routes import MAX_BODY_BYTES
from hub.work.database import FILE_NAME
from tests.live_hub import LiveHub, git, make_repository

CHANGES = ("/api/tasks/add", "/api/tasks/update", "/api/tasks/remove", "/api/tasks/steps/add", "/api/tasks/steps/set",
           "/api/tasks/steps/remove", "/api/ideas/add", "/api/ideas/remove", "/api/ideas/promote", "/api/work/import")


class HubCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.data = self.folder / "data"
        self.hub = self.started(self.data)

    def started(self, data: Path) -> LiveHub:
        hub = LiveHub(data)
        self.addCleanup(hub.close)
        return hub

    def with_repository(self, name: str = "shop") -> dict:
        make_repository(self.folder / "code" / name, {"README.md": f"# {name}\n"})
        self.hub.expect("/api/roots/add", {"path": str(self.folder / "code")})
        [project] = self.hub.expect("/api/scan", {})["projects"]
        return project


class Routes(HubCase):
    def test_a_task_is_added_beside_its_repository_changed_ticked_and_removed(self):
        project = self.with_repository()
        [task] = self.hub.expect("/api/tasks/add", {"title": "Ship", "project": project["id"]})["tasks"]
        self.assertEqual(task["project_id"], project["id"])
        [task] = self.hub.expect("/api/tasks/steps/add", {"id": task["id"], "text": "test"})["tasks"]
        step = task["steps"][0]["id"]
        [task] = self.hub.expect("/api/tasks/steps/set", {"id": task["id"], "step": step, "done": True})["tasks"]
        self.assertTrue(task["steps"][0]["done"])
        [task] = self.hub.expect("/api/tasks/steps/remove", {"id": task["id"], "step": step})["tasks"]
        [task] = self.hub.expect("/api/tasks/update", {"id": task["id"], "state": "waiting", "due": "2027-03-05"})["tasks"]
        self.assertEqual((task["steps"], task["state"], task["due"]), ([], "waiting", "2027-03-05"))
        self.assertEqual(self.hub.expect("/api/tasks/remove", {"id": task["id"]})["tasks"], [])

    def test_an_idea_is_saved_made_into_a_task_or_removed(self):
        self.hub.expect("/api/ideas/add", {"text": "dark mode"})
        dark, = self.hub.expect("/api/state")["ideas"]
        state = self.hub.expect("/api/ideas/promote", {"id": dark["id"]})
        self.assertEqual(([task["title"] for task in state["tasks"]], state["ideas"]), (["dark mode"], []))
        [idea] = self.hub.expect("/api/ideas/add", {"text": "gift cards"})["ideas"]
        self.assertEqual(self.hub.expect("/api/ideas/remove", {"id": idea["id"]})["ideas"], [])

    def test_a_refusal_says_why_and_an_item_that_is_gone_is_not_found(self):
        status, answer = self.hub.ask("/api/tasks/add", {"title": "  "})
        self.assertEqual((status, answer), (409, {"error": "the task is empty"}))
        self.assertEqual(self.hub.ask("/api/tasks/remove", {"id": "nope"})[0], 404)

    def test_every_new_route_needs_the_launch_token(self):
        port = self.hub._launch.port  # noqa: SLF001 - asked here as a stranger, without the token
        # An empty body: a refused request's body is never read, and Windows then drops the connection.
        for path, body in [(path, b"") for path in CHANGES] + [("/api/work/export", None)]:
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body), timeout=30)  # noqa: S310 - this machine
            self.assertEqual(refused.exception.code, 401)
            refused.exception.close()

    def test_an_export_goes_back_in_through_the_import_route_without_doubling(self):
        self.hub.expect("/api/tasks/add", {"title": "Ship"})
        self.hub.expect("/api/ideas/add", {"text": "dark mode"})
        exported = self.hub.expect("/api/work/export")
        other = self.started(self.folder / "other")
        self.assertEqual(other.expect("/api/work/import", exported)["imported"]["tasks_added"], 1)
        again = other.expect("/api/work/import", exported)
        self.assertEqual(again["imported"], {"tasks_added": 0, "ideas_added": 0, "already_here": 2, "kept_yours": 0})
        self.assertEqual((len(again["tasks"]), len(again["ideas"])), (1, 1))
        self.assertEqual(other.expect("/api/work/export"), exported)

    def test_only_the_import_takes_a_body_larger_than_a_small_object(self):
        large = [{"uid": f"i{number}", "text": "x" * 400, "created_at": 1} for number in range(300)]
        document = {"format": "cs-powerhouse-hub-work", "version": 1, "tasks": [], "ideas": large}
        self.assertGreater(len(json.dumps(document)), MAX_BODY_BYTES)
        self.assertEqual(self.hub.expect("/api/work/import", document)["imported"]["ideas_added"], 300)
        status, answer = self.hub.ask("/api/ideas/add", {"text": "x" * MAX_BODY_BYTES})
        self.assertEqual(status, 400)
        self.assertIn(str(MAX_BODY_BYTES), answer["error"])

    def test_the_alert_list_follows_the_repository(self):
        project = self.with_repository()
        [line] = self.hub.expect("/api/state")["alerts"]
        self.assertEqual((line["about"], line["what"]), (project["name"], "no origin remote"))
        self.assertIn("Add a remote", line["action"])
        # When the repository is given a remote and pushed, and the folder scanned again, the line is gone
        repository = self.folder / "code" / "shop"
        git(self.folder, "init", "-q", "--bare", "origin.git")
        git(repository, "remote", "add", "origin", str(self.folder / "origin.git"))
        git(repository, "push", "-q", "-u", "origin", "main")
        self.assertEqual(self.hub.expect("/api/scan", {})["alerts"], [])


class Upgrade(HubCase):
    def test_a_data_folder_without_the_new_file_keeps_its_folders_services_and_logs(self):
        """A 0.3.0 data folder is this one with no `work.sqlite3`: the other files have not changed."""
        launch = json.dumps({"configurations": [{"name": "web", "runtimeExecutable": "python", "port": 8765}]})
        make_repository(self.folder / "code" / "shop", {".claude/launch.json": launch})
        self.hub.expect("/api/roots/add", {"path": str(self.folder / "code")})
        before = self.hub.expect("/api/scan", {})
        logs = self.data / "logs"
        logs.mkdir(exist_ok=True)
        (logs / "kept.log").write_text("an old line\n", encoding="utf-8")
        self.hub.close()
        (self.data / FILE_NAME).unlink(missing_ok=True)
        kept = {path.name: path.read_bytes() for path in self.data.glob("*.json") if path.name != "launch.json"}
        # When the new version starts over it
        after = self.started(self.data).expect("/api/state")
        # Then it has an empty task list and everything it had before
        self.assertEqual((after["tasks"], after["ideas"], after["work_error"]), ([], [], None))
        self.assertEqual(after["roots"], before["roots"])
        self.assertEqual([service["id"] for service in after["services"]], [service["id"] for service in before["services"]])
        self.assertEqual({name: (self.data / name).read_bytes() for name in kept}, kept)
        self.assertEqual((logs / "kept.log").read_text(encoding="utf-8"), "an old line\n")


if __name__ == "__main__":
    unittest.main()
