"""Tests that start what `Launcher` builds, because what `cmd` makes of a line is the thing under test.

The failures these exist against: a batch file in a folder with a space, given
an argument with a space, did not start; an argument `a&echo.X` ran a second
command; and `npm`, a `.cmd`, was "not found".
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from hub.process.launcher import Launcher


class Logs:
    def __init__(self, folder: Path):
        self.path = folder / "service.log"

    def open_for_append(self, service_id):
        return self.path, open(self.path, "ab")


@unittest.skipUnless(os.name == "nt", "cmd and CreateProcess")
class StartedThroughCmd(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "my project"
        self.root.mkdir()
        self.script = self.root / "show args.bat"
        # `%1` is echoed as received, quotes and all: what the batch file was handed.
        self.script.write_text("@echo off\necho first=[%1]\necho second=[%2]\n", encoding="utf-8")
        self.logs = Logs(self.root.parent)

    def output(self, executable, args, env=None):
        import ctypes
        service = {"id": "t::batch", "name": "batch", "path": str(self.root), "executable": executable,
                   "args": args, "env": env or {}}
        process, log, _ = Launcher(self.logs).spawn(service)
        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, process.pid)
        if handle:
            ctypes.windll.kernel32.WaitForSingleObject(handle, 60_000)
            ctypes.windll.kernel32.CloseHandle(handle)
        return log.read_text(encoding="utf-8", errors="replace").splitlines()

    def test_spaces_and_metacharacters_reach_the_script_as_arguments(self):
        lines = self.output("show args.bat", ["two words", "a&echo.X"])
        self.assertEqual(lines, ['first=["two words"]', 'second=["a&echo.X"]'])

    def test_a_batch_program_found_on_the_path_starts(self):
        lines = self.output("show args", ["run"], env={"PATH": str(self.root) + os.pathsep + os.environ["PATH"]})
        self.assertEqual(lines[0], "first=[run]")

    def test_a_bare_python_is_the_paths_not_the_one_beside_the_hub(self):
        # given a PATH whose `python` is a batch file that says who it is
        (self.root.parent / "python.cmd").write_text("@echo off\necho from-the-path\n", encoding="utf-8")
        lines = self.output("python", [], env={"PATH": str(self.root.parent) + os.pathsep + os.environ["PATH"]})
        self.assertEqual(lines, ["from-the-path"], f"ran another python; the Hub's is {sys.executable}")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
