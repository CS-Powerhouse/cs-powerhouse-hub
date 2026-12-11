"""One switch, `DESIGN_SYSTEM_PAGE`, serves the design-system page and its header entry, or neither.

The pages are read from the real `static/` folder and parsed, so a test sees the links a browser
would follow rather than a substring of the markup.
"""

from __future__ import annotations

import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from hub.http.design_system import DesignSystemPage
from hub.http.routes import StaticFiles
from hub.http.server import LaunchBuilder
from hub.settings import Settings, SettingsError, SettingsReader

STATIC = Path(__file__).resolve().parent.parent / "static"
HOME = Path("C:/Users/someone")


class _Links(HTMLParser):
    """Every anchor's `href` and text, and every element id, in one page."""

    def __init__(self) -> None:
        super().__init__()
        self.links: dict[str, str] = {}
        self.ids: set[str] = set()
        self._open: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(str(values["id"]))
        if tag == "a" and values.get("href"):
            self._open = str(values["href"])
            self.links[self._open] = ""

    def handle_data(self, data: str) -> None:
        if self._open is not None:
            self.links[self._open] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._open = None


def _parse(body: bytes) -> _Links:
    page = _Links()
    page.feed(body.decode("utf-8"))
    return page


def _served(files: StaticFiles, path: str) -> _Links:
    found = files.find(path)
    assert found is not None, f"{path} was not served"
    return _parse(files.read(found))


class TheSwitchIsReadFromTheEnvironment(unittest.TestCase):
    def test_an_unset_or_blank_switch_leaves_the_page_on(self) -> None:
        for environ in ({}, {"DESIGN_SYSTEM_PAGE": ""}, {"DESIGN_SYSTEM_PAGE": "  "}):
            with self.subTest(environ=environ):
                # given an environment that does not set the switch, when the settings are read
                settings = SettingsReader(environ, HOME).read([])
                # then the page is on
                self.assertTrue(settings.design_system_page)

    def test_each_accepted_word_turns_it_on_or_off_in_any_case(self) -> None:
        for word, expected in (("on", True), ("TRUE", True), ("1", True), ("Yes", True),
                               ("off", False), ("False", False), ("0", False), ("NO", False)):
            with self.subTest(word=word):
                # given the switch set to the word, when the settings are read
                settings = SettingsReader({"DESIGN_SYSTEM_PAGE": word}, HOME).read([])
                # then it reads as that word means
                self.assertIs(settings.design_system_page, expected)

    def test_any_other_word_is_refused_at_startup_naming_the_variable(self) -> None:
        # given a word that is neither on nor off
        reader = SettingsReader({"DESIGN_SYSTEM_PAGE": "maybe"}, HOME)
        # when the settings are read, then the launch is refused with the variable named
        with self.assertRaisesRegex(SettingsError, "DESIGN_SYSTEM_PAGE"):
            reader.read([])


class WhileOnThePageIsServedAndInTheHeader(unittest.TestCase):
    def setUp(self) -> None:
        self.files = StaticFiles(STATIC, DesignSystemPage(enabled=True))

    def test_the_main_page_links_the_design_system_page(self) -> None:
        # given the switch on, when the main page is served
        page = _served(self.files, "/")
        # then its header has a "Design system" entry pointing at the page
        self.assertEqual(page.links.get("/design-system"), "Design system")

    def test_the_design_system_page_is_served(self) -> None:
        # given the switch on, when the page is asked for, then it is the design-system page
        self.assertEqual(self.files.find("/design-system"), (STATIC / "design-system.html").resolve())


class WhileOffThePageAndItsEntryAreGone(unittest.TestCase):
    def setUp(self) -> None:
        self.files = StaticFiles(STATIC, DesignSystemPage(enabled=False))

    def test_the_design_system_page_is_not_served_at_any_address(self) -> None:
        # given the switch off, when the page or its files are asked for, then nothing is found
        for path in ("/design-system", "/static/design-system.html", "/static/design-system.js"):
            with self.subTest(path=path):
                self.assertIsNone(self.files.find(path))

    def test_the_main_page_drops_the_entry_and_keeps_everything_else(self) -> None:
        # given the switch off, when the main page is served
        on = _served(StaticFiles(STATIC, DesignSystemPage(enabled=True)), "/")
        off = _served(self.files, "/")
        # then the entry is gone, and every other link and element is still there
        self.assertNotIn("/design-system", off.links)
        self.assertEqual(off.links, {href: text for href, text in on.links.items() if href != "/design-system"})
        self.assertEqual(off.ids, on.ids)

    def test_the_rest_of_the_page_is_still_served(self) -> None:
        # given the switch off, when the stylesheet is asked for, then it is served unchanged
        found = self.files.find("/static/app.css")
        assert found is not None
        self.assertEqual(self.files.read(found), found.read_bytes())


class ALaunchHonorsTheSwitch(unittest.TestCase):
    def _status(self, design_system_page: bool, path: str) -> int:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        launch = LaunchBuilder(Settings(Path(folder.name), 0, False, False, design_system_page)).build()
        self.addCleanup(launch.server.server_close)
        threading.Thread(target=launch.server.serve_forever, daemon=True).start()
        self.addCleanup(launch.server.shutdown)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{launch.port}{path}", timeout=5) as answer:
                return int(answer.status)
        except urllib.error.HTTPError as error:
            return error.code

    def test_a_launch_with_the_switch_off_answers_404_for_the_page(self) -> None:
        # given a launch with the switch off, when the page is asked for over HTTP, then it is not found
        self.assertEqual(self._status(False, "/design-system"), 404)

    def test_a_launch_with_the_switch_on_serves_the_page(self) -> None:
        # given a launch with the switch on, when the page is asked for over HTTP, then it is served
        self.assertEqual(self._status(True, "/design-system"), 200)


if __name__ == "__main__":
    unittest.main()
