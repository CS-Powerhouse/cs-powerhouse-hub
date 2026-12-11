"""The version is one number everywhere a person or the package builder can read it."""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

from hub.identity import PRODUCT_NAME, VERSION

ROOT = Path(__file__).resolve().parents[1]


class VersionTest(unittest.TestCase):
    def test_pyproject_carries_the_same_version_as_the_app(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["version"], VERSION)

    def test_changelog_leads_with_this_version(self) -> None:
        headings = re.findall(r"^## (\d+\.\d+\.\d+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
        self.assertEqual(headings[0], VERSION)

    def test_version_flag_prints_it_and_exits(self) -> None:
        done = subprocess.run([sys.executable, str(ROOT / "server.py"), "--version"],  # noqa: S603
                              capture_output=True, text=True, timeout=30, check=False, cwd=ROOT)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, f"{PRODUCT_NAME} {VERSION}"))


if __name__ == "__main__":
    unittest.main()
