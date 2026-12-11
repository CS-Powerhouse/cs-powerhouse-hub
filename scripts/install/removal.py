"""Removing a folder on Windows, where a file another program still has open cannot be deleted at that moment.

A program that was just stopped, or a virus scanner reading what was just written, can hold a file for a moment
after the person or the installer has finished with it: `shutil.rmtree` then fails with a PermissionError (WinError 32,
or 5) although nothing is wrong. `FolderRemoval` tries again a bounded number of times, and when the folder is still
held says which folder it was and that something has it open, instead of leaving a bare error.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from pathlib import Path

ATTEMPTS = 10
PAUSE_SECONDS = 0.5


class FolderRemoval:
    """Deletes a folder tree, waiting a little for whatever holds a file in it to let go."""

    def __init__(self, attempts: int = ATTEMPTS, pause_seconds: float = PAUSE_SECONDS,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._attempts = attempts
        self._pause = pause_seconds
        self._sleep = sleep

    def remove(self, folder: Path) -> None:
        """Removes `folder`; raises an OSError naming it when a file in it is still open after every attempt."""
        for attempt in range(1, self._attempts + 1):
            try:
                shutil.rmtree(folder)
                return
            except FileNotFoundError:
                return
            except PermissionError as error:
                if attempt == self._attempts:
                    raise PermissionError(
                        f"could not remove {folder}: a file in it is still open in another program ({error}). "
                        "Close that program, or wait a moment, and try again.") from error
                self._sleep(self._pause)
