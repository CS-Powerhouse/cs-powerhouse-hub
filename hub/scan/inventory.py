"""Finds the git repositories under the scan folders and reads each one's state.

A repository is a folder with a `.git` entry, found at most two levels below a scan
folder: `code/app` and `code/clients/site` are found, deeper nesting is not walked,
because a whole drive is not what a scan folder means. A linked worktree is left out,
since it is a second checkout of a repository already listed.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hub.checks.docs import DocumentFinder
from hub.checks.leftovers import LeftoverWork
from hub.checks.pins import PinReader
from hub.exposed.finder import NO_GIT, SecretFinder
from hub.exposed.redact import redact
from hub.scan.drift import DriftDetector
from hub.scan.folders import SKIPPED_NAMES
from hub.scan.gitinfo import GitReader
from hub.scan.hygiene import HygieneDetector
from hub.scan.treewalk import is_linked_worktree, is_own_directory
from hub.services.manifest import LaunchManifest

#: How far below a scan folder a repository is looked for.
MAX_DEPTH = 2
_UNSAFE_ID = re.compile(r"[^a-z0-9._-]+")
_log = logging.getLogger(__name__)


def _path_key(repository: Path) -> str:
    """A repository's place, compared the way Windows compares paths."""
    return os.path.normcase(str(repository))


@dataclass(frozen=True)
class _KnownIds:
    by_path: dict[str, str]
    ids: set[str]


@dataclass(frozen=True)
class Project:
    """One repository as the last scan saw it."""

    id: str
    name: str
    path: str
    git: dict[str, Any] | None
    hygiene: list[dict[str, Any]] | None
    services: list[dict[str, Any]] = field(default_factory=list)
    modified_at: float | None = None
    doc_paths: dict[str, str] = field(default_factory=dict)
    drift: list[dict[str, Any]] | None = None
    pins: list[dict[str, str]] = field(default_factory=list)
    #: Why this repository could not be read, when it could not; its other fields are then empty.
    scan_error: str | None = None
    #: Exposed secrets by name, never by value; None when this repository was not looked at.
    secrets: dict[str, Any] | None = None

    def to_record(self) -> dict[str, Any]:
        """The snapshot's shape, which the shared hygiene, issue and change readers take.

        No secret value is in it: see `hub/exposed/redact.py`.
        """
        return redact({
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "group": None,
            "archived": False,
            "git": self.git,
            "hygiene": self.hygiene,
            "services": self.services,
            "modified_at": self.modified_at,
            "doc_paths": self.doc_paths,
            "drift": self.drift,
            "pins": self.pins,
            "scan_error": self.scan_error,
            "secrets": self.secrets,
        })


