"""JsonDocument: a corrupt file is kept, a held file is refused, neither is overwritten with defaults."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hub.data.jsondocument import JsonDocument


class Writes(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.path = self.dir / "config.json"

    def test_an_unreadable_file_is_kept_beside_the_new_one(self):
        self.path.write_text('{"roots": [1,], }', encoding="utf-8")
        doc = JsonDocument(self.path, {"roots": []})
        with self.assertLogs("hub.data.jsondocument", "WARNING"):
            doc.write(doc.read())
        kept = list(self.dir.glob("config.json.unreadable-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(encoding="utf-8"), '{"roots": [1,], }')
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"roots": []})

    def test_a_readable_file_is_replaced_and_no_temp_is_left(self):
        doc = JsonDocument(self.path, {})
        doc.write({"a": 1})
        doc.write({"a": 2})
        self.assertEqual(doc.read(), {"a": 2})
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["config.json"])


if __name__ == "__main__":
    unittest.main()


class HeldFiles(unittest.TestCase):
    """A file another process holds is not a missing file.

    Windows refuses an open while an antivirus scan or a concurrent replace
    has the file. Answering the default there let a read-modify-write save an
    empty document over every launch record in supervised.json.
    """

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "supervised.json"
        self.path.write_text('{"running": {"a": 1, "b": 2}}', encoding="utf-8")
        self.doc = JsonDocument(self.path, {"running": {}}, retry_delays=(0, 0))

    def held(self, times):
        from unittest import mock

        real_open = Path.open
        refusals = []

        def open_(path, *args, **kwargs):
            if path == self.path and len(refusals) < times:
                refusals.append(1)
                raise PermissionError(13, "The process cannot access the file")
            return real_open(path, *args, **kwargs)

        return mock.patch.object(Path, "open", open_)

    def test_a_briefly_held_file_is_read_after_a_retry(self):
        # Given a file held for the first two attempts
        with self.held(times=2):
            # When it is read
            data = self.doc.read()
        # Then the real contents come back
        self.assertEqual(data, {"running": {"a": 1, "b": 2}})

    def test_a_file_that_stays_held_is_refused_and_not_overwritten(self):
        from hub.data.jsondocument import DocumentUnavailable

        # Given a file held through every attempt of one read, then released
        # (retry_delays=(0, 0) is three attempts) before the write
        with self.held(times=3):
            # When a read-modify-write runs against it
            with self.assertRaises(DocumentUnavailable):
                self.doc.update(lambda data: {**data, "running": {**data["running"], "c": 3}})
        # Then the records on disk are untouched
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"running": {"a": 1, "b": 2}})

    def test_a_missing_file_still_reads_as_the_default(self):
        self.path.unlink()
        self.assertEqual(self.doc.read(), {"running": {}})

    def test_a_file_of_the_wrong_shape_reads_as_the_default_and_is_kept_when_replaced(self):
        # Given valid JSON that is not an object (a hand-edit), for a document whose default is one
        for text in ("[]", "null", '"x"', "3"):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                # When it is read, then the default answers and nothing raises
                self.assertEqual(self.doc.read(), {"running": {}})
                # And replacing it sets the original aside, as for invalid JSON
                with self.assertLogs("hub.data.jsondocument", "WARNING"):
                    self.doc.write(self.doc.read())
                kept = sorted(self.path.parent.glob("supervised.json.unreadable-*"))
                self.assertEqual(kept[-1].read_text(encoding="utf-8"), text)
                for old in kept:
                    old.unlink()
