"""The design-system page shows every token the stylesheet defines, so it cannot quietly fall behind.

The page reads each value live from app.css; what it cannot discover is a token's name, so its list
is held to the stylesheet's `:root` here.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
_DEFINED = re.compile(r"^\s*(--[a-z0-9-]+)\s*:", re.MULTILINE)
_LISTED = re.compile(r"'(--[a-z0-9-]+)'")


class DesignSystemPageTests(unittest.TestCase):
    def test_every_token_in_the_stylesheet_is_on_the_page(self) -> None:
        defined = set(_DEFINED.findall((STATIC / "app.css").read_text(encoding="utf-8")))
        script = (STATIC / "design-system.js").read_text(encoding="utf-8")
        listed = set(_LISTED.findall(script.split("export const TOKENS", 1)[1].split("};", 1)[0]))
        self.assertTrue(defined)
        self.assertEqual(sorted(defined - listed), [], "tokens in app.css the design-system page leaves out")
        self.assertEqual(sorted(listed - defined), [], "tokens the page lists that app.css no longer defines")

    def test_the_page_runs_no_inline_script_or_style(self) -> None:
        # The Content-Security-Policy refuses both, so either would fail silently in the browser.
        page = (STATIC / "design-system.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"<script(?![^>]*\bsrc=)")
        self.assertNotRegex(page, r"<style|\sstyle=")


if __name__ == "__main__":
    unittest.main()
