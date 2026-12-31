"""Tasks and ideas to a file and back.

Import only adds. An item is known by its id: one already here is left as it is, whether
or not the file's copy differs, and the answer says how many of each there were. The whole
file is checked before anything is written, so a file is taken in full or not at all.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hub.work import rules
from hub.work.database import WorkDatabase
from hub.work.rules import WorkRefused
from hub.work.table import WorkTables

FORMAT = "cs-powerhouse-hub-work"
FORMAT_VERSION = 1
#: The largest file the import route reads.
MAX_FILE_BYTES = 5 * 1024 * 1024
_TASK_FIELDS = ("title", "state", "due", "repo_path", "repo_name", "steps")


class WorkTransfer:
    def __init__(self, database: WorkDatabase, now: Callable[[], float]) -> None:
        self._database = database
        self._now = now

    def export(self) -> dict[str, Any]:
        with self._database.reading() as connection:
            tables = WorkTables(connection)
            tasks, ideas = tables.tasks(), tables.ideas()
        for task in tasks:
            task["steps"] = [{"text": step["text"], "done": step["done"]} for step in task["steps"]]
        return {"format": FORMAT, "version": FORMAT_VERSION, "tasks": tasks, "ideas": ideas}

    def import_file(self, document: Any) -> dict[str, int]:
        """Adds what is new. Answers counts: tasks and ideas added, items already here, items here but different."""
        tasks, ideas = self._read(document)
        counts = {"tasks_added": 0, "ideas_added": 0, "already_here": 0, "kept_yours": 0}
        with self._database.writing() as connection:
            tables = WorkTables(connection)
            here_tasks = {task["uid"]: task for task in tables.tasks()}
            here_ideas = {idea["uid"]: idea for idea in tables.ideas()}
            for task in tasks:
                uid = task["uid"]
                if uid in here_tasks:
                    counts["already_here" if self._same(here_tasks[uid], task) else "kept_yours"] += 1
                elif uid in here_ideas:
                    counts["kept_yours"] += 1
                else:
                    tables.add_task(task)
                    for step in task["steps"]:
                        tables.add_step(uid, step["text"], step["done"])
                    counts["tasks_added"] += 1
            for idea in ideas:
                uid = idea["uid"]
                if uid in here_tasks:  # it was made into a task here since the file was written
                    counts["already_here"] += 1
                elif uid in here_ideas:
                    counts["already_here" if here_ideas[uid]["text"] == idea["text"] else "kept_yours"] += 1
                else:
                    tables.add_idea(idea)
                    counts["ideas_added"] += 1
        return counts

    def _read(self, document: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not isinstance(document, dict) or document.get("format") != FORMAT:
            raise WorkRefused("this is not a tasks and ideas file from this app")
        if document.get("version") != FORMAT_VERSION:
            raise WorkRefused("this file was written by a different version of this app; update this one to read it")
        tasks = self._each(document, "tasks", self._task)
        ideas = self._each(document, "ideas", self._idea)
        ids = [item["uid"] for item in (*tasks, *ideas)]
        if len(ids) != len(set(ids)):
            raise WorkRefused("the file holds the same id twice")
        return tasks, ideas

    @staticmethod
    def _each(document: dict[str, Any], name: str, read: Callable[[dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
        items = document.get(name)
        if not isinstance(items, list):
            raise WorkRefused(f"the file has no list of {name}")
        found = []
        for number, item in enumerate(items, start=1):
            try:
                if not isinstance(item, dict):
                    raise WorkRefused("it is not a record")
                found.append(read(item))
            except WorkRefused as error:
                raise WorkRefused(f"nothing was imported: {name} entry {number}: {error}") from error
        return found

    def _task(self, item: dict[str, Any]) -> dict[str, Any]:
        steps = item.get("steps") or []
        if not isinstance(steps, list) or len(steps) > rules.MAX_STEPS or not all(isinstance(step, dict) for step in steps):
            raise WorkRefused(f"a checklist is a list of at most {rules.MAX_STEPS} steps")
        path, name = item.get("repo_path"), item.get("repo_name")
        created = rules.moment(item.get("created_at"), self._now())
        return {
            "uid": rules.identifier(item.get("uid")),
            "title": rules.text(item.get("title"), "the task"),
            "state": rules.state(item.get("state")),
            "due": rules.due(item.get("due")),
            "repo_path": None if path is None else rules.text_as_is(path, "the repository's folder"),
            "repo_name": None if path is None else rules.text_as_is(name, "the repository's name"),
            "created_at": created,
            "updated_at": rules.moment(item.get("updated_at"), created),
            "steps": [{"text": rules.text(step.get("text"), "the step"), "done": rules.done(step.get("done"))}
                      for step in steps],
        }

    def _idea(self, item: dict[str, Any]) -> dict[str, Any]:
        return {"uid": rules.identifier(item.get("uid")), "text": rules.text(item.get("text"), "the idea"),
                "created_at": rules.moment(item.get("created_at"), self._now())}

    @staticmethod
    def _same(here: dict[str, Any], theirs: dict[str, Any]) -> bool:
        def comparable(task: dict[str, Any]) -> list[Any]:
            steps = [(step["text"], step["done"]) for step in task["steps"]]
            return [steps if field == "steps" else task[field] for field in _TASK_FIELDS]

        return comparable(here) == comparable(theirs)
