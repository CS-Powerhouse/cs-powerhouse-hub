"""The exposed secrets finder over real repositories, and that no value ever leaves a file it read.

Every key here is made up and put together from pieces, so no scanner reads this file as a leak.
"""

from __future__ import annotations

import json
import logging
import tempfile
import time
import unittest
from pathlib import Path

from live_hub import LiveHub, git, make_repository
from repo_templates import RepoTemplates

from hub.checks.exposed import secrets_report
from hub.data import shapes
from hub.exposed.finder import Limits, SecretFinder
from hub.exposed.rules import SecretRules

#: The random part of every made-up key: mixed, with no run, word or sequence that reads as filler.
BODY = "q7Zr2LmX9bTw4VnK8sJd3HcF6gPy5RaE1uQo0MiBkS2hNfWjDtGx7CvLzY4eA9pUqOr" * 2
PASSWORD = "hunter" + "Zq93kLm7"

KEYS = {
    "Stripe live key": "sk_" + "live_" + BODY[:24],
    "AWS access key ID": "AK" + "IA" + "QZ7RW2MK9XT4BN6H",
    "GitHub token": "gh" + "p_" + BODY[:36],
    "GitLab token": "gl" + "pat-" + BODY[:20],
    "Slack token": "xo" + "xb-" + "4829301746-" + BODY[:24],
    "Slack webhook address": "https://hooks." + "slack.com/services/T0AB12CD/B0EF34GH/" + BODY[:24],
    "Anthropic API key": "sk-" + "ant-api03-" + BODY[:60],
    "OpenAI API key": "sk-" + "proj-" + BODY[:60],
    "Google API key": "AI" + "za" + BODY[:35],
    "SendGrid API key": "SG" + "." + BODY[:22] + "." + BODY[22:65],
    "npm token": "np" + "m_" + BODY[:36],
    "PyPI token": "pypi-" + "AgEIcHlwaS5vcmc" + BODY[:60],
}


def private_key() -> str:
    return "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n" + BODY[:70] + "\n-----END OPENSSH PRIVATE KEY-----\n"


def kinds(path: str, text: str) -> list[tuple[str, int, str]]:
    return [(match.kind, match.line, match.variable) for match in SecretRules().matches(path, text)]


