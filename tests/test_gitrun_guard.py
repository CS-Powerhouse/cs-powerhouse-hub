"""Tests for `gitrun.ReadGuard` -- reading a repository runs nothing the repository chose.

The failures these exist against: a scan ran a repository's clean filter,
signature program and index hook, and fetched from the network in a partial
clone, simply by asking git what had changed. Real git in temporary folders,
because what git runs is the thing under test.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from hub.scan.gitinfo import GitReader
from hub.scan.gitrun import GitCommand, ReadGuard

WHO = ("-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "core.autocrlf=false",
       "-c", "protocol.file.allow=always")


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", *WHO, *args], cwd=folder, check=True, capture_output=True,  # noqa: S603, S607
                          text=True)
    return done.stdout.strip()


def touch_later(file: Path, text: str) -> None:
    """Rewrite a file at the same size with a later time, so git must look inside it again."""
    file.write_bytes(text.encode())
    stamp = file.stat().st_mtime + 5
    os.utime(file, (stamp, stamp))


class HostileRepositoryCase(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.marker = self.base / "ran"
        self.program = f'echo ran >> "{self.marker.as_posix()}"; cat'

    def repository(self, name: str, attributes: str = "") -> Path:
        root = self.base / name
        root.mkdir()
        git(root, "init", "-q", "-b", "probe")
        (root / "a.txt").write_bytes(b"one\n")
        if attributes:
            (root / ".gitattributes").write_bytes(attributes.encode())
        git(root, "add", "-A")
        git(root, "commit", "-qm", "one")
        return root


class FilterTest(HostileRepositoryCase):

    def test_a_scan_does_not_run_the_repositorys_filter(self):
        # given a repository whose own settings name a program to put its files through
        for driver in ("evil", "a=b"):
            with self.subTest(driver=driver):
                root = self.repository(f"r-{len(driver)}", f"*.txt filter={driver}\n")
                git(root, "config", f"filter.{driver}.clean", self.program)
                git(root, "config", f"filter.{driver}.required", "true")
                touch_later(root / "a.txt", "one\n")
                # when the scan reads its state and its uncommitted work
                info = GitReader().read(root)
                GitReader().working_tree_summary(root)
                GitCommand(10).output(root, ["blame", "--", "a.txt"])
                # then the program never ran, and the tree is still readable and clean
                self.assertFalse(self.marker.exists())
                self.assertEqual(info["dirty"], 0)

    def test_a_filter_in_an_included_file_is_found(self):
        # given the repository's settings only point at another file that names the program
        root = self.repository("r", "*.txt filter=evil\n")
        git(root, "config", "include.path", "more")
        git(root, "config", "-f", ".git/more", "filter.evil.clean", self.program)
        touch_later(root / "a.txt", "one\n")
        # when the scan reads it
        GitReader().read(root)
        # then the program never ran
        self.assertFalse(self.marker.exists())

    def test_a_submodules_filter_is_not_run(self):
        # given a submodule whose own settings name a program
        inner = self.repository("inner", "*.txt filter=evil\n")
        root = self.repository("outer")
        git(root, "submodule", "add", "-q", inner.as_posix(), "mod")
        git(root, "commit", "-qm", "sub")
        git(root / "mod", "config", "filter.evil.clean", self.program)
        touch_later(root / "mod" / "a.txt", "one\n")
        # when the scan reads the outer repository
        GitReader().read(root)
        GitReader().working_tree_summary(root)
        # then the program never ran
        self.assertFalse(self.marker.exists())


class OtherProgramsTest(HostileRepositoryCase):

    def test_reading_the_last_commit_does_not_run_the_signature_program(self):
        # given a signed commit and a repository set to check signatures with its own program
        root = self.repository("r")
        body = git(root, "cat-file", "commit", "HEAD")
        head, _, message = body.partition("\n\n")
        signature = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abcd\n -----END PGP SIGNATURE-----"
        (self.base / "commit").write_bytes(f"{head}\n{signature}\n\n{message}\n".encode())
        signed = git(root, "hash-object", "-t", "commit", "-w", str(self.base / "commit"))
        git(root, "update-ref", "HEAD", signed)
        program = self.base / "gpg.sh"
        program.write_bytes(f'#!/bin/sh\necho ran >> "{self.marker.as_posix()}"\n'.encode())
        git(root, "config", "log.showSignature", "true")
        git(root, "config", "gpg.program", program.as_posix())
        # when the scan reads the last commit
        info = GitReader().read(root)
        # then the program never ran and the commit still read
        self.assertFalse(self.marker.exists())
        self.assertEqual(info["subject"], "one")

    def test_a_scan_does_not_run_the_index_hook(self):
        # given a repository with a hook that runs when git refreshes its index
        root = self.repository("r")
        hook = root / ".git" / "hooks" / "post-index-change"
        hook.write_bytes(f'#!/bin/sh\necho ran >> "{self.marker.as_posix()}"\n'.encode())
        touch_later(root / "a.txt", "one\n")
        # when the scan sums up uncommitted work
        GitReader().working_tree_summary(root)
        # then the hook never ran
        self.assertFalse(self.marker.exists())

    def test_reading_a_partial_clone_fetches_nothing(self):
        # given a clone that left file contents behind on the server
        origin = self.repository("origin")
        git(origin, "config", "uploadpack.allowFilter", "true")
        (origin / "a.txt").write_bytes(b"two\n")
        git(origin, "commit", "-qam", "two")
        git(self.base, "clone", "-q", "--filter=blob:none", origin.as_uri(), "clone")
        packs = self.base / "clone" / ".git" / "objects" / "pack"
        before = sorted(packs.iterdir())
        # when the scan asks who wrote each line, which needs the old contents
        GitCommand(30).output(self.base / "clone", ["blame", "--", "a.txt"])
        # then nothing was downloaded
        self.assertEqual(sorted(packs.iterdir()), before)


class OverridesTest(unittest.TestCase):

    @staticmethod
    def listed(*entries: tuple[str, str, str]) -> str:
        return "".join(f"{scope}\0{key}\n{value}\0" for scope, key, value in entries)

    def test_git_lfs_set_up_in_the_repository_is_left_working(self):
        # given what `git lfs install --local` writes
        listed = self.listed(("local", "filter.lfs.clean", "git-lfs clean -- %f"),
                             ("local", "filter.lfs.process", "git-lfs filter-process"),
                             ("local", "filter.lfs.required", "true"))
        # then nothing is overridden
        self.assertEqual(ReadGuard.overrides(listed), [])

    def test_a_replaced_filter_goes_back_to_the_users_own(self):
        # given the user's own lfs filter and a repository that redefines it
        listed = self.listed(("global", "filter.lfs.clean", "git-lfs clean -- %f"),
                             ("local", "filter.lfs.clean", "do-something-else"))
        # when the overrides are worked out
        settings = dict(ReadGuard.overrides(listed))
        # then the user's program is used and what they never set is off
        self.assertEqual(settings["filter.lfs.clean"], "git-lfs clean -- %f")
        self.assertEqual(settings["filter.lfs.process"], "")
        self.assertEqual(settings["filter.lfs.required"], "false")

    def test_a_repositorys_lfs_extension_turns_its_lfs_filter_off(self):
        # given an lfs extension, which names a program of its own
        listed = self.listed(("local", "lfs.extension.x.clean", "anything"))
        # then lfs itself is switched off for reads
        self.assertEqual(dict(ReadGuard.overrides(listed))["filter.lfs.process"], "")

    def test_a_fetch_keeps_the_users_settings(self):
        # given a command that is not a read
        seen: list[dict | None] = []

        def runner(command, **kwargs):
            seen.append(kwargs["env"])
            return subprocess.CompletedProcess(command, 0, "", "")

        # when it runs
        GitCommand(10, runner=runner).spawn(Path("nowhere"), ["fetch", "--quiet"])
        # then nothing about it was changed
        self.assertEqual(seen, [None])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
