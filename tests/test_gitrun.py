"""Tests for gitrun.py -- a git that timed out gets one more try.

The failure these exist against: where the operating system takes seconds to
start a process while git's own work takes milliseconds, a 10 s limit is passed
by a slow launch alone, and a check that read one file reported the whole
check as unreadable.

The runner is a fake: what is under test is how often git is asked and what a
caller is told, not git itself, and a real timeout would wait on the clock.
"""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from hub.scan.gitrun import COULD_NOT_RUN, GitCommand, GitDidNotAnswer

TREE = Path("C:/some/repo")


class ScriptedRunner:
    """Plays one outcome per call: an exception to raise, or stdout to answer with."""

    def __init__(self, *outcomes: BaseException | str) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def __call__(self, command, **kwargs) -> subprocess.CompletedProcess:
        outcome = self._outcomes[self.calls]
        self.calls += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return subprocess.CompletedProcess(command, 0, outcome, "")


def timeout() -> subprocess.TimeoutExpired:
    return subprocess.TimeoutExpired("git", 10)


class GitCommandRetryTest(unittest.TestCase):

    def test_a_slow_launch_that_answers_on_the_second_try_is_an_answer(self):
        # given git times out once and then answers
        runner = ScriptedRunner(timeout(), "main\n")
        # when a caller asks for the answer
        answer = GitCommand(10, runner=runner).answer(TREE, ["rev-parse", "--abbrev-ref", "HEAD"])
        # then it gets the answer, not "git never answered"
        self.assertEqual(answer, "main")
        self.assertEqual(runner.calls, 2)

    def test_a_git_that_never_answers_is_asked_twice_and_no_more(self):
        # given git times out on every try
        runner = ScriptedRunner(timeout(), timeout(), "never reached")
        # when the command runs
        completed = GitCommand(10, runner=runner).spawn(TREE, ["show", "main:MISSION.md"])
        # then it is reported as never run, saying both tries timed out, and the wait stays bounded
        self.assertEqual(completed.returncode, COULD_NOT_RUN)
        self.assertEqual(completed.stderr, "timed out after 10s on each of 2 tries")
        self.assertEqual(runner.calls, 2)

    def test_a_caller_that_acts_on_the_answer_still_hears_it_never_came(self):
        # given git times out on both tries
        runner = ScriptedRunner(timeout(), timeout())
        # when a caller that must not mistake silence for "no" asks
        # then it is told git did not answer
        with self.assertRaises(GitDidNotAnswer):
            GitCommand(10, runner=runner).succeeds(TREE, ["merge-base", "--is-ancestor", "a", "b"])

    def test_a_command_that_opts_out_is_asked_once(self):
        # given a network fetch, whose timeout a retry would only double
        runner = ScriptedRunner(timeout(), "never reached")
        # when it times out
        completed = GitCommand(60, runner=runner, retry_after_timeout=False).spawn(TREE, ["fetch"])
        # then it is reported at once, without the retry wording
        self.assertEqual(completed.returncode, COULD_NOT_RUN)
        self.assertEqual(completed.stderr, "timed out after 60s")
        self.assertEqual(runner.calls, 1)

    def test_a_git_that_cannot_start_is_not_retried(self):
        # given git is missing, which no second try fixes
        runner = ScriptedRunner(FileNotFoundError("git not found"), "never reached")
        # when the command runs
        completed = GitCommand(10, runner=runner).spawn(TREE, ["status"])
        # then it is reported once, with the reason
        self.assertEqual(completed.returncode, COULD_NOT_RUN)
        self.assertEqual(completed.stderr, "git not found")
        self.assertEqual(runner.calls, 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
