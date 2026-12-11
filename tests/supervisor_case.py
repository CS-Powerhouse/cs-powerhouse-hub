"""Shared fixtures for the supervisor tests: one running record, the process that matches it, and a supervisor over a throwaway data folder.
"""

from __future__ import annotations

import tempfile
import unittest
from unittest import mock

from hub.data.store import Store
from hub.process.supervisor import Supervisor

SERVICE_ID = "e:\\proj::app"


COMMAND = "E:\\proj\\venv\\Scripts\\python.exe -m uvicorn app.main:app"


RECORD = {
    "service_id": SERVICE_ID,
    "name": "app",
    "project": "proj",
    "path": "E:\\proj",
    "port": 8004,
    "pid": 45928,
    "started_at": 1_787_970_455.0,
    "command": COMMAND,
}


# What describe_processes returns for a PID that is still the thing we
# launched. OwnershipResolver.matches_record settles it on creation time -- a process
# older than the launch it claims to be cannot be that launch.
OURS = {"name": "python.exe", "exe": COMMAND.split()[0], "cmdline": COMMAND,
        "created": RECORD["started_at"], "parent": 4}


class SupervisorCase(unittest.TestCase):
    """A supervisor over a throwaway data directory with one running record."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.store.supervised.write({"running": {SERVICE_ID: dict(RECORD)}, "crashed": {}})
        self.supervisor = Supervisor(self.store)

    def patch(self, *, alive, listening, described=None):
        """Stand in for the three machine reads the supervisor makes."""
        for patcher in (
            mock.patch("hub.process.supervisor.winjob.alive", return_value=alive),
            mock.patch("hub.process.supervisor.winjob.close"),
            mock.patch("hub.process.sockets.SocketProbe.listening_ports", return_value=listening),
            mock.patch("hub.process.probes.ProcessProbe.describe",
                       return_value=described if described is not None else {}),
            mock.patch("hub.process.probes.ProcessProbe.describe_if_readable",
                       return_value=described if described is not None else {}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def crashed(self):
        return sorted(self.store.supervised.read()["crashed"])

    def running(self):
        return sorted(self.store.supervised.read()["running"])
