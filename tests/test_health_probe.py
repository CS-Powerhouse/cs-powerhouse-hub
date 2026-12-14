"""Tests for the health probe: a probe of this machine never goes through a proxy."""

from __future__ import annotations

import http.server
import os
import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub.process.health import HealthProbe  # noqa: E402


class _Answering(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 -- the name http.server calls
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_):
        pass


class ProbeIgnoresProxies(unittest.TestCase):
    """A probe of 127.0.0.1 must reach this machine, whatever proxy is set.

    `urlopen` sent it to `HTTP_PROXY` unless `NO_PROXY` named the host, so behind
    a corporate proxy a service that was answering read as down.
    """

    def test_a_dead_proxy_in_the_environment_does_not_fail_a_live_service(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), _Answering)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        dead_proxy = "http://127.0.0.1:9"
        with mock.patch.dict(os.environ, {"HTTP_PROXY": dead_proxy, "http_proxy": dead_proxy,
                                          "NO_PROXY": "", "no_proxy": ""}), \
                mock.patch.object(HealthProbe, "_OPENER", None), \
                mock.patch.object(urllib.request, "_opener", None):
            result = HealthProbe.probe(f"http://127.0.0.1:{server.server_port}", "/health")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], 200)


if __name__ == "__main__":
    unittest.main()
