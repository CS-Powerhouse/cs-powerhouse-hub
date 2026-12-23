"""The double-click installer's PowerShell bootstrap: what it decides when Python, git or winget are missing.

The real commands are never run. Each test builds a folder of stand-in `.cmd` programs and makes it the
only place the bootstrap's PATH looks (beside System32 for `cmd`), so a Python or git on this machine
cannot be found by accident. A stand-in logs every call it receives, and the tests read that log.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

BOOTSTRAP = Path(__file__).resolve().parents[1] / "scripts" / "install" / "bootstrap.ps1"
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
SYSTEM32 = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
PYTHON_URL = "https://www.python.org/downloads/windows/"
GIT_URL = "https://git-scm.com/download/win"
TIMEOUT_SECONDS = 120


class Machine:
    """A throwaway machine: stand-in programs, the log of what called them, and one bootstrap run."""

    def __init__(self, root: Path) -> None:
        self.programs = root / "programs"
        self.programs.mkdir()
        self.log = root / "calls.log"
        self.log.write_text("", encoding="utf-8")

    def add(self, name: str, version_text: str = "", exit_code: int = 0) -> None:
        """A stand-in `name.cmd` on the PATH. It logs its call and prints `version_text` for --version."""
        self._write(self.programs, name, version_text, exit_code)

    def winget(self, exit_code: int = 0, installs: tuple[str, ...] = ()) -> None:
        """A stand-in winget. A successful install puts each program in `installs` on the PATH, as the real one would."""
        pending = self.programs.parent / "pending"
        pending.mkdir(exist_ok=True)
        for name in installs:
            self._write(pending, name, self.INSTALLED_VERSION[name], 0)
        lines = ["@echo off", f'echo winget %*>> "{self.log}"']
        if exit_code == 0:
            lines += ['echo %* | findstr /c:"install" >nul']
            lines += [f'if not errorlevel 1 copy /y "{pending}{os.sep}*.cmd" "{self.programs}" >nul']
        lines += [f"exit /b {exit_code}"]
        self._save(self.programs / "winget.cmd", lines)

    @staticmethod
    def _save(path: Path, lines: list[str]) -> None:
        crlf = chr(13) + chr(10)
        path.write_bytes((crlf.join(lines) + crlf).encode("ascii"))

    INSTALLED_VERSION = {"py": "Python 3.12.4", "git": "git version 2.50.0", "gh": "gh version 2.60.0"}

    def _write(self, folder: Path, name: str, version_text: str, exit_code: int) -> None:
        lines = ["@echo off", f'echo {name} %*>> "{self.log}"']
        if version_text:
            lines += ['echo %* | findstr /c:"--version" >nul', f"if not errorlevel 1 echo {version_text}"]
        lines += [f"exit /b {exit_code}"]
        self._save(folder / f"{name}.cmd", lines)

    def run(self, *arguments: str, answers: tuple[str, ...] = ()) -> subprocess.CompletedProcess[str]:
        environment = {**os.environ, "PATH": f"{self.programs};{SYSTEM32}", "CSPH_BOOTSTRAP_NO_PATH_REFRESH": "1",
                       "CSPH_BOOTSTRAP_NO_OPEN": "1"}
        return subprocess.run(  # noqa: S603 - the Windows PowerShell on this machine, our own script
            [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BOOTSTRAP), *arguments],
            input="".join(f"{answer}\r\n" for answer in answers), env=environment, capture_output=True, text=True,
            timeout=TIMEOUT_SECONDS, check=False)

    def calls(self) -> list[str]:
        return [line.strip() for line in self.log.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]

    def called(self, prefix: str) -> list[str]:
        return [call for call in self.calls() if call.startswith(prefix)]


@unittest.skipUnless(POWERSHELL.is_file(), "Windows PowerShell is not on this machine")
class BootstrapDecisions(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.machine = Machine(self.root)

    def present(self, *, python: str = "Python 3.12.4", git: bool = True, gh: bool = True) -> None:
        if python:
            self.machine.add("py", python)
        if git:
            self.machine.add("git", "git version 2.50.0")
        if gh:
            self.machine.add("gh", "gh version 2.60.0")

    def test_with_everything_present_it_asks_nothing_and_hands_straight_to_the_installer(self) -> None:
        # Given Python 3.12, git and gh are all installed, and no winget
        self.present()
        # When the bootstrap runs with an installer argument
        result = self.machine.run("--target", r"D:\Hub")
        # Then it asked nothing, installed nothing, and the installer got Python and the argument unchanged
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("[Y/n]", result.stdout)
        handoff = self.machine.called("py ")
        self.assertEqual(len(handoff), 2, handoff)  # the --version probe, then the install
        self.assertRegex(handoff[1], r"^py -3 .*install\.py --target D:\\Hub$")

    def test_uninstalling_asks_for_neither_git_nor_the_github_cli(self) -> None:
        # Given Python alone, on a machine whose git was removed after the install
        self.present(git=False, gh=False)
        self.machine.winget(installs=("git",))
        # When the documented uninstall command runs
        result = self.machine.run("--uninstall")
        # Then it went straight to the installer, asking and installing nothing
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.machine.called("winget"), [])
        self.assertRegex(self.machine.called("py ")[-1], r"install\.py --uninstall$")

    def test_a_missing_python_is_installed_with_winget_when_the_person_says_yes(self) -> None:
        # Given no Python, git present, and a winget that makes Python when asked
        self.present(python="", gh=True)
        self.machine.winget(installs=("py",))
        # When the person answers yes
        result = self.machine.run(answers=("y",))
        # Then winget was asked for exactly Python 3.12, and the installer then ran with it
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installs = self.machine.called("winget install")
        self.assertEqual(len(installs), 1, installs)
        self.assertIn("--id Python.Python.3.12 -e --source winget", installs[0])
        self.assertTrue(any("install.py" in call for call in self.machine.called("py ")))

    def test_a_python_that_is_too_old_counts_as_missing(self) -> None:
        # Given only Python 3.10
        self.present(python="Python 3.10.11")
        self.machine.winget(installs=("py",))
        # When the person says yes
        result = self.machine.run(answers=("y",))
        # Then it offered to install rather than handing the old one to the installer
        self.assertIn("Python 3.12 or later was not found", result.stdout)
        self.assertEqual(len(self.machine.called("winget install")), 1)

    def test_a_python_stand_in_that_only_opens_the_store_counts_as_missing(self) -> None:
        # Given a `python` that, like Windows' app-execution alias, prints a notice and exits 9009
        self.present(python="", gh=True)
        (self.machine.programs / "python.cmd").write_text(
            "@echo off\r\necho Python was not found; run without arguments to install from the Microsoft Store\r\nexit /b 9009\r\n",
            encoding="ascii")
        # When the bootstrap runs with no winget and no answer
        result = self.machine.run()
        # Then it is reported missing, with the download page
        self.assertEqual(result.returncode, 1)
        self.assertIn("Python 3.12 or later was not found", result.stdout)
        self.assertIn(PYTHON_URL, result.stdout)

    def test_declining_winget_stops_at_the_download_page_and_installs_nothing(self) -> None:
        # Given no Python and a winget that would install it
        self.present(python="")
        self.machine.winget(installs=("py",))
        # When the person answers no, and no to opening the page
        result = self.machine.run(answers=("n", "n"))
        # Then winget was never asked to install, the page is named, and the installer did not run
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.machine.called("winget install"), [])
        self.assertIn(PYTHON_URL, result.stdout)
        self.assertEqual(self.machine.called("py "), [])

    def test_without_winget_it_goes_straight_to_the_download_page(self) -> None:
        # Given git but neither Python nor winget
        self.present(python="")
        # When it runs
        result = self.machine.run(answers=("n",))
        # Then it says winget is missing, names the page, and never offered a winget install
        self.assertEqual(result.returncode, 1)
        self.assertIn("winget", result.stdout)
        self.assertIn(PYTHON_URL, result.stdout)
        self.assertNotIn("Install Python 3.12 or later now with winget?", result.stdout)

    def test_a_missing_git_is_installed_the_same_way(self) -> None:
        # Given Python but no git, and a winget that makes git
        self.present(git=False)
        self.machine.winget(installs=("git",))
        # When the person says yes
        result = self.machine.run(answers=("y",))
        # Then winget was asked for Git.Git, and the installer ran
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--id Git.Git -e --source winget", self.machine.called("winget install")[0])
        self.assertTrue(any("install.py" in call for call in self.machine.called("py ")))

    def test_a_winget_that_fails_falls_back_to_the_download_page(self) -> None:
        # Given git is missing and winget exits 1
        self.present(git=False)
        self.machine.winget(exit_code=1)
        # When the person says yes, then no to opening the page
        result = self.machine.run(answers=("y", "n"))
        # Then it says winget did not manage it, names the git page and does not run the installer
        self.assertEqual(result.returncode, 1)
        self.assertIn("winget could not install git", result.stdout)
        self.assertIn(GIT_URL, result.stdout)
        self.assertEqual([call for call in self.machine.called("py ") if "install.py" in call], [])

    def test_the_github_cli_is_offered_but_enter_declines_it_and_the_install_goes_on(self) -> None:
        # Given Python and git but no gh, and winget
        self.present(gh=False)
        self.machine.winget(installs=("gh",))
        # When the person just presses Enter at the offer
        result = self.machine.run(answers=("",))
        # Then gh was offered, not installed, and the installer still ran
        self.assertIn("It is optional", result.stdout)
        self.assertEqual(self.machine.called("winget install"), [])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any("install.py" in call for call in self.machine.called("py ")))

    def test_the_github_cli_is_installed_only_when_the_person_types_yes(self) -> None:
        # Given the same machine
        self.present(gh=False)
        self.machine.winget(installs=("gh",))
        # When the person answers y
        self.machine.run(answers=("y",))
        # Then gh's own package was asked for
        self.assertIn("--id GitHub.cli -e", self.machine.called("winget install")[0])

    def test_a_failed_github_cli_install_never_stops_the_install(self) -> None:
        # Given a winget that fails
        self.present(gh=False)
        self.machine.winget(exit_code=1)
        # When the person says yes to the optional gh
        result = self.machine.run(answers=("y",))
        # Then the installer still ran
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Carrying on without it", result.stdout)
        self.assertTrue(any("install.py" in call for call in self.machine.called("py ")))

    def test_unattended_yes_installs_what_is_required_and_leaves_the_optional_alone(self) -> None:
        # Given no Python and no gh, with winget, and the unattended switch
        self.present(python="", gh=False)
        self.machine.winget(installs=("py",))
        # When it runs with -Yes and no input at all
        result = self.machine.run("-Yes")
        # Then Python was installed and gh was not
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installs = self.machine.called("winget install")
        self.assertEqual(len(installs), 1)
        self.assertIn("Python.Python.3.12", installs[0])

    def test_no_input_at_all_installs_nothing(self) -> None:
        # Given no git and a winget, and a window that gives no answer (closed or piped out)
        self.present(git=False)
        self.machine.winget(installs=("git",))
        # When it runs with no answers
        result = self.machine.run()
        # Then nothing was installed and it stopped at the download page
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.machine.called("winget install"), [])


class BootstrapNeverOpensABrowserInATest(unittest.TestCase):
    """A test must never open a page in the browser of the person running it (12/07/2026: two tabs, twice)."""

    def test_the_only_start_process_is_inside_the_guarded_open_step(self) -> None:
        source = BOOTSTRAP.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(source.count("Start-Process"), 1)
        body = source.split("function Open-DownloadPage", 1)[1].split("\nfunction ", 1)[0]
        self.assertLess(body.index("CSPH_BOOTSTRAP_NO_OPEN"), body.index("Start-Process"))

    def test_a_yes_to_opening_the_download_page_opens_nothing_during_a_test(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        machine = Machine(root)
        machine.add("git", "git version 2.50.0")
        # Given no Python and no winget, and the person says yes to opening the download page
        result = machine.run(answers=("y",))
        # Then the script only says it would have, which is how this test knows no tab was opened
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"(Test run: would open {PYTHON_URL})", result.stdout)


if __name__ == "__main__":
    unittest.main()
