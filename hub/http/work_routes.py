"""The task and idea routes. Each change answers with the whole state, as the other changes do."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hub.app import HubApp
from hub.work.transfer import MAX_FILE_BYTES

IMPORT_PATH = "/api/work/import"
#: The one route whose body may be larger than a small JSON object.
BODY_LIMITS = {IMPORT_PATH: MAX_FILE_BYTES}


class WorkRoutes:
    """Maps each path to the `WorkList` operation it asks for; what a value may hold is `hub/work/rules.py`'s."""

    def __init__(self, app: HubApp) -> None:
        self._app = app

    def gets(self) -> dict[str, Callable[[dict[str, list[str]]], Any]]:
        return {"/api/work/export": lambda _query: self._app.work.transfer.export()}

    def posts(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        app = self._app
        changes: dict[str, Callable[[dict[str, Any]], None]] = {
            "/api/tasks/add": lambda body: app.work.add_task(body.get("title"), body.get("project"), body.get("due")),
            "/api/tasks/update": lambda body: app.work.update_task(body.get("id"), body),
            "/api/tasks/remove": lambda body: app.work.remove_task(body.get("id")),
            "/api/tasks/steps/add": lambda body: app.work.add_step(body.get("id"), body.get("text")),
            "/api/tasks/steps/set": lambda body: app.work.set_step(body.get("id"), body.get("step"), body.get("done")),
            "/api/tasks/steps/remove": lambda body: app.work.remove_step(body.get("id"), body.get("step")),
            "/api/ideas/add": lambda body: app.work.add_idea(body.get("text")),
            "/api/ideas/remove": lambda body: app.work.remove_idea(body.get("id")),
            "/api/ideas/promote": lambda body: app.work.promote_idea(body.get("id")),
        }
        routes = {path: self._answering_state(change) for path, change in changes.items()}
        routes[IMPORT_PATH] = lambda body: {"imported": app.work.transfer.import_file(body), **app.state()}
        return routes

    def _answering_state(self, change: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], Any]:
        def run(body: dict[str, Any]) -> Any:
            change(body)
            return self._app.state()

        return run