class Rules(unittest.TestCase):
    def test_each_kind_of_key_is_named_with_its_line_and_variable(self) -> None:
        for kind, key in KEYS.items():
            with self.subTest(kind=kind):
                self.assertEqual(kinds("app.py", f"import os\nSERVICE = '{key}'\n"), [(kind, 2, "SERVICE")])

    def test_a_private_key_block_is_found_in_a_file_and_inside_a_json_string(self) -> None:
        self.assertEqual(kinds("deploy_key", private_key()), [("private key", 1, "")])
        quoted = json.dumps({"private_key": private_key()}, indent=1)
        self.assertEqual(kinds("account.json", quoted), [("private key", 2, "private_key")])

    def test_an_encrypted_key_with_header_lines_and_a_putty_key_are_found(self) -> None:
        pem = "-----BEGIN RSA " + "PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES\n\n" + BODY[:64]
        self.assertEqual(kinds("old.pem", pem), [("private key", 1, "")])
        ppk = "PuTTY-User-" + "Key-File-3: ssh-ed25519\nPrivate-Lines: 1\nAAAA\n"
        self.assertEqual(kinds("me.ppk", ppk), [("private key", 1, "")])

    def test_prose_and_code_that_only_mention_a_key_header_are_not_findings(self) -> None:
        header = "-----BEGIN " + "PRIVATE KEY-----"
        self.assertEqual(kinds("notes.md", f"A key starts with {header} and then base64.\n"), [])
        self.assertEqual(kinds("check.py", f'if text.startswith("{header}"):\n    raise ValueError\n'), [])

    def test_env_lines_named_for_a_secret_are_found_by_variable(self) -> None:
        text = (f"DB_PASSWORD={PASSWORD}\nexport SESSION_SECRET='{BODY[:30]}'\nSTRIPE_API_KEY={BODY[:30]}\n"
                f"DATABASE_URL=postgres://shop:{PASSWORD}@db.internal/shop\n")
        self.assertEqual(kinds(".env", text), [
            ("password in an env file", 1, "DB_PASSWORD"), ("secret in an env file", 2, "SESSION_SECRET"),
            ("secret in an env file", 3, "STRIPE_API_KEY"), ("password in a connection address", 4, "DATABASE_URL")])

    def test_a_key_in_an_env_file_is_named_once_by_its_own_kind(self) -> None:
        self.assertEqual(kinds("prod.env", f"STRIPE_SECRET={KEYS['Stripe live key']}\n"),
                         [("Stripe live key", 1, "STRIPE_SECRET")])

    def test_env_lines_that_hold_no_secret_are_left_alone(self) -> None:
        lines = ["PASSWORD=", "PASSWORD=changeme", "API_KEY=your-key-here", "TOKEN=xxx", "TOKEN=xxxxxxxxxxxx",
                 "SECRET=<paste it here>", "SECRET=${OTHER_SECRET}", "SECRET=op://vault/item/field",
                 "PASSWORD=password", f"VITE_API_KEY={BODY[:30]}", "TOKEN_URL=https://sign.in/token",
                 "PASSWORD_MIN_LENGTH=12", "AWS_ACCESS_KEY_ID_NAME=primary", "NODE_ENV=production",
                 "DATABASE_URL=postgres://postgres:postgres@localhost/shop", f"# DB_PASSWORD={PASSWORD}",
                 "PRIVATE_KEY_PATH=C:/keys/me", "SESSION_SECRET=replace-me-before-deploy"]
        self.assertEqual(kinds(".env", "\n".join(lines)), [])

    def test_the_same_line_outside_an_env_file_is_not_judged_by_its_name(self) -> None:
        self.assertEqual(kinds("settings.py", f"DB_PASSWORD = '{PASSWORD}'\n"), [])

    def test_filler_keys_test_keys_and_published_google_keys_are_not_findings(self) -> None:
        self.assertEqual(kinds("a.py", "k = '" + "sk_" + "live_" + "x" * 24 + "'\n"), [])
        self.assertEqual(kinds("a.py", "k = '" + "AK" + "IA" + "IOSFODNN7EXAMPLE'\n"), [])
        self.assertEqual(kinds("a.py", "k = '" + "sk_" + "test_" + BODY[:24] + "'\n"), [])
        web = f'{{"apiKey": "{KEYS["Google API key"]}", "authDomain": "shop.firebaseapp.com"}}'
        self.assertEqual(kinds("web.js", web), [])

    def test_a_path_a_local_default_and_a_limit_in_an_env_file_are_not_secrets(self) -> None:
        for line in ("SECRET_KEY=/run/secrets/app_key", "TLS_PRIVATE_KEY=/etc/ssl/k.pem", "API_KEY=~/keys/a",
                     "SIGNING_KEY=C:\\keys\\a.pem", "MAX_TOKEN=4096", "DB_PASSWORD=${DB:-local}",
                     "API_TOKEN=${TOKEN-changeme}"):
            with self.subTest(line):
                self.assertEqual(kinds(".env", line), [])

    def test_a_real_looking_default_and_a_numeric_password_are_still_found(self) -> None:
        for line in ("API_TOKEN=${TOKEN:-" + PASSWORD + "}", "DB_PASSWORD=" + "48151623",
                     "SECRET_KEY=/" + BODY[:30] + "/" + BODY[30:42]):
            with self.subTest(length=len(line)):
                self.assertEqual(len(kinds(".env", line)), 1)

    def test_a_long_or_crowded_line_is_read_in_the_time_its_length_takes(self) -> None:
        key = "sk_" + "live_" + BODY[:24] + " "
        for path, text in ((".env", "API_KEY=x" + " " * 200_000 + "y\n"), ("a.js", key * 40_000)):
            with self.subTest(path):
                started = time.perf_counter()
                SecretRules().matches(path, text)
                self.assertLess(time.perf_counter() - started, 3.0)

    def test_the_marker_on_the_line_or_the_line_above_clears_a_false_alarm(self) -> None:
        key = KEYS["GitHub token"]
        self.assertEqual(kinds("a.py", f"k = '{key}'  # hub:not-a-secret\n"), [])
        self.assertEqual(kinds("a.pem", "hub:not-a-secret\n" + private_key()), [])
        self.assertEqual(len(kinds("a.py", f"# hub:not-a-secret\n\nk = '{key}'\n")), 1)

    def test_a_name_is_only_reported_when_the_line_begins_with_it(self) -> None:
        key = KEYS["GitHub token"]
        self.assertEqual(kinds("a.txt", f"login: {PASSWORD}: {key}\n"), [("GitHub token", 1, "")])


