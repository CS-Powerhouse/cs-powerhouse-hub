"""Tests for telling a service's heartbeat from what it actually said.

The asymmetry these protect: leaving noise in is a nuisance, and taking a
real line out is a lie the screen cannot correct. Every case here that could
go either way is asserted to be *kept*.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub.process import lognoise, servicelog  # noqa: E402
from hub.process.servicelog import PRUNE_REPLACE_DELAYS, LogStore  # noqa: E402

UVICORN_OK = 'INFO:     127.0.0.1:53088 - "GET /health HTTP/1.1" 200 OK'
UVICORN_FAIL = 'INFO:     127.0.0.1:53088 - "GET /health HTTP/1.1" 500 Internal Server Error'
COMMON_OK = '::ffff:127.0.0.1 - - [27/Aug/2026 11:36:56] "GET /healthz HTTP/1.1" 200 -'
WSGIREF_OK = '[Thu Aug 27 10:02:48 2026] 127.0.0.1:60795 [200]: GET /health'
WSGIREF_ACCEPT = '[Thu Aug 27 10:02:48 2026] 127.0.0.1:60795 Accepted'


class Recognised(unittest.TestCase):
    def test_the_three_access_log_shapes_these_services_emit(self):
        for line in (UVICORN_OK, COMMON_OK, WSGIREF_OK, WSGIREF_ACCEPT):
            self.assertTrue(lognoise.is_noise(line), line)


class Kept(unittest.TestCase):
    """Everything this must not throw away."""

    def test_a_failing_health_check_is_the_opposite_of_noise(self):
        # The line most worth keeping in the whole file.
        self.assertFalse(lognoise.is_noise(UVICORN_FAIL))

    def test_a_probe_hitting_a_path_the_service_does_not_serve(self):
        # This is why site-studio-editor reads as "not answering", and
        # it is exactly the line that explains it.
        self.assertFalse(lognoise.is_noise(
            'INFO:     127.0.0.1:5 - "GET /health HTTP/1.1" 404 Not Found'))

    def test_a_real_request_that_happens_to_succeed(self):
        self.assertFalse(lognoise.is_noise(
            'INFO:     127.0.0.1:5 - "GET /dashboard HTTP/1.1" 200 OK'))

    def test_a_path_that_merely_starts_like_the_probe(self):
        # A page a service might really serve, not the probe hitting /health.
        self.assertFalse(lognoise.is_noise(
            'INFO:     127.0.0.1:5 - "GET /healthcheck-results HTTP/1.1" 200 OK'))

    def test_a_write_to_the_health_endpoint_is_not_a_probe(self):
        self.assertFalse(lognoise.is_noise(
            'INFO:     127.0.0.1:5 - "POST /health HTTP/1.1" 200 OK'))

    def test_anything_unrecognised(self):
        for line in ("Traceback (most recent call last):",
                     "WARNING:app:Failed to decrypt credentials",
                     "  File \"app.py\", line 3, in <module>",
                     "Serving HTTP on :: port 8006 ..."):
            self.assertFalse(lognoise.is_noise(line), line)

    def test_a_query_string_does_not_hide_the_probe(self):
        self.assertTrue(lognoise.is_noise(
            'INFO:     127.0.0.1:5 - "GET /health?full=1 HTTP/1.1" 200 OK'))


class Strip(unittest.TestCase):
    def test_it_reports_what_it_removed(self):
        text = "\n".join([UVICORN_OK, "real line", UVICORN_OK, UVICORN_FAIL])
        kept, dropped = lognoise.strip(text)
        self.assertEqual(dropped, 2)
        self.assertIn("real line", kept)
        self.assertIn("500", kept)
        self.assertNotIn("200 OK", kept)


class TailAndPrune(unittest.TestCase):
    """Reading backwards past the noise, and removing it from disk."""

    SERVICE = "site::app"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = LogStore(Path(temp.name))

    def write(self, lines):
        path = self.store.path_for(self.SERVICE)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_the_tail_reads_past_thousands_of_heartbeat_lines(self):
        # The case a naive tail gets wrong: the last 20 lines of this file are
        # all heartbeat, so a tail that read a fixed slice returns nothing and
        # looks like a log with no content.
        self.write(["real one", "real two"] + [UVICORN_OK] * 3000)
        page = self.store.tail_lines(self.SERVICE, limit=5)
        self.assertEqual(page["lines"], ["real one", "real two"])
        self.assertEqual(page["dropped"], 3000)

    def test_a_page_is_newest_last_and_walks_backwards(self):
        self.write([f"line {n}" for n in range(100)])
        first = self.store.tail_lines(self.SERVICE, limit=10)
        self.assertEqual(first["lines"][-1], "line 99")
        self.assertFalse(first["exhausted"])
        older = self.store.tail_lines(self.SERVICE, limit=10, before=first["next_before"])
        self.assertTrue(all(line != "line 99" for line in older["lines"]))

    def test_the_noise_can_be_asked_for(self):
        self.write(["real"] + [UVICORN_OK] * 3)
        page = self.store.tail_lines(self.SERVICE, limit=10, include_noise=True)
        self.assertEqual(len(page["lines"]), 4)
        self.assertEqual(page["dropped"], 0)

    def test_a_missing_log_is_an_empty_page_not_an_error(self):
        page = self.store.tail_lines("nothing::here", limit=10)
        self.assertEqual(page["lines"], [])
        self.assertTrue(page["exhausted"])

    def test_pruning_removes_the_heartbeat_and_keeps_the_rest(self):
        path = self.write([UVICORN_OK, "kept one", UVICORN_OK, UVICORN_FAIL, "kept two"])
        self.assertEqual(self.store.prune(path), 2)
        text = path.read_text(encoding="utf-8")
        self.assertIn("kept one", text)
        self.assertIn("kept two", text)
        self.assertIn("500", text)
        self.assertNotIn("200 OK", text)

    def test_pruning_a_clean_log_rewrites_nothing(self):
        path = self.write(["kept one", "kept two"])
        before = path.stat().st_mtime_ns
        self.assertEqual(self.store.prune(path), 0)
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_pruning_keeps_a_line_that_is_not_utf8_byte_for_byte(self):
        path = self.store.path_for(self.SERVICE)
        path.write_bytes(UVICORN_OK.encode() + b"\nnot utf-8 \xff\xfe\r\nkept\n")
        self.assertEqual(self.store.prune(path), 1)
        self.assertEqual(path.read_bytes(), b"not utf-8 \xff\xfe\r\nkept\n")

    def test_a_log_held_open_is_skipped_after_a_short_wait(self):
        # A service that started mid-sweep holds its log, and Windows refuses
        # the replace. The sweep gives up in under a second, not sturdykit's
        # default ten, and leaves the file as it was with no partial beside it.
        waits = []
        store = LogStore(self.store.directory.parent, sleep=waits.append)
        path = self.write([UVICORN_OK, "kept"])
        with mock.patch("os.replace", side_effect=PermissionError("held open")) as replace:
            self.assertEqual(store.prune(path), 0)
        self.assertEqual(replace.call_count, 5)
        self.assertEqual(waits, list(PRUNE_REPLACE_DELAYS))
        self.assertLess(sum(waits), 1.0)
        self.assertIn("200 OK", path.read_text(encoding="utf-8"))
        self.assertEqual([p.name for p in store.directory.iterdir()], [path.name])

    def test_a_sweep_skips_the_logs_of_running_services(self):
        # The precondition the whole design rests on: a file a child holds
        # open cannot be replaced on Windows, so held files are not touched.
        path = self.write([UVICORN_OK, "kept"])
        result = self.store.sweep(held={self.SERVICE})
        self.assertEqual(result["pruned"], 0)
        self.assertIn("200 OK", path.read_text(encoding="utf-8"))

    def test_a_sweep_prunes_everything_else_and_says_how_much(self):
        path = self.write([UVICORN_OK, UVICORN_OK, "kept"])
        result = self.store.sweep(held=set())
        self.assertEqual(result["pruned"], 1)
        self.assertEqual(result["lines"], 2)
        self.assertEqual(path.read_text(encoding="utf-8").strip(), "kept")

    def test_a_page_that_fills_mid_block_resumes_where_it_stopped(self):
        # The bug this exists for: `next_before` was the block boundary, not
        # the point the page stopped at, so a 100-line file returned its last
        # ten lines and declared itself exhausted -- losing ninety.
        self.write([f"line {n}" for n in range(100)])
        seen = []
        page = {"next_before": None, "exhausted": False}
        while not page["exhausted"]:
            page = self.store.tail_lines(self.SERVICE, limit=10,
                                         before=page["next_before"])
            seen = page["lines"] + seen
        self.assertEqual(len(seen), 100)
        self.assertEqual(seen[0], "line 0")
        self.assertEqual(seen[-1], "line 99")

    def walk(self, limit):
        """Every page from the newest back, oldest line first; stops if paging stalls."""
        seen, before, previous = [], None, object()
        while before != previous:
            page = self.store.tail_lines(self.SERVICE, limit=limit, before=before)
            seen = page["lines"] + seen
            if page["exhausted"]:
                break
            previous, before = before, page["next_before"]
        return seen

    def test_a_page_ended_by_the_scan_cap_does_not_split_a_line(self):
        # The cap ends a page part-way through a line: the line's tail was
        # carried, then dropped, and the next page showed only its head.
        lines = [f"line {n:03d} " + "x" * (n % 7) for n in range(60)]
        self.write(lines)
        with mock.patch.object(servicelog, "REVERSE_BLOCK_BYTES", 16), \
                mock.patch.object(servicelog, "REVERSE_MAX_BYTES", 40):
            self.assertEqual(self.walk(limit=1000), lines)

    def test_a_line_longer_than_the_scan_cap_still_lets_paging_move_on(self):
        lines = ["first", "y" * 200, "last"]
        self.write(lines)
        with mock.patch.object(servicelog, "REVERSE_BLOCK_BYTES", 16), \
                mock.patch.object(servicelog, "REVERSE_MAX_BYTES", 40):
            seen = self.walk(limit=1000)
        self.assertEqual((seen[0], seen[-1]), ("first", "last"))
