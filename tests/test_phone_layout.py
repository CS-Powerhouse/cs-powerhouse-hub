"""On a phone the masthead is compact, so content starts near the top of the first screen.

This holds the two things that make it so, the header's markup and the phone rules for it. It cannot
measure a screen; the heights are measured in a browser when the layout changes.
"""

from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
_PHONE_BLOCK = re.compile(r"@media \(max-width: 40rem\) \{\n(.*?)\n\}", re.DOTALL)


class _ClassesByElement(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.classes: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.classes.setdefault(tag, []).extend((dict(attrs).get("class") or "").split())


class PhoneLayoutTests(unittest.TestCase):
    def test_the_home_masthead_is_the_one_the_phone_rules_compact(self) -> None:
        page = _ClassesByElement()
        page.feed((STATIC / "index.html").read_text(encoding="utf-8"))
        self.assertIn("masthead-home", page.classes["header"])
        self.assertIn("about", page.classes["div"])

    def test_on_a_phone_the_description_is_left_out(self) -> None:
        phone = "\n".join(_PHONE_BLOCK.findall((STATIC / "app.css").read_text(encoding="utf-8")))
        self.assertIn(".masthead-home .about { display: none; }", phone)


if __name__ == "__main__":
    unittest.main()
