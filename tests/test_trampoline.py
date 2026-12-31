"""A slow start must never leave a running service the Hub has no record of.

On 11/09/2026 a Hub restart of CS Powerhouse waited twenty seconds for the
trampoline, gave up, and deleted the file the trampoline reports through. The
trampoline carried on, started the service, and wrote its PID to a file that
was gone, so the service ran with no record: nothing would restart it, stop it,
or let the next start through its port. These pin the rule that replaced it --
the Hub stops waiting only once the trampoline can no longer start anything,
and a service it did start is handed back however late it reported.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub.data.store import Store  # noqa: E402
from hub.process import winjob  # noqa: E402
from hub.process.launcher import Launcher  # noqa: E402
from hub.process.supervisor import Supervisor  # noqa: E402
from hub.process.trampoline import DetachedSpawner  # noqa: E402

SERVICE_PID = 4242
TRAMPOLINE_PID = 9001


class FakeTrampoline:
    """Stands in for the trampoline process, reporting through the same result file the real one does.

    `report` is what it writes, and `when` is the moment: "at_once" before
    the first wait returns, "after_timeout" once the Hub's wait has already
    run out (the 11/09 incident), or None for a trampoline killed before it
    got that far. `dies_on_kill=False` is a machine too loaded to reap it.
    """

    def __init__(self, args, *, report=None, when=None, dies_on_kill=True):
        self.pid = TRAMPOLINE_PID
        self.result_file = Path(json.loads(args[3])["result"])
        self._report, self._when = report, when
        self._dies_on_kill = dies_on_kill
        self.killed = False
        self.exited = False

    def _write(self):
        self.result_file.write_text(self._report, encoding="utf-8")

    def wait(self, timeout=None):
        if self.exited:
            return 0
        if self._when == "at_once":
            self._write()
            self.exited = True
            return 0
        if self._when == "after_timeout" and not self.killed:
            self._write()  # it gets there, but only after the deadline has passed
        raise subprocess.TimeoutExpired("trampoline", timeout)

    def kill(self):
        self.killed = True
        self.exited = self._dies_on_kill


class SpawnCase(unittest.TestCase):
    def spawner(self, *, children=None, **behaviour):
        """A spawner over one fake trampoline; `self.trampoline` is it once spawn has run."""
        def popen(args, **_):
            self.trampoline = FakeTrampoline(args, **behaviour)
            return self.trampoline
        return DetachedSpawner(timeout=1, popen=popen, children_of=lambda pids: dict(children or {}),
                               interpreter="python")

    def spawn(self, spawner):
        return spawner.spawn(["svc.exe"], None, {}, None, 0)


class SlowStart(SpawnCase):
    def test_a_pid_reported_after_the_timeout_is_still_handed_back(self):
        # The incident: the old code raised here and deleted the file, so the
        # service it went on to start was never recorded.
        spawner = self.spawner(report=str(SERVICE_PID), when="after_timeout")
        self.assertEqual(self.spawn(spawner).pid, SERVICE_PID)

    def test_the_hub_stops_waiting_only_after_the_trampoline_is_dead(self):
        spawner = self.spawner(report=str(SERVICE_PID), when="after_timeout")
        self.spawn(spawner)
        self.assertTrue(self.trampoline.killed)
        self.assertTrue(self.trampoline.exited)

    def test_a_trampoline_that_never_reported_is_killed_and_the_start_refused(self):
        spawner = self.spawner()
        with self.assertRaises(OSError) as raised:
            self.spawn(spawner)
        self.assertTrue(self.trampoline.exited, "gave up while the trampoline could still start the service")
        self.assertIn("no service it started was found", str(raised.exception))

    def test_a_service_started_but_not_reported_is_adopted(self):
        # The kill landed between creating the service and writing its PID.
        spawner = self.spawner(children={SERVICE_PID: {"created": time.time()}})
        self.assertEqual(self.spawn(spawner).pid, SERVICE_PID)

    def test_an_older_orphan_naming_the_same_parent_is_not_adopted(self):
        spawner = self.spawner(children={SERVICE_PID: {"created": 1_000_000_000}})
        with self.assertRaises(OSError):
            self.spawn(spawner)

    def test_an_error_reported_after_the_timeout_is_raised_not_searched_past(self):
        spawner = self.spawner(report="ERR:access denied", when="after_timeout",
                               children={SERVICE_PID: {"created": time.time()}})
        with self.assertRaisesRegex(OSError, "^access denied$"):
            self.spawn(spawner)

    def test_a_trampoline_that_will_not_die_is_reported_by_pid(self):
        spawner = self.spawner(dies_on_kill=False)
        with self.assertRaises(OSError) as raised:
            self.spawn(spawner)
        self.assertIn(str(TRAMPOLINE_PID), str(raised.exception))


class QuickStart(SpawnCase):
    def test_a_reported_pid_is_returned_without_a_kill(self):
        spawner = self.spawner(report=str(SERVICE_PID), when="at_once")
        self.assertEqual(self.spawn(spawner).pid, SERVICE_PID)
        self.assertFalse(self.trampoline.killed)

    def test_an_error_from_the_trampoline_is_raised_as_its_own_words(self):
        spawner = self.spawner(report="ERR:no such file", when="at_once")
        with self.assertRaisesRegex(OSError, "^no such file$"):
            self.spawn(spawner)

    def test_the_result_file_is_removed_either_way(self):
        self.spawn(self.spawner(report=str(SERVICE_PID), when="after_timeout"))
        self.assertFalse(self.trampoline.result_file.exists())


class Logs:
    def __init__(self, folder):
        self._folder = Path(folder)

    def open_for_append(self, service_id):
        path = self._folder / "svc.log"
        return path, open(path, "ab")


@unittest.skipUnless(os.name == "nt", "the trampoline is the Windows launch path")
class LateReportIsRecorded(SpawnCase):
    def test_the_supervisor_records_a_service_whose_pid_came_late(self):
        """End to end through the supervisor: the record is what the keep-alive and every stop read."""
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            supervisor = Supervisor(store)
            spawner = self.spawner(report=str(SERVICE_PID), when="after_timeout")
            supervisor._launcher = Launcher(Logs(folder), spawner=spawner)
            (Path(folder) / "svc.exe").write_bytes(b"")
            service = {"id": "t::svc", "name": "svc", "path": folder, "executable": "svc.exe", "port": None}
            with mock.patch("hub.process.supervisor.winjob.create", return_value=None), \
                    mock.patch.object(Supervisor, "_announce"):
                record = supervisor.start(service)
            self.assertEqual(record["pid"], SERVICE_PID)
            self.assertEqual(store.supervised.read()["running"]["t::svc"]["pid"], SERVICE_PID)


@unittest.skipUnless(winjob.available(), "kills a real process; Windows only")
class RealTrampolineIsKilled(unittest.TestCase):
    def test_a_real_trampoline_past_its_limit_is_dead_when_spawn_gives_up(self):
        """The fakes model kill(); this proves a real interpreter stops when told to."""
        started = []

        def popen(args, **kwargs):
            started.append(subprocess.Popen(args, **kwargs))
            return started[0]

        spawner = DetachedSpawner(timeout=0.5, popen=popen, children_of=lambda pids: {},
                                  script="import time; time.sleep(600)")
        with tempfile.TemporaryDirectory() as folder, open(Path(folder) / "t.log", "ab") as handle,                 self.assertRaises(OSError):
            spawner.spawn([sys.executable, "-c", "pass"], folder, dict(os.environ), handle, 0)
        self.assertIsNotNone(started[0].poll(), "the trampoline outlived the Hub giving up on it")


if __name__ == "__main__":
    unittest.main()
