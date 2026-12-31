r"""Install CS Powerhouse Hub for the current Windows user, from the folder this package was unpacked into.

    python scripts\install\install.py                    install under %LOCALAPPDATA%\Programs
    python scripts\install\install.py --target D:\Hub    install somewhere else
    python scripts\install\install.py --uninstall        remove the program (the data folder stays)

`Install CS Powerhouse Hub.cmd` runs `bootstrap.ps1` first, which makes sure Python and git are there and
then runs this. Running this from another version's package moves to that version, newer or older: it
replaces the program and its environment and keeps the data folder.

It builds the program and its private Python environment (installing `requirements.txt` into it) in a
temporary folder beside the install, and replaces the installed copy only when that succeeded, so an
install that fails leaves the previous one working. Then it makes sure the data folder exists and can be
written, writes `CS Powerhouse Hub.cmd` (the file that starts it) and a Start menu shortcut to it, starts
the app and lets it open its page. It needs Python 3.12 or later, git, and a connection to the internet. It
refuses to run while the Hub is running, and it never changes what is inside the data folder.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE))

from hub.datalock import DataFolderLock  # noqa: E402 - standard library only
from hub.identity import PRODUCT_NAME  # noqa: E402 - the name lives in one file; found through the line above
from hub.process import winjob  # noqa: E402 - needs only the standard library, so it runs before anything is installed
from hub.settings import DATA_DIR_VARIABLE, SettingsReader  # noqa: E402
from first_start import FirstStart, StartResult  # noqa: E402 - beside this file, found through sys.path[0]
from removal import FolderRemoval  # noqa: E402
from shortcut import ShortcutError, StartMenuShortcut  # noqa: E402

MINIMUM_PYTHON = (3, 12)
#: Folders that are never copied: a checkout's own history and what Python writes beside code.
NOT_COPIED = (".git", "__pycache__", ".ruff_cache", ".venv", "venv")
PROGRAM_FOLDER = "app"
ENVIRONMENT_FOLDER = "venv"
#: Written into the target by an install; nothing is replaced or removed from a folder without it,
#: so `--target D:\Work` can never delete a `D:\Work\app` this installer did not make.
INSTALL_MARKER = "installed-here.txt"
#: Where a new install is built before it replaces the old one; deleted whatever happens.
STAGING_FOLDER = ".installing"
#: Where to get git, named in the message when it is missing.
GIT_DOWNLOAD = "https://git-scm.com/download/win"
_LOOPBACK_TIMEOUT_SECONDS = 1.0
#: Waits between tries at a launch record another program holds; an antivirus scan or a backup lets go within these.
_RECORD_RETRY_DELAYS = (0.05, 0.15, 0.4, 1.0)
#: Waits between tries at moving a folder into place: an antivirus scan of new files lets go within these.
_RENAME_DELAYS = (0.2, 0.5, 1.0, 2.0)
#: The longest the download of the requirements may take before the install gives up and says so.
_DOWNLOAD_TIMEOUT_SECONDS = 900
#: Named when the download fails: the places `requirements.txt` is fetched from (the app's one dependency
#: comes from GitHub with git, and pip fetches its build tool from the Python package index).
DOWNLOAD_HINT = ("This step downloads from github.com and pypi.org. Check the internet connection and any "
                 "proxy or firewall, then run the installer again; nothing was changed.")


class InstallError(Exception):
    """An install that cannot go on, with what to do about it."""


class Installation:
    """Where one install lives, and the files that make it up."""

    def __init__(self, target: Path) -> None:
        self.target = target

    @property
    def program(self) -> Path:
        return self.target / PROGRAM_FOLDER

    @property
    def environment(self) -> Path:
        return self.target / ENVIRONMENT_FOLDER

    @property
    def launcher(self) -> Path:
        return self.target / f"{PRODUCT_NAME}.cmd"

    @property
    def python(self) -> Path:
        return self.environment / "Scripts" / "python.exe"

    @property
    def marker(self) -> Path:
        return self.target / INSTALL_MARKER

    @property
    def version(self) -> str | None:
        """The version of the program installed here, or None when there is none or it names none."""
        try:
            project = tomllib.loads((self.program / "pyproject.toml").read_text(encoding="utf-8"))["project"]
            return str(project["version"])
        except (OSError, ValueError, KeyError):
            return None

    @property
    def is_ours(self) -> bool:
        """Whether this folder holds an install this installer made."""
        return self.marker.is_file()

    def foreign_folders(self) -> list[Path]:
        """The program and environment folders already here that this installer did not make."""
        if self.is_ours:
            return []
        return [path for path in (self.program, self.environment) if path.exists()]


class Installer:
    """Puts the program from `source` into `target`, optionally with its own Python environment."""

    def __init__(self, source: Path, target: Path, python: str = sys.executable,
                 data_dir: Path | None = None, shortcut: StartMenuShortcut | None = None) -> None:
        self._source = source
        self._installation = Installation(target)
        self._python = python
        #: Where a running Hub records itself and keeps what it learns; the folder the Hub reads, so the two agree.
        self._data_dir = data_dir or SettingsReader(os.environ, Path.home()).data_dir()
        self._shortcut = shortcut
        self.notes: list[str] = []

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def installation(self) -> Installation:
        return self._installation

    def install(self, with_environment: bool = True) -> Installation:
        """Builds the program and its requirements' environment aside, swaps them in, writes the launcher.

        `with_environment=False` leaves the requirements to the interpreter that runs the launcher:
        what the release's own checks use, so they need no network.

        Failure contract: an `InstallError` that says what to do, with the previous install, if any,
        exactly as it was; a first install that fails leaves no folder behind."""
        self._require_python()
        self._require_hub_stopped()
        self._prepare_data_folder()
        if with_environment:
            self._require_git()
        foreign = self._installation.foreign_folders()
        if foreign:
            raise InstallError(f"{', '.join(map(str, foreign))} already exists and was not made by this installer; "
                               "choose another --target")
        target = self._installation.target
        existed = target.exists()
        staging = target / STAGING_FOLDER
        try:
            shutil.rmtree(staging, ignore_errors=True)  # left by an install that was killed part way
            staging.mkdir(parents=True)
            self._copy_program(staging / PROGRAM_FOLDER)
            if with_environment:
                self._make_environment(staging)
            self._swap_in(staging)
        except OSError as error:
            raise InstallError(f"could not install into {target}: {error}") from error
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            if not existed and target.is_dir() and not any(target.iterdir()):
                target.rmdir()
        self._write_launcher(with_environment)
        self._write_shortcut()
        return self._installation

    def uninstall(self) -> None:
        """Removes the program, its environment and the launcher; the person's data is elsewhere."""
        if not self._installation.is_ours:
            raise InstallError(f"{self._installation.target} holds no install made by this installer; nothing was removed")
        self._require_hub_stopped()
        for path in (self._installation.program, self._installation.environment):
            if path.is_dir():
                FolderRemoval().remove(path)
        target = self._installation.target
        # What an upgrade killed part way leaves beside the program: the retired copies and the build folder.
        for leftover in (*(target / f"{name}.old" for name in (PROGRAM_FOLDER, ENVIRONMENT_FOLDER)), target / STAGING_FOLDER):
            shutil.rmtree(leftover, ignore_errors=True)
        self._installation.launcher.unlink(missing_ok=True)
        self._installation.marker.unlink(missing_ok=True)
        if self._shortcut:
            self._shortcut.remove()
        if target.is_dir() and not any(target.iterdir()):
            target.rmdir()

    def _require_python(self) -> None:
        if sys.version_info[:2] < MINIMUM_PYTHON:
            raise InstallError(f"Python {MINIMUM_PYTHON[0]}.{MINIMUM_PYTHON[1]} or later is required; "
                               f"this is {sys.version_info[0]}.{sys.version_info[1]}")

    def _prepare_data_folder(self) -> None:
        """The initial configuration: the folder the app keeps its state in exists and can be written.

        Checked now, so a folder the person cannot write to is reported by the installer, with the variable
        that moves it, instead of by the app's first start. What is already inside is never touched."""
        probe = self._data_dir / ".install-write-check"
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as error:
            raise InstallError(f"the data folder {self._data_dir} cannot be written ({error}). "
                               f"Make it writable, or set {DATA_DIR_VARIABLE} to another folder, and run this again") from error

    def _write_shortcut(self) -> None:
        """The Start menu entry. Its failure is a note, not a failed install: the launcher file still works."""
        if not self._shortcut:
            return
        try:
            self._shortcut.write(self._installation.launcher, self._installation.target)
        except (ShortcutError, OSError, subprocess.SubprocessError) as error:
            self.notes.append(f"No Start menu shortcut was made ({error}). Start it with {self._installation.launcher}")

    def _require_git(self) -> None:
        """Refuses before anything is copied when a requirement is fetched with git and git is not installed."""
        requirements = self._source / "requirements.txt"
        wanted = requirements.is_file() and "git+" in requirements.read_text(encoding="utf-8")
        if wanted and shutil.which("git") is None:
            raise InstallError(f"git is not installed, and {PRODUCT_NAME} needs it to fetch one of its parts. "
                               f"Install git from {GIT_DOWNLOAD}, open a new window, and run this again")

    def _launch_record_text(self) -> str | None:
        """The Hub's launch record, or None when there is none. A record that stays unreadable raises an
        `InstallError`: not being able to look is not the same as the Hub being stopped."""
        record = self._data_dir / "launch.json"
        for delay in (*_RECORD_RETRY_DELAYS, None):
            try:
                return record.read_text(encoding="utf-8-sig")
            except (FileNotFoundError, NotADirectoryError):
                return None
            except OSError as error:
                if delay is None:
                    raise InstallError(f"could not tell whether {PRODUCT_NAME} is running: {record} cannot be "
                                       f"read ({error}). Close {PRODUCT_NAME} and anything else holding that "
                                       "file, then run this again") from error
                time.sleep(delay)
            except ValueError:
                return None  # not text, so not a record the Hub wrote

    def _require_hub_stopped(self) -> None:
        """Refuses while the Hub is running: its program and environment files are in use and cannot be replaced.

        Running means a copy holds its place on the data folder, or (an earlier version holds none) the pid
        the launch record names is alive and its port accepts a connection; a record left by a Hub that was
        closed, or whose pid another program has since taken, does not count. Also refuses when the record
        exists but cannot be read."""
        if DataFolderLock.held(self._data_dir):
            raise InstallError(f"{PRODUCT_NAME} is running. Stop it first: close each of its console windows or "
                               "press Ctrl-C there, or end the 'python' process in Task Manager, then run this again")
        text = self._launch_record_text()
        if text is None:
            return
        try:
            record = json.loads(text)
            pid, port = int(record["pid"]), int(record["port"])
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return
        if not (0 < pid < 2**32 and 0 < port < 2**16):
            return  # no such process or port can exist, so this record names no running app
        if winjob.alive(pid) and self._accepts(port):
            raise InstallError(f"{PRODUCT_NAME} is running (process {pid}, port {port}). Stop it first: close "
                               "its console window or press Ctrl-C there, or end the 'python' process in "
                               "Task Manager, then run this again")

    @staticmethod
    def _accepts(port: int) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=_LOOPBACK_TIMEOUT_SECONDS):
                return True
        except OSError:
            return False

    def _copy_program(self, program: Path) -> None:
        shutil.copytree(self._source, program, ignore=shutil.ignore_patterns(*NOT_COPIED, STAGING_FOLDER))

    def _make_environment(self, staging: Path) -> None:
        """Makes the environment and installs the requirements into it, inside `staging`.

        A virtual environment's `python.exe` finds its libraries through `pyvenv.cfg` beside it, not
        through its own path, so one built here still runs after it is moved into place."""
        environment = staging / ENVIRONMENT_FOLDER
        self._run([self._python, "-m", "venv", str(environment)])
        self._run([str(environment / "Scripts" / "python.exe"), "-m", "pip", "install", "--disable-pip-version-check",
                   "-r", str(staging / PROGRAM_FOLDER / "requirements.txt")], hint=DOWNLOAD_HINT)

    def _swap_in(self, staging: Path) -> None:
        """Moves each built folder into place, the old one aside first, and marks the folder as installed.

        If any step fails, what this run placed is taken away again and the old folders are put back."""
        retired: list[tuple[Path, Path]] = []
        placed: list[Path] = []
        try:
            for name in (PROGRAM_FOLDER, ENVIRONMENT_FOLDER):
                built, live = staging / name, self._installation.target / name
                if not built.exists():
                    continue
                if live.exists():
                    old = live.with_name(f"{name}.old")
                    shutil.rmtree(old, ignore_errors=True)
                    self._move(live, old)
                    retired.append((live, old))
                    self._move(built, live)
                else:
                    self._move(built, live)
                    placed.append(live)
            self._installation.marker.write_text(f"{PRODUCT_NAME} is installed in this folder.\n", encoding="utf-8")
        except OSError as error:
            for live in placed:  # nothing stood here before this run
                shutil.rmtree(live, ignore_errors=True)
            stuck = self._put_back(retired)
            if stuck:
                raise OSError(f"{error}; and the earlier copy could not be put back, so it is still in "
                              f"{', '.join(str(old) for old in stuck)}: rename it back to restore it") from error
            raise
        for _live, old in retired:
            shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _move(source: Path, destination: Path) -> None:
        for delay in (*_RENAME_DELAYS, None):
            try:
                source.rename(destination)
                return
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)

    @staticmethod
    def _put_back(retired: list[tuple[Path, Path]]) -> list[Path]:
        """Restores each retired folder, trying every one even when one fails; answers the copies still set aside."""
        stuck: list[Path] = []
        for live, old in reversed(retired):
            shutil.rmtree(live, ignore_errors=True)
            try:
                old.rename(live)
            except OSError:
                stuck.append(old)
        return stuck

    def _write_launcher(self, with_environment: bool) -> None:
        python = r'"%~dp0venv\Scripts\python.exe"' if with_environment else f'"{self._python}"'
        script = r'"%~dp0app\server.py"'
        # `pause` only on failure: a window opened by double-click would otherwise close before its error can be read.
        self._installation.launcher.write_text(
            f"@echo off\r\n{python} {script} --open %*\r\nif errorlevel 1 pause\r\n", encoding="ascii",
            newline="")  # text mode would turn each \n into \r\n again, leaving \r\r\n

    @staticmethod
    def _run(command: list[str], hint: str = "") -> None:
        """Runs one build step; a failure or a stall is an `InstallError` that ends with `hint`, when there is one."""
        step = " ".join(command[:4])
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False,  # noqa: S603 - fixed arguments
                                    timeout=_DOWNLOAD_TIMEOUT_SECONDS,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as error:
            raise InstallError(f"{step} did not finish in {_DOWNLOAD_TIMEOUT_SECONDS // 60} minutes. {hint}".strip()) from error
        if result.returncode != 0:
            raise InstallError(f"{step} failed:\n{(result.stderr or result.stdout).strip()[-800:]}\n{hint}".rstrip())


