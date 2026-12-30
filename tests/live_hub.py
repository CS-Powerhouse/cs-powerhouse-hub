"""A whole Hub running for a test, asked over HTTP as its page asks it.

Nothing is faked: the launch comes from `LaunchBuilder`, the port is a real one the
system picked, the data folder is the test's own, and a service it starts is a real
process. The repositories are made here too, so nothing on the machine is scanned,
started or stopped that the test did not make.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hub.http.server import LaunchBuilder
from hub.settings import Settings

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REQUEST_SECONDS = 120
#: How long a real process may take to come up or go away on a busy machine.
CHANGE_SECONDS = 90
POLL_SECONDS = 0.2
#: A program made for a test ends by itself after this long, so a test that dies leaves nothing behind.
PROGRAM_LIFETIME_SECONDS = 300

#: A small web program: `shop.py PORT HELPER_PORT now|later|never`. It starts a helper of its own, a second
#: copy holding the other port, at once or when asked for /helper, and ends with an error when asked for /crash.
PROGRAM = f"""
import os, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
port, helper_port, when = int(sys.argv[1]), sys.argv[2], sys.argv[3]
def start_helper():
    subprocess.Popen([sys.executable, __file__, helper_port, "0", "never"])
class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/crash":
            print("the shop ran out of paper", flush=True)
            os._exit(3)
        if self.path == "/helper":
            start_helper()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(str(os.getpid()).encode() if self.path == "/pid" else b"open")
    def log_message(self, *args):
        pass
if when == "now":
    start_helper()
threading.Timer({PROGRAM_LIFETIME_SECONDS}, os._exit, [0]).start()
server = HTTPServer(("127.0.0.1", port), Answer)
print("the shop is open on", port, flush=True)
server.serve_forever()
"""


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def answers(port: int) -> bool:
    """Whether anything accepts a connection on this port of this machine."""
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_until(what: str, happened: Callable[[], bool], seconds: float = CHANGE_SECONDS) -> None:
    """Returns once `happened()` is true; fails naming what never came."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if happened():
            return
        time.sleep(POLL_SECONDS)
    raise AssertionError(f"waited {seconds:g}s and never saw: {what}")


def git(folder: Path, *args: str) -> str:
    """Runs git in a test's repository with an identity of its own; answers what it printed."""
    who = ["-c", "user.name=Test", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
           "-c", "core.hooksPath=", "-c", "init.defaultBranch=main"]
    done = subprocess.run(["git", *who, *args], cwd=folder, check=True, capture_output=True, text=True,  # noqa: S603, S607 - git, with the tests' own arguments
                          creationflags=NO_WINDOW)
    return done.stdout.strip()


def make_repository(folder: Path, files: dict[str, str]) -> Path:
    """A real repository with one commit holding `files`."""
    folder.mkdir(parents=True)
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(folder, "init", "-q")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "first")
    return folder


class LiveHub:
    """One running copy of the app over `data_dir`. `close()` ends the app only, as closing its window does."""

    def __init__(self, data_dir: Path) -> None:
        self._launch = LaunchBuilder(Settings(data_dir, port=0, require_token=True, open_browser=False)).build()
        self._launch.app.adopt()
        self._token = self._launch.url.split("#token=", 1)[1]
        threading.Thread(target=self._launch.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._launch.server.shutdown()
        self._launch.server.server_close()

    def ask(self, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        """GET, or POST when there is a body; a refusal is an answer too."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{self._launch.port}{path}",
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"X-Hub-Token": self._token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_SECONDS) as response:  # noqa: S310 - this machine only
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def expect(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        status, answer = self.ask(path, body)
        if status != 200:
            raise AssertionError(f"{path} answered {status}: {answer}")
        return answer

    def service(self) -> dict[str, Any]:
        """The one service the test's repositories declare, as the page is told about it."""
        [service] = self.expect("/api/state")["services"]
        return service

    def wait_for(self, wanted: str) -> dict[str, Any]:
        wait_until(f"the service reading {wanted!r}", lambda: self.service()["state"] == wanted)
        return self.service()


def start_program(folder: Path, port: int) -> tuple[subprocess.Popen[bytes], int]:
    """Runs the test program outside the Hub: a stranger, as far as the Hub is concerned.

    Answers what was launched and the id the program reports for itself, for `stop_and_wait`.
    """
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "stranger.py"
    script.write_text(PROGRAM, encoding="utf-8")
    process = subprocess.Popen([sys.executable, str(script), str(port), "0", "never"], cwd=folder,  # noqa: S603 - this interpreter and the script above
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    wait_until(f"the other program on port {port}", lambda: answers(port))
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/pid", timeout=REQUEST_SECONDS) as response:  # noqa: S310 - this machine only
        return process, int(response.read())
