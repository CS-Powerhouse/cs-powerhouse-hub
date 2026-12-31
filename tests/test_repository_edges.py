"""What a repository's odd corners do to a scan: a copied binary file, a junction out, two services one name apart."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from live_hub import make_repository

from hub.checks.docs import DocumentFinder
from hub.exposed.finder import SecretFinder
from hub.scan.gitrun import GitCommand
from hub.services.manifest import LaunchManifest

if sys.platform == "win32":
    import _winapi

KEY = "gh" + "p_" + "q7Zr2LmX9bTw4VnK8sJd3HcF6gPy5RaE1uQo"


class CountingGit(GitCommand):
    """The real git, remembering what it was asked."""

    def __init__(self) -> None:
        super().__init__(30)
        self.asked: list[list[str]] = []

    def spawn(self, repository: Path, arguments: list[str]):  # noqa: ANN201
        self.asked.append(arguments)
        return super().spawn(repository, arguments)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)


class CopiedRepository(Case):
    def test_a_binary_file_with_only_a_new_timestamp_costs_no_git_process(self) -> None:
        # Given committed binary files, one of them with Windows line ends inside, as a copy of the folder has them
        shop = make_repository(self.base / "shop", {"README.md": "# shop\n"})
        for name, data in (("a.png", b"\x89PNG\r\n\x1a\n\0\0"), ("b.bin", b"\0" + os.urandom(20_000))):
            (shop / name).write_bytes(data)
        git = CountingGit()
        git.spawn(shop, ["-c", "core.autocrlf=false", "add", "-A"])
        git.spawn(shop, ["-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                         "commit", "-qm", "binaries"])
        for name in ("a.png", "b.bin"):
            os.utime(shop / name, (1, 1))
        git.asked.clear()
        # When it is read
        record = SecretFinder(git).read(shop)
        # Then git is not asked for their copies
        self.assertEqual([each for each in git.asked if each[0] == "cat-file"], [])
        self.assertEqual(record["missed"], {})


@unittest.skipUnless(sys.platform == "win32", "junctions are a Windows link")
class JunctionOut(Case):
    def setUp(self) -> None:
        super().setUp()
        self.shop = make_repository(self.base / "shop", {"README.md": "# shop\n"})
        self.elsewhere = self.base / "elsewhere"
        (self.elsewhere / "deeper").mkdir(parents=True)
        for name in ("notes.md", "deeper/more.md"):
            (self.elsewhere / name).write_text(f"token = '{KEY}'\n", encoding="utf-8")

    def test_the_documents_of_a_junction_are_not_read_as_the_repositorys(self) -> None:
        # Given a docs folder that is a junction, and one inside another docs folder
        _winapi.CreateJunction(str(self.elsewhere), str(self.shop / "docs"))
        self.assertEqual(sorted(DocumentFinder().doc_paths(self.shop)), ["README.md"])
        os.rmdir(self.shop / "docs")
        (self.shop / "docs").mkdir()
        _winapi.CreateJunction(str(self.elsewhere), str(self.shop / "docs" / "linked"))
        self.assertEqual(sorted(DocumentFinder().doc_paths(self.shop)), ["README.md"])

    def test_the_secret_finder_stays_inside_the_repository(self) -> None:
        # Given a junction in the repository leading to a key kept outside it
        _winapi.CreateJunction(str(self.elsewhere), str(self.shop / "linked"))
        self.assertEqual(SecretFinder().read(self.shop)["findings"], [])


class NamesOneCaseApart(Case):
    def test_two_configurations_named_alike_but_for_case_have_ids_of_their_own(self) -> None:
        configurations = ",".join(f'{{"name": "{name}", "runtimeExecutable": "node"}}'
                                  for name in ("Web", "web", "web~2"))
        (self.base / ".claude").mkdir()
        (self.base / ".claude" / "launch.json").write_text(f'{{"configurations": [{configurations}]}}', encoding="utf-8")
        services = [each.as_service("app", "app", str(self.base)) for each in LaunchManifest().declarations(self.base)]
        ids = [service["id"] for service in services]
        self.assertEqual(len({each.lower() for each in ids}), 3, ids)
        self.assertEqual((ids[0], [service["name"] for service in services]), ("app::web", ["Web", "web", "web~2"]))


if __name__ == "__main__":
    unittest.main()
