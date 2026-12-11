"""Tests for turning a service declaration into a command.

Two of these guard behaviour that is not obvious from reading the code: a
`cwd` is untrusted input from a file, and the environment defaults exist
because capturing a service's output was once enough to kill it.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub.process.launcher import (  # noqa: E402
    AGENT_ENVIRONMENT, LaunchError, Launcher, agent_markers_present)


class WorkingDirectory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "backend").mkdir()
        self.addCleanup(self.temp.cleanup)

    def test_no_cwd_runs_at_the_project_root(self):
        self.assertEqual(Launcher.working_directory({"path": str(self.root)}), str(self.root))

    def test_a_subdirectory_is_honoured(self):
        """where-am-i-app keeps its server under backend/, and running
        `uvicorn src.main:app` from the root fails with ModuleNotFoundError."""
        result = Launcher.working_directory({"path": str(self.root), "cwd": "backend"})
        self.assertEqual(Path(result), self.root / "backend")

    def test_a_cwd_escaping_the_project_is_ignored(self):
        """A manifest is a file read off disk. It must not be able to point
        the launcher at an unrelated directory."""
        for escape in ("..", "../..", r"..\..", "backend/../..", "C:/Windows"):
            result = Launcher.working_directory({"path": str(self.root), "cwd": escape})
            self.assertEqual(result, str(self.root), f"escaped via {escape!r}")

    def test_a_missing_path_is_returned_unchanged(self):
        self.assertIsNone(Launcher.working_directory({"path": None, "cwd": "backend"}))


class Command(unittest.TestCase):
    def setUp(self):
        self.launcher = Launcher(logs=None)
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)

    def test_a_service_without_an_executable_is_refused(self):
        with self.assertRaises(LaunchError):
            self.launcher.command({"path": str(self.root), "executable": ""})

    def test_arguments_follow_the_executable(self):
        command = self.launcher.command(
            {"path": str(self.root), "executable": "python", "args": ["-m", "http.server"]})
        self.assertEqual(command, ["python", "-m", "http.server"])

    def test_a_projects_own_interpreter_is_preferred_over_path(self):
        """`venv/Scripts/python.exe` must mean *this* project's virtualenv.

        Falling through to whatever `python` is on PATH runs the app against
        the wrong dependencies and looks like the app's own fault.
        """
        venv = self.root / "venv" / "Scripts"
        venv.mkdir(parents=True)
        (venv / "python.exe").write_text("", encoding="utf-8")
        command = self.launcher.command(
            {"path": str(self.root), "executable": "venv/Scripts/python.exe", "args": ["main.py"]})
        self.assertEqual(Path(command[0]), venv / "python.exe")

    def test_an_executable_not_in_the_project_is_left_for_path(self):
        command = self.launcher.command({"path": str(self.root), "executable": "php", "args": ["-S"]})
        self.assertEqual(command[0], "php")

    def test_a_batch_file_is_run_through_a_shell(self):
        """CreateProcess cannot execute a .bat directly."""
        command = self.launcher.command({"path": str(self.root), "executable": "run.bat", "args": []})
        self.assertEqual(command[:2], ["cmd", "/c"])

    def test_a_powershell_script_gets_its_own_runner(self):
        command = self.launcher.command({"path": str(self.root), "executable": "run.ps1"})
        self.assertEqual(command[0], "powershell")
        self.assertIn("-File", command)

    def test_a_script_keeps_its_declared_arguments(self):
        """The script tier never declares any, which is why losing them went
        unnoticed -- but a launch manifest may name a `.bat` with
        `runtimeArgs`, and dropping them silently started the service in
        whatever its no-argument default happened to be."""
        for executable, expected_head in (("run.bat", ["cmd", "/c"]),
                                          ("run.ps1", ["powershell"])):
            command = self.launcher.command({
                "path": str(self.root), "executable": executable,
                "args": ["--port", "8040"]})
            self.assertEqual(command[:len(expected_head)], expected_head, executable)
            self.assertEqual(command[-2:], ["--port", "8040"], executable)


class Environment(unittest.TestCase):
    def test_python_children_default_to_utf8_and_unbuffered(self):
        """Capturing output must not change whether a service runs.

        A Python child writing to a redirected stream defaults to the ANSI
        codepage, so the first print containing a non-ASCII character raises
        UnicodeEncodeError and kills the process -- which is exactly what
        happened to auth-service-v1's mail catcher.
        """
        # The defaults are for a parent that sets neither; a shell that does
        # (an agent's sets PYTHONIOENCODING=utf-8:surrogateescape) rightly wins,
        # so the test starts from a parent without them.
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTHONIOENCODING", None)
            os.environ.pop("PYTHONUNBUFFERED", None)
            env = Launcher._environment({})
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONUNBUFFERED"], "1")

    def test_a_service_can_override_the_defaults(self):
        env = Launcher._environment({"env": {"PYTHONIOENCODING": "latin-1", "EXTRA": "1"}})
        self.assertEqual(env["PYTHONIOENCODING"], "latin-1")
        self.assertEqual(env["EXTRA"], "1")


class AgentEnvironment(unittest.TestCase):
    """A service the hub starts is not being run by an agent.

    The hub inherits the environment of whoever started it and hands it to
    every service it launches. Astro 7 reads those markers, detaches
    `astro dev` into a background process with a thirty-second budget, and the
    child exits immediately -- so a correct manifest reports as crashed while
    the site serves perfectly. Measured on 2026-09-11: same manifest, same
    command, same machine, and the only difference was the environment three
    processes up.
    """

    AGENTY = {"CLAUDECODE": "1", "AI_AGENT": "claude-code",
              "CLAUDE_CODE_SESSION_ID": "abc", "CLAUDE_AGENT_SDK_VERSION": "9",
              "PATH": "C:/Windows", "TERM_PROGRAM": "vscode"}

    def environment(self, service=None, environ=None):
        with mock.patch.dict(os.environ, environ or self.AGENTY, clear=True):
            return Launcher._environment(service or {})

    def test_the_markers_do_not_reach_the_child(self):
        env = self.environment()
        for name in ("CLAUDECODE", "AI_AGENT", "CLAUDE_CODE_SESSION_ID"):
            self.assertNotIn(name, env)

    def test_a_whole_tool_namespace_goes_not_just_the_names_we_listed(self):
        """This machine carries two dozen `CLAUDE_CODE_*` variables and the
        set changes between releases, so listing them would go stale."""
        self.assertNotIn("CLAUDE_AGENT_SDK_VERSION", self.environment())

    def test_an_unrelated_variable_is_untouched(self):
        self.assertEqual(self.environment()["PATH"], "C:/Windows")

    def test_the_terminal_is_not_an_agent(self):
        """TERM_PROGRAM names the terminal, not an agent. A service reading it
        to decide about color is entitled to the answer."""
        self.assertEqual(self.environment()["TERM_PROGRAM"], "vscode")

    def test_a_manifest_that_wants_one_back_wins(self):
        """Everything else here is a default a service may override, and this
        is no different -- `env.update` runs last on purpose."""
        env = self.environment({"env": {"CLAUDECODE": "1"}})
        self.assertEqual(env["CLAUDECODE"], "1")

    def test_a_clean_environment_is_left_alone(self):
        env = self.environment(environ={"PATH": "C:/Windows", "HOME": "C:/Users/ab"})
        self.assertEqual(env["PATH"], "C:/Windows")
        self.assertEqual(env["HOME"], "C:/Users/ab")

    def test_case_does_not_let_a_marker_through(self):
        """Asserted against a plain dict, not through `os.environ`.

        Windows normalises environment names to upper case, so a lowercase
        key set via `os.environ` comes back upper and the lookup would match
        with or without the folding -- a test routed that way passes with the
        guard removed. Mutation testing caught exactly that on 2026-09-12.
        `agent_markers_present` takes any mapping, and that is where the
        folding has to hold: a survey of some other process's environment has
        no such normalisation behind it.
        """
        self.assertEqual(agent_markers_present({"claudecode": "1"}), ["claudecode"])
        self.assertEqual(agent_markers_present({"Claude_Code_Session_Id": "x"}),
                         ["Claude_Code_Session_Id"])

    def test_the_hub_reports_what_it_is_itself_carrying(self):
        """Stripping fixes the services and says nothing about the hub. A hub
        started under an agent is worth naming, because the stripping only
        covers the tools known to detect these."""
        found = agent_markers_present(self.AGENTY)
        self.assertEqual(found, ["AI_AGENT", "CLAUDECODE",
                                 "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_SESSION_ID"])

    def test_a_clean_hub_reports_nothing(self):
        self.assertEqual(agent_markers_present({"PATH": "C:/Windows"}), [])

    def test_the_marker_list_is_not_empty(self):
        """A guard that silently became a no-op would look exactly like one
        that is working, because a clean environment is the expected case."""
        self.assertIn("CLAUDECODE", AGENT_ENVIRONMENT)


if __name__ == "__main__":
    unittest.main()
