"""The HTTP surface: the page's files, and a small JSON API that forwards to `HubApp`.

Every request passes `RequestGuard` first. Handlers parse the request and shape the
answer; what each operation does is `hub/app.py`'s.
"""

from __future__ import annotations

import json
import logging
import mimetypes
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, parse_qs, urlsplit

from hub.app import HubApp, OperationRefused, UnknownService
from hub.http.design_system import DesignSystemPage
from hub.http.token import RequestGuard
from hub.http.work_routes import BODY_LIMITS, WorkRoutes
from hub.settings import HIGHEST_PORT
from hub.work.rules import UnknownItem, WorkRefused

_log = logging.getLogger(__name__)

#: The largest request body read, `BODY_LIMITS` aside: every other body is one small JSON object.
MAX_BODY_BYTES = 64 * 1024
#: Sent with every answer. No inline script or style is used, so the policy can be strict.
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}
#: Addresses that name a whole page rather than a file under /static/.
PAGES = {"/": "index.html", "/index.html": "index.html", "/design-system": "design-system.html"}
STATIC_TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}


class BadRequest(ValueError):
    """A request this API cannot read."""


class ApiRoutes:
    """Maps each API path to the `HubApp` operation it asks for."""

    def __init__(self, app: HubApp) -> None:
        self._app = app
        self._get: dict[str, Callable[[dict[str, list[str]]], Any]] = {
            "/api/health": lambda _query: {"ok": True},
            "/api/state": lambda _query: app.state(),
            "/api/services/log": lambda query: app.log(self._one(query, "id"), self._number(query, "offset", "0")),
            "/api/services/suggest": lambda query: app.suggest_service(self._one(query, "id")),
            "/api/github/status": lambda _query: app.github_status(),
        }
        self._post: dict[str, Callable[[dict[str, Any]], Any]] = {
            "/api/scan": lambda _body: app.scan(),
            "/api/roots/add": lambda body: app.add_root(self._field(body, "path")),
            "/api/roots/remove": lambda body: app.remove_root(self._field(body, "path")),
            "/api/services/start": lambda body: app.start(self._field(body, "id")),
            "/api/services/stop": lambda body: app.stop(self._field(body, "id")),
            "/api/services/declare": lambda body: app.declare_service(
                self._field(body, "id"), self._field(body, "name"), self._field(body, "program"),
                self._text(body, "args"), self._port(body.get("port"))),
            "/api/issues/refresh": lambda _body: app.refresh_issues(),
        }
        work = WorkRoutes(app)
        self._get.update(work.gets())
        self._post.update(work.posts())

    def get(self, path: str) -> Callable[[dict[str, list[str]]], Any] | None:
        return self._get.get(path)

    def post(self, path: str) -> Callable[[dict[str, Any]], Any] | None:
        return self._post.get(path)

    @staticmethod
    def _one(query: dict[str, list[str]], name: str, default: str | None = None) -> str:
        values = query.get(name)
        if values:
            return values[0]
        if default is None:
            raise BadRequest(f"`{name}` is required")
        return default

    @classmethod
    def _number(cls, query: dict[str, list[str]], name: str, default: str) -> int:
        try:
            return int(cls._one(query, name, default))
        except ValueError as error:
            raise BadRequest(f"`{name}` must be a whole number") from error

    @staticmethod
    def _port(value: Any) -> int | None:
        """A port number, or None when none was given."""
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= HIGHEST_PORT:
            raise BadRequest(f"`port` must be a whole number from 1 to {HIGHEST_PORT}, or left out")
        return value

    @staticmethod
    def _text(body: dict[str, Any], name: str) -> str:
        """An optional field's text, or "" when left out. Another shape would be written into a file as-is."""
        value = body.get(name)
        if value is None:
            return ""
        if not isinstance(value, str):
            raise BadRequest(f"`{name}` must be text")
        return value

    @staticmethod
    def _field(body: dict[str, Any], name: str) -> str:
        value = body.get(name)
        if not isinstance(value, str) or not value:
            raise BadRequest(f"`{name}` is required")
        return value


