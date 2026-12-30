"""Turning a service declaration into a running process.

Split out of supervisor.py, which was growing two jobs at once: deciding
*whether* to start or stop something and tracking what it started, versus the
mechanics of actually spawning it. This module is only the mechanics, and it
holds no state beyond where logs go.

The two tiers are still distinguished elsewhere (a `run.bat` is not treated as
a service entrypoint), but they spawn the same way here: no console window, output captured to a log
file. A popup per launch was intrusive, and a script tier's install/build
output still needs somewhere to go, so it goes to the same kind of log file
the supervised tier already uses.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any

from .servicelog import LogStore
from .trampoline import DetachedSpawner
from .winjob import job_name

# CREATE_NO_WINDOW, not the detach flag. The two sound interchangeable and are
# not: detaching only says the child must not inherit the parent's console, so
# Windows hands a console application one of its own -- which is the popup this
# module's docstring promises never to show. The flags are mutually exclusive,
# so suppressing the window means choosing this one. Neither governs whether
# the child outlives the hub; on Windows a child does that by default unless it
# is in a job object.
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200

#: What a spawn hands back: a `Popen`, or the trampoline's stand-in carrying the same `pid`.
Spawned = subprocess.Popen[bytes] | SimpleNamespace

SHELL_RUNNERS = {
    ".bat": ["cmd", "/c"],
    ".cmd": ["cmd", "/c"],
    ".ps1": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"],
}

#: Environment variables that announce "an AI agent is driving this", stripped
#: from every service the hub launches. See `_environment` for why.
#:
#: Exact names plus two prefixes, and the split is deliberate. The prefixes
#: cover a tool's own namespace, which grows -- this machine carries two dozen
#: `CLAUDE_CODE_*` variables and the set changes between releases, so listing
#: them would go stale silently. The exact names are the ones with no shared
#: prefix, which a rule about prefixes would miss.
#:
#: `TERM_PROGRAM` is deliberately NOT here. It names the terminal, not an
#: agent, and a service that reads it to decide about color is entitled to the
#: answer. Detectors like `am-i-vibing` read the markers below.
AGENT_ENVIRONMENT = frozenset({
    "CLAUDECODE", "AI_AGENT", "CURSOR_TRACE_ID", "REPL_ID",
    "AIDER_CHAT", "CODEX_SANDBOX", "ANTIGRAVITY_SESSION",
})
AGENT_ENVIRONMENT_PREFIXES = ("CLAUDE_CODE_", "CLAUDE_AGENT_", "COPILOT_AGENT_")


def _is_agent_marker(name: str) -> bool:
    """Does this variable announce that an agent is driving?

    Case-insensitive on Windows, where the environment is, so a lowercase
    `claudecode` does not slip through a set lookup that only knows one
    spelling.
    """
    upper = (name or "").upper()
    return upper in AGENT_ENVIRONMENT or upper.startswith(AGENT_ENVIRONMENT_PREFIXES)


def agent_markers_present(environ: Mapping[str, str] | None = None) -> list[str]:
    """The agent markers this hub process is itself carrying, sorted.

    Reported rather than only acted on. Stripping them fixes the services the
    hub launches and says nothing about the hub itself -- and a hub started
    from inside an agent session is worth knowing about, because it changes
    how everything on the page should be read. Cheap enough to ask on every
    render: it is a dict scan.
    """
    source = os.environ if environ is None else environ
    return sorted(name for name in source if _is_agent_marker(name))


class LaunchError(Exception):
    """A service that could not be turned into a command, with a reason."""


class Launcher:
    """Builds the command for a service and spawns it."""

    @staticmethod
    def working_directory(service: dict[str, Any]) -> str | None:
        """Where to run the service, honouring an optional `cwd`.

        Projects do not all keep their server at the repository root --
        a backend may live under `backend/`, and running `uvicorn
        src.main:app` from the root fails with ModuleNotFoundError. Without
        this the only workaround is `cmd /c cd backend && ...`, which makes
        the recorded process a shell whose grandchild is the real server and
        turns the command line into something nothing can read back.

        A `cwd` that escapes the project is ignored rather than honoured: a
        manifest is read from disk and should not be able to point the
        launcher at an unrelated directory.
        """
        root = service.get("path")
        relative = service.get("cwd")
        if not root or not relative:
            return root
        base = Path(root).resolve()
        target = (base / relative).resolve()
        if base != target and base not in target.parents:
            return root
        return str(target)

    def __init__(self, logs: LogStore, spawner: DetachedSpawner | None = None) -> None:
        self._logs = logs
        self._spawner = spawner or DetachedSpawner()

    def command(self, service: dict[str, Any]) -> list[str]:
        """The argument list that starts the service, through a shell runner when its file needs one."""
        executable = service.get("executable") or ""
        if not executable:
            raise LaunchError("service declares no executable")
        runner = SHELL_RUNNERS.get(Path(executable).suffix.lower())
        resolved = self._resolve(service.get("path"), executable)
        args = [str(item) for item in (service.get("args") or [])]
        # Arguments follow the script, not just the bare executable. The
        # script tier never has any, which is why dropping them here went
        # unnoticed -- but a launch manifest may perfectly well declare a
        # `.bat` with `runtimeArgs`, and those were silently discarded, so
        # the service came up in whatever its no-argument default was.
        if runner:
            return [*runner, resolved, *args]
        return [resolved, *args]

    def spawn(self, service: dict[str, Any]) -> tuple[Spawned, Path, list[str]]:
        """Start the process. Returns (process, log_path, command)."""
        command = self.command(service)
        log_path, handle = self._logs.open_for_append(service["id"])
        try:
            process = self._spawn_supervised(service, command, handle)
        finally:
            handle.close()
        return process, log_path, command

    @staticmethod
    def _resolve(project_path: str | None, executable: str) -> str:
        """Prefer the project's own copy of an interpreter over PATH.

        `venv/Scripts/python.exe` must mean *this* project's virtualenv;
        falling through to whatever `python` is on PATH would run the app
        against the wrong dependencies and look like the app's own fault.
        """
        if not project_path:
            return executable
        candidate = Path(project_path) / executable
        return str(candidate) if candidate.exists() else executable

    def _spawn_supervised(self, service: dict[str, Any], command: list[str], handle: IO[bytes]) -> Spawned:
        """No console, output to a file, detached so it outlives the hub.

        Output goes to a file rather than a pipe because a detached child
        writing to a pipe the hub owns dies of a broken pipe when the hub
        exits -- see servicelog.py. This applies to both tiers: a script
        tier's install/build output still needs somewhere to go, it just goes
        to the log the dashboard can show instead of a console window.
        """
        flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        cwd = self.working_directory(service)
        environment = self._environment(service)
        if os.name != "nt":
            return subprocess.Popen(command, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                                    stdout=handle, stderr=subprocess.STDOUT, close_fds=True)
        return self._spawner.spawn(command, cwd, environment, handle, flags, job_name(service["id"]))

    @staticmethod
    def _environment(service: dict[str, Any]) -> dict[str, str]:
        """The child's environment: agent markers removed, two logging defaults.

        `PYTHONIOENCODING=utf-8`: a Python child writing to a redirected
        stream defaults to the ANSI codepage (cp1252 here), so the first
        `print` containing a non-ASCII character raises UnicodeEncodeError and
        kills the process. Capturing output must not change whether a service
        runs -- a service that prints an emoji on its first line would die on it. Log files are read back as UTF-8.

        `PYTHONUNBUFFERED=1`: block buffering on a redirected stream means
        roughly 8KB of output accumulates before anything reaches the file, so
        a live log tail would sit empty through exactly the startup window you
        opened it to watch.

        Both are defaults, not overrides: a service that sets either in its own
        manifest wins.

        The agent markers go for a different reason, and it is easy to miss. A supervised service inherits this
        process's environment, and this process inherits whoever started it --
        so a hub launched from inside an agent session hands every service it
        starts a set of variables that say "an AI agent is driving".

        Tools act on that. Astro 7 detects an agent environment and detaches
        `astro dev` into a background process it manages itself, giving up if
        startup exceeds thirty seconds. Launched that way the child exits
        immediately, the hub sees no process, and the dashboard reports a
        perfectly correct manifest as crashed -- while the site serves fine.
        Same manifest, same command, same machine: the only difference was the
        environment three processes up. With these cleared it stays in the
        foreground, which is what a supervised entry needs.

        A service the hub starts is not being run by an agent, whoever started
        the hub, so removing them makes the launch honest rather than
        pretending. It is also not Astro-specific -- a test runner that
        switches to non-interactive output or a CLI that skips a prompt takes
        the same path, and this covers those too.

        A manifest that deliberately sets one of these wins, like everything
        else here: `env.update` runs last on purpose.
        """
        env = {key: value for key, value in os.environ.items()
               if not _is_agent_marker(key)}
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.update(service.get("env") or {})
        return env