ENV = f"DB_PASSWORD={PASSWORD}\n"


def build(folder: Path) -> None:
    """A tracked env file and key, an ignored env file, an untracked file, and an example file."""
    make_repository(folder / "shop", {
        ".gitignore": "local.env\n", ".env": ENV, ".env.example": ENV, "pay.py": "KEY = None\n",
        "id_ed25519": private_key(), "store.pfx": "\x00binary", "debug.keystore": "\x00binary"})
    (folder / "shop" / "local.env").write_text(ENV, encoding="utf-8")
    (folder / "shop" / "notes.py").write_text(f"token = '{KEYS['GitHub token']}'\n", encoding="utf-8")


def setUpModule() -> None:
    global TEMPLATES
    TEMPLATES = RepoTemplates()


def tearDownModule() -> None:
    TEMPLATES.cleanup()


class RepositoryCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        TEMPLATES.copy("shop", build, self.base / "work")
        self.shop = self.base / "work" / "shop"

    def found(self, **limits: float) -> dict[tuple[str, str], str]:
        record = SecretFinder(limits=Limits(**limits)).read(self.shop)
        return {(entry["path"], entry["kind"]): entry["where"] for entry in record["findings"]}


class Repositories(RepositoryCase):
    def test_tracked_and_untracked_files_are_found_and_ignored_and_example_files_are_not(self) -> None:
        self.assertEqual(self.found(), {
            (".env", "password in an env file"): "tracked", ("id_ed25519", "private key"): "tracked",
            ("store.pfx", "private key store file"): "tracked", ("notes.py", "GitHub token"): "untracked"})

    def test_a_secret_still_in_the_last_commit_or_the_index_is_found(self) -> None:
        (self.shop / ".env").write_text("DB_PASSWORD=\n", encoding="utf-8")
        self.assertEqual(self.found()[(".env", "password in an env file")], "committed")
        (self.shop / ".env").unlink()
        self.assertEqual(self.found()[(".env", "password in an env file")], "committed")
        (self.shop / "pay.py").write_text(f"KEY = '{KEYS['npm token']}'\n", encoding="utf-8")
        git(self.shop, "add", "pay.py")
        (self.shop / "pay.py").write_text("KEY = None\n", encoding="utf-8")
        self.assertEqual(self.found()[("pay.py", "npm token")], "staged")

    def test_a_utf16_env_file_as_windows_powershell_writes_it_is_read(self) -> None:
        (self.shop / "new.env").write_text(ENV, encoding="utf-16")
        self.assertEqual(self.found()[("new.env", "password in an env file")], "untracked")

    def test_what_is_not_read_is_counted_and_never_reads_as_clean(self) -> None:
        (self.shop / "big.txt").write_text("a" * 3000, encoding="utf-8")
        (self.shop / "photo.bin").write_bytes(b"\0" * 3000)
        finder = SecretFinder(limits=Limits(file_bytes=2000))
        self.assertEqual(finder.read(self.shop)["missed"], {"too-large": 1})
        self.assertIn("too-many", SecretFinder(limits=Limits(files=1)).read(self.shop)["missed"])
        ticks = iter(range(0, 1000, 10))
        self.assertIn("time", SecretFinder(limits=Limits(seconds=5), clock=lambda: next(ticks)).read(self.shop)["missed"])
        (self.base / "bare").mkdir()
        self.assertEqual(SecretFinder().read(self.base / "bare")["missed"], {"git": 1})

    def test_only_so_many_findings_are_listed_and_the_rest_are_counted(self) -> None:
        record = SecretFinder(limits=Limits(findings=1)).read(self.shop)
        self.assertEqual((len(record["findings"]), record["more"]), (1, 3))
        self.assertEqual(record["findings"][0]["where"], "tracked")

    def test_a_repository_with_no_commit_yet_is_read(self) -> None:
        fresh = self.base / "fresh"
        fresh.mkdir()
        git(fresh, "init", "-q")
        (fresh / ".env").write_text(ENV, encoding="utf-8")
        git(fresh, "add", ".env")
        record = SecretFinder().read(fresh)
        self.assertEqual([(entry["path"], entry["where"]) for entry in record["findings"]], [(".env", "tracked")])
        self.assertEqual(record["missed"], {})

    def test_a_changed_submodule_is_not_counted_as_an_unread_file(self) -> None:
        (self.shop / "vendor").mkdir()  # a submodule not yet fetched is an empty folder
        head = git(self.shop, "rev-parse", "HEAD")
        git(self.shop, "update-index", "--add", "--cacheinfo", f"160000,{head},vendor")
        git(self.shop, "commit", "-q", "-m", "submodule")
        git(self.shop, "update-index", "--cacheinfo", f"160000,{'1' * 40},vendor")
        self.assertEqual(SecretFinder().read(self.shop)["missed"], {})

    def test_looking_writes_nothing_in_the_repository(self) -> None:
        (self.shop / "pay.py").write_text("KEY = 1\n", encoding="utf-8")
        before = {path: path.stat().st_mtime_ns for path in self.shop.rglob("*") if path.is_file()}
        self.found()
        self.assertEqual({path: path.stat().st_mtime_ns for path in self.shop.rglob("*") if path.is_file()}, before)


