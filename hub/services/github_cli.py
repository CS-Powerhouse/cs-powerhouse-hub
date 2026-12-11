"""Whether the GitHub CLI (`gh`) is installed and signed in, so the setup walkthrough can say what is missing.

Asking `gh auth status` reads the machine's own sign-in; nothing is sent to GitHub by this check.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sturdykit.quiet import NO_WINDOW

_TIMEOUT_SECONDS = 15
Runner = Callable[..., Any]


@dataclass(frozen=True)
class GitHubCliStatus:
    installed: bool
    signed_in: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {"installed": self.installed, "signed_in": self.signed_in, "detail": self.detail}


class GitHubCli:
    """Asks the local `gh` program about itself; both the finder and the runner can be replaced by a test."""

    def __init__(self, which: Callable[[str], str | None] = shutil.which, run: Runner = subprocess.run) -> None:
        self._which = which
        self._run = run

    def status(self) -> GitHubCliStatus:
        if not self._which("gh"):
            return GitHubCliStatus(False, False, "The GitHub CLI (gh) is not installed. Get it from https://cli.github.com/")
        try:
            result = self._run(["gh", "auth", "status"], capture_output=True, text=True, timeout=_TIMEOUT_SECONDS,
                               encoding="utf-8", errors="replace", creationflags=NO_WINDOW, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            return GitHubCliStatus(True, False, f"gh is installed but could not be asked ({type(error).__name__})")
        if result.returncode == 0:
            return GitHubCliStatus(True, True, "gh is installed and signed in.")
        return GitHubCliStatus(True, False, "gh is installed but not signed in. Run gh auth login in a Command Prompt.")
