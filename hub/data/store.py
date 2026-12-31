"""The documents this app keeps in its data folder.

One folder, chosen by `hub.settings`, holds everything: what was launched, the folders
to scan, the last scan and the issue cache. Each is a whole-file JSON document, so a
crash mid-write leaves the previous copy rather than half of one.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from hub.data import shapes
from hub.data.shapes import ShapedDocument, ShapedIssueCache
from hub.exposed.redact import redact

#: The shape `hub/process/supervisor.py` reads and writes.
DEFAULT_SUPERVISED = {"running": {}, "crashed": {}, "last_exit": {}}
DEFAULT_ROOTS: dict[str, list[str]] = {"roots": []}
DEFAULT_SNAPSHOT: dict[str, object] = {"projects": [], "generated_at": None}


def _as_read(document: object) -> object:
    """For a document whose reader checks the shape itself: only the parsing is guarded."""
    return document


class _WithoutSecrets(ShapedDocument):
    """A document that holds what was read from repositories, so no secret value is written to it or read from it.

    Reading cleans too: a file an earlier version saved may still hold one.
    """

    def __init__(self, path: Path, default: Any, clean: Callable[[Any], Any]) -> None:
        super().__init__(path, default, lambda document: redact(clean(document)))

    def write(self, data: Any) -> None:
        super().write(redact(data))


class Store:
    """Opens each document this app keeps, under one data folder."""

    def __init__(self, data_dir: Path | str) -> None:
        self._dir = Path(data_dir)
        self.supervised = _WithoutSecrets(self._dir / "supervised.json", DEFAULT_SUPERVISED, shapes.supervised)
        self.roots = ShapedDocument(self._dir / "roots.json", DEFAULT_ROOTS, _as_read)
        self.snapshot = _WithoutSecrets(self._dir / "snapshot.json", DEFAULT_SNAPSHOT, shapes.snapshot)
        self.previous_snapshot = _WithoutSecrets(self._dir / "snapshot.previous.json", DEFAULT_SNAPSHOT, shapes.snapshot)
        self.issues = ShapedIssueCache(self._dir / "issues.json")
        self.launch = ShapedDocument(self._dir / "launch.json", {}, _as_read)

    def declared_services(self) -> list[dict[str, Any]]:
        """Every service the last scan found, in every repository."""
        return [service for project in self.snapshot.read().get("projects") or []
                for service in project.get("services") or []]

    @property
    def directory(self) -> Path:
        return self._dir
