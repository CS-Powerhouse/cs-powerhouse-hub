"""The Start menu shortcut that starts CS Powerhouse Hub, written through Windows' own shell object.

Python's standard library cannot make a `.lnk`, so this asks Windows PowerShell's `WScript.Shell` to, with
the paths handed over in the environment (never spliced into the script, so a quote in a folder name
cannot change what runs). The shortcut is read back after it is written: a shortcut that was not made, or
points elsewhere, is a failure here and not a line that says "done".
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_SHELL_TIMEOUT_SECONDS = 30
# Windows PowerShell by its full path, so a program of that name earlier on PATH is never the one that runs.
_POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
_WRITE_SCRIPT = (
    "$shell = New-Object -ComObject WScript.Shell;"
    "$link = $shell.CreateShortcut($env:HUB_LINK);"
    "$link.TargetPath = $env:HUB_TARGET;"
    "$link.WorkingDirectory = $env:HUB_FOLDER;"
    "$link.Description = $env:HUB_NAME;"
    "$link.Save()"
)
_READ_SCRIPT = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:HUB_LINK).TargetPath"


class ShortcutError(Exception):
    """A shortcut that could not be made, with what Windows said."""


class StartMenuShortcut:
    """One `.lnk` file in a Start menu folder: written, read back, and removed."""

    def __init__(self, folder: Path, name: str) -> None:
        self._folder = folder
        self._name = name

    @classmethod
    def for_current_user(cls, name: str) -> StartMenuShortcut:
        """The shortcut in this user's own Start menu, which needs no administrator rights."""
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return cls(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs", name)

    @property
    def path(self) -> Path:
        return self._folder / f"{self._name}.lnk"

    def write(self, target: Path, working_folder: Path) -> None:
        """Makes or replaces the shortcut, then checks it points at `target`."""
        self._folder.mkdir(parents=True, exist_ok=True)
        self._powershell(_WRITE_SCRIPT, HUB_TARGET=str(target), HUB_FOLDER=str(working_folder), HUB_NAME=self._name)
        pointed_at = self.target()
        if pointed_at is None or os.path.normcase(pointed_at) != os.path.normcase(str(target)):
            raise ShortcutError(f"{self.path} was written but points at {pointed_at!r}, not {str(target)!r}")

    def target(self) -> str | None:
        """What the shortcut starts, or None when there is no shortcut."""
        if not self.path.is_file():
            return None
        return self._powershell(_READ_SCRIPT).strip() or None

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)

    def _powershell(self, script: str, **variables: str) -> str:
        environment = {**os.environ, "HUB_LINK": str(self.path), **variables}
        result = subprocess.run(  # noqa: S603 - Windows PowerShell with a fixed script; the values travel as variables
            [str(_POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", script], env=environment,
            capture_output=True, text=True, timeout=_SHELL_TIMEOUT_SECONDS, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            raise ShortcutError(f"Windows would not make the shortcut: {(result.stderr or result.stdout).strip()[-300:]}")
        return result.stdout
