"""Whatever the data folder holds, the page still gets a state it can read."""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from hub.data.store import Store
from hub.process.probes import ProcessProbe
from hub.process.sockets import SocketProbe
from hub.process.supervisor import Supervisor
from hub.state import StateBuilder
from tests.fuzz_case import FuzzCase, damage, mutate
from tests.test_state_and_app import FakeProcesses, FakeSockets

SERVICE = {"id": "app::web", "name": "web", "port": 8100, "executable": "node", "args": ["server.js"],
           "path": "C:/code/app", "cwd": "C:/code/app", "url": "http://127.0.0.1:8100", "health": "/ok",
           "project": "app", "project_id": "app"}
PROJECT = {
    "id": "app", "name": "app", "path": "C:/code/app", "kind": "node", "group": "code", "kind_group": "apps",
    "modified_at": 1_700_000_000.0, "touched_at": 1_700_000_000.0, "services": [SERVICE],
    "git": {"branch": "main", "hash": "abc", "remote": "https://github.com/o/app.git", "dirty": 2, "ahead": 1,
            "has_upstream": True, "oldest_ahead_at": "2026-01-01T00:00:00+00:00", "unreadable": None},
    "pins": [{"ecosystem": "npm", "name": "left-pad", "spec": "^1.2.0", "file": "package.json"}],
    "hygiene": [{"kind": "no_readme", "detail": "x"}], "drift": [{"kind": "missing", "detail": "x"}],
}
DOCUMENTS = {
    "snapshot.json": {"generated_at": 1_700_000_000.0, "projects": [
        PROJECT, {**PROJECT, "id": "two", "name": "two",
                  "pins": [{"ecosystem": "npm", "name": "left-pad", "spec": "^2.0.0", "file": "package.json"}]}]},
    "snapshot.previous.json": {"generated_at": 1.0, "projects": [{**PROJECT, "git": {"branch": "old", "hash": "a"}}]},
    "supervised.json": {"running": {"app::web": {"pid": 4242, "port": 8100, "started_at": 1_700_000_000.0}},
                        "crashed": {"two::web": {"crashed_at": 1_700_000_000.0}},
                        "last_exit": {"app::web": {"count": 1}}, "held": {"app::web": 1.0}},
    "issues.json": {"o/app": {"open": 2, "prs": 1, "checked_at": 1_700_000_000.0,
                              "items": [{"number": 1, "title": "t", "url": "https://x"}]}},
    "roots.json": {"roots": ["C:/code"]},
}
REPORT = (b'<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite><testcase classname="a" name="b" '
          b'time="0.5"><failure message="no">trace</failure></testcase><testcase name="c" time="1"><skipped/>'
          b"</testcase></testsuite></testsuites>")
_PROCESS = {"name": "node.exe", "exe": "node", "cmdline": "node server.js", "created": 1_700_000_000.0, "parent": 4}


class StateOverDamagedData(FuzzCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        logging.disable(logging.CRITICAL)  # thousands of "could not read" lines are the expected behavior here
        self.addCleanup(logging.disable, logging.NOTSET)

    def state_from(self, files: dict[str, bytes]) -> dict:
        shutil.rmtree(self.folder, ignore_errors=True)
        for name, content in files.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        store = Store(self.folder)
        builder = StateBuilder(store, Supervisor(store), FakeSockets({8100: 4242}), FakeProcesses({4242: _PROCESS}))
        with mock.patch.object(ProcessProbe, "describe_if_readable", return_value={4242: _PROCESS}), \
                mock.patch.object(SocketProbe, "listening_ports", return_value={8100: 4242}):
            return builder.build(["C:/code"])

    def readable(self, files: dict[str, bytes]) -> None:
        # A browser's JSON.parse refuses NaN and Infinity, which Python writes unless told not to.
        json.dumps(self.state_from(files), allow_nan=False)

    def test_the_undamaged_documents_show_both_repositories(self):
        files = {name: json.dumps(document).encode() for name, document in DOCUMENTS.items()}
        files["test-results/app/unit.xml"] = REPORT
        state = self.state_from(files)
        self.assertEqual([project["id"] for project in state["projects"]], ["app", "two"])
        self.assertEqual(state["test_results"]["failing"], 1)

    def test_documents_edited_into_other_shapes(self):
        def make(rng):
            files = {name: json.dumps(mutate(rng, document) if rng.random() < 0.5 else document).encode()
                     for name, document in DOCUMENTS.items()}
            files["test-results/app/unit.xml"] = REPORT
            return files

        self.fuzz(90, make, self.readable)

    def test_documents_and_reports_with_damaged_bytes(self):
        def make(rng):
            files = {name: json.dumps(document).encode() for name, document in DOCUMENTS.items()}
            files["test-results/app/unit.xml"] = REPORT
            for name in rng.sample(sorted(files), rng.randrange(1, 4)):
                files[name] = damage(rng, files[name])
            return files

        self.fuzz(60, make, self.readable)
