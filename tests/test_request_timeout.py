"""A client that stops sending part-way through a request does not hold a server thread forever."""

from __future__ import annotations

import socket
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from hub.http.routes import ApiRoutes, RequestHandler, StaticFiles, handler_for
from hub.http.token import LaunchToken, RequestGuard
from hub.http.server import STATIC_DIR


class SlowClient(unittest.TestCase):
    def test_a_handler_gives_up_on_a_stalled_connection_after_a_bounded_wait(self) -> None:
        # The default must be a number: `None` (the standard library's default) waits forever.
        self.assertIsNotNone(RequestHandler.timeout)
        self.assertLessEqual(RequestHandler.timeout, 60)

    def test_a_body_that_never_finishes_is_dropped_and_the_connection_closed(self) -> None:
        handler = handler_for(mock.Mock(spec=ApiRoutes), RequestGuard(LaunchToken.disabled(), 1), StaticFiles(STATIC_DIR))
        handler.timeout = 0.4  # the real wait is longer; the mechanism is what is under test
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)  # runs second: the socket is closed only after the loop has stopped
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(client.close)
        # Given a request that promises 100 bytes of body and sends 5
        client.sendall(f"POST /api/scan HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 100\r\n\r\nhello".encode())
        # When the client then says nothing, then the server closes the connection instead of waiting on it
        started = time.monotonic()
        client.settimeout(5)
        try:
            while client.recv(4096):
                pass
        except ConnectionError:
            pass
        self.assertLess(time.monotonic() - started, 3)


if __name__ == "__main__":
    unittest.main()