class Inventory:
    """Scans folders for repositories, with its readers passed in so a test can fake git."""

    def __init__(self, git: GitReader, manifest: LaunchManifest, hygiene: HygieneDetector,
                 documents: DocumentFinder | None = None, drift: DriftDetector | None = None,
                 pins: PinReader | None = None, leftovers: LeftoverWork | None = None,
                 secrets: SecretFinder | None = None) -> None:
        self._git = git
        self._manifest = manifest
        self._hygiene = hygiene
        self._documents = documents or DocumentFinder()
        self._drift = drift or DriftDetector()
        self._pins = pins or PinReader()
        self._leftovers = leftovers or LeftoverWork()
        self._secrets = secrets or SecretFinder()

    def scan(self, roots: list[Path], previous: dict[str, Any] | None = None) -> dict[str, Any]:
        """A snapshot document: every repository found, and when.

        `previous` is the last snapshot. A repository found there keeps the id it had, so a
        new repository with the same name can never take it, and ids do not depend on the
        order folders are listed or walked.
        """
        repositories = sorted(self.repositories(roots), key=_path_key)
        taken = self._known_ids(previous)
        projects: list[Project] = []
        for repository in repositories:
            project_id = taken.by_path.get(_path_key(repository)) or self._unique_id(repository, taken.ids)
            projects.append(self._read_or_report(repository, project_id))
        projects.sort(key=lambda project: project.name.lower())
        return {"generated_at": time.time(), "projects": [project.to_record() for project in projects]}

    @staticmethod
    def _known_ids(previous: dict[str, Any] | None) -> _KnownIds:
        """The ids the last snapshot gave, by repository path, reserved before any new one is named."""
        by_path = {_path_key(Path(project["path"])): project["id"]
                   for project in (previous or {}).get("projects") or []
                   if project.get("path") and project.get("id")}
        return _KnownIds(by_path, set(by_path.values()))

    def repositories(self, roots: list[Path]) -> Iterator[Path]:
        seen: set[str] = set()
        for root in roots:
            for repository in self._walk(root, 0):
                key = _path_key(repository)
                if key not in seen:
                    seen.add(key)
                    yield repository

    def _walk(self, folder: Path, depth: int) -> Iterator[Path]:
        if (folder / ".git").exists():
            if not is_linked_worktree(folder):
                yield folder
            return
        if depth >= MAX_DEPTH:
            return
        for child in self._subfolders(folder):
            yield from self._walk(child, depth + 1)

    @staticmethod
    def _subfolders(folder: Path) -> list[Path]:
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name.lower())
        except OSError:
            return []
        return [Path(entry.path) for entry in entries
                if is_own_directory(entry)
                and not entry.name.startswith(".")
                and entry.name.lower() not in SKIPPED_NAMES]

    def _read_or_report(self, repository: Path, project_id: str) -> Project:
        """The repository's row; one whose files a reader cannot take gets a row saying so.

        A scan folder holds repositories nobody here wrote, so a file of a shape no
        reader foresaw must cost that one row, never the scan of every other one.
        """
        try:
            return self._read(repository, project_id)
        except Exception as error:  # noqa: BLE001 - recorded on the row and logged, never hidden
            _log.exception("%s could not be read", repository)
            return Project(id=project_id, name=repository.name, path=str(repository), git=None, hygiene=None,
                           scan_error=f"could not be read ({type(error).__name__}: {error})")

    def _read(self, repository: Path, project_id: str) -> Project:
        name = repository.name
        documents = self._documents.find(repository)
        git = self._git.read(repository)
        hygiene = [*(self._hygiene.detect(repository) or []), *(self._leftovers.findings(repository) if git else [])]
        drift = [*(self._drift.detect(repository, documents.paths) or []), *documents.unread_findings()]
        return Project(
            id=project_id,
            name=name,
            path=str(repository),
            git=git,
            hygiene=hygiene or None,
            services=[declaration.as_service(project_id, name, str(repository))
                      for declaration in self._manifest.declarations(repository)],
            modified_at=self._modified_at(repository),
            doc_paths=documents.paths,
            drift=drift or None,
            pins=self._pins.read(repository),
            # A repository git cannot read is counted as unread, never as holding no secret.
            secrets=self._secrets.read(repository) if git and not git.get("unreadable")
            else {"findings": [], "more": 0, "missed": {NO_GIT: 1}, "files_read": 0},
        )

    @staticmethod
    def _unique_id(repository: Path, taken: set[str]) -> str:
        """The folder's name, made unique with its parent's when two scan folders share one."""
        base = _UNSAFE_ID.sub("-", repository.name.lower()).strip("-") or "repository"
        candidate = base
        if candidate in taken:
            candidate = f"{_UNSAFE_ID.sub('-', repository.parent.name.lower()).strip('-')}-{base}"
        suffix = 2
        while candidate in taken:
            candidate = f"{base}-{suffix}"
            suffix += 1
        taken.add(candidate)
        return candidate

    @staticmethod
    def _modified_at(repository: Path) -> float | None:
        """When git last recorded a change here: the index or HEAD, whichever is newer."""
        stamps = []
        for name in ("index", "HEAD"):
            try:
                stamps.append((repository / ".git" / name).stat().st_mtime)
            except OSError:
                continue
        return max(stamps) if stamps else None
