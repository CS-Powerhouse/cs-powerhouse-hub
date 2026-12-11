"""Makes a test run offline for certain: any Python connection to an address that is not this machine is refused.

Python imports `sitecustomize` at start-up from anything on PYTHONPATH, so putting this folder there (the commit hook
does) covers the test run and every Python process a test starts. A refused connection raises an OSError that says so
and is appended to `OFFLINE_GUARD_LOG` when that is set, so a test that quietly depends on the network fails the same
way every time instead of timing out some of the time. Tools that are not Python (git, gh) are kept off the network
by the proxy variables the hook sets.
"""

from __future__ import annotations

import os
import socket

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex


def _refuse_if_remote(address: object) -> None:
    host = address[0] if isinstance(address, tuple) else address
    if not isinstance(host, str) or host in LOCAL_HOSTS or host.startswith("\0") or not host:
        return
    log = os.environ.get("OFFLINE_GUARD_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as record:
            record.write(f"{host}\n")
    raise OSError(f"offline guard: a test tried to reach {host}; tests must not use the network")


def _guarded_connect(self: socket.socket, address: object) -> None:
    _refuse_if_remote(address)
    return _connect(self, address)  # type: ignore[arg-type]


def _guarded_connect_ex(self: socket.socket, address: object) -> int:
    _refuse_if_remote(address)
    return _connect_ex(self, address)  # type: ignore[arg-type]


socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
