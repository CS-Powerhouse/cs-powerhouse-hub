"""Tests with real processes: whose a program is, and that a start which cannot be recorded leaves none.

The failures these exist against, all found by trying them: two services'
ids made one job name, so Stop on one ended the other; two repositories
declaring `python server.py` on one port read each other as Running, and Stop
on the idle one ended the busy one; and a start whose record could not be
written left its process running, ready to be started a second time.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from hub.identity import JOB_NAME_PREFIX
from hub.process import winjob
from hub.process.supervisor import Supervisor, SupervisorError
from hub.data.store import Store

SERVER = """import socket, sys, time
listener = socket.socket()
listener.bind(("127.0.0.1", int(open("port").read())))
listener.listen()
time.sleep(120)
"""


def spare_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_for(condition, seconds: float = 30) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False


@unittest.skipUnless(winjob.available(), "real processes and job objects; Windows only")
class RealServices(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.port = spare_port()
        (self.root / "data").mkdir()
        self.store = Store(self.root / "data")
        self.run_id = uuid.uuid4().hex[:8]
        self.started: list[int] = []
        self.addCleanup(self._end_started)

    def _end_started(self):
        for pid in self.started:
            if winjob.alive(pid):
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)  # noqa: S603, S607

    def service(self, repository: str, name: str | None = None) -> dict:
        folder = self.root / repository
        folder.mkdir(exist_ok=True)
        (folder / "server.py").write_text(SERVER, encoding="utf-8")
        (folder / "port").write_text(str(self.port), encoding="utf-8")
        return {"id": name or f"t-{self.run_id}-{repository}::web", "name": repository, "path": str(folder),
                "executable": sys.executable, "args": ["server.py"], "port": self.port}

    def supervisor(self, *declared: dict) -> Supervisor:
        return Supervisor(self.store, declared=lambda: list(declared))

    def start(self, supervisor: Supervisor, service: dict) -> int:
        pid = supervisor.start(service)["pid"]
        self.started.append(pid)
        self.assertTrue(wait_for(lambda: listening(self.port)))
        return pid

    def test_stop_never_ends_another_services_recorded_program(self):
        # given two repositories that declare the same command on one port, and B running
        a, b = self.service("a"), self.service("b")
        for label, declared in (("told of B", [a, b]), ("told of nothing", [])):
            with self.subTest(label):
                supervisor = self.supervisor(*declared)
                pid = self.start(supervisor, b)
                # when A is asked whether it is up, and then stopped
                self.assertFalse(supervisor.is_running(a))
                with self.assertRaises(SupervisorError):
                    supervisor.stop(a)
                # then B is untouched and can still be stopped as itself
                self.assertTrue(winjob.alive(pid))
                self.assertTrue(supervisor.is_running(b))
                self.assertTrue(supervisor.stop(b))
                self.assertFalse(winjob.alive(pid))

    def test_a_bare_file_name_claims_nothing_another_service_matches_too(self):
        # given B's program started by hand, so nothing records whose it is
        a, b = self.service("a"), self.service("b")
        process = subprocess.Popen([sys.executable, "server.py"], cwd=b["path"],  # noqa: S603
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.kill)
        self.assertTrue(wait_for(lambda: listening(self.port)))
        supervisor = self.supervisor(a, b)
        # when A is stopped
        with self.assertRaises(SupervisorError):
            supervisor.stop(a)
        # then the program nobody can place is left alone
        self.assertIsNone(process.poll())

    def test_two_ids_that_read_alike_keep_separate_jobs(self):
        # given two services whose ids differ only in what a job name cannot hold
        first = self.service("a", f"shop-{self.run_id}::web-api")
        second = dict(self.service("b", f"shop-{self.run_id}-web::api"), port=None)
        supervisor = self.supervisor()
        pid = self.start(supervisor, first)
        with mock.patch.object(Supervisor, "_announce"):
            other = supervisor.start(second)["pid"]
        self.started.append(other)
        # when the second is stopped
        supervisor.stop(second)
        # then the first is still running
        self.assertTrue(winjob.alive(pid))

    def test_a_service_started_under_the_old_job_name_is_still_stopped(self):
        # given a service the version before recorded, its job named the old way
        service = self.service("a")
        process = subprocess.Popen([sys.executable, "server.py"], cwd=service["path"],  # noqa: S603
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.kill)
        old_name = JOB_NAME_PREFIX + service["id"].replace("::", "-")
        handle = winjob._kernel.dll.CreateJobObjectW(None, old_name)
        self.addCleanup(winjob.close, handle)
        winjob.assign(handle, process.pid)
        self.store.supervised.write({"running": {service["id"]: {
            "service_id": service["id"], "pid": process.pid, "started_at": time.time(),
            "port": self.port, "path": service["path"]}}})
        self.assertTrue(wait_for(lambda: listening(self.port)))
        # when this version stops it
        self.supervisor(service).stop(service)
        # then it is gone
        self.assertIsNotNone(process.wait(30))

    def test_a_start_that_cannot_be_recorded_leaves_nothing_running(self):
        # given a disk that refuses the record
        service = self.service("a")
        supervisor = self.supervisor(service)
        spawned = []
        real = supervisor._launcher.spawn

        def spawn(item):
            result = real(item)
            spawned.append(result[0].pid)
            self.started.append(result[0].pid)
            return result

        with mock.patch.object(supervisor._launcher, "spawn", spawn), \
                mock.patch.object(supervisor, "_write", side_effect=OSError(28, "No space left on device")):
            # when the service is started
            with self.assertRaisesRegex(SupervisorError, "No space left"):
                supervisor.start(service)
        # then the program it started is gone, so a second start cannot make a second copy
        self.assertTrue(wait_for(lambda: not winjob.alive(spawned[0])))
        self.assertFalse(supervisor._jobs)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
