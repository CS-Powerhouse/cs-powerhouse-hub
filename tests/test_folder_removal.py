"""Removing a folder a program still holds open: tried again, then said plainly, never a bare error."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "install"))

from removal import FolderRemoval  # noqa: E402 - the installer's module, found through the line above


@unittest.skipUnless(sys.platform == "win32", "only Windows refuses to delete a file another handle has open")
class FolderRemovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp()) / "installed"
        self.folder.mkdir()
        self.held = self.folder / "held.pyc"
        self.held.write_bytes(b"x")
        self.handle = self.held.open("rb")
        self.addCleanup(self.handle.close)
        self.addCleanup(shutil.rmtree, self.folder.parent, True)

    def test_an_open_file_really_stops_a_plain_removal(self) -> None:
        # Given a file another handle holds open, when the folder is removed plainly, then Windows refuses (the flake, on demand)
        with self.assertRaises(PermissionError):
            shutil.rmtree(self.folder)

    def test_a_holder_that_lets_go_during_the_wait_is_waited_for(self) -> None:
        waits: list[float] = []

        def sleep(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 2:
                self.handle.close()

        FolderRemoval(attempts=5, pause_seconds=0.5, sleep=sleep).remove(self.folder)
        self.assertFalse(self.folder.exists())
        self.assertEqual(waits, [0.5, 0.5])

    def test_a_holder_that_never_lets_go_ends_in_an_error_naming_the_folder(self) -> None:
        with self.assertRaises(PermissionError) as caught:
            FolderRemoval(attempts=3, sleep=lambda _seconds: None).remove(self.folder)
        self.assertIn(str(self.folder), str(caught.exception))
        self.assertIn("still open", str(caught.exception))

    def test_a_folder_that_is_already_gone_is_not_an_error(self) -> None:
        self.handle.close()
        shutil.rmtree(self.folder)
        FolderRemoval(sleep=lambda _seconds: None).remove(self.folder)


if __name__ == "__main__":
    unittest.main()
