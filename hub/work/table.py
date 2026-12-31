"""Every SQL statement over tasks, steps and ideas, all with bound values. Callers own the transaction."""

from __future__ import annotations

import sqlite3
from typing import Any

from hub.work.rules import UnknownItem


class WorkTables:
    """Reads and writes rows on one open connection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def tasks(self) -> list[dict[str, Any]]:
        """Every task, oldest first, each with its checklist."""
        steps: dict[str, list[dict[str, Any]]] = {}
        for row in self._connection.execute("SELECT id, task_uid, text, done FROM steps ORDER BY id"):
            steps.setdefault(row["task_uid"], []).append({"id": row["id"], "text": row["text"], "done": bool(row["done"])})
        rows = self._connection.execute("SELECT * FROM tasks ORDER BY created_at, uid")
        return [{**dict(row), "steps": steps.get(row["uid"], [])} for row in rows]

    def task(self, uid: str) -> dict[str, Any]:
        row = self._connection.execute("SELECT * FROM tasks WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            raise UnknownItem("that task is not there any more")
        return dict(row)

    def add_task(self, task: dict[str, Any]) -> None:
        self._connection.execute(
            "INSERT INTO tasks (uid, title, state, due, repo_path, repo_name, created_at, updated_at) "
            "VALUES (:uid, :title, :state, :due, :repo_path, :repo_name, :created_at, :updated_at)", task)

    def save_task(self, task: dict[str, Any]) -> None:
        self._connection.execute(
            "UPDATE tasks SET title = :title, state = :state, due = :due, repo_path = :repo_path, "
            "repo_name = :repo_name, updated_at = :updated_at WHERE uid = :uid", task)

    def remove_task(self, uid: str) -> None:
        self._removed(self._connection.execute("DELETE FROM tasks WHERE uid = ?", (uid,)), "task")

    def step_count(self, uid: str) -> int:
        return int(self._connection.execute("SELECT COUNT(*) FROM steps WHERE task_uid = ?", (uid,)).fetchone()[0])

    def add_step(self, uid: str, text: str, done: bool = False) -> None:
        self._connection.execute("INSERT INTO steps (task_uid, text, done) VALUES (?, ?, ?)", (uid, text, int(done)))

    def set_step(self, uid: str, step: int, done: bool) -> None:
        self._removed(self._connection.execute(
            "UPDATE steps SET done = ? WHERE id = ? AND task_uid = ?", (int(done), step, uid)), "step")

    def remove_step(self, uid: str, step: int) -> None:
        self._removed(self._connection.execute("DELETE FROM steps WHERE id = ? AND task_uid = ?", (step, uid)), "step")

    def ideas(self) -> list[dict[str, Any]]:
        """Newest first: the thought just saved is the one looked for."""
        return [dict(row) for row in self._connection.execute("SELECT * FROM ideas ORDER BY created_at DESC, uid")]

    def idea(self, uid: str) -> dict[str, Any]:
        row = self._connection.execute("SELECT * FROM ideas WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            raise UnknownItem("that idea is not there any more")
        return dict(row)

    def add_idea(self, idea: dict[str, Any]) -> None:
        self._connection.execute("INSERT INTO ideas (uid, text, created_at) VALUES (:uid, :text, :created_at)", idea)

    def remove_idea(self, uid: str) -> None:
        self._removed(self._connection.execute("DELETE FROM ideas WHERE uid = ?", (uid,)), "idea")

    @staticmethod
    def _removed(cursor: sqlite3.Cursor, what: str) -> None:
        if not cursor.rowcount:
            raise UnknownItem(f"that {what} is not there any more")