class Report(unittest.TestCase):
    def test_a_repository_not_looked_at_or_not_read_in_full_is_never_counted_as_clear(self) -> None:
        projects = [{"name": "old"}, {"name": "big", "secrets": {"findings": [], "missed": {"too-large": 2}}},
                    {"name": "fine", "secrets": {"findings": [], "missed": {}}}]
        report = secrets_report(projects)
        self.assertEqual((report["not_looked"], report["read_in_full"]), (1, 1))
        self.assertEqual(report["rows"][0]["unread"], "2 files over the size limit")

    def test_a_damaged_saved_record_reads_as_not_looked_at(self) -> None:
        saved = {"id": "a", "name": "a", "path": "a", "secrets": "nothing"}
        self.assertIsNone(shapes.snapshot({"projects": [saved]})["projects"][0]["secrets"])


class NoValueLeaves(RepositoryCase):
    def test_a_planted_value_is_nowhere_in_the_state_the_saved_files_or_the_log(self) -> None:
        planted = [PASSWORD, BODY[:20], *KEYS.values()]
        (self.shop / "all.py").write_text("".join(f"K{n} = '{key}'\n" for n, key in enumerate(KEYS.values())),
                                          encoding="utf-8")
        (self.shop / f"{KEYS['GitHub token']}.txt").write_text(KEYS["npm token"], encoding="utf-8")
        data = self.base / "data"
        data.mkdir()
        with self.assertLogs(level=logging.DEBUG) as logged:
            logging.getLogger().debug("start")
            hub = LiveHub(data)
            self.addCleanup(hub.close)
            state = hub.expect("/api/roots/add", {"path": str(self.base / "work")})
        self.assertGreater(state["secrets"]["total"], len(KEYS))
        saved = [path.read_bytes().decode("utf-8", errors="replace") for path in data.rglob("*") if path.is_file()]
        everything = "\n".join([json.dumps(state), *saved, *logged.output])
        for value in planted:
            # The message names no value: a failure here must not print one either.
            self.assertFalse(value in everything, f"a planted value of {len(value)} characters leaked")
        tracked = [alert for alert in state["alerts"] if "tracked by git" in alert["what"]]
        self.assertTrue(tracked)
        self.assertEqual({alert["tone"] for alert in tracked}, {"failure"})
        order = [("untracked" in alert["what"]) for alert in state["alerts"] if "secret" in alert["what"]
                 or "key" in alert["what"] or "token" in alert["what"] or "password" in alert["what"]]
        self.assertEqual(order, sorted(order), "a tracked secret is listed before an untracked one")


if __name__ == "__main__":
    unittest.main()
