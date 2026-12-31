"""Any bytes sent to the server get an HTTP answer: no dropped connection, no unhandled error, no 500."""

from __future__ import annotations

import io
import json
import logging
from unittest import mock

from hub.app import HubApp
from hub.http.routes import ApiRoutes, StaticFiles, handler_for
from hub.http.server import STATIC_DIR
from hub.http.token import LaunchToken, RequestGuard
from tests.fuzz_case import FuzzCase, damage, junk, mutate

_PATHS = ("/", "/index.html", "/static/app.js", "/static/", "/static/..%2f..%2fREADME.md", "/static/../server.py",
          "/static/\x00", "/static/CON", "/static/" + "a" * 3000, "//[", "http://[x/api/scan", "/api/health",
          "/api/state", "/api/services/log?id=a&offset=0", "/api/services/log?offset=" + "9" * 5000,
          "/api/services/suggest?id=a", "/api/scan", "/api/roots/add", "/api/services/start",
          "/api/services/declare", "/api/issues/refresh", "*", "?", "/%ff", "/api/work/export", "/api/work/import",
          "/api/tasks/add", "/api/tasks/update", "/api/tasks/steps/set", "/api/ideas/promote")
_BODY = {"path": "C:/code", "id": "app::web", "name": "web", "program": "node", "args": "server.js", "port": 8100}
_HEADERS = ("Origin: http://evil.example", "Sec-Fetch-Site: cross-site", "Content-Length: -1",
            "Content-Length: nan", "Content-Length: " + "9" * 30, "Transfer-Encoding: chunked",
            "Expect: 100-continue", "Host: [", "Connection: keep-alive")


def _app() -> mock.Mock:
    app = mock.Mock(spec=HubApp)
    for name in ("state", "log", "suggest_service", "github_status", "scan", "add_root", "remove_root",
                 "start", "stop", "declare_service", "refresh_issues"):
        getattr(app, name).return_value = {"ok": True}
    # The work list is set up in `HubApp.__init__`, so `spec` does not know it; its own values are fuzzed in test_work.py.
    app.work = mock.Mock()
    app.work.transfer.export.return_value = {"ok": True}
    app.work.transfer.import_file.return_value = {"ok": True}
    return app


class Wire:
    """One connection held in memory: what the client sent, and what the server sent back.

    The handler runs on it directly, so no port is opened and an error it lets through reaches the test.
    """

    def __init__(self, sent_by_client: bytes) -> None:
        self._incoming = io.BytesIO(sent_by_client)
        self.answered = bytearray()

    def settimeout(self, seconds) -> None:
        pass

    def makefile(self, *args, **kwargs) -> io.BytesIO:
        return self._incoming

    def sendall(self, data: bytes) -> None:
        self.answered += data


class HostileRequests(FuzzCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.handler = handler_for(ApiRoutes(_app()), RequestGuard(LaunchToken.disabled(), 1), StaticFiles(STATIC_DIR))

    def answer(self, request: bytes) -> bytes:
        wire = Wire(request)
        self.handler(wire, ("127.0.0.1", 50000), None)
        return bytes(wire.answered)

    def served(self, request: bytes) -> None:
        received = self.answer(request)
        first_line = request.split(b"\n", 1)[0].rstrip(b"\r")
        well_formed = first_line.startswith((b"GET /", b"POST /")) and first_line.endswith(b" HTTP/1.1")
        if received.startswith(b"HTTP/"):
            status = int(received.split()[1])
            # 501 and 505 are the honest answers to a method or HTTP version this server does not speak.
            self.assertTrue(status < 500 or status in (501, 505), received[:300])
        elif well_formed:
            self.assertTrue(received, "a well-formed request line got no answer")

    def request(self, method: str, path: str, body: bytes, extra: tuple[str, ...] = ()) -> bytes:
        lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{1}", *extra]
        if body and not any(line.startswith("Content-Length") for line in extra):
            lines.append(f"Content-Length: {len(body)}")
        return "\r\n".join(lines).encode("utf-8", "surrogatepass") + b"\r\n\r\n" + body

    def test_odd_paths_headers_and_bodies(self):
        def make(rng):
            body = json.dumps(mutate(rng, _BODY) if rng.random() < 0.6 else junk(rng)).encode()
            if rng.random() < 0.3:
                body = damage(rng, body)[:70_000]
            return (rng.choice(("GET", "POST", "PUT", "HEAD")), rng.choice(_PATHS), body,
                    tuple(rng.sample(_HEADERS, rng.choice((0, 0, 0, 1, 2)))))

        self.fuzz(200, make, lambda case: self.served(self.request(*case)))

    def test_damaged_request_bytes(self):
        def make(rng):
            whole = self.request("POST", rng.choice(_PATHS[11:21]), json.dumps(_BODY).encode())
            return damage(rng, whole)[:70_000]

        self.fuzz(150, make, self.served)
