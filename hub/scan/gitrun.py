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

A read runs in a repository somebody else may have set up, and git runs
programs that repository's own configuration names: filter drivers during
`status`, `diff` and `blame`, the signature program during `log`, an index hook,
and in a partial clone a fetch for any object that is not there. `ReadGuard`
switches all of that off for the commands that only read; commands that write or
fetch are left as the user configured them.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from sturdykit import quiet

#: fsmonitor off: a scan must never start a daemon in someone's repository.
GIT_PREFIX: tuple[str, ...] = ("git", "-c", "core.fsmonitor=false")

#: The exit code of a git that never ran or never finished. Git itself exits
#: 0, 1 or 128 and up, so this cannot be mistaken for one of its answers.
COULD_NOT_RUN = -1

#: A folder, as the text or the `Path` a caller has.
GitPath = str | os.PathLike[str]


class ReadGuard:
    """What a read-only git command is told so that reading a repository runs nothing of its choosing.

    Configuration goes through `GIT_CONFIG_KEY_n`, not `-c`: a filter's name
    may contain `=`, which `-c name=value` would split in the wrong place, and
    the variables reach the git processes git starts itself.
    """

    #: The subcommands that only read. Anything else is left exactly as asked.
    READS = frozenset({"blame", "cat-file", "diff", "for-each-ref", "grep", "log", "ls-files", "ls-tree",
                       "merge-base", "rev-list", "rev-parse", "show", "status"})
    #: Those that put working-tree files through the repository's filters.
    FILTERING = frozenset({"blame", "diff", "status"})
    #: Those that would otherwise run a second git inside each submodule, under that submodule's own settings.
    RECURSING = frozenset({"diff", "status"})
    #: Scopes the person at the keyboard wrote. Every other one travels with the repository.
    OWN_SCOPES = frozenset({"system", "global", "command"})
    #: What `git lfs install --local` writes: safe in a repository's own configuration.
    LFS_COMMANDS = frozenset({"git-lfs clean -- %f", "git-lfs smudge -- %f", "git-lfs filter-process",
                              "git-lfs smudge --skip -- %f", "git-lfs filter-process --skip", "true", "false"})
    FILTER_KEYS = ("clean", "smudge", "process", "required")
    #: One of these words is in any configuration file that could name a filter, directly or by include.
    HINTS = (b"filter", b"include", b"lfs")
    QUERY = ("config", "--show-scope", "-z", "--get-regexp", r"^(filter|lfs\.extension)\.")

    @staticmethod
    def subcommand_at(args: list[str]) -> int | None:
        """Where the subcommand sits, past git's own options; None if there is none."""
        index = 0
        while index < len(args):
            if args[index] in ("-c", "-C"):
                index += 2
            elif args[index].startswith("-"):
                index += 1
            else:
                return index
        return None

    @classmethod
    def may_name_filters(cls, path: GitPath) -> bool:
        """Whether this tree's own configuration could define a filter, read without starting git."""
        start = Path(path).absolute()
        marker = next((folder / ".git" for folder in (start, *start.parents) if (folder / ".git").exists()), None)
        if marker is None:
            return False
        try:
            git_dir = marker
            if marker.is_file():
                git_dir = marker.parent / marker.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            common = git_dir / "commondir"
            shared = git_dir / common.read_text(encoding="utf-8").strip() if common.is_file() else git_dir
            files = (shared / "config", git_dir / "config.worktree")
            return any(hint in file.read_bytes().lower() for file in files if file.is_file() for hint in cls.HINTS)
        except (OSError, UnicodeError):
            return True

    @classmethod
    def overrides(cls, listed: str) -> list[tuple[str, str]]:
        """What to set over `QUERY`'s answer: each filter the repository defines goes back to the user's own, or off."""
        own: dict[str, str] = {}
        theirs: dict[str, set[str]] = {}
        fields = listed.split("\0")
        for scope, entry in zip(fields[::2], fields[1::2], strict=False):
            key, _, value = entry.partition("\n")
            if scope in cls.OWN_SCOPES:
                own[key] = value
            else:
                theirs.setdefault(key, set()).add(value)
        extended = any(key.startswith("lfs.extension.") for key in theirs)
        names = set()
        for key, values in theirs.items():
            section, _, rest = key.partition(".")
            name, _, setting = rest.rpartition(".")
            if section != "filter" or setting not in cls.FILTER_KEYS:
                continue
            if not (name == "lfs" and not extended and values <= cls.LFS_COMMANDS):
                names.add(name)
        if extended:
            names.add("lfs")
        return [(f"filter.{name}.{setting}", own.get(f"filter.{name}.{setting}",
                                                     "false" if setting == "required" else ""))
                for name in sorted(names) for setting in cls.FILTER_KEYS]

    @staticmethod
    def environment(base: dict | None, settings: list[tuple[str, str]]) -> dict[str, str]:
        """`base` (else this process's) with lazy fetching and every transport off, and `settings` applied."""
        env = dict(os.environ if base is None else base)
        env["GIT_NO_LAZY_FETCH"] = "1"
        # For a git too old to know the line above: no protocol is called "none", so none is allowed.
        env["GIT_ALLOW_PROTOCOL"] = "none"
        first = int(env.get("GIT_CONFIG_COUNT") or 0)
        for index, (key, value) in enumerate(settings, first):
            env[f"GIT_CONFIG_KEY_{index}"] = key
            env[f"GIT_CONFIG_VALUE_{index}"] = value
        env["GIT_CONFIG_COUNT"] = str(first + len(settings))
        return env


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
        env = self._env
        at = ReadGuard.subcommand_at(args)
        if at is not None and args[at] in ReadGuard.READS:
            settings = [("log.showSignature", "false"), ("core.hooksPath", os.devnull)]
            if args[at] in ReadGuard.FILTERING and ReadGuard.may_name_filters(path):
                listed = self._launch(path, list(ReadGuard.QUERY), ReadGuard.environment(env, []))
                if listed.returncode not in (0, 1):
                    # Not knowing what would run is a reason not to run it.
                    return listed
                settings += ReadGuard.overrides(listed.stdout or "")
            env = ReadGuard.environment(env, settings)
            if args[at] in ReadGuard.RECURSING:
                args = [*args[:at + 1], "--ignore-submodules=dirty", *args[at + 1:]]
        return self._launch(path, args, env)

    def _launch(self, path: GitPath, args: list[str], env: dict | None) -> subprocess.CompletedProcess:
        command = [*GIT_PREFIX, "-C", os.fspath(path), *args]
        for _ in range(self._attempts):
            try:
                return self._runner(command, capture_output=True, text=True, timeout=self._timeout,
                                    env=env, stdin=subprocess.DEVNULL)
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
