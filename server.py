"""Start CS Powerhouse Hub on this machine and print the link that opens it.

    python server.py            serve on the default port
    python server.py --open     and open the page in the default browser
    python server.py --port 0   let the system pick a free port
"""

from __future__ import annotations

import logging
import os
import sys
import webbrowser
from pathlib import Path

from hub.http.server import DataFolderError, LaunchBuilder, PortError
from hub.identity import PRODUCT_NAME
from hub.settings import DATA_DIR_VARIABLE, SettingsError, SettingsReader


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = SettingsReader(os.environ, Path.home()).read(argv)
    except SettingsError as error:
        print(f"{PRODUCT_NAME}: {error}", file=sys.stderr)
        return 2
    try:
        launch = LaunchBuilder(settings).build()
    except PortError as error:
        print(f"{PRODUCT_NAME} {error}. If it is already running, use its console window and link; otherwise close the program "
              "using that port, or start with --port 0 to let the system pick one.",
              file=sys.stderr)
        return 1
    except DataFolderError as error:
        print(f"{PRODUCT_NAME} {error}. Make that folder writable, or set {DATA_DIR_VARIABLE} to another one.",
              file=sys.stderr)
        return 1
    LaunchBuilder.prepare(launch)
    print(f"{PRODUCT_NAME} is running. Open: {launch.url}", flush=True)
    if not settings.require_token:
        print("The API token is off (--no-token): any program on this machine can drive it.", flush=True)
    if settings.open_browser:
        webbrowser.open(launch.url)
    try:
        launch.server.serve_forever()
    except KeyboardInterrupt:
        pass  # Ctrl-C is how a person stops it from the console; services it started keep running
    finally:
        launch.server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
