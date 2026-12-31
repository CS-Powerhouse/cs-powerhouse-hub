"""Which of one repository's secrets can leak, read within fixed limits.

Looks at what git tracks (the working file, and the last commit or the index where they
differ from it) and at untracked files git does not ignore. An ignored file is never
listed, so it is never read. Nothing is written in the repository, older history is not
read, and whatever could not be read is counted, so a partial look never reads as clean.
"""

from __future__ import annotations

import codecs
import hashlib
import logging
import stat
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from hub.exposed.rules import KEY_STORE, Match, SecretRules, is_env_file, is_example, is_key_store, redacted
from hub.scan.gitrun import GitCommand
from hub.scan.treewalk import is_own_directory

GIT_TIMEOUT_SECONDS = 30
#: Files read at once. A first read waits on antivirus far longer than on the disk, and those waits overlap.
READERS = 16
_BATCH = 2 * READERS
_SNIFFED_BYTES = 8192
#: The largest binary file hashed to see whether git's copy of it is the same.
_HASHED_BYTES = 100 * 1024 * 1024

TRACKED, STAGED, COMMITTED, UNTRACKED = "tracked", "staged", "committed", "untracked"

#: Why something was not read.
TOO_LARGE, UNREADABLE, OUT_OF_TIME, TOO_MANY, NO_GIT = "too-large", "unreadable", "time", "too-many", "git"

