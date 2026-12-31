"""A secret in anything else read from a repository is taken out before it is saved or shown; Start still runs it."""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path

from live_hub import LiveHub, git, make_repository, wait_until

from hub.data.store import Store
from hub.exposed.redact import redact
from hub.exposed.rules import redacted
from hub.http.server import LaunchBuilder
from hub.process.ownership import OwnershipResolver
from hub.services.manifest import LaunchManifest
from hub.services.runnable import RunnableServices
from hub.settings import Settings

#: Made up, and put together here so no scanner reads this file as holding a key.
TOKEN = "gh" + "p_" + "q7Zr2LmX9bTw4VnK8sJd3HcF6gPy5RaE1uQo0MiB"
WORD = "hunter" + "Zq93kLm7"
#: The program the declared service runs: it writes down what it was given, then waits to be stopped.
PROGRAM = """
import os, sys, time
with open("given.txt", "w", encoding="utf-8") as out:
    out.write(" ".join(sys.argv[1:]) + " " + os.environ["DB_PASSWORD"])
time.sleep(120)
"""


class Redacting(unittest.TestCase):
    def test_key_shapes_address_credentials_and_key_blocks_are_replaced(self) -> None:
        block = "-----BEGIN " + "PRIVATE KEY-----\n" + "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" * 2 + "\n-----END PRIVATE KEY-----"
        for text in (TOKEN, f"https://me:{WORD}@host/x.git", f"https://{WORD}@host/x.git",
                     f"postgres://me:{WORD}@db/x", block):
            with self.subTest(length=len(text)):
                said = redacted(f"before {text} after")
                self.assertFalse(TOKEN in said or WORD in said or "MIIEvQ" in said)
                self.assertTrue(said.startswith("before ") and said.endswith(" after"))

    def test_an_ordinary_address_is_left_alone(self) -> None:
        for text in ("https://github.com/a/b.git", "ssh://git@github.com/a/b.git", "git@github.com:a/b.git",
                     "http://127.0.0.1:8000/?q=a@b"):
            self.assertEqual(redacted(text), text)

    def test_a_secret_named_setting_is_hidden_in_a_command_and_its_environment(self) -> None:
        record = {"args": ["app.py", f"--password={WORD}", "--api-key", WORD, f"TOKEN={WORD}", "--port", "8000"],
                  "env": {"DB_PASSWORD": WORD, "PORT": "8000"}, "command": f"python app.py --token {WORD}"}
        said = redact(record)
        self.assertNotIn(WORD, json.dumps(said))
        self.assertEqual((said["env"]["PORT"], said["args"][-2:]), ("8000", ["--port", "8000"]))

    def test_a_file_an_earlier_version_saved_is_cleaned_when_read(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "snapshot.json").write_text(json.dumps(
                {"projects": [{"id": "a", "name": "a", "path": "C:/a", "git": {"remote": f"https://{TOKEN}@h/a"}}]}),
                encoding="utf-8")
            self.assertNotIn(TOKEN, json.dumps(Store(temp).snapshot.read()))


class Rivals(unittest.TestCase):
    def test_another_repository_with_the_same_secret_bearing_command_still_contests_a_process(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            argument = f"postgres://me:{WORD}@db/x.y"
            launch = {"configurations": [{"name": "web", "runtimeExecutable": "node", "runtimeArgs": [argument]}]}
            projects = []
            for name in ("shop", "blog"):
                folder = base / name / ".claude"
                folder.mkdir(parents=True)
                (folder / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
                declared = LaunchManifest().declarations(base / name)
                projects.append({"id": name, "name": name, "path": str(base / name), "services": [
                    each.as_service(name, name, str(base / name)) for each in declared]})
            store = Store(base / "data")
            store.snapshot.write({"projects": projects, "generated_at": 1.0})
            # given our service as Stop runs it, beside the others as the running app reads them
            launched = LaunchBuilder(Settings(base / "data", port=0, require_token=True, open_browser=False)).build()
            everyone = launched.app._supervisor._declared()
            launched.server.server_close()
            ours = RunnableServices().of(store.declared_services()[0])
            process = {"cmdline": f"node {argument}", "name": "node.exe"}
            # then a process that names neither folder is claimed by neither
            self.assertFalse(OwnershipResolver.matches_service(process, ours, everyone))


@unittest.skipUnless(sys.platform == "win32", "services start on Windows only")
class EveryReader(unittest.TestCase):
    def test_a_value_in_any_field_is_nowhere_saved_or_shown_and_start_still_runs_it(self) -> None:
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        launch = {"configurations": [{
            "name": "web", "runtimeExecutable": sys.executable, "env": {"DB_PASSWORD": WORD},
            "runtimeArgs": ["web.py", TOKEN, f"postgres://me:{WORD}@db/x"]}]}
        shop = make_repository(base / "work" / "shop", {
            ".claude/launch.json": json.dumps(launch), "web.py": PROGRAM, ".gitignore": "given.txt\n",
            "requirements.txt": f"thing @ git+https://me:{WORD}@example.invalid/thing@v1\n",
            "README.md": f"[gone](missing/{TOKEN}.md)\n"})
        git(shop, "remote", "add", "origin", f"https://{TOKEN}@github.com/someone/shop.git")
        git(shop, "commit", "-q", "--allow-empty", "-m", f"use {TOKEN} for now")
        data = base / "data"
        data.mkdir()
        with self.assertLogs(level=logging.DEBUG) as logged:
            logging.getLogger().debug("start")
            hub = LiveHub(data)
            self.addCleanup(hub.close)
            hub.expect("/api/roots/add", {"path": str(base / "work")})
            service = hub.service()
            hub.expect("/api/services/start", {"id": service["id"]})
            self.addCleanup(hub.ask, "/api/services/stop", {"id": service["id"]})
            wait_until("the program writing what it was given", lambda: (shop / "given.txt").exists()
                       and WORD in (shop / "given.txt").read_text(encoding="utf-8").split()[-1])
            given = (shop / "given.txt").read_text(encoding="utf-8")
            state = hub.expect("/api/scan", {})
            shown = hub.expect(f"/api/services/log?id={service['id']}&offset=0")
            hub.expect("/api/services/stop", {"id": service["id"]})
        self.assertEqual(given.split(), [TOKEN, f"postgres://me:{WORD}@db/x", WORD])
        saved = [path.read_bytes().decode("utf-8", errors="replace") for path in data.rglob("*") if path.is_file()]
        everything = "\n".join([json.dumps(state), json.dumps(shown), *saved, *logged.output])
        for value in (TOKEN, WORD):
            self.assertFalse(value in everything, f"a planted value of {len(value)} characters leaked")
        [project] = state["projects"]
        self.assertTrue(project["git"]["remote"].endswith("@github.com/someone/shop.git"))
        self.assertTrue(project["pins"] and project["drift"], "each reader still reports, without the value")


if __name__ == "__main__":
    unittest.main()
