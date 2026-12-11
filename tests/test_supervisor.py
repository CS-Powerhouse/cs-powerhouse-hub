"""Tests for starting a service and waiting for it to answer.
"""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from supervisor_case import SERVICE_ID  # noqa: E402

from hub.data.store import Store  # noqa: E402
from hub.process.supervisor import Supervisor, SupervisorError  # noqa: E402


class ReadinessWait(unittest.TestCase):
    """Waiting for a start to bind costs a loopback connect, not a netstat sweep per poll.

    The sweep enumerates every socket on the machine and takes seconds; it ran
    every half second for up to thirty seconds after each start.
    """

    def test_a_port_that_accepts_on_loopback_never_runs_the_sweep(self):
        import socket
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            port = server.getsockname()[1]
            with mock.patch("hub.process.sockets.SocketProbe.listening_ports") as sweep:
                self.assertTrue(Supervisor.wait_until_ready({"port": port}, timeout=2))
        sweep.assert_not_called()

    def test_a_port_bound_elsewhere_is_found_by_a_sweep_every_few_polls(self):
        with mock.patch("hub.process.sockets.SocketProbe.accepts_locally", return_value=False),              mock.patch("hub.process.sockets.SocketProbe.listening_ports", return_value={}) as sweep,              mock.patch("hub.process.supervisor.time.sleep"),              mock.patch("hub.process.supervisor.time.monotonic",
                        side_effect=[0.0] + [float(i) / 100 for i in range(1, 10)] + [99.0]):
            self.assertFalse(Supervisor.wait_until_ready({"port": 1}, timeout=1))
        self.assertEqual(sweep.call_count, 3)

        with mock.patch("hub.process.sockets.SocketProbe.accepts_locally", return_value=False),              mock.patch("hub.process.sockets.SocketProbe.listening_ports", return_value={1: 7}):
            self.assertTrue(Supervisor.wait_until_ready({"port": 1}, timeout=1))


class ConcurrentStarts(unittest.TestCase):
    """A launch runs outside the lock, yet the same service never starts twice."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.supervisor = Supervisor(self.store)
        self.in_spawn = threading.Event()
        self.release_spawn = threading.Event()
        self.spawns = 0

        def slow_spawn(service):
            self.spawns += 1
            self.in_spawn.set()
            self.release_spawn.wait(5)
            return mock.Mock(pid=4242), None, ["app.exe"]

        for patcher in (
            mock.patch.object(self.supervisor._launcher, "spawn", side_effect=slow_spawn),
            mock.patch.object(self.supervisor, "_enclose"),
            mock.patch("hub.process.probes.ProcessProbe.describe_if_readable", return_value={}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = {"id": SERVICE_ID, "name": "app"}

    def _start_in_background(self):
        worker = threading.Thread(target=self.supervisor.start, args=(self.service,))
        worker.start()
        self.assertTrue(self.in_spawn.wait(5))
        return worker

    def test_a_second_start_during_the_launch_is_refused(self):
        worker = self._start_in_background()
        with self.assertRaises(SupervisorError):
            self.supervisor.start(self.service)
        self.release_spawn.set()
        worker.join(5)
        self.assertEqual(self.spawns, 1)
        self.assertIn(SERVICE_ID, self.supervisor.records())

    def test_a_hold_is_not_blocked_by_another_launch(self):
        worker = self._start_in_background()
        held = threading.Thread(target=self.supervisor.hold, args=("other::svc",))
        held.start()
        held.join(2)
        finished = not held.is_alive()
        self.release_spawn.set()
        worker.join(5)
        held.join(5)
        self.assertTrue(finished, "hold waited on a launch it has nothing to do with")
