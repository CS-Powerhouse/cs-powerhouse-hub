"""The one way the scan modules start git.

Three modules each spawned git their own way (`gitinfo`, `gitfetch`,
`docsource`), and two of them decoded its output with the Windows code page
rather than UTF-8: a commit subject with a curly quote made the read thread
die, `stdout` came back None, and the project fell out of every git panel --
the fault already fixed in `sturdykit.quiet.run`. Every
spawn now goes through that function, so the encoding, the hidden window and
the fsmonitor opt-out are decided once.

What each caller does with the answer stays its own: `gitinfo` reads metadata,
`docsource` reads content, `gitfetch` writes refs.

A command that times out is tried once more before it counts as unanswered.
Git's own work on a local read takes milliseconds, so a timeout there is nearly
always the operating system being slow to start the process (antivirus
scanning, heavy load), which the next try usually gets past. Without the retry
one slow launch turned a whole check into "could not read". A fetch opts out:
its timeouts are the network, which a retry only doubles.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable

from sturdykit import quiet

#: fsmonitor off: a scan must never start a daemon in someone's repository.
GIT_PREFIX: tuple[str, ...] = ("git", "-c", "core.fsmonitor=false")

#: The exit code of a git that never ran or never finished. Git itself exits
#: 0, 1 or 128 and up, so this cannot be mistaken for one of its answers.
COULD_NOT_RUN = -1

#: A folder, as the text or the `Path` a caller has.
GitPath = str | os.PathLike[str]


class GitDidNotAnswer(RuntimeError):
    """Git timed out or could not start, so its silence is not an answer.

    `output()` folds this into None alongside "not found", which is right for a
    metadata reader that shows a blank field; a caller that would act on the
    None -- fall back to another copy, allow an edit -- uses `answer()` or
    `succeeds()` instead and gets this.
    """


class GitCommand:
    """Runs one git command in one tree: UTF-8 text, no window, bounded, never prompting stdin."""

    def __init__(self, timeout: float, env: dict | None = None,
                 runner: Callable[..., subprocess.CompletedProcess] | None = None,
                 retry_after_timeout: bool = True) -> None:
        self._timeout = timeout
        self._env = env
        self._runner = runner or quiet.run
        self._attempts = 2 if retry_after_timeout else 1

    @property
    def timeout(self) -> float:
        return self._timeout

    def spawn(self, path: GitPath, args: list[str]) -> subprocess.CompletedProcess:
        """Always a CompletedProcess; one that could not run has COULD_NOT_RUN and the reason in stderr.

        A timeout is retried once (see the module docstring), so a command that
        never answers costs up to twice `timeout` before it is reported.
        """
        command = [*GIT_PREFIX, "-C", os.fspath(path), *args]
        for _ in range(self._attempts):
            try:
                return self._runner(command, capture_output=True, text=True, timeout=self._timeout,
                                    env=self._env, stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                continue
            except (OSError, subprocess.SubprocessError) as error:
                return subprocess.CompletedProcess(command, COULD_NOT_RUN, "", str(error) or type(error).__name__)
        tries = "" if self._attempts == 1 else f" on each of {self._attempts} tries"
        return subprocess.CompletedProcess(command, COULD_NOT_RUN, "",
                                           f"timed out after {self._timeout:g}s{tries}")

    def output(self, path: GitPath, args: list[str], strip: bool = True) -> str | None:
        """Stdout of a command that succeeded, trimmed unless asked not to; None for a failure or nothing."""
        return self._stdout(self.spawn(path, args), strip)

    def answer(self, path: GitPath, args: list[str], strip: bool = True) -> str | None:
        """As `output()`, but a git that never answered raises GitDidNotAnswer instead of returning None."""
        return self._stdout(self._answered(path, args), strip)

    def succeeds(self, path: GitPath, args: list[str]) -> bool:
        """Whether git exited 0, for commands that answer by exit code; raises GitDidNotAnswer if it never ran."""
        return self._answered(path, args).returncode == 0

    def _answered(self, path: GitPath, args: list[str]) -> subprocess.CompletedProcess:
        completed = self.spawn(path, args)
        if completed.returncode == COULD_NOT_RUN:
            raise GitDidNotAnswer(f"git {' '.join(args)} in {os.fspath(path)}: {completed.stderr}")
        return completed

    @staticmethod
    def _stdout(completed: subprocess.CompletedProcess, strip: bool) -> str | None:
        if completed.returncode != 0:
            return None
        value = completed.stdout or ""
        if strip:
            value = value.strip()
        return value or None
