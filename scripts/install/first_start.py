"""Starts a fresh install and says whether its page answered, so the installer ends on a running app.

The launcher opens the browser itself with the one-time link: the token is printed by the server and never
written to disk, so this module could not open the page with the token even if it tried. What it adds is
the proof: it waits for the new process to record its port and for the health route to answer, so "started"
means something was asked and replied.
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

START_TIMEOUT_SECONDS = 45
_POLL_SECONDS = 0.25
_REQUEST_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class StartResult:
    """Whether the app answered, the address it answered at, and what to tell the person."""

    started: bool
    url: str | None
    message: str


class FirstStart:
    """Runs an installed launcher in its own console window and waits for the app behind it."""

    def __init__(self, launcher: Path, data_dir: Path, timeout: float = START_TIMEOUT_SECONDS,
                 window: int = getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                 environment: Mapping[str, str] | None = None) -> None:
        """`window` is the process-creation flag: its own console window for a person, none for a check.
        `environment` is what the app starts with; a check points its data folder somewhere throwaway."""
        self._launcher = launcher
        self._data_dir = data_dir
        self._timeout = timeout
        self._window = window
        self._environment = dict(environment) if environment is not None else None
        self._process: subprocess.Popen[bytes] | None = None

    @property
    def _record(self) -> Path:
        return self._data_dir / "launch.json"

    def run(self, extra_arguments: Sequence[str] = ()) -> StartResult:
        """Starts the app. The install has already refused to run while an app was up, so any launch record
        here is left over from one that ended; it is removed first so the next one found is this start's."""
        self._record.unlink(missing_ok=True)
        process = self._process = subprocess.Popen(  # noqa: S603 - the launcher the installer just wrote
            [str(self._launcher), *extra_arguments], cwd=self._launcher.parent, env=self._environment,
            creationflags=self._window)
        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            address = self._answering_address()
            if address:
                return StartResult(True, address, f"{self._launcher.stem} is running at {address}")
            if process.poll() is not None:
                return StartResult(False, None, f"it closed again at once (exit code {process.returncode}); "
                                                f"start it from the Start menu to see why")
            time.sleep(_POLL_SECONDS)
        return StartResult(False, None, f"it did not answer within {self._timeout:g} seconds; "
                                        "look for its console window, or start it from the Start menu")

    def stop(self) -> None:
        """Ends the console and the app this start made, and nothing else: the one process tree it began.
        For a check that started the app itself; a person closes the console window."""
        if self._process is None:
            return
        subprocess.run(["taskkill", "/PID", str(self._process.pid), "/T", "/F"],  # noqa: S603, S607 - the pid this object started
                       capture_output=True, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._process.wait(timeout=_REQUEST_TIMEOUT_SECONDS)
        self._process = None

    def _answering_address(self) -> str | None:
        try:
            record = json.loads(self._record.read_text(encoding="utf-8"))
            address = str(record["url"])
            with urllib.request.urlopen(address + "api/health", timeout=_REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310 - loopback
                return address if json.loads(response.read()) == {"ok": True} else None
        except (OSError, ValueError, KeyError, urllib.error.URLError):
            return None
