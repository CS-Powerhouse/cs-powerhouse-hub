"""Which of a repository's Markdown files the doc-drift check reads.

The top-level documents a repository keeps beside its code, and everything under
`docs/` two folders deep. Nothing else: a Markdown file inside a dependency folder or a
build output describes someone else's code, and its drift is not this repository's.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hub.scan.folders import SKIPPED_NAMES
from hub.scan.treewalk import is_own_directory

#: How far below `docs/` a document is still read.
DOCS_DEPTH = 2
#: More than this many documents and the rest are not read; a scan should stay quick.
MAX_DOCUMENTS = 200
#: The drift finding that says documents were left unread, so an empty panel is never mistaken for a clean one.
UNREAD_KIND = "not-read"


@dataclass(frozen=True)
class Documents:
    """The documents the drift check reads, as {label: path relative to the repository}, and how many it left."""

    paths: dict[str, str] = field(default_factory=dict)
    unread: int = 0

    def unread_findings(self) -> list[dict[str, Any]]:
        """A drift finding naming how many documents were not read, or none when all were."""
        if not self.unread:
            return []
        return [{
            "kind": UNREAD_KIND,
            "doc": f"{self.unread} more documents",
            "doc_path": "",
            "detail": f"only the first {MAX_DOCUMENTS} documents are read",
            "why": "a repository with this many documents is checked in part, so a clean result covers only those read",
        }]


class DocumentFinder:
    """Finds a repository's documents, up to `MAX_DOCUMENTS` of them in name order."""

    def find(self, repository: Path) -> Documents:
        docs = repository / "docs"
        below = self._under(docs, DOCS_DEPTH) if is_own_directory(docs) else []
        found = [*self._markdown_in(repository), *below]
        relative = sorted(path.relative_to(repository).as_posix() for path in found)
        kept = relative[:MAX_DOCUMENTS]
        return Documents({path: path for path in kept}, len(relative) - len(kept))

    def doc_paths(self, repository: Path) -> dict[str, str]:
        return self.find(repository).paths

    def _under(self, folder: Path, depth: int) -> list[Path]:
        documents = self._markdown_in(folder)
        if depth > 1:
            for child in self._folders_in(folder):
                documents.extend(self._under(child, depth - 1))
        return documents

    @staticmethod
    def _markdown_in(folder: Path) -> list[Path]:
        try:
            return [Path(entry.path) for entry in os.scandir(folder)
                    if entry.is_file() and entry.name.lower().endswith(".md")]
        except OSError:
            return []

    @staticmethod
    def _folders_in(folder: Path) -> list[Path]:
        try:
            return [Path(entry.path) for entry in os.scandir(folder)
                    if is_own_directory(entry) and not entry.name.startswith(".")
                    and entry.name.lower() not in SKIPPED_NAMES]
        except OSError:
            return []
