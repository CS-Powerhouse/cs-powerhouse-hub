"""The documents this app keeps in its data folder.

One folder, chosen by `hub.settings`, holds everything: what was launched, the folders
to scan, the last scan and the issue cache. Each is a whole-file JSON document, so a
crash mid-write leaves the previous copy rather than half of one.
"""

from __future__ import annotations

from pathlib import Path

from hub.data import shapes
from hub.data.shapes import ShapedDocument, ShapedIssueCache

#: The shape `hub/process/supervisor.py` reads and writes.
DEFAULT_SUPERVISED = {"running": {}, "crashed": {}, "last_exit": {}}
DEFAULT_ROOTS: dict[str, list[str]] = {"roots": []}
DEFAULT_SNAPSHOT: dict[str, object] = {"projects": [], "generated_at": None}


def _as_read(document: object) -> object:
    """For a document whose reader checks the shape itself: only the parsing is guarded."""
    return document


class Store:
    """Opens each document this app keeps, under one data folder."""

    def __init__(self, data_dir: Path | str) -> None:
        self._dir = Path(data_dir)
        self.supervised = ShapedDocument(self._dir / "supervised.json", DEFAULT_SUPERVISED, shapes.supervised)
        self.roots = ShapedDocument(self._dir / "roots.json", DEFAULT_ROOTS, _as_read)
        self.snapshot = ShapedDocument(self._dir / "snapshot.json", DEFAULT_SNAPSHOT, shapes.snapshot)
        self.previous_snapshot = ShapedDocument(self._dir / "snapshot.previous.json", DEFAULT_SNAPSHOT, shapes.snapshot)
        self.issues = ShapedIssueCache(self._dir / "issues.json")
        self.launch = ShapedDocument(self._dir / "launch.json", {}, _as_read)

    @property
    def directory(self) -> Path:
        return self._dir
