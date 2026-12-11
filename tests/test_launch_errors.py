"""What a person is told when the app cannot start: the port and the data folder are told apart."""

from __future__ import annotations

import contextlib
import io
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server
from hub.http.server import DataFolderError, LaunchBuilder, PortError
from hub.settings import DATA_DIR_VARIABLE, Settings


class StartFailureTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def unwritable_data_folder(self) -> Path:
        """A path that cannot be a folder: a file already sits where the folder should be."""
        blocker = self.folder / "not-a-folder"
        blocker.write_text("a file", encoding="utf-8")
        return blocker

    def run_main(self, data_dir: Path, *argv: str) -> tuple[int, str]:
        errors = io.StringIO()
        with mock.patch.dict(os.environ, {DATA_DIR_VARIABLE: str(data_dir)}), contextlib.redirect_stderr(errors):
            code = server.main(["--port", "0", *argv])
        return code, errors.getvalue()

    def test_an_unwritable_data_folder_is_reported_as_the_folder_not_as_the_port(self) -> None:
        # Given a data folder that cannot be created, when the app starts
        data_dir = self.unwritable_data_folder()
        code, message = self.run_main(data_dir)
        # Then it exits 1, names the folder and says it is the data folder, and does not blame the port
        self.assertEqual(code, 1)
        self.assertIn(str(data_dir), message)
        self.assertIn("data folder", message)
        self.assertNotIn("listen", message)

    def test_building_a_launch_with_an_unwritable_data_folder_raises_the_data_folder_error(self) -> None:
        data_dir = self.unwritable_data_folder()
        with self.assertRaises(DataFolderError) as caught:
            LaunchBuilder(Settings(data_dir, 0, True, False)).build()
        self.assertEqual(caught.exception.folder, data_dir)

    def test_a_port_that_is_taken_is_reported_as_the_port_and_names_it(self) -> None:
        # Given a port another program holds
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen()
            port = holder.getsockname()[1]
            # When the app is asked to listen on it
            code, message = self.run_main(self.folder / "data", "--port", str(port))
        # Then it says the port is the problem, and does not blame the data folder
        self.assertEqual(code, 1)
        self.assertIn(f"port {port}", message)
        self.assertNotIn("data folder", message)

    def test_building_a_launch_on_a_taken_port_raises_the_port_error(self) -> None:
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen()
            with self.assertRaises(PortError):
                LaunchBuilder(Settings(self.folder / "data", holder.getsockname()[1], True, False)).build()


if __name__ == "__main__":
    unittest.main()
