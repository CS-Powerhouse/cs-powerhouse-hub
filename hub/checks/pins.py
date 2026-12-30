"""Packages the scanned repositories pin at versions that disagree.

Python repositories that share one interpreter undo each other's installs when they pin
one package differently: whichever installed last wins, and another's tests break later.
npm keeps a copy per project, so a JavaScript disagreement is a notice rather than a
fault, and specs one version satisfies (`0.8.4` and `^0.8.4`) are not a disagreement.

Read from `requirements*.txt` and `pyproject.toml`'s `[project] dependencies` for
Python, and `package.json`'s dependencies for JavaScript, at each repository's top level.
Python specs are compared as written, since they are often git references.
"""

from __future__ import annotations

import json
import logging
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hub.data.npmrange import NpmRange

PYTHON = "python"
JAVASCRIPT = "javascript"
JS_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies")
#: `name`, then whatever pins it: `==1.2`, `>=1`, ` @ git+https://...@v1`.
_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*?)\s*(?:;.*)?$")
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Pin:
    ecosystem: str
    name: str
    spec: str
    file: str

    def to_record(self) -> dict[str, str]:
        return {"ecosystem": self.ecosystem, "name": self.name, "spec": self.spec, "file": self.file}


class PinReader:
    """Reads one repository's pins from the files at its top level."""

    def read(self, repository: Path) -> list[dict[str, str]]:
        pins = [*self._requirements(repository), *self._pyproject(repository), *self._package_json(repository)]
        return [pin.to_record() for pin in pins]

    def _requirements(self, repository: Path) -> list[Pin]:
        pins = []
        for path in sorted(repository.glob("requirements*.txt")):
            for line in _text(path).splitlines():
                pin = _python_pin(line.split("#", 1)[0], path.name)
                if pin:
                    pins.append(pin)
        return pins

    def _pyproject(self, repository: Path) -> list[Pin]:
        path = repository / "pyproject.toml"
        if not path.is_file():
            return []
        try:
            project = tomllib.loads(_text(path)).get("project")
        except (ValueError, RecursionError) as error:
            _log.info("%s is not valid TOML: %s", path, error)
            return []
        dependencies = project.get("dependencies") if isinstance(project, dict) else None
        if not isinstance(dependencies, list):
            return []
        return [pin for pin in (_python_pin(entry, path.name) for entry in dependencies if isinstance(entry, str)) if pin]

    def _package_json(self, repository: Path) -> list[Pin]:
        path = repository / "package.json"
        if not path.is_file():
            return []
        try:
            manifest = json.loads(_text(path))
        except (ValueError, RecursionError) as error:
            _log.info("%s is not valid JSON: %s", path, error)
            return []
        if not isinstance(manifest, dict):
            return []
        sections = [manifest.get(section) for section in JS_SECTIONS]
        return [Pin(JAVASCRIPT, str(name), str(spec), path.name)
                for section in sections if isinstance(section, dict) for name, spec in section.items()]


def package_drift(projects: list[dict[str, Any]]) -> dict[str, Any]:
    """Each package pinned more than one way across the repositories, with who pins what."""
    pinned: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for project in projects:
        for pin in project.get("pins") or []:
            pinned[(pin["ecosystem"], _key(pin))].append({"project": project.get("name") or "", **pin})
    rows = []
    for (ecosystem, _name), pins in sorted(pinned.items()):
        specs = {pin["spec"] for pin in pins}
        if len(specs) < 2 or len({pin["project"] for pin in pins}) < 2 or _agree(ecosystem, specs):
            continue
        rows.append({"ecosystem": ecosystem, "name": pins[0]["name"], "severity":
                     "failure" if ecosystem == PYTHON else "notice",
                     "pins": sorted(({"project": p["project"], "spec": p["spec"], "file": p["file"]} for p in pins),
                                    key=lambda pin: (pin["project"], pin["spec"]))})
    return {"rows": rows, "total": len(rows)}


def _python_pin(line: str, file: str) -> Pin | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("-", "git+", "http")):
        return None
    match = _REQUIREMENT.match(stripped)
    return Pin(PYTHON, match.group(1), re.sub(r"\s+", "", match.group(2)), file) if match else None


def python_package_name(name: str) -> str:
    """A Python package name as pip compares it: case and runs of `-`, `_`, `.` do not matter."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _key(pin: dict[str, str]) -> str:
    return python_package_name(pin["name"]) if pin["ecosystem"] == PYTHON else pin["name"]


def _agree(ecosystem: str, specs: Iterable[str]) -> bool:
    if ecosystem != JAVASCRIPT:
        return False
    try:
        return NpmRange.agree(specs)
    except ValueError:  # a version number too long to read as an integer: show the two as differing
        return False


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
