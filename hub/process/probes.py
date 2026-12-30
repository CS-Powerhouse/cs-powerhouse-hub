"""Query running processes by PID or parentage.

The second question in the runtime probe sequence: is the process holding
the port actually this project's? This module handles the PowerShell
queries that describe processes and follow orphaned sockets back to
surviving children.
"""

from __future__ import annotations

import ctypes
import json
import sys
from collections.abc import Callable, Collection

from hub.process.sockets import SocketProbe
from hub.process.winjob import PROCESS_QUERY_LIMITED_INFORMATION, STILL_ACTIVE

# PowerShell process queries are slower than netstat but faster than
# per-process WMI. The timeout is generous enough to survive a busy machine.
PROCESS_TIMEOUT: int = 12

#: PowerShell rounds the start time to whole seconds; the native read does not.
CREATED_SLACK_SECONDS: float = 2.0

#: 1970-01-01 in FILETIME ticks (100 ns since 1601).
_EPOCH_AS_FILETIME = 116_444_736_000_000_000


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]


def created_at(pid: int) -> float | None:
    """When a live process started, in epoch seconds, or None if it cannot be read.

    One native call, no PowerShell: cheap enough to run for every listening PID
    on every monitor tick. An exited process whose handle someone still holds
    reads as None, as it would be absent from a process query.
    """
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p  # a HANDLE is pointer-sized, not c_int
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    handle = ctypes.c_void_p(handle)  # passed back as a pointer, never narrowed to c_int
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != STILL_ACTIVE:
            return None
        times = [_FileTime() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        ticks = (times[0].high << 32) | times[0].low
        return (ticks - _EPOCH_AS_FILETIME) / 10_000_000
    finally:
        kernel32.CloseHandle(handle)


#: How long after a launch was recorded its process may still read as created.
#: Popen returns once the process exists, so the true gap is milliseconds.
LAUNCH_SLACK_SECONDS = 10


def created_after_launch(created: float | None, started_at: float | None) -> bool:
    """Whether a creation time is clearly later than the launch; False when either is unknown."""
    return bool(created and started_at and created > started_at + LAUNCH_SLACK_SECONDS)


def was_reused(pid: int | None, started_at: float | None) -> bool:
    """Whether a recorded pid now belongs to a process created after the launch.

    Windows hands a dead process's id to the next one, so a record outliving
    its process (a Hub restart, a crash) can name a stranger. Killing by that
    id ran `taskkill /T /F` on whatever had it.
    True only when the creation time is readable and clearly later; an
    unreadable one is not evidence either way, and the callers' other checks
    stand.
    """
    if not pid or not started_at:
        return False
    return created_after_launch(created_at(pid), started_at)


class ProcessProbe:
    """Queries running processes by PID or parentage.

    Wraps PowerShell's ``Get-CimInstance Win32_Process`` behind a clean
    interface. Stateless — each call re-queries the machine.
    """

    @staticmethod
    def _as_pid(value: int | str | None) -> int | None:
        """Coerce a value to a PID integer, or None."""
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _process_query(clause: str | None) -> str:
        """PowerShell to describe a set of PIDs (every process, for None), including their creation time.

        CreationDate is projected to epoch seconds here rather than parsed on the
        Python side, so the caller can compare it against a recorded launch time
        directly. The calculated property's braces are why this is built by
        concatenation rather than str.format.
        """
        created = (
            "@{n='Created';e={[int64]((($_.CreationDate).ToUniversalTime()) - "
            "[datetime]'1970-01-01').TotalSeconds}}"
        )
        selector = "" if clause is None else ' -Filter "' + clause + '"'
        # UTF-8 out, so a path with an accented letter reads back as written
        # and still matches the manifest's path (sockets.py decodes UTF-8).
        return (
            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
            "Get-CimInstance Win32_Process" + selector + " | "
            "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,WorkingSetSize," + created + " | "
            "ConvertTo-Json -Compress -Depth 2"
        )

    @staticmethod
    def _parse_processes(output: str) -> dict[int, dict]:
        """Parse the JSON output of a process query into {pid: description}."""
        return ProcessProbe._parse_or_none(output) or {}

    @staticmethod
    def _parse_or_none(output: str | None) -> dict[int, dict] | None:
        """{pid: description}, {} for a query that matched nothing, None for unreadable output."""
        if output is None:
            return None
        text = output.strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return None
        # ConvertTo-Json emits a bare object rather than a list of one.
        if isinstance(data, dict):
            data = [data]
        # Anything else was not a process listing: unreadable, never "nothing is running".
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            return None
        described: dict[int, dict] = {}
        for item in data:
            try:
                pid = int(item.get("ProcessId"))
            except (TypeError, ValueError, OverflowError):
                continue
            described[pid] = {
                "pid": pid,
                "name": item.get("Name") or "",
                "exe": item.get("ExecutablePath") or "",
                "cmdline": item.get("CommandLine") or "",
                "created": item.get("Created") or None,
                "parent": ProcessProbe._as_pid(item.get("ParentProcessId")),
                "memory": item.get("WorkingSetSize") or 0,
            }
        return described

    @staticmethod
    def _query(clause: str | None) -> dict[int, dict]:
        """Run one process query and parse it; an unreadable machine reads as no processes."""
        return ProcessProbe._query_or_none(clause) or {}

    @staticmethod
    def _query_or_none(clause: str | None) -> dict[int, dict] | None:
        """Run one process query; None when it timed out or printed something unparseable."""
        output = SocketProbe._run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             ProcessProbe._process_query(clause)],
            PROCESS_TIMEOUT,
            require_success=False,
        )
        return ProcessProbe._parse_or_none(output)

    @staticmethod
    def describe(pids: Collection[int]) -> dict[int, dict]:
        """Map of {pid: {name, exe, cmdline, created, parent}} in a single
        query for all pids."""
        wanted = sorted({int(pid) for pid in pids if pid})
        if not wanted:
            return {}
        clause = " or ".join(f"ProcessId={pid}" for pid in wanted)
        return ProcessProbe._query(clause)

    @staticmethod
    def describe_if_readable(pids: Collection[int]) -> dict[int, dict] | None:
        """`describe`, except that a query which could not run is None, not "none of them".

        For callers that act on absence. `adopt` read a timed-out query as every
        launched service gone, recorded each as crashed, and a second copy of each
        one still running could then be started.
        """
        wanted = sorted({int(pid) for pid in pids if pid})
        if not wanted:
            return {}
        return ProcessProbe._query_or_none(" or ".join(f"ProcessId={pid}" for pid in wanted))

    @staticmethod
    def describe_all() -> dict[int, dict]:
        """Every live process, in the shape `describe` returns, in one query.

        For walking a process's ancestry: one PowerShell launch costs the same
        for every process as for one (measured 11/09/2026: ~0.2 s in-process
        either way, for 449 processes), and each further level asked
        separately would cost another launch.
        """
        return ProcessProbe._query(None)

    @staticmethod
    def describe_all_if_readable() -> dict[int, dict] | None:
        """`describe_all`, except that a machine that could not be read is None, not "nothing running"."""
        return ProcessProbe._query_or_none(None)

    @staticmethod
    def children_of(pids: Collection[int]) -> dict[int, dict]:
        """Live processes whose parent is one of ``pids``, as {pid:
        description}.

        Used to follow an orphaned listening socket back to something alive. A
        parent that has exited leaves Windows still attributing its socket to
        the PID that bound it, while a child which inherited the handle goes on
        serving -- so the dead PID is the only pointer to the process actually
        holding the port.
        """
        wanted = sorted({int(pid) for pid in pids if pid})
        if not wanted:
            return {}
        clause = " or ".join(f"ParentProcessId={pid}" for pid in wanted)
        return ProcessProbe._query(clause)

    @staticmethod
    def socket_owners(port: int) -> list[int] | None:
        """The PIDs Windows attributes ``port``'s listening sockets to, live or
        dead; None if the machine could not be read."""
        sockets = SocketProbe.listening_sockets()
        if sockets is None:
            return None
        entry = sockets.get(port)
        if not entry:
            return []
        return entry.get("pids") or ([entry["pid"]] if entry.get("pid") else [])

    @staticmethod
    def port_holders(port: int) -> list[int] | None:
        """Every live PID holding ``port``, or None if the machine could not
        be read.

        Resolves each listening socket to something that still exists: a live
        owner is itself, and a dead owner is replaced by whichever of its
        children survived to inherit the handle. A socket whose owner is gone
        and which has no surviving child is dropped — it is a closing socket,
        not a holder.
        """
        owners = ProcessProbe.socket_owners(port)
        if owners is None:
            return None
        described = ProcessProbe.describe(owners)
        holders: list[int] = []
        orphaned: list[int] = []
        for pid in owners:
            if pid in described:
                holders.append(pid)
            elif pid:
                orphaned.append(pid)
        for child in ProcessProbe.children_of(orphaned).values():
            if child["pid"] not in holders:
                holders.append(child["pid"])
        return holders


