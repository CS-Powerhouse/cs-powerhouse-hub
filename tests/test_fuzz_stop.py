"""Stop never ends a stranger: over random machines, every process killed is one the service can be shown to own."""

from __future__ import annotations

import logging
from unittest import mock

from hub.process.supervisor import SupervisorError
from tests.fuzz_case import FuzzCase
from tests.supervisor_case import COMMAND, RECORD, SERVICE_ID, SupervisorCase

SERVICE = {"id": SERVICE_ID, "name": "app", "port": RECORD["port"], "path": RECORD["path"],
           "executable": COMMAND.split()[0], "args": ["-m", "uvicorn", "app.main:app"]}
LAUNCHED = RECORD["started_at"]
#: Another project's server, a sibling folder whose name starts the same, and an unrelated program.
STRANGERS = ("E:\\other\\venv\\Scripts\\python.exe -m uvicorn web.main:app",
             "E:\\other\\venv\\Scripts\\python.exe -m uvicorn myapp.main:app",
             "E:\\proj-studio\\venv\\Scripts\\python.exe -m http.server",
             "C:\\Program Files\\db\\postgres.exe -D C:\\data")
SHELL = 4  # still running
GONE = 3  # whatever started the process has exited, as a launcher does; that alone never makes it the service's


def machine(rng):
    """Some processes, some of them holding the port, and a launch record that may point at any of them."""
    processes = {}
    for pid in rng.sample(range(100, 200), rng.randrange(1, 5)):
        ours = rng.random() < 0.3
        command = COMMAND if ours else rng.choice(STRANGERS)
        processes[pid] = {"name": "x.exe", "exe": command.split(" -")[0], "cmdline": command,
                          "parent": rng.choice((SHELL, GONE)),
                          "created": LAUNCHED + rng.choice((-86_400, -60, 0, 1, 60, 86_400)), "ours": ours}
    recorded = rng.choice((*processes, *processes, 999, None))
    if recorded in processes and processes[recorded]["created"] < LAUNCHED:
        # Process ids are unique among live processes: one older than the launch cannot wear the launched one's id.
        processes[recorded]["created"] = LAUNCHED
    holders = rng.sample(sorted(processes), rng.randrange(len(processes) + 1))
    return processes, recorded, holders


class StopKillsOnlyItsOwn(FuzzCase, SupervisorCase):
    def setUp(self):
        SupervisorCase.setUp(self)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.processes, self.holders, self.killed = {}, [], []
        describe = lambda pids: {pid: self.processes[pid] for pid in pids if pid in self.processes}  # noqa: E731
        for target, stand_in in (
            ("hub.process.winjob.alive", lambda pid: pid == SHELL or (pid in self.processes and pid not in self.killed)),
            ("hub.process.winjob.terminate", lambda *_: False),
            ("hub.process.winjob.close", lambda *_: None),
            ("hub.process.sockets.SocketProbe.listening_ports", self._listening),
            ("hub.process.probes.ProcessProbe.port_holders", lambda _port: list(self.holders)),
            ("hub.process.probes.ProcessProbe.socket_owners", lambda _port: list(self.holders)),
            ("hub.process.probes.ProcessProbe.describe", describe),
            ("hub.process.probes.ProcessProbe.describe_if_readable", describe),
            ("hub.process.probes.created_at", lambda pid: self.processes.get(pid, {}).get("created")),
            ("hub.process.stopper.ProcessStopper.taskkill", lambda pid: self.killed.append(pid) or True),
            ("hub.process.stopper.time.sleep", lambda _seconds: None),
        ):
            patcher = mock.patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _listening(self):
        remaining = [pid for pid in self.holders if pid not in self.killed]
        return {RECORD["port"]: remaining[0]} if remaining else {}

    def may_kill(self, pid, recorded) -> bool:
        process = self.processes[pid]
        if process["ours"]:
            return True
        if pid != recorded:
            return False
        # A newer process under the recorded id is a stranger, even holding the service's own port.
        return process["created"] <= LAUNCHED + 30

    def test_no_stranger_is_ever_killed(self):
        def check(case):
            self.processes, recorded, self.holders = case
            self.killed = []
            self.store.supervised.write(
                {"running": {SERVICE_ID: {**RECORD, "pid": recorded}} if recorded else {}, "crashed": {}})
            try:
                self.supervisor.stop(SERVICE)
            except SupervisorError:
                pass  # refusing to stop is always allowed
            strangers = [(pid, self.processes[pid]) for pid in self.killed if not self.may_kill(pid, recorded)]
            self.assertEqual(strangers, [], f"recorded pid {recorded}, port holders {self.holders}")

        self.fuzz(200, machine, check)
