"""The per-launch API token, and the checks every request passes before it is served.

Each launch makes a new random token. The page learns it from the launch link's
fragment (`#token=...`), which a browser never sends to a server, and keeps it for its
tab, so a refresh keeps working. The link is printed to the console and handed to the
browser; it is not written to the data folder (`launch.json` holds the address only).
A program that can reach the port but was not given the link cannot call the API, and a
web page in another tab cannot read the token. It does not stop a program running as
this same Windows user that reads this process's console or the browser's memory: it
guards the port, not the account. On by default; `--no-token` turns it off.

The other checks stop a page on another site from driving this one through the
browser: the Host header must name this machine (DNS rebinding), and an Origin, when
the browser sends one, must be this page's own.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Mapping
from dataclasses import dataclass

from sturdykit.loopback import is_loopback

#: The header the page sends the token in.
TOKEN_HEADER = "X-Hub-Token"  # noqa: S105 - a header name, not a secret
#: Routes answered without the token: whether the app is up says nothing private.
OPEN_ROUTES = frozenset({"/api/health"})
_TOKEN_BYTES = 32


class LaunchToken:
    """This launch's secret, or none when the token is turned off."""

    def __init__(self, value: str | None) -> None:
        self._value = value

    @classmethod
    def generate(cls) -> LaunchToken:
        return cls(secrets.token_urlsafe(_TOKEN_BYTES))

    @classmethod
    def disabled(cls) -> LaunchToken:
        return cls(None)

    @property
    def required(self) -> bool:
        return self._value is not None

    def admits(self, presented: str | None) -> bool:
        if self._value is None:
            return True
        return presented is not None and hmac.compare_digest(presented.encode(), self._value.encode())

    def launch_url(self, base: str) -> str:
        """The address to open: the page, with the token in the fragment when there is one."""
        return f"{base}/#token={self._value}" if self._value else f"{base}/"


@dataclass(frozen=True)
class Refusal:
    """Why a request is not served."""

    status: int
    reason: str


class RequestGuard:
    """Decides whether one request may be served, from its path and headers alone."""

    def __init__(self, token: LaunchToken, port: int) -> None:
        self._token = token
        self._port = port

    def refusal(self, path: str, headers: Mapping[str, str]) -> Refusal | None:
        """None when the request may be served; otherwise the status and reason to answer."""
        if not is_loopback(self._host_name(headers.get("Host"))):
            return Refusal(421, "this app answers only to its own address on this machine")
        origin = headers.get("Origin")
        if origin and origin not in self._own_origins():
            return Refusal(403, "requests from another site are refused")
        if headers.get("Sec-Fetch-Site") == "cross-site":
            return Refusal(403, "requests from another site are refused")
        if path.startswith("/api/") and path not in OPEN_ROUTES and not self._token.admits(headers.get(TOKEN_HEADER)):
            return Refusal(401, "open this app from its launch link; this request has no valid token")
        return None

    def _own_origins(self) -> set[str]:
        return {f"http://127.0.0.1:{self._port}", f"http://localhost:{self._port}", f"http://[::1]:{self._port}"}

    @staticmethod
    def _host_name(host: str | None) -> str | None:
        """The host part of a Host header: `127.0.0.1:8765` and `[::1]:8765` both reduce to the address."""
        if not host:
            return None
        if host.startswith("["):
            return host[1:host.find("]")] if "]" in host else None
        return host.rsplit(":", 1)[0] if host.count(":") == 1 else host
