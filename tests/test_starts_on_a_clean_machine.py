"""The app starts on a machine that has nothing but Python, sturdykit and git.

Given an empty home folder, an empty data folder and nothing importable beyond the standard
library, sturdykit and this repository,
when `server.py` starts, then its health route answers, its API refuses a caller with
no token, and answers the one holding the launch link's token. This is the check that
fails the day a change makes the app need something a stranger's machine does not have.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from pathlib import Path

from hub.identity import VERSION
from process_stop import STOPPED, stop_and_wait

ROOT = Path(__file__).resolve().parents[1]
#: All the child may import beyond the standard library: what requirements.txt installs, and this repo.
ALLOWED_PACKAGES = ("sturdykit", "hub")
START_TIMEOUT_SECONDS = 30
REQUEST_TIMEOUT_SECONDS = 10

#: Run in the child: refuse every package a clean machine would not have, then run server.py.
_LAUNCHER = """
import runpy, sys
allowed = set(sys.stdlib_module_names) | set(sys.argv[1].split(","))
class RefuseTheRest:
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top not in allowed and not top.startswith("_"):
            raise ImportError(name + " is not on a clean machine")
        return None
sys.meta_path.insert(0, RefuseTheRest())
sys.argv = ["server.py", "--port", "0"]
runpy.run_path("server.py", run_name="__main__")
"""


class StartsOnACleanMachine(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.data = Path(folder.name) / "data"
        self.home.mkdir()
        environment = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH",)}
        environment.update({
            "USERPROFILE": str(self.home),
            "HOME": str(self.home),
            "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
            "CSP_HUB_DATA_DIR": str(self.data),
        })
        self.process = subprocess.Popen(  # noqa: S603 - this interpreter and a fixed script
            [sys.executable, "-c", _LAUNCHER, ",".join(ALLOWED_PACKAGES)],
            cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.launch: dict = {}
        self.addCleanup(self._stop)
        self.launch = self._wait_for_launch()

    def _stop(self) -> None:
        stop_and_wait(self.process, self.launch.get("pid"))
        if self.process.stdout:
            self.process.stdout.close()

    def _wait_for_launch(self) -> dict:
        launch_file = self.data / "launch.json"
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                output = self.process.stdout.read().decode("utf-8", "replace") if self.process.stdout else ""
                self.fail(f"server.py exited with {self.process.returncode}:\n{output}")
            try:
                return json.loads(launch_file.read_text(encoding="utf-8"))
            except (FileNotFoundError, PermissionError):
                # Not there yet, or Windows is still moving it into place and refuses a reader meanwhile.
                time.sleep(0.1)
        self.fail("server.py did not write its launch link")

    def _get(self, path: str, token: str | None = None) -> tuple[int, dict]:
        request = urllib.request.Request(f"http://127.0.0.1:{self.launch['port']}{path}")
        if token:
            request.add_header("X-Hub-Token", token)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310 - loopback only
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    def test_stopping_waits_for_the_app_itself_to_exit(self) -> None:
        # Given a running app, when the test stops it
        self._stop()
        # Then the process doing the work was the one ended, and it has gone
        self.assertEqual(self.process.returncode, STOPPED)

    def test_the_health_route_answers_without_any_estate(self) -> None:
        # Given a clean machine (setUp), when health is asked
        status, body = self._get("/api/health")
        # Then it is up
        self.assertEqual((status, body), (200, {"ok": True}))

    def test_the_api_refuses_a_caller_without_the_launch_token(self) -> None:
        status, body = self._get("/api/state")
        self.assertEqual(status, 401)
        self.assertIn("token", body["error"])

    def _token_from_console(self) -> str:
        """The token in the link the app prints for its person: the one place it is written."""
        assert self.process.stdout is not None
        for _ in range(20):
            line = self.process.stdout.readline().decode("utf-8", "replace")
            if "#token=" in line:
                return line.split("#token=", 1)[1].strip()
        self.fail("server.py never printed its launch link")

    def test_the_launch_file_names_the_address_but_not_the_token(self) -> None:
        # Given a launch, when its record in the data folder is read, then a program that reads
        # files cannot learn the token from it; only the console and the browser hold it
        token = self._token_from_console()
        self.assertNotIn(token, (self.data / "launch.json").read_text(encoding="utf-8"))
        self.assertNotIn("#token", self.launch["url"])

    def test_the_api_answers_the_holder_of_the_launch_link(self) -> None:
        # Given the token from the launch link's fragment
        self.assertTrue(self.launch["token_required"])
        token = self._token_from_console()
        # When the state is asked with it
        status, body = self._get("/api/state", token)
        # Then it answers, with nothing scanned on a fresh machine
        self.assertEqual(status, 200)
        self.assertEqual((body["product"], body["version"], body["roots"], body["projects"]),
                         ("CS Powerhouse Hub", VERSION, [], []))

    def test_nothing_is_written_to_the_home_folder(self) -> None:
        # The data folder is the only place this app writes; a home folder it fills is an estate it assumes.
        self._get("/api/health")
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
