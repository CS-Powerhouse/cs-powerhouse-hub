"""Runs the page's own tests (`tests/js/`) under Node, so the commit gate holds them too.

The page is plain JavaScript modules served as they are; Node runs their tests with a
small fake document and no browser. Node is a development tool only: a buyer's machine
needs none, so without it this test is skipped and says so.
"""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

PAGE_TESTS = sorted((Path(__file__).resolve().parent / "js").glob("*.test.mjs"))
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node is not installed, so the page's own tests were not run")
class PageScriptTests(unittest.TestCase):
    def test_the_page_tests_pass_under_node(self) -> None:
        result = subprocess.run([NODE, "--test", "--test-reporter=tap", *map(str, PAGE_TESTS)],  # noqa: S603 - fixed arguments
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=120, check=False)
        failures = [line for line in result.stdout.splitlines() if line.startswith("not ok")]
        self.assertEqual((result.returncode, failures), (0, []), result.stdout[-3000:] + result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
