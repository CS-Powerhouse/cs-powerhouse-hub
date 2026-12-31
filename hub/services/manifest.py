"""Reads the services a repository declares it can run.

The declaration is the repository's `.claude/launch.json`, the launch format Claude
Code's preview already reads: each configuration names the exact program, its
arguments, its port and, optionally, a health route. This app only starts what a
repository declared; it never guesses a command from a script it finds.

A service the app cannot recognize when it did not start it is one launched through a
generic runner (`npm run dev`): nothing in that command line points at the project, so
its card reads "occupied". Declaring the real program (`node`, with the script path)
avoids it; the README says so.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from hub.settings import HIGHEST_PORT

_log = logging.getLogger(__name__)

MANIFEST = (".claude", "launch.json")
#: A launch manifest is a few hundred bytes; anything far larger is not one.
MAX_MANIFEST_BYTES = 100_000
#: The tier `hub/process/supervisor.py` encloses in a job object.
SUPERVISED = "supervised"


def _usable(text: str) -> bool:
    """False for a NUL or half a surrogate pair: no process can start with one, and no log be named for it."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\0" not in text


@dataclass(frozen=True)
class ServiceDeclaration:
    """One configuration from a launch manifest, validated."""

    name: str
    executable: str
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    cwd: str | None = None
    port: int | None = None
    url: str | None = None
    health: str | None = None
    depends_on: tuple[str, ...] = field(default_factory=tuple)
    #: Added to the id of a name that differs from an earlier one only by case.
    id_suffix: str = ""

    @classmethod
    def from_entry(cls, entry: Any) -> ServiceDeclaration | None:
        """The declaration, or None for an entry that names no service or no program."""
        if not isinstance(entry, dict):
            return None
        name = str(entry.get("name") or "").strip()
        executable = str(entry.get("runtimeExecutable") or "").strip()
        args = cls._strings(entry.get("runtimeArgs"))
        depends_on = cls._strings(entry.get("depends_on"))
        env = entry.get("env") or {}
        if not name or not executable or args is None or depends_on is None or not isinstance(env, dict):
            # `runtimeArgs: "run dev"` would otherwise become the arguments r, u, n, ...
            _log.warning("launch.json entry %r skipped: runtimeArgs and depends_on must be lists, env an object", name)
            return None
        url, health, cwd = (str(entry.get(key) or "") for key in ("url", "health", "cwd"))
        variables = tuple((str(key), str(value)) for key, value in env.items())
        texts = (name, executable, url, health, cwd, *args, *depends_on, *(text for pair in variables for text in pair))
        if not all(map(_usable, texts)):
            _log.warning("launch.json entry %r skipped: it holds a character no program or file name can", name)
            return None
        port = cls._port(entry.get("port"))
        return cls(
            name=name,
            executable=executable,
            args=args,
            env=variables,
            cwd=cwd.strip() or None,
            port=port,
            url=url or (f"http://127.0.0.1:{port}" if port else None),
            health=health or None,
            depends_on=depends_on,
        )

    @staticmethod
    def _strings(value: Any) -> tuple[str, ...] | None:
        """A list's items as text, nothing for a missing value, None for any other shape."""
        if value is None:
            return ()
        if not isinstance(value, list):
            return None
        return tuple(str(item) for item in value)

    @staticmethod
    def _port(value: Any) -> int | None:
        if isinstance(value, bool):
            return None
        try:
            port = int(value)
        except (TypeError, ValueError, OverflowError):  # OverflowError: int(1e999)
            return None
        return port if 0 < port <= HIGHEST_PORT else None

    def as_service(self, project_id: str, project_name: str, project_path: str) -> dict[str, Any]:
        """The record the shared process modules take (supervisor, launcher, ownership)."""
        return {
            "id": f"{project_id}::{self.name.lower()}{self.id_suffix}",
            "name": self.name,
            "tier": SUPERVISED,
            "source": "/".join(MANIFEST),
            "executable": self.executable,
            "args": list(self.args),
            "env": dict(self.env),
            "cwd": self.cwd,
            "port": self.port,
            "url": self.url,
            "health": self.health,
            "depends_on": list(self.depends_on),
            "autostart": False,
            "project_id": project_id,
            "project": project_name,
            "path": project_path,
        }


class LaunchManifest:
    """Reads one repository's launch manifest into its service declarations."""

    def declarations(self, repository: Path) -> list[ServiceDeclaration]:
        data = self._read(repository / Path(*MANIFEST))
        found = []
        entries = data.get("configurations")
        for entry in entries if isinstance(entries, list) else []:
            declaration = ServiceDeclaration.from_entry(entry)
            if declaration:
                found.append(declaration)
        return self._told_apart(found)

    @staticmethod
    def _told_apart(found: list[ServiceDeclaration]) -> list[ServiceDeclaration]:
        """Gives each declaration an id of its own. Ids and log file names ignore case, so "Web" and "web"
        would otherwise be one service; the first keeps the plain id."""
        taken = {each.name.lower() for each in found}
        seen: set[str] = set()
        told = []
        for declaration in found:
            name = declaration.name.lower()
            if name in seen:
                number = 2
                while f"{name}~{number}" in taken:
                    number += 1
                taken.add(f"{name}~{number}")
                declaration = replace(declaration, id_suffix=f"~{number}")
            seen.add(name)
            told.append(declaration)
        return told

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        """The manifest, or an empty one when there is none; an unreadable one is logged."""
        try:
            if not path.is_file():
                return {}
            if path.stat().st_size > MAX_MANIFEST_BYTES:
                _log.warning("%s is over %d bytes; not read as a launch manifest", path, MAX_MANIFEST_BYTES)
                return {}
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError) as error:
            _log.warning("%s could not be read: %s", path, error)
            return {}
        return data if isinstance(data, dict) else {}
