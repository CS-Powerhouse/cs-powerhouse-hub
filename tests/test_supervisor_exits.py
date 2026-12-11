"""Tests for how the supervisor tells a crash from an inherited record.

The fault these cover is a restart reporting a lie. Force-killing the hub and
relaunching it briefly showed a supervised service as "exited unexpectedly",
with a crash log tail, while its process was still running and still bound to
its port -- and then healed itself a minute later, leaving the running record
intact and the crashed map empty.

Two things made that possible. The monitor's first tick reached its own
verdict on records inherited from the previous hub before `adopt()` had looked
at them, and `adopt()` then wrote back a `running` map computed from a read
taken before the crash was recorded, silently restoring what the tick had just
moved. The same evidence produced two answers, and which one you saw depended
on thread timing.

The rule these lock in is narrow on purpose: crash detection is not
suppressed -- telling a crash apart from a deliberate stop is what it is for.
It simply may not run before adoption, and may not call a record gone while
either the process or its port still answers.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from supervisor_case import OURS, RECORD, SERVICE_ID, SupervisorCase  # noqa: E402

from hub.process.lifecycle import CRASH_ALERT_TTL_SECONDS  # noqa: E402
from hub.process.supervisor import Supervisor  # noqa: E402


class FirstTickAfterRestart(SupervisorCase):
    """detect_exits on a hub that has just come up, holding no handles."""

    def test_a_live_and_bound_service_is_never_called_a_crash(self):
        # The reported fault, end to end: a fresh hub, an inherited record,
        # and a process that is demonstrably still there.
        self.patch(alive=True, listening={8004: 45928}, described={45928: OURS})
        self.assertEqual(self.supervisor.detect_exits(), [])
        self.assertEqual(self.crashed(), [])
        self.assertEqual(self.running(), [SERVICE_ID])

    def test_detection_adopts_first_rather_than_judging_a_record_unseen(self):
        # The ordering is the fix, so it is asserted directly: nothing may be
        # decided about an inherited record before adoption has read it.
        self.patch(alive=True, listening={8004: 45928}, described={45928: OURS})
        with mock.patch.object(Supervisor, "adopt", autospec=True) as adopt:
            adopt.side_effect = lambda self: setattr(self, "_adopted", True) or {}
            self.supervisor.detect_exits()
        adopt.assert_called_once()

    def test_adoption_already_done_is_not_repeated_every_tick(self):
        self.patch(alive=True, listening={8004: 45928}, described={45928: OURS})
        self.supervisor.adopt()
        with mock.patch.object(Supervisor, "adopt", autospec=True) as adopt:
            self.supervisor.detect_exits()
        adopt.assert_not_called()

    def test_an_orphaned_child_still_serving_the_port_is_not_a_crash(self):
        # The recorded process is gone, but something inherited its socket --
        # a supervision gap, not an exit. Windows goes on crediting the
        # listening socket to the dead parent that created it, so the holder
        # named here is the dead PID itself.
        self.patch(alive=False, listening={8004: 45928})
        self.assertEqual(self.supervisor.detect_exits(), [])
        self.assertEqual(self.crashed(), [])

    def test_a_port_credited_to_pid_zero_still_counts_as_served(self):
        # netstat reports PID 0 for a socket it cannot attribute. Read with a
        # truthiness test that is "nothing there", and a bound port becomes a
        # crash report.
        self.patch(alive=False, listening={8004: 0})
        self.assertEqual(self.supervisor.detect_exits(), [])
        self.assertEqual(self.crashed(), [])

    def test_an_unreadable_machine_is_not_evidence_of_a_crash(self):
        self.patch(alive=False, listening=None)
        self.assertEqual(self.supervisor.detect_exits(), [])
        self.assertEqual(self.crashed(), [])
        self.assertEqual(self.running(), [SERVICE_ID])


class RealExitsStillReported(SupervisorCase):
    """The point of the code is not blunted: a genuine exit is still a crash."""

    def test_a_process_that_is_gone_with_a_free_port_is_a_crash(self):
        self.patch(alive=False, listening={}, described={45928: OURS})
        self.assertEqual(self.supervisor.detect_exits(), [SERVICE_ID])
        self.assertEqual(self.crashed(), [SERVICE_ID])
        self.assertEqual(self.running(), [])

    def test_dying_while_the_hub_was_down_is_reported_rather_than_dropped(self):
        # Adoption cannot re-attach, and nothing is on the port. Previously
        # this record was silently discarded whenever adoption won the race,
        # so whether you were told depended on thread scheduling.
        self.patch(alive=False, listening={}, described={})
        self.assertEqual(self.supervisor.adopt(), {})
        self.assertEqual(self.crashed(), [SERVICE_ID])
        self.assertEqual(self.running(), [])

    def test_the_log_tail_is_captured_with_the_crash(self):
        self.patch(alive=False, listening={}, described={})
        self.supervisor.detect_exits()
        self.assertIn("log_tail", self.store.supervised.read()["crashed"][SERVICE_ID])


class Adoption(SupervisorCase):
    def test_a_recognised_process_keeps_its_record(self):
        self.patch(alive=True, listening={8004: 45928}, described={45928: OURS})
        self.assertEqual(sorted(self.supervisor.adopt()), [SERVICE_ID])
        self.assertEqual(self.crashed(), [])

    def test_a_reused_pid_running_something_else_loses_the_record(self):
        # Windows reuses PIDs, and the port is free, so nothing supports the
        # claim that this record's service is still up.
        # Older than the launch it would have to be, which is what tells a
        # recycled PID apart from the process the record names.
        stranger = {"name": "notepad.exe", "exe": "C:\\Windows\\notepad.exe",
                    "cmdline": "notepad.exe", "parent": 4,
                    "created": RECORD["started_at"] - 9_000}
        self.patch(alive=True, listening={}, described={45928: stranger})
        self.assertEqual(self.supervisor.adopt(), {})
        self.assertEqual(self.running(), [])

    def test_an_unreadable_machine_leaves_every_record_alone(self):
        self.patch(alive=False, listening=None, described={})
        self.assertEqual(sorted(self.supervisor.adopt()), [SERVICE_ID])
        self.assertEqual(self.crashed(), [])
        self.assertEqual(self.running(), [SERVICE_ID])

    def test_adoption_does_not_overwrite_a_crash_recorded_beside_it(self):
        # The lost update that made the false crash heal itself: adoption
        # wrote back a running map built from a read taken before the crash
        # was recorded, restoring the record and discarding the crash.
        self.store.supervised.write({
            "running": {SERVICE_ID: dict(RECORD)},
            "crashed": {"e:\\other::api": {"name": "api"}},
        })
        self.patch(alive=True, listening={8004: 45928}, described={45928: OURS})
        self.supervisor.adopt()
        self.assertEqual(self.crashed(), ["e:\\other::api"])
        self.assertEqual(self.running(), [SERVICE_ID])


class AnUnreadableProcessQueryIsNotAnEmptyOne(SupervisorCase):
    """A timed-out query read as "no processes": adopt() then recorded every
    launched service as crashed and the keeper started a second copy of each
    (public-readiness review 1.G)."""

    def unreadable(self):
        for patcher in (
            mock.patch("hub.process.probes.ProcessProbe._query_or_none", return_value=None),
            mock.patch("hub.process.sockets.SocketProbe.listening_ports", return_value={}),
            mock.patch("hub.process.supervisor.winjob.close"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_adoption_keeps_every_record_when_the_query_could_not_run(self):
        self.unreadable()
        self.assertEqual(sorted(self.supervisor.adopt()), [SERVICE_ID])
        self.assertEqual(self.crashed(), [])
        self.assertEqual(self.running(), [SERVICE_ID])

    def test_a_service_is_not_called_down_when_its_process_cannot_be_read(self):
        self.unreadable()
        self.assertEqual(self.supervisor._live_record(SERVICE_ID), RECORD)


class LastExitSurvivesDismissal(SupervisorCase):
    """When a service last ended on its own, after the alert has been read.

    `crashed` and `last_exit` answer different questions and are deliberately
    not one record. Dismissing a crash means "stop telling me", and clearing
    the incident along with the alert is what made "when did this last die"
    unanswerable the moment anyone acknowledged it.
    """

    SECOND = r"e:\other::api"

    def die(self):
        self.patch(alive=False, listening={}, described={})
        return self.supervisor.detect_exits()

    def last_exit(self, service_id=SERVICE_ID):
        return (self.store.supervised.read().get("last_exit") or {}).get(service_id)

    def test_an_exit_is_recorded_in_both_places(self):
        self.die()
        self.assertEqual(self.crashed(), [SERVICE_ID])
        self.assertIsNotNone(self.last_exit())
        self.assertEqual(self.last_exit()["count"], 1)

    def test_dismissing_the_crash_leaves_the_incident(self):
        self.die()
        when = self.last_exit()["crashed_at"]
        self.assertTrue(self.supervisor.clear_crash(SERVICE_ID))
        self.assertEqual(self.crashed(), [])
        self.assertEqual(self.last_exit()["crashed_at"], when)

    def test_dismissing_does_not_drop_the_running_map(self):
        # The write-merge trap: every writer used to rebuild the document from
        # two keys, so whichever ran next silently dropped the third.
        self.die()
        self.store.supervised.write({**self.store.supervised.read(),
                                     "running": {self.SECOND: dict(RECORD)}})
        self.supervisor.clear_crash(SERVICE_ID)
        data = self.store.supervised.read()
        self.assertEqual(sorted(data["running"]), [self.SECOND])
        self.assertIn(SERVICE_ID, data["last_exit"])

    def test_one_service_exiting_keeps_anothers_record(self):
        self.die()
        data = self.store.supervised.read()
        data["last_exit"][self.SECOND] = {"crashed_at": 1.0, "first_at": 1.0,
                                          "count": 4, "first_line": ""}
        data["running"] = {SERVICE_ID: dict(RECORD)}
        self.store.supervised.write(data)
        self.die()
        self.assertEqual(self.last_exit(self.SECOND)["count"], 4)

    def test_a_repeat_offender_counts_up_without_moving_first_at(self):
        self.die()
        first = self.last_exit()["first_at"]
        self.store.supervised.write({**self.store.supervised.read(),
                                     "running": {SERVICE_ID: dict(RECORD)}})
        self.die()
        self.assertEqual(self.last_exit()["count"], 2)
        self.assertEqual(self.last_exit()["first_at"], first)


SECOND_ID = r"e:\other::api"


class CrashAlertsExpire(SupervisorCase):
    """"Exited unexpectedly" is an alert with a shelf life, not a permanent state.

    A crash is recorded whenever a launch record vanishes without a `stop()`.
    That is also what closing a script tier's console window, Ctrl-C in a
    terminal, or a reboot looks like -- deliberate shutdowns the hub has no
    way to tell apart from a real crash. Left forever, the red card stops
    meaning anything: three of them had been showing for two and three days.

    The incident record is deliberately untouched, so the card falls back to
    the quiet "last exited on its own" note rather than losing the fact.
    """

    def die(self, ago=0.0):
        self.patch(alive=False, listening={}, described={})
        self.supervisor.detect_exits()
        if ago:
            data = self.store.supervised.read()
            data["crashed"][SERVICE_ID]["crashed_at"] -= ago
            self.store.supervised.write(data)

    def test_a_fresh_crash_is_reported(self):
        self.die()
        self.assertEqual(list(self.supervisor.crashes()), [SERVICE_ID])

    def test_one_just_inside_the_window_is_still_reported(self):
        self.die(ago=CRASH_ALERT_TTL_SECONDS - 60)
        self.assertEqual(list(self.supervisor.crashes()), [SERVICE_ID])

    def test_an_old_one_is_no_longer_an_alert(self):
        self.die(ago=CRASH_ALERT_TTL_SECONDS + 60)
        self.assertEqual(self.supervisor.crashes(), {})

    def test_the_incident_outlives_the_alert(self):
        self.die(ago=CRASH_ALERT_TTL_SECONDS + 60)
        incident = (self.store.supervised.read().get("last_exit") or {}).get(SERVICE_ID)
        self.assertIsNotNone(incident)
        self.assertEqual(incident["count"], 1)

    def test_an_expired_alert_is_pruned_on_the_next_write(self):
        # Not on a timer of its own -- `crashes()` already hides it, so this
        # is only about the document not growing a record of every crash the
        # dashboard stopped mentioning days ago.
        self.die(ago=CRASH_ALERT_TTL_SECONDS + 60)
        self.store.supervised.write({
            **self.store.supervised.read(),
            "running": {SECOND_ID: dict(RECORD)},
        })
        self.patch(alive=False, listening={}, described={})
        self.supervisor.detect_exits()
        self.assertEqual(sorted(self.store.supervised.read()["crashed"]), [SECOND_ID])


class ARelaunchDuringDetectionSurvives(SupervisorCase):
    """detect_exits judges outside the lock, so a restart can land in between.

    The old record is judged gone, then Start writes a new one under the same
    id before the lock is taken. Removing by id alone deleted the new launch
    and reported it as a crash while it ran.
    """

    def test_a_record_replaced_after_the_verdict_is_kept(self):
        self.patch(alive=False, listening={}, described={45928: OURS})
        relaunched = {**RECORD, "pid": 50001, "started_at": RECORD["started_at"] + 60}
        real = Supervisor._still_answering.__func__

        def judge_then_relaunch(cls, record, listening):
            verdict = real(cls, record, listening)
            self.store.supervised.write({"running": {SERVICE_ID: relaunched}, "crashed": {}})
            return verdict

        with mock.patch.object(Supervisor, "_still_answering", classmethod(judge_then_relaunch)):
            self.assertEqual(self.supervisor.detect_exits(), [])
        self.assertEqual(self.store.supervised.read()["running"][SERVICE_ID]["pid"], 50001)
        self.assertEqual(self.crashed(), [])
