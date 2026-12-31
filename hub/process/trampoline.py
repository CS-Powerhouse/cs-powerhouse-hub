"""Starting a service through a short-lived interpreter, without ever losing what it started.

Split out of launcher.py when the wait for that interpreter turned out to be the
dangerous part. On 11/09/2026 a Hub restart of CS Powerhouse gave up on the
trampoline after twenty seconds -- a cold Python start alone takes longer than
that on this machine -- and deleted the file the trampoline reports through. The
trampoline carried on, started the service, and wrote its PID to a file that no
longer existed: a running service the Hub had no record of, so nothing would
restart it, stop it, or let the next start through its port.

The rule this module keeps: **the Hub stops waiting only once the trampoline can
no longer start anything.** A slow start is waited for, because it is a success.
Past the hard limit the trampoline is killed and waited on until it is dead, and
only then is its answer read -- so a service it did start is still handed back
and recorded, and one it did not start never will be.

The second rule: **a service is born inside its job.** Put in afterward, a
helper it had already started stayed outside the job and survived Stop. So the
trampoline joins the job first and the service inherits it from its parent.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any

from .probes import ProcessProbe

#: Run by a short-lived interpreter that the hub starts and waits for. It starts the real service and
#: exits at once, so the service's parent is a process that no longer exists. `taskkill /T` (and any
#: tool that walks parent links) finds nothing under the hub to kill. Without it every service was the
#: hub's child, and a tree kill of the hub took every running service down with it. The service's PID goes to a file, because the trampoline's own output is the log.
#: Given a job name, it first puts itself in that job (access 1 is JOB_OBJECT_ASSIGN_PROCESS). A job
#: that cannot be opened is left to the supervisor, which assigns the service once it exists.
DETACH_SCRIPT = """
import json, subprocess, sys
request = json.loads(sys.argv[1])
if request.get("job"):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel.OpenJobObjectW(1, False, request["job"])
    if job:
        kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
        kernel.CloseHandle(job)
try:
    child = subprocess.Popen(
        request["command"], cwd=request["cwd"], stdin=subprocess.DEVNULL, stdout=sys.stdout,
        stderr=subprocess.STDOUT, creationflags=request["flags"], close_fds=True)
    result = str(child.pid)
except OSError as error:
    result = "ERR:" + str(error)
open(request["result"], "w", encoding="utf-8").write(result)
"""

#: How long a start may take before the trampoline is killed. Generous on purpose: its work is one
#: interpreter start and one CreateProcess, so it always finishes, and the 20 s this used to be was
#: shorter than a cold Python start on this machine (11/09/2026). Waiting longer costs a slow answer;
#: giving up too early cost a failed restart of a service that was coming up.
START_TIMEOUT_SECONDS = 120

#: How long a killed trampoline gets to be gone. TerminateProcess is immediate; this only bounds
#: a machine too loaded to reap it, which is reported rather than waited out forever.
KILL_TIMEOUT_SECONDS = 30

ChildFinder = Callable[[Collection[int]], dict[int, Any]]
ProcessFactory = Callable[..., Any]


def _bare_interpreter() -> str:
    """The real interpreter, not a virtualenv's redirector in front of it.

    A venv's `Scripts\\python.exe` on Windows is a stub that starts the base
    interpreter as its own child, so killing the stub would leave the actual
    trampoline running and still able to start the service. The script needs
    only the standard library, so the base interpreter runs it as well.
    """
    return getattr(sys, "_base_executable", None) or sys.executable


class DetachedSpawner:
    """Starts a command through a trampoline and returns the PID of what it started, or raises."""

    def __init__(self, timeout: float = START_TIMEOUT_SECONDS, *,
                 children_of: ChildFinder = ProcessProbe.children_of,
                 popen: ProcessFactory = subprocess.Popen,
                 interpreter: str | None = None,
                 script: str = DETACH_SCRIPT) -> None:
        self._timeout = timeout
        self._children_of = children_of
        self._popen = popen
        self._interpreter = interpreter or _bare_interpreter()
        self._script = script

    def spawn(self, command: list[str] | str, cwd: str | None, environment: dict[str, str],
              handle: IO[bytes], flags: int, job: str | None = None) -> SimpleNamespace:
        """Start `command` outside the caller's process tree, inside the job named `job` if it exists.

        Raises OSError if nothing was started.
        """
        descriptor, result_path = tempfile.mkstemp(prefix="hub-spawn-", suffix=".txt")
        os.close(descriptor)
        result_file = Path(result_path)
        try:
            request = json.dumps({"command": command, "cwd": cwd, "flags": flags, "result": result_path,
                                  "job": job})
            launched_at = time.time()
            trampoline = self._popen(
                [self._interpreter, "-c", self._script, request],
                env=environment, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                creationflags=flags, close_fds=True)
            timed_out = not self._finished(trampoline)
            result = result_file.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise OSError(f"could not start the service: {error}") from error
        finally:
            result_file.unlink(missing_ok=True)
        if result.isdigit():
            return SimpleNamespace(pid=int(result))
        if result:
            raise OSError(result.removeprefix("ERR:"))
        if timed_out:
            return SimpleNamespace(pid=self._adopt_or_refuse(trampoline.pid, launched_at))
        raise OSError("the service did not start")

    def _finished(self, trampoline: Any) -> bool:
        """Wait for the trampoline; past the limit, kill it and wait until it is gone.

        Returns whether it finished on its own. Either way it has exited when
        this returns, so the result file can no longer change underneath the
        reader and the trampoline can no longer start a service.
        """
        try:
            trampoline.wait(self._timeout)
            return True
        except subprocess.TimeoutExpired:
            pass
        trampoline.kill()
        try:
            trampoline.wait(KILL_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as error:
            raise OSError(f"the start timed out after {self._timeout:g} s and its trampoline "
                          f"(pid {trampoline.pid}) could not be stopped") from error
        return False

    def _adopt_or_refuse(self, trampoline_pid: int, launched_at: float) -> int:
        """The service a killed trampoline started without reporting it, or OSError if there is none.

        The kill can land between the trampoline creating the service and
        writing its PID. The service is then the trampoline's only child, and
        Windows keeps the parent PID on it after the parent dies. Only a child
        created since the launch counts: an older orphan can carry the same
        parent PID from a process that held that number before.
        """
        earliest = int(launched_at) - 1  # creation times arrive as whole seconds
        children = sorted(pid for pid, child in self._children_of([trampoline_pid]).items()
                          if (child.get("created") or 0) >= earliest)
        if not children:
            raise OSError(f"the start timed out after {self._timeout:g} s; its trampoline was stopped "
                          "and no service it started was found")
        return children[0]
