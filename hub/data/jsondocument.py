"""One JSON file on disk with a default value, atomic writes and a per-file lock.

Kept apart from `store.py` so the scan modules that `store.py` itself imports
(the issue cache, the check ledger) can build on it without an import cycle;
before this module existed they each kept a copy of it without the lock.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sturdykit import atomic_file

_log = logging.getLogger(__name__)

#: Seconds to wait between attempts to open a file another process holds.
#: Windows refuses a read while an antivirus scan, a backup or a concurrent
#: `os.replace` has the file open; those last well under a second.
READ_RETRY_DELAYS: tuple[float, ...] = (0.05, 0.15, 0.4)


class DocumentUnavailable(OSError):
    """An existing document could not be opened, even after retrying.

    Raised instead of answering the default: a caller that read the default
    and wrote it back would replace every record in the file with nothing.
    """


class JsonDocument:
    """A JSON file on disk with a default value and atomic writes.

    A missing file, one that is not valid JSON, or one of the wrong shape (a list
    where the default is an object) reads as a fresh copy of the default, so a
    half-written or hand-edited snapshot cannot stop the dashboard from opening.
    A file that exists but cannot be opened (another process holds it) is
    retried briefly and then refused with `DocumentUnavailable`: answering the
    default there is how a read-modify-write wiped `supervised.json`.
    """

    _locks: dict[str, threading.Lock] = {}
    _locks_guard = threading.Lock()

    def __init__(self, path: Path, default: Any,
                 retry_delays: tuple[float, ...] = READ_RETRY_DELAYS) -> None:
        self._path = Path(path)
        self._default = default
        self._retry_delays = retry_delays

    @property
    def path(self) -> Path:
        return self._path

    def exists(self) -> bool:
        return self._path.exists()

    def read(self) -> Any:
        """The document, or the default when it is missing or not JSON."""
        # utf-8-sig, not utf-8: Notepad and PowerShell's Set-Content both write
        # a BOM, and a BOM makes json.load fail -- which would silently discard
        # a hand-edited config in favor of the defaults.
        try:
            return self._parse(self._read_text())
        except (FileNotFoundError, ValueError):
            return self._fresh_default()

    def update(self, change: Callable[[Any], Any]) -> Any:
        """Read, apply `change`, write, as one step against other updaters.

        Request threads each did their own read-modify-write, so a hide and a
        pin landing together wrote back two different copies and one was lost.
        The lock belongs to the file, not this object, so two documents opened
        on the same path still take turns. `change` returns the new document.
        """
        with self._lock_for(self._path):
            data = change(self.read())
            self.write(data)
            return data

    def write(self, data: Any) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._keep_unreadable()
        atomic_file.write_text(self._path, json.dumps(data, indent=2))

    def modified_at(self) -> float | None:
        try:
            return self._path.stat().st_mtime
        except OSError:
            return None

    def _read_text(self) -> str:
        """The file's text; raises FileNotFoundError, or DocumentUnavailable when held."""
        last_error: OSError | None = None
        for delay in (*self._retry_delays, None):
            try:
                with self._path.open("r", encoding="utf-8-sig") as handle:
                    return handle.read()
            except FileNotFoundError:
                raise
            except OSError as error:
                last_error = error
                if delay is not None:
                    time.sleep(delay)
        raise DocumentUnavailable(f"{self._path} could not be opened: {last_error}") from last_error

    def _parse(self, text: str) -> Any:
        """The decoded text; ValueError when it is not JSON or not the default's kind of container."""
        try:
            value = json.loads(text)
        except RecursionError as error:
            raise ValueError(f"{self._path} is nested too deeply to read") from error
        kind = type(self._default)
        if kind in (dict, list) and not isinstance(value, kind):
            raise ValueError(f"{self._path} holds {type(value).__name__}, expected {kind.__name__}")
        return value

    def _fresh_default(self) -> Any:
        return json.loads(json.dumps(self._default))

    @classmethod
    def _lock_for(cls, path: Path) -> threading.Lock:
        key = os.path.normcase(os.path.abspath(path))
        with cls._locks_guard:
            return cls._locks.setdefault(key, threading.Lock())

    def _keep_unreadable(self) -> None:
        """Set aside a file that is not valid JSON, or of the wrong shape, before it is replaced.

        `read` answers the default for a corrupt file so the dashboard still
        opens; a read-modify-write then saved those defaults over it, so one
        typo in a hand-edited config wiped it. The original survives beside it
        as `<name>.unreadable-<epoch>`. A file that cannot be opened at all is
        not corrupt, and `_read_text` refuses it rather than moving it.
        """
        try:
            self._parse(self._read_text())
        except FileNotFoundError:
            return
        except ValueError:
            keep = self._path.with_name(f"{self._path.name}.unreadable-{int(time.time())}")
            os.replace(self._path, keep)
            _log.warning("%s could not be read; kept as %s before writing", self._path, keep.name)