class ProcessDescriptions:
    """Remembers what `ProcessProbe.describe` said about each PID, for a caller asking every few seconds.

    A process's name, path, command line, parent and start time are fixed for
    its life, so the runtime monitor's tick need only ask PowerShell about a
    PID it has not seen -- launching PowerShell on every tick was most of the
    tick's cost. A remembered PID is re-checked against its start time, read
    natively, so a recycled PID or an exited process is asked about afresh.
    """

    def __init__(self, describe: Callable[[Collection[int]], dict[int, dict]] | None = None,
                 started: Callable[[int], float | None] = created_at) -> None:
        self._describe = describe or (lambda pids: ProcessProbe.describe(pids))
        self._started = started
        self._known: dict[int, dict] = {}

    def _still_same(self, entry: dict) -> bool:
        recorded, now = entry.get("created"), self._started(entry["pid"])
        return bool(recorded and now) and abs(now - recorded) <= CREATED_SLACK_SECONDS

    def describe(self, pids: Collection[int]) -> dict[int, dict]:
        """The same answer as `ProcessProbe.describe(pids)`, querying only PIDs not already known."""
        wanted = {int(pid) for pid in pids if pid}
        known = {pid: self._known[pid] for pid in wanted
                 if pid in self._known and self._still_same(self._known[pid])}
        known.update(self._describe(wanted - known.keys()))
        self._known = known
        return {pid: dict(entry) for pid, entry in known.items()}
