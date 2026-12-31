"""What a person can do with tasks and ideas.

A task may belong to a repository. It keeps the repository's folder and name, not the
scan's id: a repository that leaves the scan (moved, renamed, its folder taken off the
list) keeps its tasks, which then say the repository was not found, and they are tied to
it again when it is scanned again.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable
from typing import Any

from hub.work import rules
from hub.work.database import WorkDatabase, WorkUnavailable
from hub.work.rules import WorkRefused
from hub.work.table import WorkTables
from hub.work.transfer import WorkTransfer

Repositories = Callable[[], list[dict[str, Any]]]
#: A checklist step's id is SQLite's row number; anything outside this cannot be one.
STEP_MAX = 2**62


def folder_key(path: str) -> str:
    """One folder, however it is spelled: Windows ignores case and takes either slash."""
    return os.path.normcase(os.path.normpath(path))


class WorkList:
    """Tasks and ideas over one `WorkDatabase`, told which repositories the last scan found."""

    def __init__(self, database: WorkDatabase, repositories: Repositories, now: Callable[[], float] = time.time) -> None:
        self.database = database
        self._repositories = repositories
        self._now = now
        self.transfer = WorkTransfer(database, now)

    def view(self, projects: list[dict[str, Any]]) -> dict[str, Any]:
        """What the page draws. A file that cannot be read is said, never shown as an empty list."""
        try:
            with self.database.reading() as connection:
                tables = WorkTables(connection)
                tasks, ideas = tables.tasks(), tables.ideas()
        except WorkUnavailable as error:
            return {"tasks": [], "ideas": [], "work_error": str(error)}
        ids = {folder_key(project["path"]): project["id"] for project in projects if project.get("path")}
        return {"tasks": [self._shown(task, ids) for task in tasks],
                "ideas": [{"id": idea["uid"], "text": idea["text"], "created_at": idea["created_at"]} for idea in ideas],
                "work_error": None}

    def add_task(self, title: Any, project: Any = None, due: Any = None) -> None:
        task = self._new_task(uuid.uuid4().hex, rules.text(title, "the task"), rules.due(due), self._link(project))
        with self.database.writing() as connection:
            WorkTables(connection).add_task(task)

    def update_task(self, task_id: Any, changes: dict[str, Any]) -> None:
        """Changes only what `changes` names: `title`, `state`, `due` or `project` ("" unties it)."""
        cleaned: dict[str, Any] = {}
        if "title" in changes:
            cleaned["title"] = rules.text(changes["title"], "the task")
        if "state" in changes:
            cleaned["state"] = rules.state(changes["state"])
        if "due" in changes:
            cleaned["due"] = rules.due(changes["due"])
        if "project" in changes:
            cleaned.update(self._link(changes["project"]))
        if not cleaned:
            raise WorkRefused("nothing to change was given")
        with self.database.writing() as connection:
            tables = WorkTables(connection)
            tables.save_task({**tables.task(rules.identifier(task_id)), **cleaned, "updated_at": self._now()})

    def remove_task(self, task_id: Any) -> None:
        with self.database.writing() as connection:
            WorkTables(connection).remove_task(rules.identifier(task_id))

    def add_step(self, task_id: Any, text: Any) -> None:
        uid, line = rules.identifier(task_id), rules.text(text, "the step")
        with self.database.writing() as connection:
            tables = WorkTables(connection)
            tables.task(uid)
            if tables.step_count(uid) >= rules.MAX_STEPS:
                raise WorkRefused(f"a checklist holds at most {rules.MAX_STEPS} steps")
            tables.add_step(uid, line)

    def set_step(self, task_id: Any, step: Any, done: Any) -> None:
        with self.database.writing() as connection:
            WorkTables(connection).set_step(rules.identifier(task_id), self._step(step), rules.done(done))

    def remove_step(self, task_id: Any, step: Any) -> None:
        with self.database.writing() as connection:
            WorkTables(connection).remove_step(rules.identifier(task_id), self._step(step))

    def add_idea(self, text: Any) -> None:
        idea = {"uid": uuid.uuid4().hex, "text": rules.text(text, "the idea"), "created_at": self._now()}
        with self.database.writing() as connection:
            WorkTables(connection).add_idea(idea)

    def remove_idea(self, idea_id: Any) -> None:
        with self.database.writing() as connection:
            WorkTables(connection).remove_idea(rules.identifier(idea_id))

    def promote_idea(self, idea_id: Any) -> None:
        """The idea becomes an open task with the same id, so importing an older file cannot bring the idea back."""
        uid = rules.identifier(idea_id)
        with self.database.writing() as connection:
            tables = WorkTables(connection)
            idea = tables.idea(uid)
            tables.add_task(self._new_task(uid, idea["text"], None, self._link(None)))
            tables.remove_idea(uid)

    def _new_task(self, uid: str, title: str, due: str | None, link: dict[str, str | None]) -> dict[str, Any]:
        now = self._now()
        return {"uid": uid, "title": title, "state": "open", "due": due, **link, "created_at": now, "updated_at": now}

    def _link(self, project: Any) -> dict[str, str | None]:
        """The folder and name to keep for a repository named by the last scan's id, or neither."""
        if project is None or project == "":
            return {"repo_path": None, "repo_name": None}
        for found in self._repositories():
            if found.get("id") == project and found.get("path"):
                return {"repo_path": str(found["path"]), "repo_name": str(found.get("name") or found["id"])}
        raise WorkRefused("that repository is not in the last scan; scan again")

    @staticmethod
    def _step(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < STEP_MAX:
            raise WorkRefused("`step` must be a step's number")
        return value

    @staticmethod
    def _shown(task: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
        path = task["repo_path"]
        return {"id": task["uid"], "title": task["title"], "state": task["state"], "due": task["due"],
                "project_id": ids.get(folder_key(path)) if path else None,
                "repository": task["repo_name"], "repository_path": path, "steps": task["steps"]}
