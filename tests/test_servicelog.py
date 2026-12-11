"""Tests for the per-service log files.

The log drawer reads incrementally, so the offset arithmetic is what keeps a
long-running service from being re-sent from the top every second -- and what
keeps a rotated file from breaking the reader instead of merely skipping a
little.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub.process.servicelog import LogStore  # noqa: E402

SERVICE = r"e:\projects\thing::api"


class Paths(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = LogStore(Path(self.temp.name))
        self.addCleanup(self.temp.cleanup)

    def test_a_service_id_becomes_a_safe_filename(self):
        path = self.store.path_for(SERVICE)
        for unsafe in ("\\", ":", "/"):
            self.assertNotIn(unsafe, path.name)
        self.assertTrue(path.name.endswith(".log"))

    def test_the_same_service_always_maps_to_the_same_file(self):
        self.assertEqual(self.store.path_for(SERVICE), self.store.path_for(SERVICE))

    def test_different_services_do_not_collide(self):
        self.assertNotEqual(self.store.path_for(SERVICE), self.store.path_for(SERVICE + "2"))


class Reading(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = LogStore(Path(self.temp.name))
        self.addCleanup(self.temp.cleanup)

    def write(self, text):
        self.store.path_for(SERVICE).write_text(text, encoding="utf-8")

    def test_a_missing_log_reads_as_empty_rather_than_failing(self):
        self.assertEqual(self.store.read(SERVICE), {"text": "", "offset": 0, "size": 0})

    def test_reading_from_the_start_returns_everything(self):
        self.write("hello world")
        chunk = self.store.read(SERVICE, 0)
        self.assertEqual(chunk["text"], "hello world")
        self.assertEqual(chunk["offset"], 11)

    def test_reading_from_an_offset_returns_only_what_is_new(self):
        self.write("hello world")
        first = self.store.read(SERVICE, 0)
        self.write("hello world and more")
        second = self.store.read(SERVICE, first["offset"])
        self.assertEqual(second["text"], " and more")

    def test_an_offset_past_the_end_falls_back_to_the_tail(self):
        """The file may have rotated between two polls, and a viewer that
        breaks when that happens is worse than one that skips a little."""
        self.write("short")
        chunk = self.store.read(SERVICE, 9999)
        self.assertEqual(chunk["text"], "short")

    def test_a_negative_offset_asks_for_the_tail(self):
        """Used when capturing a crash: the last thing it said, not the first."""
        self.write("abcdefghij")
        chunk = self.store.read(SERVICE, -1, limit=4)
        self.assertEqual(chunk["text"], "ghij")

    def test_reads_are_capped_by_the_limit(self):
        self.write("x" * 500)
        self.assertEqual(len(self.store.read(SERVICE, 0, limit=100)["text"]), 100)

    def test_invalid_encoding_does_not_raise(self):
        self.store.path_for(SERVICE).write_bytes(b"\xff\xfe not utf-8")
        self.assertIn("not utf-8", self.store.read(SERVICE)["text"])

    def test_appending_yields_a_handle_the_child_can_own(self):
        path, handle = self.store.open_for_append(SERVICE)
        try:
            handle.write(b"from the child\n")
        finally:
            handle.close()
        self.assertEqual(path.read_text(encoding="utf-8"), "from the child\n")


if __name__ == "__main__":
    unittest.main()