class StaticFiles:
    """Serves the page's own files from one folder, and nothing outside it."""

    def __init__(self, folder: Path, design_system: DesignSystemPage | None = None) -> None:
        self._folder = folder.resolve()
        self._design_system = design_system or DesignSystemPage()

    def find(self, path: str) -> Path | None:
        name = PAGES.get(path) or path.removeprefix("/static/")
        if name == path:
            return None
        try:
            candidate = (self._folder / name).resolve()
            if candidate.parent != self._folder or not candidate.is_file():
                return None
        except (OSError, ValueError):  # a name no file can have
            return None
        if not self._design_system.serves(candidate.name):
            return None
        return candidate

    def read(self, path: Path) -> bytes:
        """A found file's body as it is served."""
        return self._design_system.render(path.name, path.read_bytes())

    @staticmethod
    def content_type(path: Path) -> str:
        return STATIC_TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


class RequestHandler(BaseHTTPRequestHandler):
    """Answers one request; `handler_for` binds a launch's routes, guard and files to a subclass."""

    routes: ApiRoutes
    guard: RequestGuard
    files: StaticFiles
    server_version = "CSPowerhouseHub"
    sys_version = ""
    # Seconds a read or write on one connection may stall. The standard library's default is None (wait
    # forever), so a client that sent half a request held its thread for as long as the hub ran.
    timeout = 30

    def do_GET(self) -> None:  # noqa: N802 - the name http.server dispatches to
        url = self._url()
        if url is None or self._refused(url.path):
            return
        operation = self.routes.get(url.path)
        if operation:
            self._answer(lambda: operation(parse_qs(url.query)))
            return
        found = self.files.find(url.path)
        if not found:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        self._send(HTTPStatus.OK, self.files.read(found), self.files.content_type(found))

    def do_POST(self) -> None:  # noqa: N802 - the name http.server dispatches to
        url = self._url()
        if url is None or self._refused(url.path):
            return
        operation = self.routes.post(url.path)
        if not operation:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        limit = BODY_LIMITS.get(url.path, MAX_BODY_BYTES)
        self._answer(lambda: operation(self._body(limit)))

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class's signature
        _log.debug("%s %s", self.address_string(), format % args)

    def _url(self) -> SplitResult | None:
        """The request's address, or None after answering one that cannot be read."""
        try:
            return urlsplit(self.path)
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "the address cannot be read"})
            return None

    def _refused(self, path: str) -> bool:
        refusal = self.guard.refusal(path, self.headers)
        if refusal:
            self._json(refusal.status, {"error": refusal.reason})
        return refusal is not None

    def _answer(self, operation: Callable[[], Any]) -> None:
        try:
            self._json(HTTPStatus.OK, operation())
        except (UnknownService, UnknownItem) as error:
            self._json(HTTPStatus.NOT_FOUND, {"error": str(error)})
        except (OperationRefused, WorkRefused) as error:
            self._json(HTTPStatus.CONFLICT, {"error": str(error)})
        except BadRequest as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except Exception as error:  # noqa: BLE001 - one failed request must not end the server; it is logged and answered
            _log.exception("request %s failed", self.path)
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"internal error ({type(error).__name__})"})

    def _body(self, limit: int) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as error:
            raise BadRequest("Content-Length is not a number") from error
        if length < 0 or length > limit:
            raise BadRequest(f"a request body must be under {limit} bytes")
        if not length:
            return {}
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise BadRequest("the body is not JSON") from error
        if not isinstance(body, dict):
            raise BadRequest("the body must be a JSON object")
        return body

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def handler_for(routes: ApiRoutes, guard: RequestGuard, files: StaticFiles) -> type[RequestHandler]:
    """A request handler class bound to this launch's routes, guard and files."""
    return type("BoundRequestHandler", (RequestHandler,), {"routes": routes, "guard": guard, "files": files})
