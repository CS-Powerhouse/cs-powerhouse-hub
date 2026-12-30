"""Writing a repository's first `.claude/launch.json`, only from a command the person typed and confirmed.

`ServiceSuggester` looks at a repository's top folder and proposes the plainest command it can see, with
the file that made it say so; it never writes. `ManifestWriter` writes exactly the declaration it is handed
into a repository that has no launch file, and refuses a repository that has one, so it can never replace
what a person wrote. Both work only on a folder the caller already chose from the last scan.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sturdykit import atomic_file

from hub.services.manifest import MANIFEST, ServiceDeclaration
from hub.settings import HIGHEST_PORT

MANIFEST_VERSION = "0.0.1"
#: Entry points looked for, in order: the program that runs each, and the file passed to it.
_PYTHON_ENTRY_POINTS = ("server.py", "app.py", "main.py")
_NODE_ENTRY_POINTS = ("server.js", "app.js", "index.js")


class DeclareRefused(ValueError):
    """A declaration that cannot be written, with a reason a person can act on."""


@dataclass(frozen=True)
class ServiceSuggestion:
    """A command worth offering, and what in the repository suggested it."""

    executable: str
    args: tuple[str, ...]
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"executable": self.executable, "args": list(self.args), "reason": self.reason}


class ServiceSuggester:
    """Proposes a start command from the files a repository's top folder holds."""

    def suggest(self, repository: Path) -> ServiceSuggestion | None:
        """The suggestion, or None when nothing in the top folder names a program to run."""
        return self._node(repository) or self._python(repository)

    @staticmethod
    def _node(repository: Path) -> ServiceSuggestion | None:
        main = ServiceSuggester._package_main(repository / "package.json")
        for candidate in ([main] if main else []) + list(_NODE_ENTRY_POINTS):
            if (repository / candidate).is_file():
                source = "package.json names it as main" if candidate == main else f"it holds {candidate}"
                return ServiceSuggestion("node", (candidate,), f"{source}; named as node, not npm, so it is recognized when it runs")
        return None

    @staticmethod
    def _package_main(package: Path) -> str | None:
        try:
            main = json.loads(package.read_text(encoding="utf-8-sig")).get("main")
        except (OSError, ValueError, AttributeError, RecursionError):
            return None
        return main if isinstance(main, str) and main and not Path(main).is_absolute() and ".." not in Path(main).parts else None

    @staticmethod
    def _python(repository: Path) -> ServiceSuggestion | None:
        if (repository / "manage.py").is_file():
            return ServiceSuggestion("python", ("manage.py", "runserver"), "it holds manage.py (Django)")
        for candidate in _PYTHON_ENTRY_POINTS:
            if (repository / candidate).is_file():
                return ServiceSuggestion("python", (candidate,), f"it holds {candidate}")
        return None


class CommandLine:
    """The arguments a person typed as one line: split on spaces, a double-quoted run kept whole
    wherever it stands, so `--name="My App"` is one argument.

    The setup page's preview splits with the same rule (`splitArguments` in static/setup-model.js), so the
    file shown is the file written. Single quotes are ordinary characters, as on Windows.
    """

    _PIECE = re.compile(r'(?:"[^"]*"|\S)+')
    _QUOTED = re.compile(r'"([^"]*)"')

    @classmethod
    def split(cls, text: str) -> tuple[str, ...]:
        return tuple(cls._QUOTED.sub(r"\1", piece) for piece in cls._PIECE.findall(text or ""))


class ManifestWriter:
    """Creates `.claude/launch.json` in a repository that has none."""

    @staticmethod
    def format(entry: dict[str, Any]) -> str:
        """The file's text, one configuration on one line: exactly what the setup page previews before it is written."""
        inline = ", ".join(f"{json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}" for key, value in entry.items())
        return f'{{\n  "version": "{MANIFEST_VERSION}",\n  "configurations": [\n    {{ {inline} }}\n  ]\n}}\n'

    def write(self, repository: Path, entry: dict[str, Any]) -> Path:
        """Writes `entry` as the file's one configuration; the entry must pass the same check the scan applies."""
        declaration = ServiceDeclaration.from_entry(entry)
        # The scan reads an out-of-range port as "no port"; a file written here says what the person typed, so it is refused.
        if declaration is None or (entry.get("port") is not None and declaration.port is None):
            raise DeclareRefused(
                f"that is not a service: it needs a name, a program, and a port between 1 and {HIGHEST_PORT} if one is given")
        path = repository / Path(*MANIFEST)
        # Resolved, not `is_symlink()`: a Windows junction is a link that `is_symlink()` answers False for.
        if not path.parent.resolve().is_relative_to(repository.resolve()):
            raise DeclareRefused(f"{path.parent} is a link to somewhere else, so nothing was written there")
        if path.exists():
            raise DeclareRefused(f"{path} already exists, so it was left alone. Edit it to add this service, then press Scan again")
        try:
            path.parent.mkdir(exist_ok=True)
            atomic_file.write_text(path, self.format(entry))
        except OSError as error:
            raise DeclareRefused(f"{path} could not be written: {error}") from error
        return path
