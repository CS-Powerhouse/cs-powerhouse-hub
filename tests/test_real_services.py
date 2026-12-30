"""Starting, watching and stopping a service for real, through the app's own API.

The promises: Start makes it Running and its output is in the log; Stop ends it and
everything it started; closing the Hub leaves it running and the next Hub can still stop
it; a program that ended by itself says so; a program the Hub does not recognize on the
service's port is reported, never stopped.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from hub.process import winjob
from live_hub import PROGRAM, LiveHub, answers, free_port, make_repository, start_program, wait_until
from process_stop import STOPPED, stop_and_wait


@unittest.skipUnless(sys.platform == "win32", "starting and stopping services is Windows only")
class RealServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.port, self.helper_port = free_port(), free_port()
        self.hub = self.open_hub()

    def open_hub(self) -> LiveHub:
        hub = LiveHub(self.folder / "data")
        self.addCleanup(hub.close)
        return hub

    def declare(self, port: int | None, helper: str = "later") -> str:
        """Given a repository declaring the test program; answers the service's id."""
        entry = {"name": "shop", "runtimeExecutable": sys.executable,
                 "runtimeArgs": ["shop.py", str(self.port), str(self.helper_port), helper]}
        if port is not None:
            entry["port"] = port
        manifest = json.dumps({"version": "0.0.1", "configurations": [entry]})
        make_repository(self.folder / "work" / "corner-shop", {"shop.py": PROGRAM, ".claude/launch.json": manifest})
        self.hub.expect("/api/roots/add", {"path": str(self.folder / "work")})
        self.addCleanup(self.end_what_is_left)
        return self.hub.service()["id"]

    def end_what_is_left(self) -> None:
        for port in (self.port, self.helper_port):
            self.visit(port, "/crash")

    @staticmethod
    def visit(port: int, path: str) -> None:
        """Asks the test program on `port`, if there is one, for a page; /crash ends it without an answer."""
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).close()
        except (urllib.error.URLError, OSError):
            pass

    def start(self, service_id: str) -> None:
        self.hub.expect("/api/services/start", {"id": service_id})
        wait_until("the service answering", lambda: answers(self.port))

    def start_with_helper(self, service_id: str) -> None:
        self.start(service_id)
        self.visit(self.port, "/helper")
        wait_until("its helper answering", lambda: answers(self.helper_port))

    def stop_ends_both(self, service_id: str) -> None:
        self.hub.expect("/api/services/stop", {"id": service_id})
        wait_until("the service gone", lambda: not answers(self.port))
        wait_until("its helper gone", lambda: not answers(self.helper_port))

    def test_start_runs_it_the_log_shows_its_output_and_stop_ends_it_and_what_it_started(self) -> None:
        service_id = self.declare(self.port)
        self.assertEqual(self.hub.service()["state"], "stopped")
        # When it is started, and starts a helper of its own
        self.start_with_helper(service_id)
        # Then it reads as running and the log holds what it printed
        self.hub.wait_for("running")
        self.assertIn(f"the shop is open on {self.port}", self.hub.expect(f"/api/services/log?id={service_id}&offset=0")["text"])
        # and a second copy is refused
        status, answer = self.hub.ask("/api/services/start", {"id": service_id})
        self.assertEqual(status, 409)
        self.assertIn("already running", answer["error"])
        # When it is stopped, then neither it nor its helper is there any more
        self.stop_ends_both(service_id)
        self.assertEqual(self.hub.service()["state"], "stopped")

    def test_stop_also_ends_a_helper_the_service_started_at_once(self) -> None:
        # Given a service whose first act is to start a helper, as a reloader or `npm run` does
        service_id = self.declare(self.port, helper="now")
        assign = winjob.assign

        def assign_late(job: int, pid: int) -> bool:
            # A busy machine: the helper is up before the Hub has taken hold of the service.
            wait_until("its helper answering", lambda: answers(self.helper_port))
            return assign(job, pid)

        with mock.patch.object(winjob, "assign", assign_late):
            self.start(service_id)
        self.stop_ends_both(service_id)

    def test_closing_the_hub_leaves_it_running_and_the_next_hub_can_stop_it(self) -> None:
        # Given a service started by one Hub, which is then closed
        service_id = self.declare(self.port)
        self.start_with_helper(service_id)
        self.hub.close()
        self.assertTrue(answers(self.port) and answers(self.helper_port))
        # When the Hub is started again, then it recognizes the service and stops all of it
        self.hub = self.open_hub()
        self.hub.wait_for("running")
        self.stop_ends_both(service_id)

    def test_a_service_that_ended_while_the_hub_was_closed_says_so(self) -> None:
        service_id = self.declare(self.port)
        self.start(service_id)
        self.hub.close()
        self.visit(self.port, "/crash")
        wait_until("its port free", lambda: not answers(self.port))
        self.hub = self.open_hub()
        self.assertEqual(self.hub.service()["state"], "crashed")
        self.assertIn("ran out of paper", self.hub.expect(f"/api/services/log?id={service_id}&offset=0")["text"])

    def test_a_service_that_ends_by_itself_says_so_while_the_hub_is_open(self) -> None:
        service_id = self.declare(self.port)
        self.start(service_id)
        self.hub.wait_for("running")
        # When the program ends with an error
        self.visit(self.port, "/crash")
        wait_until("its port free", lambda: not answers(self.port))
        # Then it is "Stopped on its own", its last words are in the log, and it can be started again
        self.assertEqual(self.hub.service()["state"], "crashed")
        self.assertIn("ran out of paper", self.hub.expect(f"/api/services/log?id={service_id}&offset=0")["text"])
        self.start(service_id)
        self.hub.wait_for("running")

    def test_a_service_with_no_port_stops_reading_as_running_once_it_has_ended(self) -> None:
        # Given a service that declares no port, so only its process says whether it runs
        service_id = self.declare(None)
        self.assertEqual(self.hub.service()["state"], "stopped")
        self.start(service_id)
        self.assertEqual(self.hub.service()["state"], "running")
        # When it ends, then it is not called running
        self.visit(self.port, "/crash")
        wait_until("its port free", lambda: not answers(self.port))
        self.assertEqual(self.hub.service()["state"], "crashed")

    def test_a_program_that_is_not_installed_is_refused_with_its_name(self) -> None:
        manifest = {"configurations": [{"name": "shop", "runtimeExecutable": "no-such-shop-program", "port": self.port}]}
        make_repository(self.folder / "work" / "corner-shop", {".claude/launch.json": json.dumps(manifest)})
        self.hub.expect("/api/roots/add", {"path": str(self.folder / "work")})
        status, answer = self.hub.ask("/api/services/start", {"id": self.hub.service()["id"]})
        self.assertEqual(status, 409)
        self.assertRegex(answer["error"], "no-such-shop-program.*is not installed or not on PATH")
        self.assertEqual(self.hub.service()["state"], "stopped")

    def test_a_service_started_by_hand_from_its_repository_is_recognized_and_can_be_stopped(self) -> None:
        # Given the service's own script, started in a console by its full path
        service_id = self.declare(self.port)
        by_hand, by_hand_pid = start_program(self.folder / "work" / "corner-shop", self.port)
        self.addCleanup(stop_and_wait, by_hand, by_hand_pid)
        # Then the Hub reads it as the service, and Stop ends it
        self.assertEqual(self.hub.service()["state"], "running")
        self.hub.expect("/api/services/stop", {"id": service_id})
        wait_until("the service gone", lambda: not answers(self.port))

    def test_another_program_on_the_port_is_reported_and_never_stopped(self) -> None:
        # Given a program the Hub knows nothing about, holding the port the service declares
        stranger, stranger_pid = start_program(self.folder / "elsewhere", self.port)
        self.addCleanup(stop_and_wait, stranger, stranger_pid)
        service_id = self.declare(self.port)
        # Then the service reads as occupied
        self.assertEqual(self.hub.service()["state"], "occupied")
        # and asking to stop it anyway is refused, with the other program untouched
        status, _ = self.hub.ask("/api/services/stop", {"id": service_id})
        self.assertEqual(status, 409)
        self.assertIsNone(stranger.poll())
        self.assertTrue(answers(self.port))

    def test_stopping_a_program_the_test_started_frees_its_port_before_returning(self) -> None:
        program, pid = start_program(self.folder / "elsewhere", self.port)
        stop_and_wait(program, pid)
        self.assertEqual(program.returncode, STOPPED)
        self.assertFalse(answers(self.port))


if __name__ == "__main__":
    unittest.main()
