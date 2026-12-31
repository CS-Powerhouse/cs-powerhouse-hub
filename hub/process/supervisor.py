"""Starts, stops and re-adopts the processes behind declared services.

The model is a control plane, not a parent process: children are launched
detached and deliberately outlive the hub, so closing the dashboard's console
never takes the services down with it. What ties a restarted hub back to what it
started is a record on disk plus a named job object (see winjob.py) -- not a
live handle, which would not survive the restart.

Both tiers launch with no console window and output captured to a log file --
see launcher.py. The tiers still differ in one respect: a **supervised**
service's whole process tree sits in a job object that can be terminated
cleanly, while a **script** tier (a `run.bat` that installs dependencies,
builds assets or opens browsers before it ever starts a server) is tracked
but never claimed to be supervised in that sense.

Stopping is a terminate, not a graceful shutdown. A child launched with
CREATE_NO_WINDOW into its own process group shares no console with the hub, so
there is no Ctrl-Break the hub could deliver to it; for a local
dev server that is the right trade rather than a limitation worth working
around.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from hub.process import winjob
from hub.process.health import HealthProbe
from hub.process.launcher import Launcher, LaunchError
from hub.process.lifecycle import ProcessLifecycle
from hub.process.ownership import OwnershipResolver
from hub.process.probes import ProcessProbe, was_reused
from hub.process.servicelog import LogStore
from hub.process.sockets import SocketProbe
from hub.process.stopper import ProcessStopper

# How long a dependency is given to come up before the service that needs it
# is started anyway. Starting the dependent regardless is deliberate: a hung
# dependency should not silently cancel what the user actually asked for.
READY_TIMEOUT_SECONDS = 30
READY_POLL_SECONDS = 0.5
#: Polls between full netstat sweeps while waiting -- every 2 s rather than every 0.5 s.
READY_SWEEP_EVERY = 4


class SupervisorError(Exception):
    """A start or stop that could not be carried out, with a reason to show."""


class Supervisor:
    """Owns the launched-process records and the operations that change them."""

    def __init__(
        self,
        store: Any,
        broadcaster: Any = None,
        on_change: Callable[[], None] | None = None,
        declared: Callable[[], Iterable[dict[str, Any]]] | None = None,
    ) -> None:
        """`declared` reads every declared service, so a name two projects share claims nothing."""
        self._store = store
        self._declared = declared or (lambda: ())
        self._bus = broadcaster
        self.on_change = on_change or (lambda: None)
        self._logs = LogStore(store.directory)
        self._launcher = Launcher(self._logs)
        self._lock = threading.Lock()
        # Job handles are held open for the life of the hub: a named kernel
        # object loses its name the moment its last handle closes, so
        # dropping these would leave the job alive but unreachable.
        self._jobs: dict[str, Any] = {}
        # Services whose launch is under way outside the lock.
        self._starting: set[str] = set()
        # Whether the records on disk have been reconciled against the
        # machine yet. Crash detection is meaningless until they have.
        self._adopted = False

    @property
    def logs(self) -> LogStore:
        return self._logs

    def records(self) -> dict[str, Any]:
        return self._store.supervised.read().get("running") or {}

    # ---- start ---------------------------------------------------------

    def start(self, service: dict[str, Any]) -> dict[str, Any]:
        """Launch one service. Returns its record; raises SupervisorError."""
        service_id = service["id"]
        with self._lock:
            if service_id in self._starting or self._live_record(service_id):
                raise SupervisorError(service.get("name", "service") + " is already running")
            # Reserved, so the launch itself can run without the lock: a slow
            # spawn must not stall every other start, stop and hold.
            self._starting.add(service_id)
        try:
            record = self._launch(service)
        finally:
            with self._lock:
                self._starting.discard(service_id)

        self.clear_crash(service_id)
        self.release(service_id)
        self._announce("service_started", record)
        return record

    def _launch(self, service: dict[str, Any]) -> dict[str, Any]:
        """Spawn a reserved service outside the lock, then record it under it."""
        service_id = service["id"]
        # Made before the service exists, so the trampoline can start it inside.
        job = winjob.create(service_id)
        try:
            process, log_path, command = self._launcher.spawn(service)
        except (LaunchError, OSError) as error:
            winjob.close(job)
            raise SupervisorError(str(error)) from error

        with self._lock:
            self._enclose(service_id, job, process.pid)
            try:
                record = {
                    "service_id": service_id,
                    "project_id": service.get("project_id"),
                    "name": service.get("name"),
                    "project": service.get("project"),
                    "path": service.get("path"),
                    "port": service.get("port"),
                    "tier": service.get("tier"),
                    "pid": process.pid,
                    "started_at": time.time(),
                    "command": " ".join(command),
                    "log": str(log_path) if log_path else None,
                }
                self._write(service_id, record)
            except Exception as error:  # whatever stopped the record, the program must not stay
                raise SupervisorError(self._abandon(service_id, process.pid, error)) from error
        return record

    def _abandon(self, service_id: str, pid: int, error: Exception) -> str:
        """End a program just started that could not be recorded, and say what happened.

        Unrecorded, it would be invisible to Stop's record and a second Start
        would run a second copy.
        """
        job = self._jobs.pop(service_id, None)
        self._taskkill(pid)
        winjob.terminate(service_id, job)
        winjob.close(job)
        left = f"it is still running as PID {pid}" if winjob.alive(pid) else "it was stopped again"
        return f"started it but could not record it, so {left}: {error}"

    # ---- holds ---------------------------------------------------------

    def held(self) -> dict[str, float]:
        """Services a person stopped on purpose, and when: the keeper leaves these down."""
        return self._store.supervised.read().get("held") or {}

    def hold(self, service_id: str) -> None:
        """Mark a service as stopped on purpose, so it is not started again until a person starts it."""
        with self._lock:
            data = self._store.supervised.read()
            self._save(data, held={**(data.get("held") or {}), service_id: time.time()})

    def release(self, service_id: str) -> None:
        """Forget a hold: the service was started again, so it is kept running from here on."""
        with self._lock:
            data = self._store.supervised.read()
            held = dict(data.get("held") or {})
            if held.pop(service_id, None) is not None:
                self._save(data, held=held)

    def is_launched(self, service_id: str) -> bool:
        """Whether the process the Hub launched for this service is still alive, bound or not yet."""
        return bool(self._live_record(service_id))

    def _enclose(self, service_id: str, job: int | None, pid: int) -> None:
        """Keep the job's handle, so Stop can end the new process and everything it started.

        The assign is for a process the trampoline could not start inside. A
        process that has already ended cannot be assigned, but what it started
        is still in the job, so a job with processes in it is kept either way.
        """
        if not job:
            return
        winjob.close(self._jobs.pop(service_id, None))
        if winjob.assign(job, pid) or winjob.populated(job):
            self._jobs[service_id] = job
        else:
            winjob.close(job)

    # ---- readiness -----------------------------------------------------

    def is_running(self, service: dict[str, Any]) -> bool:
        """Is this service already up, however it was started?"""
        port = service.get("port")
        if port is None:
            return bool(self._live_record(service["id"]))
        listening = SocketProbe.listening_ports()
        if listening is None:
            return bool(self._live_record(service["id"]))
        pid = listening.get(port)
        if not pid:
            return False
        records = self.records()
        processes = ProcessStopper.describe_for([pid], service["id"], records)
        process = processes.get(pid)
        record = records.get(service["id"])
        if record and record.get("pid") == pid and OwnershipResolver.matches_record(process, record):
            return True
        if ProcessStopper.belongs_to_another(pid, service, records, processes):
            return False
        return bool(OwnershipResolver.matches_service(process, service, self._declared())
                    or OwnershipResolver.matches_container(service))

    @staticmethod
    def wait_until_ready(service: dict[str, Any], timeout: float = READY_TIMEOUT_SECONDS) -> bool:
        """Block until the service answers, or the timeout expires."""
        port = service.get("port")
        deadline = time.monotonic() + timeout
        polls = 0
        while time.monotonic() < deadline:
            if port is None or Supervisor._bound(port, polls):
                if not service.get("url"):
                    return True
                # Liveness only, not `data_health`: a start waits for the process to answer,
                # and the card's next check says whether it can serve its data.
                health = HealthProbe.probe(service["url"], service.get("health"))
                if health and health["ok"]:
                    return True
            polls += 1
            time.sleep(READY_POLL_SECONDS)
        return False

    @staticmethod
    def _bound(port: int, polls: int) -> bool:
        """Whether the port is taken, asking netstat only every READY_SWEEP_EVERY polls.

        A loopback connect answers almost every service; the sweep, seconds of
        work, is kept for one bound to a single other interface.
        """
        if SocketProbe.accepts_locally(port):
            return True
        return polls % READY_SWEEP_EVERY == 0 and bool((SocketProbe.listening_ports() or {}).get(port))

    # ---- stop ----------------------------------------------------------

    def stop(self, service: dict[str, Any], service_id: str | None = None) -> bool:
        """Terminate a service's process tree. Raises if nothing was stopped."""
        service_id = service_id or service["id"]
        if OwnershipResolver.container_target(service):
            return self._stop_container(service, service_id)
        with self._lock:
            pids = self._pids_to_stop(service, service_id)
            # A job exists while its service is still starting; a Stop then has nothing to end yet.
            had_job = service_id not in self._starting and winjob.terminate(service_id, self._jobs.get(service_id))

            if not pids and not had_job:
                self._write(service_id, None)
                raise SupervisorError("nothing was running to stop")

            killed = self._confirm_gone(service, pids)
            if not killed:
                for pid in pids:
                    if winjob.alive(pid):
                        self._taskkill(pid)
                killed = self._confirm_gone(service, pids)
            if killed:
                winjob.close(self._jobs.pop(service_id, None))
                self._write(service_id, None)

        self._announce("service_stopped", {"service_id": service_id, "killed": bool(killed)})
        if not killed:
            raise SupervisorError(self._still_held_message(service))
        return killed

    def _pids_to_stop(self, service: dict[str, Any], service_id: str) -> list[int]:
        """The recorded process, then any other the service owns, each once.

        A recorded id the system has since given to a newer process is dropped:
        it is a stranger's now, and killing it by that id would be a mistake.
        """
        record = self.records().get(service_id) or {}
        recorded = record.get("pid")
        if was_reused(recorded, record.get("started_at")):
            recorded = None
        pids: list[int] = []
        for candidate in [recorded, *(self._owned_pids(service) or [])]:
            if candidate and candidate not in pids:
                pids.append(candidate)
        return pids

    def _stop_container(self, service: dict[str, Any], service_id: str) -> bool:
        """Stop a container-backed service through its engine, killing nothing."""
        with self._lock:
            if OwnershipResolver.stop_container(service) is not True:
                raise SupervisorError(
                    "could not stop it -- the container engine refused or "
                    "could not be reached")
            stopped = self._confirm_gone(service, [])
            if stopped:
                winjob.close(self._jobs.pop(service_id, None))
                self._write(service_id, None)
        self._announce("service_stopped",
                       {"service_id": service_id, "killed": bool(stopped)})
        if not stopped:
            raise SupervisorError(self._still_held_message(service))
        return stopped

    @staticmethod
    def _still_held_message(service: dict[str, Any]) -> str:
        return ProcessStopper.still_held_message(service)

    @staticmethod
    def _confirm_gone(service: dict[str, Any], pids: list[int] | int, attempts: int = 6, delay: float = 0.3) -> bool:
        return ProcessStopper.confirm_gone(service, pids, attempts=attempts, delay=delay)

    def _owned_pids(self, service: dict[str, Any]) -> list[int] | None:
        return ProcessStopper.owned_pids(service, self.records(), self._declared())

    @staticmethod
    def _inherited_the_port(process: dict[str, Any] | None, described: dict[int, Any]) -> bool:
        return ProcessStopper.inherited_the_port(process, described)

    @staticmethod
    def _taskkill(pid: int) -> bool:
        return ProcessStopper.taskkill(pid)

    @staticmethod
    def _is_ours(process: dict[str, Any] | None, record: dict[str, Any] | None) -> bool:
        return ProcessStopper.is_ours(process, record)

    # ---- exits ---------------------------------------------------------

    def last_exits(self) -> dict[str, Any]:
        """When each service last ended on its own, surviving a dismissal."""
        return self._store.supervised.read().get("last_exit") or {}

    def crashes(self) -> dict[str, Any]:
        """The crash *alerts* -- the recent ones, not every crash on record."""
        return ProcessLifecycle.filter_crashes(self._store.supervised.read().get("crashed") or {})

    @classmethod
    def _still_answering(cls, record: dict[str, Any], listening: dict[int, Any]) -> bool:
        return ProcessLifecycle.still_answering(record, listening)

    def detect_exits(self, listening: dict[int, Any] | None = None) -> list[str]:
        """Move records whose process has gone into the crashed list."""
        if not self._adopted:
            self.adopt()

        records = self.records()
        if not records:
            return []

        if listening is None:
            listening = SocketProbe.listening_ports()
        if listening is None:
            return []
        gone = [(service_id, record) for service_id, record in records.items()
                if not self._still_answering(record, listening)]
        if not gone:
            return []

        with self._lock:
            data = self._store.supervised.read()
            running = data.get("running") or {}
            # The verdict was reached outside the lock, so a service restarted
            # in between has a new record under the same id. Only the launch
            # that was judged gone may be removed.
            gone = [(service_id, record) for service_id, record in gone
                    if self._same_launch(running.get(service_id), record)]
            if not gone:
                return []
            for service_id, _ in gone:
                running.pop(service_id, None)
            self._record_exits(running, gone)

        self._announce_exits(gone)
        return [service_id for service_id, _ in gone]

    @staticmethod
    def _same_launch(current: dict[str, Any] | None, judged: dict[str, Any]) -> bool:
        """True when `current` is still the record that was judged, not a relaunch."""
        if not current:
            return False
        return (current.get("pid"), current.get("started_at")) == (
            judged.get("pid"), judged.get("started_at"))

    def _record_exits(self, running: dict[str, Any], gone: list[tuple[str, dict[str, Any]]]) -> None:
        ProcessLifecycle.record_exits(self._store, self._jobs, running, gone, self._log_tail)

    def _announce_exits(self, gone: list[tuple[str, dict[str, Any]]]) -> None:
        if not self._bus:
            return
        for service_id, record in gone:
            self._bus.emit("service_crashed", {
                "service_id": service_id,
                "name": record.get("name"),
                "project": record.get("project"),
            })

    def clear_crash(self, service_id: str) -> bool:
        """Forget a crash -- on a fresh start, or when it has been read."""
        with self._lock:
            if not ProcessLifecycle.clear_crash(self._store, service_id):
                return False
        self.on_change()
        return True

    def prune_logs(self) -> Any:
        """Drop the heartbeat from every log the hub is not writing to."""
        return self._logs.sweep(held=set(self.records()))

    def _log_tail(self, service_id: str, limit: int = 1500) -> str:
        return self._logs.read(service_id, -1, limit).get("text") or ""

    # ---- adoption ------------------------------------------------------

    def adopt(self) -> dict[str, Any]:
        """Re-attach to processes launched before the hub restarted."""
        with self._lock:
            self._adopted = True
            records = self.records()
            if not records:
                return {}
            described = ProcessProbe.describe_if_readable(
                [item.get("pid") for item in records.values()])
            listening = SocketProbe.listening_ports()
            kept, ended = ProcessLifecycle.reconcile_adoption(
                records, listening, described, self._is_ours)
            if len(kept) != len(records):
                self._record_exits(kept, ended)
        self._announce_exits(ended)
        return kept

    # ---- persistence ---------------------------------------------------

    def _live_record(self, service_id: str) -> dict[str, Any] | None:
        record = self.records().get(service_id)
        if not record:
            return None
        pid = record.get("pid")
        described = ProcessProbe.describe_if_readable([pid])
        if described is None:
            return record  # unknown is not gone: starting another copy is the worse mistake
        return record if self._is_ours(described.get(pid), record) else None

    def _write(self, service_id: str, record: dict[str, Any] | None) -> None:
        data = self._store.supervised.read()
        running = data.get("running") or {}
        if record is None:
            running.pop(service_id, None)
        else:
            running[service_id] = record
        self._save(data, running=running)

    def _save(self, data: dict[str, Any], **changes: Any) -> None:
        self._store.supervised.write({**data, **changes})

    def _announce(self, event: str, payload: Any) -> None:
        if self._bus:
            self._bus.emit(event, payload)
        self.on_change()
