"""Windows Job Objects, wrapped just enough to group a launched process tree.

Why this exists: a dev server is almost never one process. `cmd /c npm run
dev` is a shell whose grandchild is the thing actually holding the port, and
killing the PID we launched leaves that grandchild running -- still bound, now
unowned, and invisible to the dashboard that just reported it stopped. A job
object makes the whole tree one killable unit.

Two things about the lifetime, both learned the hard way and both load-bearing:

* **The handle must be held.** A named kernel object's *name* is unregistered
  as soon as its last handle closes, even though the object itself lives on
  while processes are still assigned to it. Reopening by name therefore works
  only while the hub is still holding a handle -- so the hub holds one for as
  long as it is running. Across a restart the name is gone, and stopping an
  adopted process falls back to `taskkill /T`, which kills the tree by PID.
* **`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` is deliberately NOT set.** That flag
  is the usual reason to reach for a job object, and setting it here would
  kill every running project the moment the hub exits -- the exact opposite of
  the control-plane model, where closing the console must not take the running
  projects down with it.

ctypes rather than pywin32: this needs a handful of calls and no dependency.
"""

from __future__ import annotations

import ctypes
import hashlib
import re
import sys

from hub.identity import JOB_NAME_PREFIX

WINDOWS = sys.platform == "win32"

JOB_OBJECT_ALL_ACCESS = 0x1F001F
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
#: The `JobObjectBasicAccountingInformation` class of `QueryInformationJobObject`.
BASIC_ACCOUNTING = 1

NAME_PREFIX = JOB_NAME_PREFIX
UNSAFE = re.compile(r"[^a-z0-9._-]+")


def job_name(service_id: str) -> str:
    """A stable kernel-object name for one service.

    Stable rather than random so that two code paths in the same hub always
    mean the same job without passing a handle between them. The readable part
    alone is not the service: `shop::web-api` and `shop-web::api` read the same,
    and Stop on one ended both, so a hash of the whole id ends the name.

    A job made under the older, shorter name is not looked for. Its name went
    with the Hub that held it, and Stop ends that service by its recorded PID.
    """
    slug = UNSAFE.sub("-", str(service_id).lower()).strip("-")
    digest = hashlib.sha256(str(service_id).encode("utf-8")).hexdigest()[:12]
    return f"{NAME_PREFIX}{slug[:160]}-{digest}"


class _JobAccounting(ctypes.Structure):
    """`JOBOBJECT_BASIC_ACCOUNTING_INFORMATION`; only the live process count is read."""

    _fields_ = [("times", ctypes.c_int64 * 4), ("page_faults", ctypes.c_uint),
                ("total_processes", ctypes.c_uint), ("active_processes", ctypes.c_uint),
                ("terminated_processes", ctypes.c_uint)]


class _Kernel:
    """Lazily-bound kernel32 entry points with argtypes declared."""

    def __init__(self) -> None:
        self.dll = ctypes.WinDLL("kernel32", use_last_error=True) if WINDOWS else None
        if not self.dll:
            return
        self.dll.CreateJobObjectW.restype = ctypes.c_void_p
        self.dll.OpenJobObjectW.restype = ctypes.c_void_p
        self.dll.OpenProcess.restype = ctypes.c_void_p
        self.dll.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.dll.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        self.dll.QueryInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                                       ctypes.c_uint, ctypes.c_void_p]
        self.dll.CloseHandle.argtypes = [ctypes.c_void_p]
        self.dll.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]


_kernel = _Kernel()


def available() -> bool:
    return _kernel.dll is not None


def create(service_id: str) -> int | None:
    """Create the named job for a service.

    The caller must keep the returned handle for as long as it may want to
    terminate the job -- see the note on names in the module docstring.
    """
    if not available():
        return None
    handle = _kernel.dll.CreateJobObjectW(None, job_name(service_id))
    return handle or None


def assign(handle: int | None, pid: int) -> bool:
    """Put an already-running process into the job."""
    if not available() or not handle:
        return False
    access = PROCESS_TERMINATE | PROCESS_SET_QUOTA
    process = _kernel.dll.OpenProcess(access, False, int(pid))
    if not process:
        return False
    try:
        return bool(_kernel.dll.AssignProcessToJobObject(handle, process))
    finally:
        _kernel.dll.CloseHandle(process)


def populated(handle: int | None) -> bool:
    """Whether any process is still running in the job."""
    if not available() or not handle:
        return False
    accounting = _JobAccounting()
    answered = _kernel.dll.QueryInformationJobObject(
        handle, BASIC_ACCOUNTING, ctypes.byref(accounting), ctypes.sizeof(accounting), None)
    return bool(answered) and accounting.active_processes > 0


def terminate(service_id: str, handle: int | None = None) -> bool:
    """Kill every process in a service's job.

    Returns False when there is no reachable job, which usually means nothing
    is running -- or that the job was created by a previous run of the hub and
    its name died with that process. Either way the caller falls back to
    killing the recorded PID's tree rather than treating this as a failure.
    """
    if not available():
        return False
    owned = handle is None
    if owned:
        handle = _kernel.dll.OpenJobObjectW(JOB_OBJECT_ALL_ACCESS, False, job_name(service_id))
    if not handle:
        return False
    try:
        return bool(_kernel.dll.TerminateJobObject(handle, 1))
    finally:
        if owned:
            _kernel.dll.CloseHandle(handle)


#: `OpenProcess` failed because the caller is not allowed to open that
#: process, not because there is no such process. A PID owned by SYSTEM is the
#: ordinary case, and it means the process is definitely running -- the
#: opposite of what a bare "no handle" reads as.
ERROR_ACCESS_DENIED = 5
#: A Windows process id is an unsigned 32-bit number; ctypes raises on a larger one.
MAX_PID = 0xFFFFFFFF


def alive(pid: int | None) -> bool:
    """Is this PID a running process?

    Lives here rather than in probes.py because this is the module that
    already binds kernel32, and because the alternative -- another PowerShell
    process query -- costs most of a second, which is far too slow for
    something a stop has to poll.

    A refused handle is treated as alive, and that distinction is not
    academic. This once returned False for `wslservice.exe`, a
    SYSTEM process that was plainly running, because the hub cannot open one.
    `Supervisor._inherited_the_port` reads a dead parent as proof that the
    holder on a service's port is an orphaned worker of that service, so the
    WSL port relay was adopted as the database's own process and
    killed -- taking down the WSL VM's port forwarding, the podman machine and
    the database with it. "I was not allowed to look" is not "it is gone", and
    a kill path is the last place to conflate them.
    """
    if not available() or not pid or not 0 < int(pid) <= MAX_PID:
        return False
    handle = _kernel.dll.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_uint(0)
        if not _kernel.dll.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        _kernel.dll.CloseHandle(handle)


def close(handle: int | None) -> None:
    if available() and handle:
        _kernel.dll.CloseHandle(handle)
