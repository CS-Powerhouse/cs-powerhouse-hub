"""An install that cannot finish leaves no half of itself, and no Hub is replaced while one is running."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from live_hub import LiveHub

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "install"))

import install  # noqa: E402 - found through the line above


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.source = self.base / "source"
        self.source.mkdir()
        (self.source / "server.py").write_text("print('hub')\n", encoding="utf-8")
        self.data = self.base / "data"
        self.installer = install.Installer(self.source, self.base / "target", data_dir=self.data)

    def built_environment(self) -> mock._patch:
        """Stands in for the download of the requirements, which needs the network."""
        return mock.patch.object(install.Installer, "_make_environment",
                                 lambda _self, staging: (staging / install.ENVIRONMENT_FOLDER).mkdir())


class HalfAnInstall(Case):
    def failing(self, what: str) -> mock._patch:
        real = getattr(Path, what)

        def stand_in(path: Path, *args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            name = install.ENVIRONMENT_FOLDER if what == "rename" else install.INSTALL_MARKER
            if path.name == name and (what != "rename" or path.parent.name == install.STAGING_FOLDER):
                raise PermissionError("in use")
            return real(path, *args, **kwargs)

        return mock.patch.object(Path, what, stand_in)

    def test_a_first_install_that_cannot_finish_leaves_nothing_and_the_next_one_works(self) -> None:
        for step in ("rename", "write_text"):
            with self.subTest(step):
                with self.built_environment(), self.failing(step), mock.patch.object(install, "_RENAME_DELAYS", (0,)), \
                        self.assertRaises(install.InstallError):
                    self.installer.install()
                self.assertFalse(self.installer.installation.target.exists())
        with self.built_environment():
            self.installer.install()
        self.assertTrue(self.installer.installation.is_ours)

    def test_an_upgrade_that_cannot_finish_keeps_the_earlier_copy(self) -> None:
        with self.built_environment():
            self.installer.install()
        (self.source / "server.py").write_text("print('newer')\n", encoding="utf-8")
        for step in ("rename", "write_text"):
            with self.subTest(step):
                with self.built_environment(), self.failing(step), mock.patch.object(install, "_RENAME_DELAYS", (0,)), \
                        self.assertRaises(install.InstallError):
                    self.installer.install()
                self.assertEqual((self.installer.installation.program / "server.py").read_text(encoding="utf-8"),
                                 "print('hub')\n")
                self.assertTrue(self.installer.installation.environment.is_dir())

    def test_a_folder_held_for_a_moment_is_tried_again(self) -> None:
        real, refused = Path.rename, []

        def once(path: Path, to: Path) -> Path:
            if path.name == install.ENVIRONMENT_FOLDER and not refused:
                refused.append(path)
                raise PermissionError("scanning")
            return real(path, to)

        with self.built_environment(), mock.patch.object(Path, "rename", once), \
                mock.patch.object(install, "_RENAME_DELAYS", (0,)):
            self.installer.install()
        self.assertTrue(refused and self.installer.installation.environment.is_dir())


class TwoHubsOnOneDataFolder(Case):
    def test_the_installer_still_sees_the_one_left_running_after_the_other_is_closed(self) -> None:
        # Given two copies on one data folder, the later of which is closed again
        first = LiveHub(self.data)
        self.addCleanup(first.close)
        LiveHub(self.data).close()
        # And every file there can still be read, as a backup would read it
        self.assertTrue([path.read_bytes() for path in self.data.rglob("*") if path.is_file()])
        # Then the installer refuses, and once the first is closed too, installs
        with self.assertRaisesRegex(install.InstallError, "is running"):
            self.installer.install(with_environment=False)
        first.close()
        self.installer.install(with_environment=False)


if __name__ == "__main__":
    unittest.main()
