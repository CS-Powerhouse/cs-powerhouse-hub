"""Declaring a repository's first service from the setup walkthrough, and the GitHub sign-in check beside it."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from hub.app import HubApp, OperationRefused, UnknownProject
from hub.data.store import Store
from hub.http.routes import ApiRoutes, BadRequest
from hub.scan.hygiene import HygieneDetector
from hub.scan.inventory import Inventory
from hub.services.declare import CommandLine, DeclareRefused, ManifestWriter, ServiceSuggester
from hub.services.github_cli import GitHubCli
from hub.services.manifest import LaunchManifest
from hub.state import StateBuilder
from tests.test_scan import FakeGit, make_repo
from tests.test_state_and_app import FakeLaunches, FakeProcesses, FakeSockets

if sys.platform == "win32":
    import _winapi


class RepositoryCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.root = Path(folder)
        self.repository = make_repo(self.root / "code" / "shop")


class ServiceSuggesterTests(RepositoryCase):
    def suggest(self) -> dict | None:
        suggestion = ServiceSuggester().suggest(self.repository)
        return suggestion.as_dict() if suggestion else None

    def test_a_package_main_is_suggested_as_node_not_npm(self) -> None:
        # Given a package.json naming its main file
        (self.repository / "package.json").write_text(json.dumps({"main": "src/start.js"}), encoding="utf-8")
        (self.repository / "src").mkdir()
        (self.repository / "src" / "start.js").write_text("", encoding="utf-8")
        # When it is suggested a command
        found = self.suggest()
        # Then it is node with that file, and the reason says package.json
        self.assertEqual((found or {}).get("executable"), "node")
        self.assertEqual((found or {}).get("args"), ["src/start.js"])
        self.assertIn("package.json", (found or {}).get("reason", ""))

    def test_a_main_that_leaves_the_repository_is_never_suggested(self) -> None:
        # Given a package.json whose main climbs out of the folder
        (self.repository / "package.json").write_text(json.dumps({"main": "../outside.js"}), encoding="utf-8")
        (self.root / "code" / "outside.js").write_text("", encoding="utf-8")
        # Then nothing is suggested
        self.assertIsNone(self.suggest())

    def test_a_python_entry_point_is_suggested_as_python(self) -> None:
        (self.repository / "app.py").write_text("", encoding="utf-8")
        self.assertEqual(self.suggest(), {"executable": "python", "args": ["app.py"], "reason": "it holds app.py"})

    def test_a_repository_with_no_entry_point_gets_no_guess(self) -> None:
        (self.repository / "README.md").write_text("", encoding="utf-8")
        self.assertIsNone(self.suggest())


class CommandLineTests(unittest.TestCase):
    def test_arguments_split_like_windows_and_lose_their_surrounding_quotes(self) -> None:
        self.assertEqual(CommandLine.split('server.js --name "My App" --port 3000'),
                         ("server.js", "--name", "My App", "--port", "3000"))

    def test_nothing_typed_is_no_arguments(self) -> None:
        self.assertEqual(CommandLine.split(""), ())

    def test_quotes_inside_an_argument_keep_it_whole_as_windows_does(self) -> None:
        self.assertEqual(CommandLine.split('serve.py --name="My App" --open'), ("serve.py", "--name=My App", "--open"))


class PreviewParityTests(unittest.TestCase):
    """The same line and the same file text are asserted by tests/js/setup.test.mjs: the page previews what is written."""

    def test_several_arguments_and_quotes_make_the_file_the_page_previews(self) -> None:
        entry = {"name": "web", "runtimeExecutable": "python", "runtimeArgs": list(CommandLine.split('manage.py runserver --name "my app" \'x y\'')), "port": 8000}
        self.assertEqual(ManifestWriter.format(entry), '{\n  "version": "0.0.1",\n  "configurations": [\n    { "name": "web", "runtimeExecutable": "python", "runtimeArgs": ["manage.py", "runserver", "--name", "my app", "\'x", "y\'"], "port": 8000 }\n  ]\n}\n')


class ManifestWriterTests(RepositoryCase):
    ENTRY = {"name": "web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": 3000}

    def test_it_writes_the_one_declaration_the_scan_then_reads_back(self) -> None:
        # Given a repository with no launch file
        # When the declaration is written
        path = ManifestWriter().write(self.repository, self.ENTRY)
        # Then the file holds exactly it, and the scan's own reader finds the service
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"version": "0.0.1", "configurations": [self.ENTRY]})
        found = LaunchManifest().declarations(self.repository)
        self.assertEqual([(each.name, each.executable, each.port) for each in found], [("web", "node", 3000)])

    def test_the_file_is_laid_out_exactly_as_the_setup_page_previews_it(self) -> None:
        # The same literal is asserted by the page's own test (tests/js/setup.test.mjs): a preview that
        # differed from the file would be a promise the button does not keep.
        self.assertEqual(
            ManifestWriter.format(self.ENTRY),
            '{\n  "version": "0.0.1",\n  "configurations": [\n'
            '    { "name": "web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": 3000 }\n  ]\n}\n')
        path = ManifestWriter().write(self.repository, self.ENTRY)
        self.assertEqual(path.read_text(encoding="utf-8"), ManifestWriter.format(self.ENTRY))

    def test_a_repository_that_already_has_a_launch_file_is_left_exactly_as_it_was(self) -> None:
        # Given a launch file a person wrote
        (self.repository / ".claude").mkdir()
        existing = self.repository / ".claude" / "launch.json"
        existing.write_text('{"configurations": []}', encoding="utf-8")
        # When a declaration is written
        with self.assertRaisesRegex(DeclareRefused, "already exists"):
            ManifestWriter().write(self.repository, self.ENTRY)
        # Then the file is untouched
        self.assertEqual(existing.read_text(encoding="utf-8"), '{"configurations": []}')

    @unittest.skipUnless(sys.platform == "win32", "junctions are a Windows link")
    def test_a_claude_folder_that_is_a_junction_to_elsewhere_is_refused_and_nothing_is_written_there(self) -> None:
        # Given a .claude that is a junction to a folder outside the repository
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        _winapi.CreateJunction(str(elsewhere), str(self.repository / ".claude"))
        # When a declaration is written, then it is refused and the other folder stays empty
        with self.assertRaisesRegex(DeclareRefused, "link to somewhere else"):
            ManifestWriter().write(self.repository, self.ENTRY)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_declaration_the_scan_would_ignore_is_refused_and_nothing_is_written(self) -> None:
        for entry in ({**self.ENTRY, "name": ""}, {**self.ENTRY, "runtimeExecutable": " "}, {**self.ENTRY, "port": 70000}):
            with self.subTest(entry=entry), self.assertRaises(DeclareRefused):
                ManifestWriter().write(self.repository, entry)
        self.assertFalse((self.repository / ".claude").exists())


class DeclareThroughTheAppTests(RepositoryCase):
    def setUp(self) -> None:
        super().setUp()
        store_folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, store_folder, True)
        self.store = Store(store_folder)
        launches = FakeLaunches()
        self.app = HubApp(self.store, launches,  # type: ignore[arg-type]
                          Inventory(FakeGit(), LaunchManifest(), HygieneDetector()),
                          StateBuilder(self.store, launches, FakeSockets({}), FakeProcesses({})))
        self.app.add_root(str(self.root / "code"))
        (self.repository / "server.js").write_text("", encoding="utf-8")

    def test_declaring_a_service_writes_the_file_and_the_next_state_lists_the_service(self) -> None:
        # Given a scanned repository with no services
        self.assertEqual(self.app.state()["services"], [])
        # When the person confirms a command
        state = self.app.declare_service("shop", "web", "node", "server.js", 3000)
        # Then the file exists and the state, rescanned, lists it
        self.assertTrue((self.repository / ".claude" / "launch.json").is_file())
        self.assertEqual([(each["name"], each["port"]) for each in state["services"]], [("web", 3000)])

    def test_the_suggestion_comes_with_whether_a_launch_file_exists(self) -> None:
        suggestion = self.app.suggest_service("shop")
        self.assertEqual(suggestion["suggestion"]["args"], ["server.js"])
        self.assertFalse(suggestion["has_manifest"])

    def test_a_repository_the_scan_did_not_find_cannot_be_written_to(self) -> None:
        # Given an id that is not a scanned repository (here, a path)
        with self.assertRaises(UnknownProject):
            self.app.declare_service(str(self.root), "web", "node", "", None)
        # Then nothing was written anywhere
        self.assertFalse((self.root / ".claude").exists())

    def test_a_refusal_reaches_the_page_as_its_reason(self) -> None:
        self.app.declare_service("shop", "web", "node", "server.js", 3000)
        with self.assertRaisesRegex(OperationRefused, "already exists"):
            self.app.declare_service("shop", "api", "node", "api.js", 3001)


class DeclareRouteTests(unittest.TestCase):
    def test_a_port_must_be_a_whole_number_in_range_or_left_out(self) -> None:
        self.assertIsNone(ApiRoutes._port(None))
        self.assertIsNone(ApiRoutes._port(""))
        self.assertEqual(ApiRoutes._port(3000), 3000)
        for bad in ("3000", 0, 65536, True, 3.5):
            with self.subTest(port=bad), self.assertRaises(BadRequest):
                ApiRoutes._port(bad)


class GitHubCliTests(unittest.TestCase):
    @staticmethod
    def runner(code: int):
        return lambda *_args, **_kwargs: SimpleNamespace(returncode=code, stdout="", stderr="")

    def test_a_missing_gh_says_so_and_where_to_get_it(self) -> None:
        status = GitHubCli(which=lambda _name: None).status()
        self.assertEqual((status.installed, status.signed_in), (False, False))
        self.assertIn("cli.github.com", status.detail)

    def test_an_installed_gh_that_is_signed_out_says_so_and_leaves_the_command_to_the_page(self) -> None:
        status = GitHubCli(which=lambda _name: "gh.exe", run=self.runner(1)).status()
        self.assertEqual((status.installed, status.signed_in), (True, False))
        self.assertIn("not signed in", status.detail)
        # The setup page shows `gh auth login` as its own command right below this line, so saying it here too repeats it
        self.assertNotIn("gh auth login", status.detail)

    def test_a_signed_in_gh_is_reported_signed_in(self) -> None:
        status = GitHubCli(which=lambda _name: "gh.exe", run=self.runner(0)).status()
        self.assertEqual((status.installed, status.signed_in), (True, True))

    def test_a_gh_that_cannot_be_run_is_not_reported_signed_in(self) -> None:
        def broken(*_args: object, **_kwargs: object) -> None:
            raise subprocess.TimeoutExpired("gh", 15)

        status = GitHubCli(which=lambda _name: "gh.exe", run=broken).status()
        self.assertEqual((status.installed, status.signed_in), (True, False))


if __name__ == "__main__":
    unittest.main()
