"""The settings one launch runs with, read once from the command line and the environment.

Everything a stranger's machine might differ on is here and nowhere else: where the
data folder is, which port the page is served on, whether the per-launch token is
asked for, and whether the design-system page is served. Nothing in it depends on any other app being installed.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hub.identity import PRODUCT_NAME, VERSION

#: The page's default port. Outside the ranges other local tools commonly default to
#: (3000, 5000, 8000, 8080), and changeable with `--port`.
DEFAULT_PORT = 8765

#: Overrides the data folder; a test points it at a temporary one.
DATA_DIR_VARIABLE = "CSP_HUB_DATA_DIR"

#: Turns the design-system page and its header entry off. Not prefixed with this app's name: the
#: same switch has the same name in every app, so one search finds it everywhere.
DESIGN_SYSTEM_PAGE_VARIABLE = "DESIGN_SYSTEM_PAGE"
_ON_WORDS = frozenset({"on", "true", "1", "yes"})
_OFF_WORDS = frozenset({"off", "false", "0", "no"})

#: The highest TCP port number; every port this app reads or accepts is checked against it.
HIGHEST_PORT = 65535


class SettingsError(ValueError):
    """A setting that cannot be used, with a reason to show."""


@dataclass(frozen=True)
class Settings:
    """One launch's settings. `port` 0 asks the system for a free port."""

    data_dir: Path
    port: int
    require_token: bool
    open_browser: bool
    design_system_page: bool = True

    def __post_init__(self) -> None:
        if not 0 <= self.port <= HIGHEST_PORT:
            raise SettingsError(f"port {self.port} is not between 0 and {HIGHEST_PORT}")


class SettingsReader:
    """Builds `Settings` from arguments and an environment, so a test can pass both."""

    def __init__(self, environ: Mapping[str, str], home: Path, platform: str = sys.platform) -> None:
        self._environ = environ
        self._home = home
        self._platform = platform

    def read(self, argv: Sequence[str]) -> Settings:
        args = self._parser().parse_args(list(argv))
        return Settings(
            data_dir=self.data_dir(),
            port=args.port,
            require_token=not args.no_token,
            open_browser=args.open,
            design_system_page=self.design_system_page(),
        )

    def data_dir(self) -> Path:
        """`CSP_HUB_DATA_DIR`, else the product's folder: local app data on Windows, the XDG data folder elsewhere."""
        override = self._environ.get(DATA_DIR_VARIABLE)
        if override:
            return Path(override)
        if self._platform != "win32":
            xdg = self._environ.get("XDG_DATA_HOME")
            return (Path(xdg) if xdg else self._home / ".local" / "share") / PRODUCT_NAME
        local = self._environ.get("LOCALAPPDATA")
        base = Path(local) if local else self._home / "AppData" / "Local"
        return base / PRODUCT_NAME

    def design_system_page(self) -> bool:
        """`DESIGN_SYSTEM_PAGE`: on when unset or blank; any word but on/off and its synonyms is refused."""
        raw = self._environ.get(DESIGN_SYSTEM_PAGE_VARIABLE)
        if raw is None or not raw.strip():
            return True
        word = raw.strip().lower()
        if word not in _ON_WORDS | _OFF_WORDS:
            raise SettingsError(f"{DESIGN_SYSTEM_PAGE_VARIABLE} must be on or off (or true/false, 1/0, yes/no), "
                                f"not {raw!r}")
        return word in _ON_WORDS

    @staticmethod
    def _parser() -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(prog="server.py", description=f"Run {PRODUCT_NAME} on this machine.")
        parser.add_argument("--version", action="version", version=f"{PRODUCT_NAME} {VERSION}",
                            help="print the version and exit")
        parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                            help=f"port to serve the page on (default {DEFAULT_PORT}; 0 picks a free one)")
        parser.add_argument("--no-token", action="store_true",
                            help="accept API calls without this launch's token (not recommended)")
        parser.add_argument("--open", action="store_true", help="open the page in the default browser")
        parser.add_argument("--no-open", dest="open", action="store_false",
                            help="do not open the page (the launcher passes --open first; the last of the two wins)")
        parser.set_defaults(open=False)
        return parser
