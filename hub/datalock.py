"""Which data folders have a running copy of the app.

A launch record names one copy, the last to start; when that one closes, another still running on the
same folder is not in it. So each running copy also holds a lock on one byte of a file there. The
system drops a lock when its process ends however it ends, so a lock is never left behind.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import BinaryIO

LOCK_FILE = "running.lock"
#: Copies that can each hold a place on one data folder; one byte of the file per copy.
_PLACES = 16
#: Where those bytes are: far past the end of the empty file, because Windows refuses a read of a locked
#: byte, and a backup of the data folder must still be able to read every file in it.
_FIRST_PLACE = 1 << 30

if sys.platform == "win32":
    import msvcrt

    def _lock(handle: BinaryIO, place: int) -> None:
        handle.seek(place)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle: BinaryIO, place: int) -> None:
        handle.seek(place)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(handle: BinaryIO, place: int) -> None:
        fcntl.lockf(handle, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, place)

    def _unlock(handle: BinaryIO, place: int) -> None:
        fcntl.lockf(handle, fcntl.LOCK_UN, 1, place)


class DataFolderLock:
    """One running copy's place on a data folder, held until `release` or the process ends."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle

    @classmethod
    def take(cls, data_dir: Path) -> DataFolderLock | None:
        """A place, or None where none can be had (every one taken, or a drive that does not lock)."""
        try:
            handle = os.fdopen(os.open(data_dir / LOCK_FILE, os.O_RDWR | os.O_CREAT), "r+b")
        except OSError:
            return None
        for place in range(_FIRST_PLACE, _FIRST_PLACE + _PLACES):
            try:
                _lock(handle, place)
            except OSError:
                continue
            return cls(handle)
        handle.close()
        return None

    def release(self) -> None:
        self._handle.close()

    @staticmethod
    def held(data_dir: Path) -> bool:
        """Whether another running copy holds a place. False where there is no lock file: an earlier
        version makes none, so this never stands alone as proof that nothing runs."""
        try:
            handle = (data_dir / LOCK_FILE).open("r+b")
        except OSError:
            return False
        with handle:
            for place in range(_FIRST_PLACE, _FIRST_PLACE + _PLACES):
                try:
                    _lock(handle, place)
                except OSError:
                    return True
                _unlock(handle, place)
        return False
