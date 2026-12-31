"""Process stopping, port holder analysis, and termination verification."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterable
from typing import Any

from sturdykit.quiet import NO_WINDOW

from hub.process import winjob
from hub.process.ownership import OwnershipResolver
from hub.process.probes import ProcessProbe, created_after_launch
from hub.process.sockets import SocketProbe

#: taskkill normally answers in well under a second. It runs under the
#: supervisor's lock, so one that hangs would freeze every start and stop.
TASKKILL_TIMEOUT_SECONDS = 15


class ProcessStopper:
    """Handles stopping service processes, confirming termination, and verifying ownership."""

    @staticmethod
    def taskkill(pid: int) -> bool:
        """Forcibly terminate a process tree by PID; False if it failed or hung."""
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                creationflags=NO_WINDOW,
                timeout=TASKKILL_TIMEOUT_SECONDS,
            )
        except (subprocess.TimeoutExpired, OSError):
            # OSError: taskkill could not be started at all. Either way the
            # process was not confirmed killed, which is what False means.
            return False
        return result.returncode == 0

    @staticmethod
    def confirm_gone(
        service: dict[str, Any] | None,
        pids: list[int] | int | None,
        attempts: int = 6,
        delay: float = 0.3,
    ) -> bool:
        """Wait until both signals agree that it really stopped.

        Both, not either. An unbound port on its own proves nothing: a
        service stopped a second after being started has not bound yet, and
        treating that as death would report a successful stop while the
        process went on to claim the port anyway. A dead PID on its own
        proves nothing either, because a surviving child can still be
        holding the socket -- which is the case job objects exist for.

        Every PID has to be gone, not just the first: the point of stopping
        several holders is that any one of them left alive goes on serving.
        """
        wanted = [pids] if isinstance(pids, int) else [pid for pid in (pids or []) if pid]
        port = (service or {}).get("port")
        for attempt in range(attempts):
            listening = SocketProbe.listening_ports()
            # An unreadable sweep is not evidence the port is free, so treat
            # it as still held and let the loop retry.
            held = port is not None and (listening is None or listening.get(port) is not None)
            if not any(winjob.alive(pid) for pid in wanted) and not held:
                return True
            if attempt < attempts - 1:
                time.sleep(delay)
        return False

    @staticmethod
    def still_held_message(service: dict[str, Any] | None) -> str:
        """Name what is still on the port, so the failure is actionable.

        "Something is still holding the port" was true and useless: it gave no
        way to tell an unkillable process from one the hub simply declined to
        touch, which is the difference between a bug and a refusal.
        """
        port = (service or {}).get("port")
        holders = ProcessProbe.port_holders(port) if port else None
        if holders is None:
            return "could not stop it -- the machine could not be read to confirm"
        if not holders:
            return "could not stop it -- the port did not come free in time"
        described = ProcessProbe.describe(holders)
        named = ", ".join(
            f"{pid} ({described[pid]['name']})" if pid in described else f"{pid} (exited)"
            for pid in holders
        )
        return f"could not stop it -- port {port} is still held by PID {named}"

    @classmethod
    def owned_pids(
        cls,
        service: dict[str, Any] | None,
        records: dict[str, Any],
        rivals: Iterable[dict[str, Any]] = (),
    ) -> list[int] | None:
        """Every PID on this service's port that is provably ours.

        This is what makes Stop work on something started outside the hub -- by
        hand, or by the project's own script. Ownership is verified first, so
        the dashboard can never be talked into killing an unrelated process
        that merely happens to be holding the port, or one the Hub launched as
        a different service. ``rivals`` are the other declared services, as
        `OwnershipResolver.matches_service` takes them.
        """
        if not service or not service.get("port"):
            return None
        holders = ProcessProbe.port_holders(service["port"])
        if not holders:
            return []
        described = cls.describe_for(holders, service["id"], records)
        record = records.get(service["id"])
        rivals = list(rivals)
        ours = []
        for pid in holders:
            process = described.get(pid)
            if cls.belongs_to_another(pid, service, records, described):
                continue
            if (OwnershipResolver.matches_service(process, service, rivals)
                    or cls.is_recorded_pid(process, record, pid)
                    or (cls.inherited_the_port(process, described)
                        and cls.bound_by_parent(process, service["port"]))):
                ours.append(pid)
        return ours

    @staticmethod
    def describe_for(pids: list[int], service_id: str, records: dict[str, Any]) -> dict[int, dict]:
        """Describe the port's holders, with their ancestors when another launch could be one of them."""
        if any(key != service_id for key in records):
            return ProcessProbe.describe_all()
        return ProcessProbe.describe(pids)

    @classmethod
    def belongs_to_another(
        cls,
        pid: int,
        service: dict[str, Any],
        records: dict[str, Any],
        processes: dict[int, Any],
    ) -> bool:
        """Is this process, or the launch it descends from, recorded for a different service?

        The nearest recorded launch above the process decides. The port is
        often held by a child of the recorded PID (a virtual environment's
        `python.exe` starts the real one), so the PID alone is not enough.
        A launcher that has exited still names its children as their parent.
        """
        own = records.get(service["id"])
        others = [record for key, record in records.items() if key != service["id"]]
        seen: set[int] = set()
        current = processes.get(pid)
        while others and current and pid not in seen:
            seen.add(pid)
            if cls.is_recorded_pid(current, own, pid):
                return False
            if any(cls.is_recorded_pid(current, record, pid) for record in others):
                return True
            parent_id = current.get("parent")
            parent = processes.get(parent_id)
            if not parent:
                return (not OwnershipResolver.owns(current, service.get("path"))
                        and any(record.get("pid") == parent_id
                                and OwnershipResolver.matches_record(current, record) for record in others))
            # A parent younger than its child is a stranger that was given the dead parent's PID.
            if (parent.get("created") or 0) > (current.get("created") or float("inf")):
                return False
            pid, current = parent_id, parent
        return False

    @staticmethod
    def is_recorded_pid(
        process: dict[str, Any] | None,
        record: dict[str, Any] | None,
        pid: int | None,
    ) -> bool:
        """Is this holder the exact process the launch record names?

        The PID has to match, not merely the record's creation-time test.
        `OwnershipResolver.matches_record` only rules out a process that *predates* the
        launch, so on its own it accepts any holder of the declared port that
        started afterwards -- including something unrelated that took the port
        after the service died.

        The PID is not enough either: Windows reuses them, so a holder created
        well after the launch wears the launched process's id without being it.
        """
        if not process or not record or not pid or record.get("pid") != pid:
            return False
        if created_after_launch(process.get("created"), record.get("started_at")):
            return False
        return OwnershipResolver.matches_record(process, record)

    @staticmethod
    def inherited_the_port(
        process: dict[str, Any] | None,
        described: dict[int, Any],
    ) -> bool:
        """Did this process inherit the port from a binder that has since died?

        A holder whose own parent is no longer running may be one that outlived
        the server it was forked from -- the orphaned-worker case. A dead
        parent alone does not show that (most programs started through a
        launcher have one), so `bound_by_parent` has to agree.
        """
        if not process:
            return False
        parent = process.get("parent")
        if not parent or parent in described:
            return False
        return not winjob.alive(parent)

    @staticmethod
    def bound_by_parent(process: dict[str, Any] | None, port: int) -> bool:
        """Did this process's parent bind the port, rather than the process itself?

        Windows goes on attributing an inherited socket to the PID that bound
        it. A holder that bound the port itself inherited nothing, and Stop
        once ended any such program whose launcher had exited.
        """
        return (process or {}).get("parent") in (ProcessProbe.socket_owners(port) or [])

    @staticmethod
    def is_ours(
        process: dict[str, Any] | None,
        record: dict[str, Any] | None,
    ) -> bool:
        """Both ownership signals, strongest first.

        The launch record wins because it can answer for services `owns`
        cannot see -- an executable resolved from PATH leaves no trace of
        the project in its command line. Command-line matching remains the
        fallback for a process the hub did not start itself.
        """
        if not process:
            return False
        return (OwnershipResolver.matches_record(process, record)
                or OwnershipResolver.owns(process, (record or {}).get("path")))
