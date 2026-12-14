"""HTTP health checks against running services.

The third question in the runtime probe sequence: does it answer? A bound
port is not a working service. This module owns the single health probe
and the TLS context it uses.
"""

from __future__ import annotations

import ssl
import time
import urllib.error
import urllib.request

# A dev server with reload enabled can take well over a second to answer its
# first request; cs-powerhouse measured 1842ms. Too tight a timeout does
# not report a slow service, it reports a broken one.
HEALTH_TIMEOUT: float = 5.0


class HealthProbe:
    """HTTP health checks against running services.

    Stateless — each call makes a fresh request. The TLS context is shared
    at class scope for efficiency.
    """

    _TLS_CONTEXT: ssl.SSLContext | None = None
    _OPENER: urllib.request.OpenerDirector | None = None

    @classmethod
    def _create_unverified_tls(cls) -> ssl.SSLContext:
        """A TLS context that does not check the certificate.

        A dev server with a self-signed certificate is the normal case here
        (sports-score-keeper serves https on localhost), so validation is
        deliberately not attempted: a TLS failure would be reported as a dead
        service. Safe because health probes only ever address 127.0.0.1.

        Built from ``create_default_context`` rather than the underscore-prefixed
        ``ssl._create_unverified_context``, which is a private helper with no
        compatibility promise, and built once rather than per probe -- six
        workers every five seconds is a lot of contexts to throw away.
        """
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    @classmethod
    def get_tls_context(cls) -> ssl.SSLContext:
        """Shared unverified TLS context for local probes."""
        if cls._TLS_CONTEXT is None:
            cls._TLS_CONTEXT = cls._create_unverified_tls()
        return cls._TLS_CONTEXT

    @classmethod
    def get_opener(cls) -> urllib.request.OpenerDirector:
        """An opener that never sends a probe through a proxy.

        ``urlopen`` honours ``HTTP_PROXY``/``HTTPS_PROXY`` for every host, and
        on Windows the system proxy too, unless ``NO_PROXY`` names the host. A
        probe of 127.0.0.1 sent to a corporate proxy reaches the proxy's own
        loopback, not this machine's, so a service that is answering reads as
        down. An empty ``ProxyHandler`` turns proxying off for this opener only.
        """
        if cls._OPENER is None:
            cls._OPENER = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=cls.get_tls_context()))
        return cls._OPENER

    @staticmethod
    def probe(url: str | None, path: str | None = None) -> dict | None:
        """GET the service and report (ok, status, latency_ms) — never raises.

        ``path`` is a path on the service, which is the form a launch manifest
        uses (``"health": "/livez"``). An absolute URL is accepted there too
        and taken as the whole target: machine.json declared one, and
        concatenating it onto the base produced
        ``http://127.0.0.1:8787http://127.0.0.1:8787/livez`` -- a service that
        was answering perfectly reported as unresponsive, with nothing on the
        card to suggest its manifest was the problem.
        """
        if not url:
            return None
        path = path or ""
        if path.startswith(("http://", "https://")):
            target = path
        else:
            normalized_path = ("/" + path.lstrip("/")) if path else ""
            target = url.rstrip("/") + normalized_path
        started = time.monotonic()
        try:
            with HealthProbe.get_opener().open(target, timeout=HEALTH_TIMEOUT) as response:
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
        except (urllib.error.URLError, OSError, ValueError):
            return {"ok": False, "status": None, "latency_ms": None}
        return {
            "ok": 200 <= status < 400,
            "status": status,
            "latency_ms": int((time.monotonic() - started) * 1000),
        }

    @classmethod
    def check(cls, url: str | None, health: str | None = None,
              data_health: str | None = None) -> dict | None:
        """Liveness, then -- when the manifest declares one -- a route that needs the service's data.

        A `/health` that answers 200 proves the process serves, not that it can
        reach what it serves from: a service can answer 200 there while every
        database route returns 500, because it was started with its data folder
        on a dead drive, and its card stays green.
        ``data_health`` is a cheap read route the manifest names for that.

        It is asked only once liveness passes, and its verdict decides ``ok``.
        Its own result is carried under ``data``, so a card can say which of the
        two failed.
        """
        result = cls.probe(url, health)
        if not result or not result["ok"] or not data_health:
            return result
        data = cls.probe(url, data_health)
        return {**result, "ok": data["ok"], "data": {
            "path": data_health, "ok": data["ok"], "status": data["status"],
            "latency_ms": data["latency_ms"]}}


# Module-level export for backward compatibility
UNVERIFIED_TLS: ssl.SSLContext = HealthProbe.get_tls_context()
