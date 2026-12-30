"""The fuzz harness itself: the same seed gives the same inputs, and a failure can be replayed from its message."""

from __future__ import annotations

import contextlib
import io
import os
import re
from unittest import mock

from tests.fuzz_case import FuzzCase


class ReplayingAFuzzRun(FuzzCase):
    def generated(self, **environment: str) -> list[int]:
        seen: list[int] = []
        with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(io.StringIO()):
            self.fuzz(5, lambda rng: rng.randrange(10**9), seen.append)
        return seen

    def test_a_seed_gives_the_same_inputs_every_time(self):
        self.assertEqual(self.generated(), self.generated(FUZZ_SEED="1"))
        self.assertNotEqual(self.generated(), self.generated(FUZZ_SEED="2"))

    def test_the_case_count_can_be_raised_and_one_case_run_alone(self):
        longer = self.generated(FUZZ_CASES="8")
        self.assertEqual((len(longer), longer[:5]), (8, self.generated()))
        self.assertEqual(self.generated(FUZZ_CASE="3"), [longer[3]])

    def test_a_random_seed_is_printed_first_and_replays_the_run(self):
        said = io.StringIO()
        first: list[int] = []
        with mock.patch.dict(os.environ, {"FUZZ_SEED": "random"}, clear=True), contextlib.redirect_stderr(said):
            self.fuzz(5, lambda rng: rng.randrange(10**9), first.append)
        seed = re.search(r"FUZZ_SEED=(\d+) FUZZ_CASES=5 ", said.getvalue()).group(1)
        self.assertEqual(self.generated(FUZZ_SEED=seed), first)

    def test_a_failure_names_the_input_and_the_command_that_replays_it(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(AssertionError) as failure:
            self.fuzz(5, lambda rng: "the input", lambda value: self.fail("broken"))
        message = str(failure.exception)
        self.assertIn("seed 1, case 0\ninput: 'the input'", message)
        self.assertIn("set FUZZ_SEED=1&& set FUZZ_CASE=0&& python -m unittest tests.test_fuzz_case.ReplayingAFuzzRun."
                      "test_a_failure_names_the_input_and_the_command_that_replays_it", message)
