"""The folders the person asked to be scanned for git repositories.

Nothing is scanned until a folder is added: there is no default location to assume on
a stranger's machine, and guessing one would read folders nobody asked about.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hub.data.jsondocument import JsonDocument


class RootRefused(ValueError):
    """A folder that cannot be added or removed, with a reason to show."""


class ScanRoots:
    """Lists, adds and removes the scan folders, kept in one document."""

    def __init__(self, document: JsonDocument) -> None:
        self._document = document

    def list(self) -> list[Path]:
        return [Path(item) for item in self._saved(self._document.read())]

    def add(self, folder: str) -> list[Path]:
        path = self._normalize(folder)
        if not path.is_dir():
            raise RootRefused(f"{path} is not a folder on this machine")

        def append(roots: list[str]) -> list[str]:
            # Checked here, inside the one locked read-modify-write: two requests for the same
            # folder (a double-pressed button) must not both pass a check made before either saves.
            if self._key(path) in {self._key(Path(item)) for item in roots}:
                raise RootRefused(f"{path} is already scanned")
            return [*roots, str(path)]

        return self._save(append)

    def remove(self, folder: str) -> list[Path]:
        key = self._key(self._normalize(folder))

        def without(roots: list[str]) -> list[str]:
            if key not in {self._key(Path(item)) for item in roots}:
                raise RootRefused(f"{folder} is not a scanned folder")
            return [item for item in roots if self._key(Path(item)) != key]

        return self._save(without)

    def _save(self, change: Callable[[list[str]], list[str]]) -> list[Path]:
        def apply(document: Any) -> dict[str, Any]:
            return {**(document if isinstance(document, dict) else {}), "roots": change(self._saved(document))}

        return [Path(item) for item in self._document.update(apply)["roots"]]

    @staticmethod
    def _saved(document: Any) -> list[str]:
        """The folders a roots file names. A file that parses but is not `{"roots": [text, ...]}` names none:
        a hand-edit of the wrong shape must not turn every request into an internal error."""
        roots = document.get("roots") if isinstance(document, dict) else None
        # A NUL cannot be in a path; scanning one raised ValueError, so every scan answered 500.
        return [item for item in roots if isinstance(item, str) and item and "\0" not in item] if isinstance(roots, list) else []

    @staticmethod
    def _normalize(folder: str) -> Path:
        text = (folder or "").strip().strip('"')
        if not text:
            raise RootRefused("no folder was given")
        path = Path(os.path.expanduser(text))
        if not path.is_absolute():
            raise RootRefused(f"{text} is not a full path")
        return path.resolve()

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(str(path))
