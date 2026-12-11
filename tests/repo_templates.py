"""Git fixtures built once per test run and copied into each test's folder.

Starting a process costs this machine 0.5 to 8 seconds (the antivirus hooks process
creation), so a fixture repository made with eight `git` calls in every test's
`setUp` was most of the suite's hour on 11/01/2026. A template is built on first
use with real git and then copied: the copy is the same repository, made with no
process at all. Tests that exercise git still run their own git calls; only the
identical starting state is shared.

A clone records its origin as an absolute path, so a copy re-points every
`.git/config` from the template's folder to the test's. A worktree's `.git` file is
not re-pointed, so a template holds no worktrees: a test adds its own.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path


class RepoTemplates:
    """Builds each named folder once, then copies it wherever a test asks.

    A module holding one calls `cleanup()` from `tearDownModule`.
    """

    def __init__(self) -> None:
        self._folder: tempfile.TemporaryDirectory | None = None
        self._built: set[str] = set()

    def copy(self, key: str, build: Callable[[Path], None], destination: Path) -> None:
        """Copies template `key` into `destination`, calling `build(folder)` the first time.

        The template's top-level entries land directly in `destination`, merging
        with folders already there (two repositories' `origins/`, for instance).
        """
        source = self._root / key
        if key not in self._built:
            source.mkdir(parents=True)
            build(source)
            self._built.add(key)
        shutil.copytree(source, destination, dirs_exist_ok=True)
        self._repoint(source, destination)

    def cleanup(self) -> None:
        if self._folder is not None:
            self._folder.cleanup()
        self._folder = None
        self._built.clear()

    @property
    def _root(self) -> Path:
        if self._folder is None:
            self._folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        return Path(self._folder.name)

    @staticmethod
    def _repoint(source: Path, destination: Path) -> None:
        """Rewrites the template's absolute path to the copy's in every git config."""
        # Escaped first, as git writes it, so the plain spelling cannot half-match it.
        spellings = [(str(source).replace("\\", "\\\\"), str(destination).replace("\\", "\\\\")),
                     (str(source), str(destination)),
                     (source.as_posix(), destination.as_posix())]
        for config in destination.rglob("config"):
            if config.parent.name != ".git" and config.parent.suffix != ".git":
                continue
            text = config.read_text(encoding="utf-8")
            updated = text
            for old, new in spellings:
                updated = updated.replace(old, new)
            if updated != text:
                config.write_text(updated, encoding="utf-8")