#: Read first, so that a limit cuts the files least likely to hold a secret.
_LIKELY_SUFFIXES = (".pem", ".key", ".ppk", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf")

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limits:
    """What one repository may cost a scan."""

    file_bytes: int = 5 * 1024 * 1024
    files: int = 20_000
    total_bytes: int = 300 * 1024 * 1024
    seconds: float = 30.0
    #: Committed or staged copies read beside the working files.
    copies: int = 200
    findings: int = 50


@dataclass(frozen=True)
class _Loaded:
    """One working file as a reader thread found it: its bytes (a binary one has git's names for them instead),
    or why it has none."""

    data: bytes = b""
    missed: str | None = None
    absent: bool = False
    #: A folder, a link or a submodule: not this tree's text.
    other: bool = False
    #: What git would call a binary file's bytes.
    names: frozenset[str] = frozenset()


def _binary_names(handle: BinaryIO, first: bytes, size: int) -> frozenset[str]:
    """What git would call a file of `size` bytes beginning with `first`, hashed without holding it in memory."""
    if size > _HASHED_BYTES:
        return frozenset()
    hashes = (hashlib.sha1(usedforsecurity=False), hashlib.sha256())
    chunk = b"blob %d\0" % size + first
    while chunk:
        for each in hashes:
            each.update(chunk)
        chunk = handle.read(1 << 20)
    return frozenset(each.hexdigest() for each in hashes)


def _load(file: Path, limit: int) -> _Loaded:
    try:
        found = file.lstat()
        if not stat.S_ISREG(found.st_mode):
            return _Loaded(other=True)
        with file.open("rb") as handle:
            data = handle.read(_SNIFFED_BYTES)
            if b"\0" in data and not data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                return _Loaded(names=_binary_names(handle, data, found.st_size))
            data += handle.read(max(limit + 1 - len(data), 0))
    except FileNotFoundError:
        return _Loaded(absent=True)
    except OSError:
        return _Loaded(missed=UNREADABLE)
    return _Loaded(missed=TOO_LARGE) if len(data) > limit else _Loaded(data)


@dataclass(frozen=True)
class _Copy:
    """A file as git holds it, where that differs from what is on disk or may."""

    path: str
    blob: str
    where: str


@dataclass(frozen=True)
class _Finding:
    path: str
    line: int
    kind: str
    variable: str
    where: str


class _Look:
    """One repository being read: what was found, what was missed, what is left of the limits."""

    def __init__(self, limits: Limits, clock: Any) -> None:
        self.limits = limits
        self.findings: list[_Finding] = []
        self.missed: Counter[str] = Counter()
        self.files_read = 0
        self.bytes_read = 0
        self._clock = clock
        self._deadline = clock() + limits.seconds

    def spent(self) -> str | None:
        """The reason nothing more may be read, if a limit is reached."""
        if self.files_read >= self.limits.files or self.bytes_read >= self.limits.total_bytes:
            return TOO_MANY
        return OUT_OF_TIME if self._clock() >= self._deadline else None

    def add(self, path: str, matches: list[Match], where: str) -> None:
        self.findings.extend(_Finding(path, match.line, match.kind, match.variable, where) for match in matches)

    def add_copy(self, path: str, matches: list[Match], where: str) -> None:
        """Findings in git's copy that the file on disk no longer shows."""
        known = {(found.path, found.kind, found.variable) for found in self.findings}
        self.add(path, [match for match in matches if (path, match.kind, match.variable) not in known], where)

    def record(self) -> dict[str, Any]:
        ordered = sorted(self.findings, key=lambda found: (found.where == UNTRACKED, found.path, found.line, found.kind))
        kept = ordered[:self.limits.findings]
        return {"findings": [{**asdict(found), "path": redacted(found.path)} for found in kept],
                "more": len(ordered) - len(kept), "missed": dict(self.missed), "files_read": self.files_read}


class _OwnFolders:
    """Whether a listed path stays in the repository: no folder on the way to it is a link or a junction.

    Each folder is asked about once, however many files are in it.
    """

    def __init__(self, repository: Path) -> None:
        self._own = {PurePosixPath(): True}
        self._repository = repository

    def holds(self, path: str) -> bool:
        return self._folder(PurePosixPath(path).parent)

    def _folder(self, folder: PurePosixPath) -> bool:
        if folder not in self._own:
            here = self._repository / folder
            # A folder that is not there holds nothing to follow; git's copy is read instead.
            self._own[folder] = self._folder(folder.parent) and (is_own_directory(here) or not here.exists())
        return self._own[folder]


class SecretFinder:
    """Looks through one repository and answers a record that holds no value."""

    def __init__(self, git: GitCommand | None = None, rules: SecretRules | None = None,
                 limits: Limits | None = None, clock: Any = time.monotonic) -> None:
        self._git = git or GitCommand(GIT_TIMEOUT_SECONDS)
        self._rules = rules or SecretRules()
        self._limits = limits or Limits()
        self._clock = clock

    def read(self, repository: Path) -> dict[str, Any]:
        look = _Look(self._limits, self._clock)
        try:
            self._read(repository, look)
        except Exception as error:  # noqa: BLE001 - counted as unread; only the type is logged, never file content
            _log.error("%s: could not look for secrets (%s)", repository, type(error).__name__)
            look.missed[UNREADABLE] += 1
        return look.record()

    def _read(self, repository: Path, look: _Look) -> None:
        listed = self._listed(repository)
        copies = self._copies(repository)
        if listed is None or copies is None:
            look.missed[NO_GIT] += 1
            return
        differing = {copy.path for copy in copies}
        on_disk: dict[str, set[str]] = {}
        inside = _OwnFolders(repository)
        wanted = sorted((item for item in listed.items() if not is_example(item[0]) and inside.holds(item[0])),
                        key=lambda item: self._order(*item))
        stores = [item for item in wanted if is_key_store(item[0])]
        for path, where in stores:  # judged by name, so no limit keeps one from being named
            if (repository / path).is_file():
                look.add(path, [Match(KEY_STORE, 0)], where)
        self._read_files(repository, [item for item in wanted if item not in stores], differing, on_disk, look)
        self._read_copies(repository, copies, on_disk, look)

    def _listed(self, repository: Path) -> dict[str, str] | None:
        """Each tracked file and each untracked one git does not ignore, with which of the two it is."""
        entries = self._paths(repository, ["ls-files", "-z", "-t", "--cached", "--others", "--exclude-standard"])
        if entries is None:
            return None
        # Each entry is a tag, a space and the path; "?" marks an untracked one.
        return {entry[2:]: UNTRACKED if entry.startswith("?") else TRACKED for entry in entries}

    @staticmethod
    def _order(path: str, where: str) -> tuple[bool, bool, str]:
        likely = is_env_file(path) or path.lower().endswith(_LIKELY_SUFFIXES)
        return (not likely, where == UNTRACKED, path)

    def _read_files(self, repository: Path, wanted: list[tuple[str, str]], differing: set[str],
                    on_disk: dict[str, set[str]], look: _Look) -> None:
        """Reads the working files, several at once; `on_disk` gets the git blob names of those git also holds."""
        with ThreadPoolExecutor(READERS) as readers:
            start = 0
            while start < len(wanted):
                if reason := look.spent():
                    look.missed[reason] += len(wanted) - start
                    return
                batch = wanted[start:start + min(_BATCH, look.limits.files - look.files_read)]
                start += len(batch)
                files = [repository / path for path, _ in batch]
                for (path, where), loaded in zip(batch, readers.map(_load, files, [look.limits.file_bytes] * len(files)),
                                                 strict=True):
                    self._take(path, where, loaded, path in differing, on_disk, look)

    def _take(self, path: str, where: str, loaded: _Loaded, has_copy: bool, on_disk: dict[str, set[str]],
              look: _Look) -> None:
        if loaded.absent:
            # Deleted here: git's copy is read instead. With no copy to read, say it was not seen.
            if not has_copy:
                look.missed[UNREADABLE] += 1
        elif loaded.missed:
            look.missed[loaded.missed] += 1
        elif not loaded.other:
            look.files_read += 1
            look.bytes_read += len(loaded.data)
            text = None if loaded.names else self._text(loaded.data)
            if text is None:
                if has_copy:
                    on_disk[path] = set(loaded.names)
                return
            look.add(path, self._rules.matches(path, text), where)
            if has_copy:
                on_disk[path] = self._blob_names(loaded.data)

    def _read_copies(self, repository: Path, copies: list[_Copy], on_disk: dict[str, set[str]], look: _Look) -> None:
        wanted = [copy for copy in copies
                  if not is_example(copy.path) and copy.blob not in on_disk.get(copy.path, set())]
        for index, copy in enumerate(wanted):
            if is_key_store(copy.path):
                look.add_copy(copy.path, [Match(KEY_STORE, 0)], copy.where)
                continue
            if reason := (TOO_MANY if index >= look.limits.copies else look.spent()):
                look.missed[reason] += 1
                continue
            size = self._git.output(repository, ["cat-file", "-s", copy.blob])
            if size is None:
                look.missed[UNREADABLE] += 1
            elif int(size) > look.limits.file_bytes:
                look.missed[TOO_LARGE] += 1
            else:
                self._read_copy(repository, copy, look)

    def _read_copy(self, repository: Path, copy: _Copy, look: _Look) -> None:
        done = self._git.spawn(repository, ["cat-file", "blob", copy.blob])
        if done.returncode != 0:
            look.missed[UNREADABLE] += 1
            return
        text = done.stdout or ""
        if text.startswith("\ufffd\ufffd"):  # UTF-16 read as UTF-8: the marks go, the letters are what is left
            text = text[2:].replace("\0", "")
        if "\0" not in text[:_SNIFFED_BYTES]:
            look.files_read += 1
            look.bytes_read += len(text)
            look.add_copy(copy.path, self._rules.matches(copy.path, text), copy.where)

    @staticmethod
    def _text(data: bytes) -> str | None:
        """The bytes as text, or None for a binary file. Windows PowerShell writes UTF-16."""
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return data.decode("utf-16", errors="replace")
        if b"\0" in data[:_SNIFFED_BYTES]:
            return None
        return data.decode("utf-8-sig", errors="replace")

    @staticmethod
    def _blob_names(data: bytes) -> set[str]:
        """What git would call these bytes, with Windows line ends as they are and as git may store them."""
        names = set()
        for content in (data, data.replace(b"\r\n", b"\n")):
            blob = b"blob %d\0" % len(content) + content
            names.add(hashlib.sha1(blob, usedforsecurity=False).hexdigest())
            names.add(hashlib.sha256(blob).hexdigest())
        return names

    def _copies(self, repository: Path) -> list[_Copy] | None:
        """The last commit's and the index's version of each file that differs; None when git would not say."""
        # Plumbing only: `git diff` and `git status` may rewrite the index, and a scan writes nothing.
        unstaged = self._raw(repository, ["diff-files", "-z", "--no-renames"])
        staged = self._raw(repository, ["diff-index", "-z", "--no-renames", "--cached", "HEAD"])
        # With no commit yet there is no HEAD to compare with, which is not a failure.
        if staged is None and self._git.spawn(repository, ["rev-parse", "--verify", "-q", "HEAD"]).returncode == 1:
            staged = iter(())
        if unstaged is None or staged is None:
            return None
        copies = {(path, old): _Copy(path, old, COMMITTED) for path, old in staged}
        changed = {copy.path for copy in copies.values()}
        for path, old in unstaged:
            copies.setdefault((path, old), _Copy(path, old, STAGED if path in changed else COMMITTED))
        return [copy for copy in copies.values() if set(copy.blob) != {"0"}]

    def _raw(self, repository: Path, arguments: list[str]) -> Iterator[tuple[str, str]] | None:
        """(path, old blob) for each file in a raw diff; a submodule or a link is not a file's text."""
        fields = self._paths(repository, arguments)
        if fields is None:
            return None
        entries = ((header.split(), path) for header, path in zip(fields[::2], fields[1::2], strict=False))
        return ((path, header[2]) for header, path in entries if header[0].startswith(":100"))

    def _paths(self, repository: Path, arguments: list[str]) -> list[str] | None:
        """A NUL-separated listing; None when git failed, which is not the same as an empty one."""
        done = self._git.spawn(repository, arguments)
        if done.returncode != 0:
            return None
        return [item for item in (done.stdout or "").split("\0") if item]
