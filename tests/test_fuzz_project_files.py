"""A repository's own files, however damaged, are read or passed over: a scan never fails on one."""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
from pathlib import Path

from hub.checks.pins import PinReader, package_drift
from hub.services.declare import CommandLine, DeclareRefused, ManifestWriter, ServiceSuggester
from hub.services.manifest import MANIFEST, LaunchManifest
from tests.fuzz_case import FuzzCase, damage, junk, mutate

LAUNCH = {"version": "0.0.1", "configurations": [
    {"name": "web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": 8100, "url": "http://x",
     "health": "/ok", "cwd": "app", "env": {"A": "1"}, "depends_on": ["db"]}]}
PACKAGE = {"main": "server.js", "dependencies": {"left-pad": "^1.2.0", "a": "1.x || >=2 <3"},
           "devDependencies": {"b": "workspace:*"}}
FILES = {
    "/".join(MANIFEST): json.dumps(LAUNCH).encode(),
    "package.json": json.dumps(PACKAGE).encode(),
    "requirements.txt": b"requests>=2.0\nflask == 3.0 ; python_version > '3'\n# x\n-r other.txt\n",
    "pyproject.toml": b'[project]\nname = "x"\ndependencies = ["requests>=2", "rich"]\n'
                      b'[project.optional-dependencies]\ndev = ["ruff==0.1"]\n',
    "server.js": b"", "app.py": b"",
}


class DamagedRepository(FuzzCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "repo"
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def write(self, files: dict[str, bytes]) -> Path:
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir()
        for name, content in files.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return self.folder

    def scan(self, files: dict[str, bytes]) -> None:
        repository = self.write(files)
        services = [item.as_service("app", "app", str(repository))
                    for item in LaunchManifest().declarations(repository)]
        ServiceSuggester().suggest(repository)
        pins = PinReader().read(repository)
        other = [{**pin, "spec": "^9.9.9"} for pin in pins]
        drift = package_drift([{"id": "a", "name": "a", "pins": pins}, {"id": "b", "name": "b", "pins": other}])
        json.dumps([services, pins, drift], allow_nan=False).encode("utf-8")

    def test_files_edited_into_other_shapes(self):
        def make(rng):
            return {**FILES, "/".join(MANIFEST): json.dumps(mutate(rng, LAUNCH)).encode(),
                    "package.json": json.dumps(mutate(rng, PACKAGE)).encode()}

        self.fuzz(90, make, self.scan)

    def test_files_with_damaged_bytes(self):
        def make(rng):
            files = dict(FILES)
            for name in rng.sample(sorted(files), rng.randrange(1, 4)):
                files[name] = damage(rng, files[name])
            return files

        self.fuzz(90, make, self.scan)


class TypedDeclaration(FuzzCase):
    """What the setup page sends is either refused with a reason or written so the scan reads it back."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def round_trip(self, entry: dict) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir()
        try:
            ManifestWriter().write(self.folder, entry)
        except DeclareRefused:
            return
        (declared,) = LaunchManifest().declarations(self.folder)
        self.assertEqual(declared.name, entry["name"].strip())
        self.assertEqual(declared.executable, entry["runtimeExecutable"].strip())
        self.assertEqual(list(declared.args), entry["runtimeArgs"])
        self.assertEqual(declared.port, entry.get("port"))

    def test_any_typed_name_program_and_arguments(self):
        def text(rng):
            value = junk(rng)
            return value if isinstance(value, str) else "node"

        def make(rng):
            entry = {"name": text(rng), "runtimeExecutable": text(rng),
                     "runtimeArgs": list(CommandLine.split(" ".join(text(rng) for _ in range(rng.randrange(4)))))}
            if rng.random() < 0.5:
                entry["port"] = rng.choice((1, 80, 65535, 0, 70000))
            return entry

        self.fuzz(100, make, self.round_trip)
