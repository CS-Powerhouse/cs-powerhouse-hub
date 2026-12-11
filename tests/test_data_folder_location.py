"""Where the data folder is on each system: Windows' local app data, and on any other system the XDG data folder."""

from __future__ import annotations

import unittest
from pathlib import Path

from hub.identity import PRODUCT_NAME
from hub.settings import SettingsReader

HOME = Path("/home/someone")


class DataFolderLocationTests(unittest.TestCase):
    def test_on_linux_it_is_under_the_xdg_data_home_when_one_is_set(self) -> None:
        reader = SettingsReader({"XDG_DATA_HOME": "/srv/data"}, HOME, platform="linux")
        self.assertEqual(reader.data_dir(), Path("/srv/data") / PRODUCT_NAME)

    def test_on_linux_without_an_xdg_data_home_it_is_under_dot_local_share_not_a_windows_shaped_folder(self) -> None:
        reader = SettingsReader({}, HOME, platform="linux")
        self.assertEqual(reader.data_dir(), HOME / ".local" / "share" / PRODUCT_NAME)

    def test_on_windows_it_is_local_app_data(self) -> None:
        reader = SettingsReader({"LOCALAPPDATA": "C:/Users/someone/AppData/Local"}, HOME, platform="win32")
        self.assertEqual(reader.data_dir(), Path("C:/Users/someone/AppData/Local") / PRODUCT_NAME)

    def test_on_windows_without_local_app_data_it_is_still_under_the_homes_app_data(self) -> None:
        reader = SettingsReader({}, HOME, platform="win32")
        self.assertEqual(reader.data_dir(), HOME / "AppData" / "Local" / PRODUCT_NAME)

    def test_the_override_wins_on_every_system(self) -> None:
        reader = SettingsReader({"CSP_HUB_DATA_DIR": "/elsewhere"}, HOME, platform="linux")
        self.assertEqual(reader.data_dir(), Path("/elsewhere"))


if __name__ == "__main__":
    unittest.main()
