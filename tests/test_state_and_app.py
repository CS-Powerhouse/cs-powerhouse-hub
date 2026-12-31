"""The state a service is shown in, the operations the page asks for, and the files the page is served from."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from hub.app import HubApp, OperationRefused, UnknownService
from hub.data.store import Store
from hub.http.routes import ApiRoutes, BadRequest, StaticFiles
from hub.process.supervisor import SupervisorError
from hub.scan.hygiene import HygieneDetector
from hub.scan.inventory import Inventory
from hub.services.manifest import LaunchManifest
from tests.test_scan import FakeGit, make_repo
from hub.state import CRASHED, OCCUPIED, RUNNING, STOPPED, UNKNOWN, StateBuilder

SERVICE = {"id": "app::web", "name": "web", "port": 8100, "executable": "node", "args": ["C:/code/app/server.js"],
           "path": "C:/code/app", "project": "app", "project_id": "app"}


class FakeSockets:
    def __init__(self, listening: dict[int, int] | None) -> None:
        self.listening = listening

    def listening_ports(self) -> dict[int, int] | None:
        return self.listening


class FakeProcesses:
    def __init__(self, described: dict[int, dict]) -> None:
        self.described = described
        self.asked: list[Any] = []

    def describe(self, pids: Any) -> dict[int, dict]:
        self.asked.append(list(pids))
        return self.described


class FakeLaunches:
    def __init__(self, records: dict | None = None, crashes: dict | None = None) -> None:
        self._records = records or {}
        self._crashes = crashes or {}
        self.started: list[str] = []
        self.held: list[str] = []
        self.refuse: str | None = None

    def records(self) -> dict:
        return self._records

    def crashes(self) -> dict:
        return self._crashes

    def detect_exits(self, listening: dict | None = None) -> list[str]:
        return []

    def start(self, service: dict) -> dict:
        if self.refuse:
            raise SupervisorError(self.refuse)
        self.started.append(service["id"])
        return {"service_id": service["id"]}

    def hold(self, service_id: str) -> None:
        self.held.append(service_id)

    def stop(self, service: dict) -> bool:
        return True


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.store.snapshot.write({"generated_at": 1.0, "projects": [
            {"id": "app", "name": "app", "path": "C:/code/app", "git": None, "services": [SERVICE]}]})


class ServiceStateTests(StoreCase):
    def state_of(self, listening: dict[int, int] | None, described: dict[int, dict] | None = None,
                 launches: FakeLaunches | None = None) -> str:
        builder = StateBuilder(self.store, launches or FakeLaunches(), FakeSockets(listening),
                               FakeProcesses(described or {}))
        return builder.service_states([SERVICE])[0]["state"]

    def test_a_free_port_is_stopped(self) -> None:
        self.assertEqual(self.state_of({}), STOPPED)

    def test_a_free_port_after_an_unasked_exit_is_crashed(self) -> None:
        self.assertEqual(self.state_of({}, launches=FakeLaunches(crashes={"app::web": {}})), CRASHED)

    def test_a_port_held_by_the_services_own_program_is_running(self) -> None:
        process = {"cmdline": "node C:/code/app/server.js", "name": "node.exe"}
        self.assertEqual(self.state_of({8100: 42}, {42: process}), RUNNING)

    def test_a_port_held_by_another_program_is_occupied(self) -> None:
        process = {"cmdline": "C:/other/tool.exe --serve", "name": "tool.exe"}
        self.assertEqual(self.state_of({8100: 42}, {42: process}), OCCUPIED)

    def test_the_program_this_app_started_is_running_even_when_windows_is_too_busy_to_describe_it(self) -> None:
        launches = FakeLaunches({"app::web": {"pid": 42, "started_at": 1000.0}})
        self.assertEqual(self.state_of({8100: 42}, {}, launches), RUNNING)

    def test_a_program_known_only_by_a_name_two_repositories_declare_is_occupied(self) -> None:
        # given two repositories that both run `server.py`, and one such program that says nothing of where it is from
        ours = {**SERVICE, "args": ["server.py"]}
        theirs = {**ours, "id": "shop::web", "path": "C:/code/shop", "project": "shop", "project_id": "shop"}
        process = {"cmdline": "node server.py", "name": "node.exe"}
        builder = StateBuilder(self.store, FakeLaunches(), FakeSockets({8100: 42}), FakeProcesses({42: process}))
        # then alone it is ours, and with both declared neither claims it
        self.assertEqual([each["state"] for each in builder.service_states([ours])], [RUNNING])
        self.assertEqual([each["state"] for each in builder.service_states([ours, theirs])], [OCCUPIED, OCCUPIED])

    def test_another_program_wearing_the_started_ones_process_id_is_occupied(self) -> None:
        # Given a program created long before this app started its own
        launches = FakeLaunches({"app::web": {"pid": 42, "started_at": 100000.0}})
        process = {"cmdline": "C:/other/tool.exe --serve", "name": "tool.exe", "created": 1000.0}
        self.assertEqual(self.state_of({8100: 42}, {42: process}, launches), OCCUPIED)

    def test_sockets_that_cannot_be_read_make_every_service_unknown_not_stopped(self) -> None:
        self.assertEqual(self.state_of(None), UNKNOWN)

    def test_the_machine_is_asked_once_for_every_service(self) -> None:
        processes = FakeProcesses({})
        StateBuilder(self.store, FakeLaunches(), FakeSockets({8100: 1, 8200: 2}), processes).service_states(
            [SERVICE, {**SERVICE, "id": "app::api", "port": 8200}])
        self.assertEqual(processes.asked, [[1, 2]])


class HubAppTests(StoreCase):
    def make_app(self, launches: FakeLaunches, windows: bool = True) -> HubApp:
        builder = StateBuilder(self.store, launches, FakeSockets({}), FakeProcesses({}))
        return HubApp(self.store, launches, Inventory.__new__(Inventory), builder,  # type: ignore[arg-type]
                      windows=windows)

    def test_starting_a_service_off_windows_is_refused_and_starts_nothing(self) -> None:
        # Given a machine that is not Windows, where the Hub could start a service but never find or stop it
        launches = FakeLaunches()
        # When the person presses Start, then it says why and nothing was started
        with self.assertRaisesRegex(OperationRefused, "Windows only"):
            self.make_app(launches, windows=False).start("app::web")
        self.assertEqual(launches.started, [])

    def test_starting_a_service_the_last_scan_did_not_find_is_refused(self) -> None:
        launches = FakeLaunches()
        with self.assertRaises(UnknownService):
            self.make_app(launches).start("app::nothing")
        self.assertEqual(launches.started, [])

    def test_a_supervisor_refusal_reaches_the_page_as_its_reason(self) -> None:
        launches = FakeLaunches()
        launches.refuse = "web is already running"
        with self.assertRaisesRegex(OperationRefused, "already running"):
            self.make_app(launches).start("app::web")

    def test_a_program_that_is_not_installed_is_named_with_what_to_do_about_it(self) -> None:
        # Given a service whose program is not on this machine (Windows says only "cannot find the file")
        launches = FakeLaunches()
        launches.refuse = "[WinError 2] The system cannot find the file specified"
        # When the person presses Start, then the reason names the program and the file to fix
        with self.assertRaises(OperationRefused) as caught:
            self.make_app(launches).start("app::web")
        message = str(caught.exception)
        self.assertIn("'node'", message)
        self.assertIn("not installed", message)
        self.assertIn(".claude/launch.json", message)
        self.assertNotIn("WinError", message)

    def test_stopping_holds_the_service_so_nothing_restarts_it(self) -> None:
        launches = FakeLaunches()
        self.make_app(launches).stop("app::web")
        self.assertEqual(launches.held, ["app::web"])


class ScanKeepsIdsTests(StoreCase):
    def test_a_second_scan_gives_each_repository_the_id_the_first_gave_it(self) -> None:
        # given two same-named repositories, scanned once through the app
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        for folder in ("one", "two"):
            make_repo(root / folder / "site")
        app = HubApp(self.store, FakeLaunches(), Inventory(FakeGit(), LaunchManifest(), HygieneDetector()),  # type: ignore[arg-type]
                     StateBuilder(self.store, FakeLaunches(), FakeSockets({}), FakeProcesses({})))
        app.add_root(str(root / "one"))
        app.add_root(str(root / "two"))
        before = {project["path"]: project["id"] for project in self.store.snapshot.read()["projects"]}
        # when a same-named repository that would sort first appears and the app scans again
        make_repo(root / "zero" / "site")
        app.add_root(str(root / "zero"))
        # then the first two are still told apart by the ids they had
        after = {project["path"]: project["id"] for project in self.store.snapshot.read()["projects"]}
        self.assertEqual({path: after[path] for path in before}, before)


class FakeIssues:
    """Stands in for `IssueFetcher`: records how it was asked and answers a failure for every repository."""

    asked_ttl: list[int] = []

    @classmethod
    def refresh(cls, slugs: list[str], cache: object, ttl: int = 900) -> dict:
        cls.asked_ttl.append(ttl)
        return {slug: {"checked_at": 1.0, "error": "gh unavailable"} for slug in slugs}


class IssueRefreshTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.store.snapshot.write({"generated_at": 1.0, "projects": [
            {"id": "app", "name": "app", "path": "C:/code/app", "services": [],
             "git": {"remote": "https://github.com/someone/app.git"}},
            {"id": "local", "name": "local", "path": "C:/code/local", "services": [], "git": {"remote": None}}]})
        FakeIssues.asked_ttl = []
        launches = FakeLaunches()
        builder = StateBuilder(self.store, launches, FakeSockets({}), FakeProcesses({}))
        self.app = HubApp(self.store, launches, Inventory.__new__(Inventory), builder, FakeIssues)  # type: ignore[arg-type]

    def test_a_press_asks_github_now_however_recently_it_was_asked(self) -> None:
        self.app.refresh_issues()
        self.assertEqual(FakeIssues.asked_ttl, [0])

    def test_the_answer_says_how_many_were_asked_and_which_failed_and_why(self) -> None:
        # Given one repository on GitHub and gh that cannot be run, when Refresh is pressed
        outcome = self.app.refresh_issues()["issue_refresh"]
        # Then the page is told one was asked and it failed, not that GitHub was read
        self.assertEqual(outcome, {"asked": 1, "failed": [{"slug": "someone/app", "error": "gh unavailable"}]})


class ApiRoutesTests(unittest.TestCase):
    def test_a_log_offset_that_is_not_a_number_is_a_bad_request_not_an_internal_error(self) -> None:
        routes = ApiRoutes(HubApp.__new__(HubApp))
        with self.assertRaises(BadRequest):
            routes.get("/api/services/log")({"id": ["app::web"], "offset": ["abc"]})


class StaticFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "static").mkdir()
        (self.root / "static" / "index.html").write_text("<!doctype html>", encoding="utf-8")
        (self.root / "secret.txt").write_text("not served", encoding="utf-8")
        self.files = StaticFiles(self.root / "static")

    def test_the_page_is_served_at_the_root(self) -> None:
        self.assertEqual(self.files.find("/"), (self.root / "static" / "index.html").resolve())

    def test_the_design_system_page_has_its_own_address(self) -> None:
        (self.root / "static" / "design-system.html").write_text("<!doctype html>", encoding="utf-8")
        self.assertEqual(self.files.find("/design-system"), (self.root / "static" / "design-system.html").resolve())

    def test_a_path_out_of_the_static_folder_is_not_served(self) -> None:
        for path in ("/static/../secret.txt", "/static/..%2Fsecret.txt", "/secret.txt", "/static/sub/x.js"):
            with self.subTest(path=path):
                self.assertIsNone(self.files.find(path))


if __name__ == "__main__":
    unittest.main()