def default_target() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs" / PRODUCT_NAME


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="install.py", description=f"Install {PRODUCT_NAME}.")
    parser.add_argument("--target", type=Path, default=default_target(), help="folder to install into")
    parser.add_argument("--uninstall", action="store_true", help="remove the program instead")
    parser.add_argument("--no-start", action="store_true", help="install without starting the app afterward")
    parser.add_argument("--no-browser", action="store_true", help="start the app but do not open its page")
    parser.add_argument("--start-menu-dir", type=Path, default=None,
                        help="put the shortcut in this folder instead of the current user's Start menu")
    parser.add_argument("--use-this-python", action="store_true",
                        help="skip the private environment and run on this Python (for the release's own checks)")
    return parser.parse_args(argv)


def _change(before: str, version: str) -> str:
    """What an install over an earlier one did, from the two version numbers."""
    if version == before:
        return f"{version} reinstalled"
    if _release_order(version) < _release_order(before):
        return f"went back from {before} to {version}"
    return f"upgraded from {before} to {version}"


def _release_order(version: str) -> tuple[int, ...]:
    """The numbers in a version, in order: `0.1.10` comes after `0.1.9`, and `0.1.2.post1` after `0.1.2`."""
    return tuple(int(number) for number in re.findall(r"\d+", version))


