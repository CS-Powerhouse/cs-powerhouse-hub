"""Builds the one document the page renders: repositories, services and the checks.

A service's state comes from one look at the machine per build: which ports are
listened on, and which process holds each. A port held by a process this app can tie
to the service is "running"; held by anything else, "occupied"; free, "stopped", or
"crashed" when the app saw a process it started end on its own. On a busy machine the
holder may not be described in time; the process this app started is then still its own.
"""

from __future__ import annotations

import time
from typing import Any, Protocol

from hub.checks.exposed import secrets_report
from hub.checks.freshness import last_checked
from hub.checks.pins import package_drift
from hub.checks.ports import contested_ports
from hub.checks.testresults import TestResults
from hub.data.store import Store
from hub.identity import PRODUCT_NAME, VERSION
from hub.process.ownership import OwnershipResolver
from hub.scan.changes import ChangeSet
from hub.scan.drift import drift_report
from hub.scan.hygiene import hygiene_report
from hub.scan.issues import IssueReporter
from hub.services.runnable import RunnableServices

RUNNING = "running"
OCCUPIED = "occupied"
STOPPED = "stopped"
CRASHED = "crashed"
#: The machine's sockets could not be read, so no service can be judged.
UNKNOWN = "unknown"


class SocketReader(Protocol):
    def listening_ports(self) -> dict[int, int] | None: ...


class ProcessReader(Protocol):
    def describe(self, pids: Any) -> dict[int, dict]: ...


class LaunchRecords(Protocol):
    def records(self) -> dict[str, Any]: ...

    def crashes(self) -> dict[str, Any]: ...

    def detect_exits(self, listening: dict[int, Any] | None = None) -> list[str]: ...


class StateBuilder:
    """Assembles the page's state from the store and one look at the machine."""

    def __init__(self, store: Store, launches: LaunchRecords, sockets: SocketReader,
                 processes: ProcessReader) -> None:
        self._store = store
        self._launches = launches
        self._sockets = sockets
        self._processes = processes
        self._tests = TestResults(store.directory)
        self._runnable = RunnableServices()

    def build(self, roots: list[str]) -> dict[str, Any]:
        snapshot = self._store.snapshot.read()
        projects = snapshot.get("projects") or []
        services = [service for project in projects for service in project.get("services") or []]
        state = {
            "product": PRODUCT_NAME,
            "version": VERSION,
            "generated_at": time.time(),
            "scanned_at": snapshot.get("generated_at"),
            "roots": roots,
            "projects": projects,
            "services": self.service_states(services),
            "issues": IssueReporter.report(projects, self._store.issues),
            "hygiene": hygiene_report(projects),
            "secrets": secrets_report(projects),
            "changes": ChangeSet.between(self._store.previous_snapshot.read(), snapshot),
            "drift": drift_report(projects),
            "package_drift": package_drift(projects),
            "contested_ports": contested_ports(projects),
            "test_results": self._tests.report(projects),
        }
        state["last_checked"] = last_checked(state, self._store.issues.read())
        return state

    def service_states(self, services: list[dict[str, Any]]) -> list[dict[str, Any]]:
        listening = self._sockets.listening_ports()
        if listening is None:
            return [{**service, "state": UNKNOWN} for service in services]
        held = {listening[service["port"]] for service in services if service.get("port") in listening}
        described = self._processes.describe(sorted(held)) if held else {}
        self._launches.detect_exits(listening)  # else a service that ended on its own reads as stopped, or running
        records = self._launches.records()
        crashes = self._launches.crashes()
        # The process is matched against the command as declared; the page gets the record without its secrets.
        declared = self._runnable.every(services)
        return [{**service, "state": self._state(command, declared, listening, described, records, crashes)}
                for service, command in zip(services, declared, strict=True)]

    @staticmethod
    def _state(service: dict[str, Any], declared: list[dict[str, Any]], listening: dict[int, int],
               described: dict[int, dict], records: dict[str, Any], crashes: dict[str, Any]) -> str:
        record = records.get(service["id"])
        pid = listening.get(service.get("port")) if service.get("port") else None
        if pid is None:
            if record and not service.get("port"):
                return RUNNING
            return CRASHED if service["id"] in crashes else STOPPED
        process = described.get(pid)
        if record and record.get("pid") == pid and (process is None or OwnershipResolver.matches_record(process, record)):
            return RUNNING
        return RUNNING if OwnershipResolver.matches_service(process, service, declared) else OCCUPIED
