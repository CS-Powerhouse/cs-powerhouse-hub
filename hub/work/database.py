"""The one SQLite file that holds tasks and ideas, and the steps that bring an older file up to date.

The file's version is SQLite's `user_version`. A step is only ever added to `MIGRATIONS`,
never edited, so every file an earlier version wrote can be brought forward. A file a newer
version wrote, or one that is not a database, is left exactly as it is and reported.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from hub.work.rules import WorkRefused

FILE_NAME = "work.sqlite3"
BUSY_SECONDS = 10

#: MIGRATIONS[n] takes a file from version n to n + 1.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE tasks (
               uid TEXT PRIMARY KEY,
               title TEXT NOT NULL,
               state TEXT NOT NULL CHECK (state IN ('open', 'waiting', 'on_hold', 'done')),
               due TEXT,
               repo_path TEXT,
               repo_name TEXT,
               created_at REAL NOT NULL,
               updated_at REAL NOT NULL)""",
        """CREATE TABLE steps (
               id INTEGER PRIMARY KEY,
               task_uid TEXT NOT NULL REFERENCES tasks(uid) ON DELETE CASCADE,
               text TEXT NOT NULL,
               done INTEGER NOT NULL CHECK (done IN (0, 1)))""",
        "CREATE INDEX steps_of_task ON steps (task_uid)",
        """CREATE TABLE ideas (
               uid TEXT PRIMARY KEY,
               text TEXT NOT NULL,
               created_at REAL NOT NULL)""",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)


class WorkUnavailable(WorkRefused):
    """The file cannot be read or written; nothing in it was changed."""


class WorkDatabase:
    """Opens the file for one operation at a time, creating or migrating it first."""

    def __init__(self, data_dir: Path | str) -> None:
        self.path = Path(data_dir) / FILE_NAME

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        with self._opened("BEGIN") as connection:
            yield connection

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        """One transaction: everything done inside is kept, or none of it."""
        with self._opened("BEGIN IMMEDIATE") as connection:
            yield connection

    @contextmanager
    def _opened(self, begin: str) -> Iterator[sqlite3.Connection]:
        try:
            connection = sqlite3.connect(self.path, timeout=BUSY_SECONDS, isolation_level=None)
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")
                self._migrate(connection)
                connection.execute(begin)
                try:
                    yield connection
                except BaseException:
                    connection.execute("ROLLBACK")
                    raise
                connection.execute("COMMIT")
            finally:
                connection.close()
        except sqlite3.Error as error:
            raise WorkUnavailable(f"tasks and ideas could not be read or saved ({error}); the file is {self.path}") from error

    def _migrate(self, connection: sqlite3.Connection) -> None:
        if self._version(connection) == SCHEMA_VERSION:
            return
        connection.execute("BEGIN IMMEDIATE")
        try:
            version = self._version(connection)  # read again: another request may have just done this
            if version > SCHEMA_VERSION:
                raise WorkUnavailable(f"{self.path} was written by a newer version of this app; update this one to read it")
            for step in MIGRATIONS[version:]:
                for statement in step:
                    connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")

    @staticmethod
    def _version(connection: sqlite3.Connection) -> int:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])
