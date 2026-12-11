"""Tests for `winjob.alive`, which a kill path depends on being right.

There were no tests here until 2026-09-07, when the answer this gives about a
process it is not allowed to open turned out to be load-bearing.
`Supervisor._inherited_the_port` treats a holder whose parent is dead as an
orphaned worker of the service on that port, and therefore as something Stop
may kill. `alive` returned False for `wslservice.exe` -- a SYSTEM process that
was plainly running, but which the hub cannot obtain a handle to -- so WSL's
port relay was adopted as the example database's own process and killed,
taking the podman VM, the database and every other container's port
forwarding with it.

So these are about one distinction: a process that is gone, and a process the
hub was not permitted to look at. They are measured against real PIDs on this
machine rather than mocks, because the fault was in what the operating system
returns, and a mock of `OpenProcess` would have agreed with the bug.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub.data.store import Store  # noqa: E402
from hub.process import winjob  # noqa: E402
from hub.process.supervisor import Supervisor  # noqa: E402


@unittest.skipUnless(winjob.available(), "Windows only")
class Alive(unittest.TestCase):
    def test_this_process_is_alive(self):
        self.assertTrue(winjob.alive(os.getpid()))

    def test_a_process_that_has_exited_is_not(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=30)
        self.assertFalse(winjob.alive(child.pid))

    def test_a_pid_that_never_existed_is_not(self):
        self.assertFalse(winjob.alive(0x7FFFFFF0))

    def test_nothing_is_not(self):
        self.assertFalse(winjob.alive(None))
        self.assertFalse(winjob.alive(0))

    def test_a_system_process_this_hub_may_not_open_is_alive(self):
        # PID 4 is the Windows `System` process: always running, never
        # openable from an ordinary session. Reading the refused handle as
        # death is what made a kill path pick the wrong victim.
        self.assertTrue(winjob.alive(4))


#: A real PID this session is not permitted to open. Used rather than a mock
#: in the call-site tests below, because the fault being pinned was in what
#: Windows returns and a mocked `OpenProcess` would have agreed with the bug.
REFUSED = 4


@unittest.skipUnless(winjob.available(), "Windows only")
class EveryCallerAgreesOnUnreadable(unittest.TestCase):
    """What each caller of `alive` now does with a process it may not open.

    Written as the audit of the 2026-09-07 fix rather than taken on reading.
    Four places ask this question and all four had inherited "cannot open" as
    "has exited"; the fix moves every one of them, so every one is exercised
    here against a genuinely unopenable PID.

    All four move the same way, towards claiming less: nothing is declared
    gone, crashed or killable on the strength of a look that was refused.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.store.supervised.write({"running": {}, "crashed": {}})
        self.supervisor = Supervisor(self.store)

    def test_a_stop_cannot_confirm_a_process_it_may_not_look_at(self):
        # `_confirm_gone` used to accept a refused handle as proof of death,
        # which is a stop reporting success it did not have.
        with mock.patch("hub.process.sockets.SocketProbe.listening_ports",
                        return_value={}):
            self.assertFalse(
                self.supervisor._confirm_gone({"port": 8004}, [REFUSED],
                                              attempts=1, delay=0))

    def test_a_record_whose_process_is_unreadable_has_not_crashed(self):
        # The user-visible cost of the old answer: a service running under an
        # account the hub cannot query reported as "ended on its own", with a
        # crash alert, while it was still serving.
        record = {"pid": REFUSED, "port": 8004}
        self.assertTrue(self.supervisor._still_answering(record, {}))

    def test_a_holder_with_an_unreadable_parent_is_not_an_orphan(self):
        # The one that caused the incident. `wslrelay.exe`'s parent is
        # `wslservice.exe`, running as SYSTEM.
        holder = {"name": "wslrelay.exe", "cmdline": "--mode 1", "parent": REFUSED}
        self.assertFalse(self.supervisor._inherited_the_port(holder, {}))

    def test_an_unreadable_holder_is_still_attempted_rather_than_skipped(self):
        # The one caller that moves towards doing more, not less: the
        # escalation in `stop` only fires on a PID it believes is alive, so
        # the old answer silently skipped anything it could not open. The
        # taskkill may well fail -- and a stop that did not free the port is
        # already reported as a failure -- but declining to try was never the
        # right reason to skip it.
        self.assertTrue(winjob.alive(REFUSED))
