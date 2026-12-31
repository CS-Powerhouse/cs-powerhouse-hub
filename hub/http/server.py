"""Builds one launch: the objects, the listening socket and the launch link.

Kept apart from `server.py` so a test can build a launch in-process with a fake
machine, and so the entry point stays a few lines.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sturdykit.loopback import LOCAL_HOST

from hub import REPO_ROOT
from hub.app import HubApp
from hub.data.store import Store
from hub.datalock import DataFolderLock
from hub.http.design_system import DesignSystemPage
from hub.http.routes import ApiRoutes, StaticFiles, handler_for
from hub.http.token import LaunchToken, RequestGuard
from hub.process.probes import ProcessDescriptions
from hub.process.sockets import SocketProbe
from hub.process.supervisor import Supervisor
from hub.scan.gitinfo import GitReader
from hub.scan.hygiene import HygieneDetector
from hub.scan.inventory import Inventory
from hub.services.manifest import LaunchManifest
from hub.services.runnable import RunnableServices
from hub.settings import Settings
from hub.state import StateBuilder

_log = logging.getLogger(__name__)

STATIC_DIR = REPO_ROOT / "static"


class ExclusiveServer(ThreadingHTTPServer):
    """Refuses a port another server already holds.

    `HTTPServer` sets `allow_reuse_address`, which on Windows lets a second copy bind
    the same port and share its requests with the first. A second launch must fail
    with "address in use" instead.
    """

    allow_reuse_address = False
    daemon_threads = True
    #: This copy's place on its data folder, which the installer looks for; given up when the server closes.
    data_lock: DataFolderLock | None = None

    def server_close(self) -> None:
        super().server_close()
        if self.data_lock:
            self.data_lock.release()


class StartupError(OSError):
    """A launch that cannot start, saying which part failed."""


class PortError(StartupError):
    """The page's port cannot be bound: another program holds it, or the system refuses it."""

    def __init__(self, port: int, cause: OSError) -> None:
        super().__init__(f"could not listen on port {port}: {cause}")
        self.port = port


class DataFolderError(StartupError):
    """The data folder cannot be created or written."""

    def __init__(self, folder: Path, cause: OSError) -> None:
        super().__init__(f"could not write to the data folder {folder}: {cause}")
        self.folder = folder


@dataclass(frozen=True)
class Launch:
    """A bound server and the link that opens its page."""

    server: ExclusiveServer
    url: str
    app: HubApp

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])


class LaunchBuilder:
    """Wires one launch together from its settings."""

    def __init__(self, settings: Settings, static_dir: Path = STATIC_DIR) -> None:
        self._settings = settings
        self._static_dir = static_dir

    def build(self) -> Launch:
        store = Store(self._settings.data_dir)
        try:
            # Makes the folder for service logs, so a bad data folder fails here.
            runnable = RunnableServices()
            supervisor = Supervisor(store, declared=lambda: runnable.every(store.declared_services()))
        except OSError as error:
            raise DataFolderError(store.directory, error) from error
        app = HubApp(
            store,
            supervisor,
            Inventory(GitReader(), LaunchManifest(), HygieneDetector()),
            StateBuilder(store, supervisor, SocketProbe(), ProcessDescriptions()),
        )
        token = LaunchToken.generate() if self._settings.require_token else LaunchToken.disabled()
        # Bound before the guard exists: with port 0 the system picks the port, and the
        # guard has to know which one to accept as this page's own origin.
        # The base handler stands in until then; no request is accepted before serve_forever.
        try:
            server = ExclusiveServer((LOCAL_HOST, self._settings.port), BaseHTTPRequestHandler)
        except OSError as error:
            raise PortError(self._settings.port, error) from error
        port = int(server.server_address[1])
        server.data_lock = DataFolderLock.take(store.directory)
        files = StaticFiles(self._static_dir, DesignSystemPage(self._settings.design_system_page))
        server.RequestHandlerClass = handler_for(ApiRoutes(app), RequestGuard(token, port), files)
        url = token.launch_url(f"http://{LOCAL_HOST}:{port}")
        try:
            # The link's token stays out of this file: it holds the address only, so a program that
            # can read the data folder is not handed the key to the API.
            store.launch.write({"url": f"http://{LOCAL_HOST}:{port}/", "port": port, "pid": os.getpid(),
                                "started_at": time.time(), "token_required": token.required})
        except OSError as error:
            server.server_close()
            raise DataFolderError(store.directory, error) from error
        return Launch(server, url, app)

    @staticmethod
    def prepare(launch: Launch) -> None:
        """Re-attach to running services, then scan in the background so the page opens at once."""
        launch.app.adopt()
        threading.Thread(target=launch.app.scan, name="first-scan", daemon=True).start()
