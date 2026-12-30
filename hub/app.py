"""The operations the page can ask for, in one place the HTTP layer only forwards to.

Scanning, changing the scan folders, starting and stopping a service, reading its log,
declaring a repository's first service and refreshing GitHub issues. Each raises `OperationRefused` with a reason a person can
act on when it cannot be done; the HTTP layer turns that into a 4xx answer.
"""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from typing import Any

from hub.data.store import Store
from hub.process.supervisor import Supervisor, SupervisorError
from hub.scan.inventory import Inventory
from hub.scan.issues import IssueFetcher, IssueReporter
from hub.scan.roots import RootRefused, ScanRoots
from hub.services.declare import CommandLine, DeclareRefused, ManifestWriter, ServiceSuggester
from hub.services.github_cli import GitHubCli
from hub.state import StateBuilder

#: How a start that found no program (2) or no folder on the way to it (3) reads. The start happens in another
#: process, so only its text arrives; Windows translates the words after these codes, never the codes.
PROGRAM_NOT_FOUND = ("[WinError 2]", "[WinError 3]")

_log = logging.getLogger(__name__)


class OperationRefused(ValueError):
    """An operation that cannot be carried out, with a reason to show."""


class UnknownService(OperationRefused):
    """A service id the last scan did not find."""


class UnknownProject(UnknownService):
    """A repository id the last scan did not find."""


class HubApp:
    """Owns the store, the supervisor and the scan, and carries out what the page asks."""

    def __init__(self, store: Store, supervisor: Supervisor, inventory: Inventory,
                 state: StateBuilder, issues: type[IssueFetcher] = IssueFetcher,
                 github: GitHubCli | None = None, windows: bool = sys.platform == "win32") -> None:
        self._store = store
        self._supervisor = supervisor
        self._inventory = inventory
        self._state = state
        self._issues = issues
        self._github = github or GitHubCli()
        self._roots = ScanRoots(store.roots)
        self._scan_lock = threading.Lock()
        self._windows = windows

    def state(self) -> dict[str, Any]:
        return self._state.build([str(root) for root in self._roots.list()])

    def scan(self) -> dict[str, Any]:
        """Scan every folder again, keeping the last snapshot to compare against."""
        with self._scan_lock:
            previous = self._store.snapshot.read()
            snapshot = self._inventory.scan(self._roots.list(), previous)
            self._store.previous_snapshot.write(previous)
            self._store.snapshot.write(snapshot)
        return self.state()

    def add_root(self, folder: str) -> dict[str, Any]:
        try:
            self._roots.add(folder)
        except RootRefused as error:
            raise OperationRefused(str(error)) from error
        return self.scan()

    def remove_root(self, folder: str) -> dict[str, Any]:
        try:
            self._roots.remove(folder)
        except RootRefused as error:
            raise OperationRefused(str(error)) from error
        return self.scan()

    def start(self, service_id: str) -> dict[str, Any]:
        service = self._service(service_id)
        if not self._windows:
            raise OperationRefused("Starting and stopping services is Windows only for now: here the Hub could start "
                                   "it but could not find it again or stop it, so it does not start it.")
        try:
            return self._supervisor.start(service)
        except SupervisorError as error:
            raise OperationRefused(self._start_reason(service, error)) from error

    def stop(self, service_id: str) -> dict[str, Any]:
        service = self._service(service_id)
        try:
            self._supervisor.hold(service_id)
            return {"stopped": self._supervisor.stop(service)}
        except SupervisorError as error:
            raise OperationRefused(str(error)) from error

    def log(self, service_id: str, offset: int) -> dict[str, Any]:
        self._service(service_id)
        return self._supervisor.logs.read(service_id, offset)

    def suggest_service(self, project_id: str) -> dict[str, Any]:
        """What a repository's top folder suggests it runs, and whether it already declares anything."""
        repository = self._repository(project_id)
        suggestion = ServiceSuggester().suggest(repository)
        return {"suggestion": suggestion.as_dict() if suggestion else None,
                "path": str(repository), "has_manifest": (repository / ".claude" / "launch.json").exists()}

    def declare_service(self, project_id: str, name: str, program: str, args: str, port: int | None) -> dict[str, Any]:
        """Writes the repository's first `.claude/launch.json` from the command the person confirmed, then scans."""
        repository = self._repository(project_id)
        entry: dict[str, Any] = {"name": name.strip(), "runtimeExecutable": program.strip(),
                                 "runtimeArgs": list(CommandLine.split(args))}
        if port is not None:
            entry["port"] = port
        try:
            ManifestWriter().write(repository, entry)
        except DeclareRefused as error:
            raise OperationRefused(str(error)) from error
        return self.scan()

    def github_status(self) -> dict[str, Any]:
        return self._github.status().as_dict()

    def refresh_issues(self) -> dict[str, Any]:
        """Ask GitHub, through `gh`, for each scanned repository's open issues.

        The state comes back with `issue_refresh`: how many repositories were asked and which
        failed and why, so the page never reports "read" when `gh` is missing or signed out.
        """
        slugs = IssueReporter.slugs_for(self._projects())
        # A person pressed Refresh, so every repository is asked now, however recent the last answer.
        cache = self._issues.refresh(slugs, self._store.issues, ttl=0)
        failed = [{"slug": slug, "error": str(error)} for slug in slugs
                  if (error := (cache.get(slug) or {}).get("error"))]
        return {**self.state(), "issue_refresh": {"asked": len(slugs), "failed": failed}}

    def adopt(self) -> None:
        """Re-attach to services started before this launch."""
        self._supervisor.adopt()

    @staticmethod
    def _start_reason(service: dict[str, Any], error: SupervisorError) -> str:
        """Why a start failed, in words a person can act on: Windows' own "cannot find the file" names nothing."""
        if str(error).startswith(PROGRAM_NOT_FOUND):
            return (f"{service.get('name', 'the service')} could not start: {service.get('executable')!r} is not "
                    "installed or not on PATH. Install it, or correct runtimeExecutable in the repository's "
                    ".claude/launch.json and press Scan.")
        return str(error)

    def _projects(self) -> list[dict[str, Any]]:
        """Every repository in the last scan."""
        return self._store.snapshot.read().get("projects") or []

    def _repository(self, project_id: str) -> Path:
        for project in self._projects():
            if project.get("id") == project_id and project.get("path"):
                return Path(project["path"])
        raise UnknownProject(f"no repository {project_id!r} in the last scan; scan again")

    def _service(self, service_id: str) -> dict[str, Any]:
        for project in self._projects():
            for service in project.get("services") or []:
                if service.get("id") == service_id:
                    return service
        raise UnknownService(f"no service {service_id!r} in the last scan; scan again")
