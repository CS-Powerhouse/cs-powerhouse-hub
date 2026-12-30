"""Tests for how the supervisor stops a service: only what is ours, only when it is really gone, and containers through their engine.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from supervisor_case import OURS, RECORD, SERVICE_ID  # noqa: E402

from hub.data.store import Store  # noqa: E402
from hub.process.ownership import OwnershipResolver  # noqa: E402
from hub.process.supervisor import Supervisor, SupervisorError  # noqa: E402


class AReusedPidIsNeverKilled(unittest.TestCase):
    """Windows gives a dead process's id to the next one, and Stop ran
    `taskkill /T /F` on the recorded id unchecked (public-readiness review 1.F)."""

    SERVICE = {"id": SERVICE_ID, "name": "app", "port": 8004, "path": "E:\\proj"}

    def test_a_recorded_pid_now_held_by_a_later_process_is_left_alone(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Store(temp.name)
        store.supervised.write({"running": {SERVICE_ID: dict(RECORD)}, "crashed": {}})
        supervisor = Supervisor(store)
        killed = mock.Mock(return_value=True)
        for patcher in (
            mock.patch("hub.process.probes.created_at", return_value=RECORD["started_at"] + 3600),
            mock.patch("hub.process.probes.ProcessProbe.port_holders", return_value=[]),
            mock.patch("hub.process.supervisor.winjob.terminate", return_value=False),
            mock.patch("hub.process.supervisor.winjob.alive", return_value=True),
            mock.patch("hub.process.supervisor.winjob.close"),
            mock.patch.object(Supervisor, "_taskkill", killed),
            mock.patch.object(Supervisor, "_confirm_gone", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        with self.assertRaises(SupervisorError):
            supervisor.stop(self.SERVICE)
        killed.assert_not_called()

    def test_the_launched_process_itself_is_not_mistaken_for_a_reuse(self):
        from hub.process import probes
        with mock.patch("hub.process.probes.created_at", return_value=RECORD["started_at"] - 0.2):
            self.assertFalse(probes.was_reused(RECORD["pid"], RECORD["started_at"]))
        with mock.patch("hub.process.probes.created_at", return_value=None):
            self.assertFalse(probes.was_reused(RECORD["pid"], RECORD["started_at"]))


class TaskkillTests(unittest.TestCase):
    def test_a_hung_taskkill_is_a_failed_stop_not_a_frozen_supervisor(self):
        import subprocess

        from hub.process import stopper
        with mock.patch.object(stopper.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("taskkill", 15)) as run:
            self.assertFalse(stopper.ProcessStopper.taskkill(4242))
        self.assertEqual(run.call_args.kwargs["timeout"], stopper.TASKKILL_TIMEOUT_SECONDS)

    def test_a_taskkill_that_cannot_start_is_a_failed_stop_not_a_500(self):
        from hub.process import stopper
        # Given taskkill cannot be launched at all
        with mock.patch.object(stopper.subprocess, "run", side_effect=FileNotFoundError("taskkill")):
            # When a stop asks for it, then the stop reads as not confirmed
            self.assertFalse(stopper.ProcessStopper.taskkill(4242))


class OwnershipBeforeKilling(unittest.TestCase):
    """What Stop is allowed to treat as ours.

    `_owned_pids` is what makes Stop work on something the hub did not start,
    and the price of that reach is that it must never be talked into killing
    an unrelated process that merely holds the declared port. The launch
    record was the weak link: `OwnershipResolver.matches_record` only rules out a
    process *older* than the launch, so without pinning the PID any holder
    that started afterwards qualified -- including a stranger that took the
    port once the service died. A record survives exactly that long whenever
    `detect_exits` cannot read the machine.
    """

    SERVICE = {"id": SERVICE_ID, "name": "app", "port": 8004,
               "path": "E:\\proj", "args": []}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.store.supervised.write({"running": {SERVICE_ID: dict(RECORD)}, "crashed": {}})
        self.supervisor = Supervisor(self.store)

    def patch(self, holders, described):
        for patcher in (
            mock.patch("hub.process.probes.ProcessProbe.port_holders", return_value=holders),
            mock.patch("hub.process.probes.ProcessProbe.describe",
                       return_value=described),
            mock.patch("hub.process.supervisor.winjob.alive", return_value=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_recorded_process_is_ours(self):
        self.patch([RECORD["pid"]], {RECORD["pid"]: OURS})
        self.assertEqual(self.supervisor._owned_pids(self.SERVICE), [RECORD["pid"]])

    def test_a_stranger_on_the_port_is_not_ours_however_recently_it_started(self):
        # Nothing ties it to the project: a different PID from the record, a
        # command line naming neither the path nor any declared argument, and
        # a start time comfortably after the launch -- which is exactly what
        # made the creation-time test on its own say yes.
        stranger = {"name": "notepad.exe", "exe": "C:\\Windows\\notepad.exe",
                    "cmdline": "notepad.exe untitled.txt",
                    "created": RECORD["started_at"] + 500, "parent": 4}
        self.patch([777], {777: stranger})
        self.assertEqual(self.supervisor._owned_pids(self.SERVICE), [])

    def owned_with_a_dead_parent(self, bound_by):
        """What Stop would end when process 777, whose parent 400 has exited, serves the port."""
        self.patch([777], {777: {"cmdline": "python -c spawn_main()", "exe": "", "parent": 400,
                                 "created": RECORD["started_at"] + 500}})
        with mock.patch("hub.process.stopper.winjob.alive", return_value=False), \
                mock.patch("hub.process.probes.ProcessProbe.socket_owners", return_value=bound_by):
            return self.supervisor._owned_pids(self.SERVICE)

    def test_a_worker_serving_the_port_its_dead_parent_bound_is_ours(self):
        self.assertEqual(self.owned_with_a_dead_parent([400]), [777])

    def test_a_program_that_bound_the_port_itself_is_not_ours_once_its_launcher_exits(self):
        self.assertEqual(self.owned_with_a_dead_parent([777]), [])

    def test_an_unreadable_machine_is_no_reason_to_end_anything(self):
        self.assertEqual(self.owned_with_a_dead_parent(None), [])


class ProcessListings(unittest.TestCase):
    def test_output_that_is_not_a_process_listing_is_unreadable_not_empty(self):
        from hub.process.probes import ProcessProbe
        for output in ("5", '"x"', "[1]", "[null]", "null", "[" * 200_000):
            with self.subTest(output=output[:20]):
                self.assertIsNone(ProcessProbe._parse_or_none(output))

    def test_an_infinite_id_is_dropped(self):
        from hub.process.probes import ProcessProbe
        self.assertEqual(ProcessProbe._parse_or_none('{"ProcessId": 1e999}'), {})


class DamagedCrashRecords(unittest.TestCase):
    def test_records_without_a_usable_time_are_dropped(self):
        from hub.process.lifecycle import ProcessLifecycle
        for crashed in ({"a": "text"}, {"a": {"crashed_at": "yesterday"}}, {"a": {"crashed_at": 10**400}}, ["a"]):
            with self.subTest(str(crashed)[:40]):
                self.assertEqual(ProcessLifecycle.filter_crashes(crashed), {})


class StopThatDidNotWork(unittest.TestCase):
    """A stop that failed must not also give up the record.

    Clearing it either way lost control of a process that was still running:
    the hub forgot it owned it, so the card dropped to unsupervised,
    `detect_exits` stopped watching it, no `last_exit` was ever written for
    it, and closing the job handle unregistered the job's name so the retry
    that might have worked had nothing left to terminate.
    """

    SERVICE = {"id": SERVICE_ID, "name": "app", "port": 8004, "path": "E:\\proj"}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.store.supervised.write({"running": {SERVICE_ID: dict(RECORD)}, "crashed": {}})
        self.supervisor = Supervisor(self.store)

    def patch(self, gone):
        for patcher in (
            mock.patch("hub.process.probes.ProcessProbe.port_holders",
                       return_value=[RECORD["pid"]]),
            mock.patch("hub.process.probes.ProcessProbe.describe",
                       return_value={RECORD["pid"]: OURS}),
            mock.patch("hub.process.supervisor.winjob.terminate", return_value=True),
            mock.patch("hub.process.supervisor.winjob.alive", return_value=not gone),
            mock.patch("hub.process.supervisor.winjob.close"),
            mock.patch.object(Supervisor, "_taskkill", return_value=False),
            mock.patch.object(Supervisor, "_confirm_gone", return_value=gone),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def running(self):
        return sorted(self.store.supervised.read()["running"])

    def test_a_stop_that_could_not_kill_it_keeps_the_record(self):
        self.patch(gone=False)
        with self.assertRaises(SupervisorError):
            self.supervisor.stop(self.SERVICE)
        self.assertEqual(self.running(), [SERVICE_ID])

    def test_a_stop_that_worked_gives_the_record_up(self):
        self.patch(gone=True)
        self.supervisor.stop(self.SERVICE)
        self.assertEqual(self.running(), [])


DATABASE = {"id": "__machine__::example database",
            "name": "example database", "port": 8034,
            "executable": "podman", "path": None,
            "args": ["start", "-a", "example-database"]}


#: WSL's relay, as `describe_processes` reports it: it holds the published
#: container port on the Windows side, its command line names nothing, and its
#: parent is a SYSTEM service the hub is not allowed to open.
RELAY = {"name": "wslrelay.exe", "exe": r"C:\Program Files\WSL\wslrelay.exe",
         "cmdline": " --mode 1 --vm-id {69cce4f6} --handle 2136",
         "created": 1_788_489_474, "parent": 6288}


class StoppingAContainer(unittest.TestCase):
    """Stopping a container is asking the engine, never killing a PID.

    On 2026-09-07 Stop on the example database reported success and took
    down the podman VM. `_owned_pids` claimed WSL's port relay as an orphaned
    worker of this service -- its parent is `wslservice.exe`, and
    `winjob.alive` could not open a SYSTEM process, so an unreadable parent
    read as a dead one -- and `taskkill /T /F` did the rest. The relay serves
    every container on the machine, so the database, the four site containers
    and the VM's whole port forwarding went with it.

    Two independent guards came out of that, and these cover both: the engine
    path never collects a PID at all, and `winjob.alive` no longer calls a
    process it may not open dead.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.store.supervised.write({"running": {}, "crashed": {}})
        self.supervisor = Supervisor(self.store)
        self.addCleanup(mock.patch.stopall)

    def patch(self, *, stopped=True, listening=None):
        self.engine = mock.patch("hub.process.ownership.OwnershipResolver.stop_container",
                                 return_value=stopped).start()
        self.killed = mock.patch("hub.process.supervisor.Supervisor._taskkill").start()
        self.terminated = mock.patch("hub.process.supervisor.winjob.terminate").start()
        mock.patch("hub.process.supervisor.winjob.close").start()
        mock.patch("hub.process.sockets.SocketProbe.listening_ports",
                   return_value=listening if listening is not None else {}).start()

    def test_the_engine_is_asked_and_nothing_is_killed(self):
        self.patch()
        self.assertTrue(self.supervisor.stop(DATABASE))
        self.engine.assert_called_once_with(DATABASE)
        self.killed.assert_not_called()
        self.terminated.assert_not_called()

    def test_a_port_still_held_is_a_failed_stop_not_a_kill(self):
        # The engine said it stopped and the port is still bound. The old path
        # answered that by escalating to taskkill, which is the step that
        # killed the relay. Here it is reported as a failure instead.
        self.patch(listening={8034: {"pid": 6180, "address": "127.0.0.1"}})
        mock.patch("hub.process.probes.ProcessProbe.port_holders",
                   return_value=[6180]).start()
        mock.patch("hub.process.probes.ProcessProbe.describe",
                   return_value={6180: RELAY}).start()
        with self.assertRaises(SupervisorError):
            self.supervisor.stop(DATABASE)
        self.killed.assert_not_called()

    def test_an_engine_that_refuses_stops_nothing(self):
        self.patch(stopped=False)
        with self.assertRaises(SupervisorError):
            self.supervisor.stop(DATABASE)
        self.killed.assert_not_called()

    def test_the_relay_is_never_collected_as_a_pid_to_kill(self):
        # The other half, at the layer that actually chose the victim. Even
        # asked directly, `_owned_pids` must not claim the relay: its parent
        # is alive, it simply cannot be opened.
        mock.patch("hub.process.probes.ProcessProbe.port_holders",
                   return_value=[6180]).start()
        mock.patch("hub.process.probes.ProcessProbe.describe",
                   return_value={6180: RELAY}).start()
        mock.patch("hub.process.supervisor.winjob.alive", return_value=True).start()
        self.assertEqual(self.supervisor._owned_pids(DATABASE), [])


class StartIsNotOfferedForARunningContainer(unittest.TestCase):
    """`is_running` has to see the container, or Start launches a second copy.

    The same recognition the card uses, and deliberately not the one
    `_owned_pids` uses: this answer decides whether to launch, that one
    decides what to kill.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.store.supervised.write({"running": {}, "crashed": {}})
        self.supervisor = Supervisor(self.store)
        self.addCleanup(mock.patch.stopall)

    def machine(self, published):
        mock.patch("hub.process.sockets.SocketProbe.listening_ports",
                   return_value={8034: 6180}).start()
        mock.patch("hub.process.probes.ProcessProbe.describe",
                   return_value={6180: RELAY}).start()
        mock.patch.object(OwnershipResolver, "container_host_ports",
                          return_value=published).start()

    def test_a_running_container_counts_as_running(self):
        self.machine({8034: {"example-database"}})
        self.assertTrue(self.supervisor.is_running(DATABASE))

    def test_a_stranger_on_the_port_does_not(self):
        self.machine({8034: {"something-else"}})
        self.assertFalse(self.supervisor.is_running(DATABASE))