def _say_installed(installer: Installer, before: str | None) -> None:
    installation = installer.installation
    version = installation.version or "unknown version"
    if before:
        print(f"{PRODUCT_NAME} {_change(before, version)}. Your data folder, {installer.data_dir}, was kept.")
    else:
        print(f"{PRODUCT_NAME} {version} installed in {installation.target}. Its data folder is {installer.data_dir}.")
    print(f"Start menu: search for {PRODUCT_NAME}. Or double-click: {installation.launcher}")
    for note in installer.notes:
        print(f"Note: {note}")


def _start(installer: Installer, open_browser: bool) -> None:
    print(f"Starting {PRODUCT_NAME}...")
    try:
        result: StartResult = FirstStart(installer.installation.launcher, installer.data_dir).run(
            [] if open_browser else ["--no-open"])
    except OSError as error:  # the install is finished and works; only the first start could not be made
        result = StartResult(False, None, str(error))
    if result.started:
        print(f"{result.message}. Its page opens in your browser; keep its console window open.")
    else:
        print(f"Installed, but {PRODUCT_NAME} was not seen starting: {result.message}")


def main(argv: list[str]) -> int:
    args = _parse(argv)
    shortcuts = StartMenuShortcut(args.start_menu_dir, PRODUCT_NAME) if args.start_menu_dir \
        else StartMenuShortcut.for_current_user(PRODUCT_NAME)
    installer = Installer(SOURCE, args.target, shortcut=shortcuts)
    try:
        if args.uninstall:
            installer.uninstall()
            print(f"{PRODUCT_NAME} removed from {args.target}. Its data folder was left alone.")
            return 0
        before = installer.installation.version if installer.installation.is_ours else None
        installer.install(with_environment=not args.use_this_python)
        _say_installed(installer, before)
        if not args.no_start:
            _start(installer, open_browser=not args.no_browser)
    except (InstallError, OSError) as error:
        print(f"{PRODUCT_NAME} install failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
