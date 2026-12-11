"""How one launch is wired from its parts, which no single part's test can see."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hub.data.store import Store
from hub.http.server import LaunchBuilder
from hub.process.probes import ProcessProbe, created_at
from hub.process.sockets import SocketProbe
from hub.settings import Settings


class HeldPortRefreshTests(unittest.TestCase):
    def test_a_held_port_is_not_looked_up_with_powershell_on_every_refresh(self) -> None:
        # given a launch whose declared port is held by a process that stays the same
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        own = os.getpid()
        Store(Path(folder.name)).snapshot.write({"generated_at": 1.0, "projects": [{
            "id": "app", "name": "app", "path": "C:/code/app", "git": None,
            "services": [{"id": "app::web", "name": "web", "port": 8100, "executable": "node",
                          "args": ["server.js"], "path": "C:/code/app", "project": "app", "project_id": "app"}]}]})
        launch = LaunchBuilder(Settings(Path(folder.name), 0, False, False)).build()
        self.addCleanup(launch.server.server_close)
        answer = {own: {"pid": own, "name": "node.exe", "cmdline": "", "exe": "", "created": created_at(own)}}
        asked: list[list[int]] = []

        def describe(pids: object) -> dict[int, dict]:
            """Like the real probe: no PowerShell launched, and nothing returned, for no PIDs."""
            wanted = sorted(pids)  # type: ignore[call-overload]
            if wanted:
                asked.append(wanted)
            return answer if wanted else {}

        with mock.patch.object(SocketProbe, "listening_ports", return_value={8100: own}), \
                mock.patch.object(ProcessProbe, "describe", side_effect=describe):
            # when the page refreshes its state twice, as it does every five seconds
            launch.app.state()
            launch.app.state()
        # then the machine was asked about that process once
        self.assertEqual(asked, [[own]])


if __name__ == "__main__":
    unittest.main()
