"""Scan folders, launch manifests and the inventory: what is found, and what is left out."""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from hub.data.jsondocument import JsonDocument
from hub.scan.gitinfo import GitReader
from hub.scan.hygiene import HygieneDetector
from hub.scan.inventory import Inventory
from hub.scan.roots import RootRefused, ScanRoots
from hub.services.manifest import LaunchManifest, ServiceDeclaration


class FakeGit:
    """Answers like `GitReader.read` without starting git."""

    def read(self, path: Path) -> dict:
        return {"branch": "main", "dirty": 0, "ahead": 0, "behind": 0, "remote": None, "hash": "abc1234"}


def make_repo(path: Path) -> Path:
    (path / ".git").mkdir(parents=True)
    return path


class ScanRootsTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.roots = ScanRoots(JsonDocument(self.folder / "roots.json", {"roots": []}))

    def test_an_existing_folder_is_added_once(self) -> None:
        self.roots.add(str(self.folder))
        with self.assertRaises(RootRefused):
            self.roots.add(str(self.folder))
        self.assertEqual(self.roots.list(), [self.folder.resolve()])

    def test_two_adds_of_the_same_folder_at_once_save_it_once(self) -> None:
        """A double-pressed Add folder sends two requests together; the check and the save are one step."""
        outcomes: list[str] = []

        def add() -> None:
            try:
                self.roots.add(str(self.folder))
                outcomes.append("added")
            except RootRefused:
                outcomes.append("refused")

        for _ in range(20):
            (self.folder / "roots.json").unlink(missing_ok=True)
            outcomes.clear()
            threads = [threading.Thread(target=add) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(self.roots.list(), [self.folder.resolve()])
            self.assertEqual(outcomes.count("added"), 1)

    def test_a_roots_file_of_the_wrong_shape_reads_as_no_folders_and_can_be_replaced(self) -> None:
        for text in ('[]', 'null', '"x"', '{"roots": "abc"}', '{"roots": {"a": 1}}', '{"roots": [1, null]}',
                     r'{"roots": ["C:\\a\u0000b"]}'):
            with self.subTest(text=text):
                (self.folder / "roots.json").write_text(text, encoding="utf-8")
                self.assertEqual(self.roots.list(), [])
                self.roots.add(str(self.folder))
                self.assertEqual(self.roots.list(), [self.folder.resolve()])

    def test_a_folder_that_does_not_exist_is_refused_and_nothing_is_saved(self) -> None:
        with self.assertRaises(RootRefused):
            self.roots.add(str(self.folder / "missing"))
        self.assertEqual(self.roots.list(), [])

    def test_a_relative_path_is_refused(self) -> None:
        with self.assertRaises(RootRefused):
            self.roots.add("code")

    def test_removing_a_folder_that_is_not_scanned_is_refused(self) -> None:
        with self.assertRaises(RootRefused):
            self.roots.remove(str(self.folder))

    def test_a_removed_folder_is_no_longer_listed(self) -> None:
        self.roots.add(str(self.folder))
        self.roots.remove(str(self.folder))
        self.assertEqual(self.roots.list(), [])


class ManifestTests(unittest.TestCase):
    def test_a_configuration_without_a_program_is_not_a_service(self) -> None:
        self.assertIsNone(ServiceDeclaration.from_entry({"name": "web"}))
        self.assertIsNone(ServiceDeclaration.from_entry("web"))

    def test_a_declared_service_becomes_the_record_the_supervisor_takes(self) -> None:
        declaration = ServiceDeclaration.from_entry(
            {"name": "Web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": "8100"})
        assert declaration is not None
        record = declaration.as_service("app", "app", "C:/code/app")
        self.assertEqual((record["id"], record["port"], record["url"], record["args"]),
                         ("app::web", 8100, "http://127.0.0.1:8100", ["server.js"]))

    def test_a_port_out_of_range_is_dropped_not_trusted(self) -> None:
        declaration = ServiceDeclaration.from_entry({"name": "x", "runtimeExecutable": "x", "port": 70000})
        self.assertIsNone(declaration.port if declaration else "missing")

    def test_an_unreadable_manifest_declares_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            (Path(name) / ".claude").mkdir()
            (Path(name) / ".claude" / "launch.json").write_text("{not json", encoding="utf-8")
            self.assertEqual(LaunchManifest().declarations(Path(name)), [])


class InventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.inventory = Inventory(FakeGit(), LaunchManifest(), HygieneDetector())  # type: ignore[arg-type]

    def names(self) -> list[str]:
        return [project["name"] for project in self.inventory.scan([self.root])["projects"]]

    def test_repositories_one_and_two_levels_down_are_found(self) -> None:
        make_repo(self.root / "app")
        make_repo(self.root / "clients" / "site")
        self.assertEqual(self.names(), ["app", "site"])

    def test_a_repository_three_levels_down_is_not_walked_to(self) -> None:
        make_repo(self.root / "a" / "b" / "deep")
        self.assertEqual(self.names(), [])

    def test_dependency_folders_and_hidden_folders_are_skipped(self) -> None:
        make_repo(self.root / "node_modules" / "pkg")
        make_repo(self.root / ".cache" / "thing")
        self.assertEqual(self.names(), [])

    def test_a_linked_worktree_is_not_listed_as_a_second_project(self) -> None:
        make_repo(self.root / "app")
        worktree = self.root / "app-feature"
        worktree.mkdir()
        (worktree / ".git").write_text("gitdir: C:/code/app/.git/worktrees/app-feature\n", encoding="utf-8")
        self.assertEqual(self.names(), ["app"])

    def test_two_repositories_with_one_name_get_different_ids(self) -> None:
        make_repo(self.root / "one" / "site")
        make_repo(self.root / "two" / "site")
        ids = [project["id"] for project in self.inventory.scan([self.root])["projects"]]
        self.assertEqual(len(set(ids)), 2)

    def ids_by_path(self, roots: list[Path], previous: dict | None = None) -> dict[str, str]:
        snapshot = self.inventory.scan(roots) if previous is None else self.inventory.scan(roots, previous)
        return {project["path"]: project["id"] for project in snapshot["projects"]}

    def test_ids_do_not_depend_on_the_order_the_folders_are_listed(self) -> None:
        # given two repositories with one name, under two scan folders
        make_repo(self.root / "one" / "site")
        make_repo(self.root / "two" / "site")
        # when the same folders are scanned in either order
        forward = self.ids_by_path([self.root / "one", self.root / "two"])
        backward = self.ids_by_path([self.root / "two", self.root / "one"])
        # then each repository has the id it had
        self.assertEqual(forward, backward)

    def test_a_repository_keeps_its_id_when_a_same_named_one_is_added(self) -> None:
        # given a scan that gave two same-named repositories their ids
        make_repo(self.root / "one" / "site")
        make_repo(self.root / "two" / "site")
        roots = [self.root / "one", self.root / "two"]
        first = self.inventory.scan(roots)
        before = {project["path"]: project["id"] for project in first["projects"]}
        # when a third, which would sort first, appears and the folders are scanned again
        make_repo(self.root / "zero" / "site")
        after = self.ids_by_path([self.root / "zero", *roots], previous=first)
        # then the first two keep theirs, and the new one takes an id of its own
        self.assertEqual({path: after[path] for path in before}, before)
        self.assertEqual(len(set(after.values())), 3)

    def test_declared_services_are_read_with_the_project(self) -> None:
        repo = make_repo(self.root / "app")
        (repo / ".claude").mkdir()
        (repo / ".claude" / "launch.json").write_text(json.dumps(
            {"configurations": [{"name": "api", "runtimeExecutable": "python", "port": 8100}]}), encoding="utf-8")
        project = self.inventory.scan([self.root])["projects"][0]
        self.assertEqual([service["id"] for service in project["services"]], ["app::api"])


class InventoryWithRealGitTests(unittest.TestCase):
    def test_a_real_repository_reports_its_branch(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            repo = Path(name) / "real"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "trunk", str(repo)], check=True)  # noqa: S603, S607
            snapshot = Inventory(GitReader(), LaunchManifest(), HygieneDetector()).scan([Path(name)])
            self.assertEqual(snapshot["projects"][0]["git"]["branch"], "trunk")


if __name__ == "__main__":
    unittest.main()
