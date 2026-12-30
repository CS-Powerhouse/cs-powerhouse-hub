"""Starting the app the way the README says to: `python server.py` with its options, as a real process.

Each test reads what the console tells the person and then does what they would: opens the link.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from live_hub import free_port
from process_stop import STOPPED, stop_and_wait

ROOT = Path(__file__).resolve().parents[1]
START_SECONDS = 45
REQUEST_SECONDS = 30


class CommandLineCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name) / "data"
        #: For each app that showed its link, the id it recorded for itself.
        self.working_pids: dict[subprocess.Popen[str], int] = {}

    def run_app(self, *options: str, **environment: str) -> subprocess.Popen[str]:
        """`python server.py` with `options`, its data in this test's own folder."""
        app = subprocess.Popen(  # noqa: S603 - this interpreter and this repository's server.py
            [sys.executable, "server.py", *options], cwd=ROOT, text=True, encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "CSP_HUB_DATA_DIR": str(self.data), **environment},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.addCleanup(self.end, app)
        return app

    def end(self, app: subprocess.Popen[str]) -> None:
        stop_and_wait(app, self.working_pids.get(app))
        app.communicate()

    def link(self, app: subprocess.Popen[str]) -> str:
        """The link the console shows; what the app said instead when it shows none in time."""
        # The log on stderr is drained so a full pipe never holds the app up.
        threading.Thread(target=app.stderr.read, daemon=True).start()
        line = self.next_line(app)
        self.assertIn("CS Powerhouse Hub is running. Open: http://127.0.0.1:", line)
        self.working_pids[app] = json.loads((self.data / "launch.json").read_text(encoding="utf-8"))["pid"]
        return line.split("Open: ", 1)[1].strip()

    def next_line(self, app: subprocess.Popen[str]) -> str:
        """The console's next line; a failure, never a hang, when it prints none in time."""
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: lines.put(app.stdout.readline()), daemon=True).start()
        try:
            return lines.get(timeout=START_SECONDS)
        except queue.Empty:
            self.fail(f"the app printed nothing more in {START_SECONDS} seconds")

    def refusal(self, app: subprocess.Popen[str]) -> str:
        """What the app says when it will not start."""
        _, errors = app.communicate(timeout=START_SECONDS)
        self.assertNotEqual(app.returncode, 0)
        return errors

    @staticmethod
    def status(url: str, token: str | None = None) -> int:
        request = urllib.request.Request(url, headers={"X-Hub-Token": token} if token else {})  # noqa: S310 - this machine only
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_SECONDS) as response:  # noqa: S310 - this machine only
                return response.status
        except urllib.error.HTTPError as error:
            return error.code


class StartingTheAppTests(CommandLineCase):
    def test_each_start_shows_a_link_on_the_port_asked_for_and_an_old_link_no_longer_works(self) -> None:
        # Given the app was started on a chosen port, opened and closed
        port = free_port()
        first = self.run_app("--port", str(port))
        old = urlsplit(self.link(first))
        old_token = old.fragment.removeprefix("token=")
        state = f"http://127.0.0.1:{port}/api/state"
        self.assertEqual(old.port, port)
        self.assertEqual(self.status(state, old_token), 200)
        self.end(first)
        # When it is started again on that port
        new_token = urlsplit(self.link(self.run_app("--port", str(port)))).fragment.removeprefix("token=")
        # Then the new link opens it, and the old one and the bare address do not
        self.assertEqual([self.status(state, token) for token in (new_token, old_token, None)], [200, 401, 401])

    def test_with_the_token_off_the_bare_address_works_and_the_console_warns(self) -> None:
        app = self.run_app("--port", "0", "--no-token")
        address = self.link(app)
        self.assertNotIn("token", address)
        self.assertEqual(self.status(f"{address.rstrip('/')}/api/state"), 200)
        self.assertIn("any program on this machine can drive it", self.next_line(app))


    def test_ending_the_app_waits_for_the_process_that_was_serving(self) -> None:
        app = self.run_app("--port", "0")
        self.link(app)
        self.end(app)
        self.assertEqual(app.returncode, STOPPED)


class RefusingToStartTests(CommandLineCase):
    def test_a_port_in_use_is_named_with_how_to_use_another(self) -> None:
        with socket.create_server(("127.0.0.1", 0)) as holder:
            port = str(holder.getsockname()[1])
            said = self.refusal(self.run_app("--port", port))
        self.assertIn(f"could not listen on port {port}", said)
        self.assertIn("--port 0", said)

    def test_a_design_system_setting_it_does_not_know_stops_the_start_and_says_what_it_takes(self) -> None:
        said = self.refusal(self.run_app("--port", "0", DESIGN_SYSTEM_PAGE="perhaps"))
        self.assertIn("DESIGN_SYSTEM_PAGE must be on or off", said)


if __name__ == "__main__":
    unittest.main()
