"""Ending a process a test started, and waiting until it has really gone.

In a virtual environment on Windows, python.exe only relays to a second process that does the
work. `Popen.kill()` ends the relay, so `wait()` returns while the other still has its files
open and its port bound. Ending the working process instead ends both, and the relay goes last.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

STOP_SECONDS = 30
#: The return code `stop_and_wait` leaves behind; `Popen.kill()` leaves another one.
STOPPED = int(signal.SIGTERM) if sys.platform == "win32" else -int(signal.SIGTERM)


def stop_and_wait(process: subprocess.Popen, working_pid: int | None = None) -> None:
    """Ends `process` at once, and returns when it has exited.

    `working_pid` is the id the started program reported for itself. It cannot have passed to
    another program: whatever launched it holds it until `process` exits.
    """
    if process.poll() is None:
        try:
            os.kill(working_pid or process.pid, signal.SIGTERM)
        except OSError:
            pass  # it has ended already, and the relay is about to
        process.wait(timeout=STOP_SECONDS)
