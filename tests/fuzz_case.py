"""Seeded random inputs for the fuzz tests: the same inputs on every run, and a failure that says how to replay it.

Three modes, chosen by environment variables:

* default: a fixed seed and a fixed number of cases, so the same code always gives the same result;
* explore: `FUZZ_SEED=random` draws a new seed and prints it first; `FUZZ_CASES=<n>` sets the cases per test;
* replay: `FUZZ_SEED=<number>` with the same `FUZZ_CASES` repeats a run; `FUZZ_CASE=<i>` runs one case of it.

A case's generator comes from a hash of the seed, the test's name and the case number, so it does not depend on
which other tests run, in what order, or how the test was named on the command line. An input that finds a bug is
written out as its own test (`test_hostile_input.py`): a seed stops reproducing it once a generator changes.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import os
import random
import secrets
import sys
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

SEED_VARIABLE, CASES_VARIABLE, CASE_VARIABLE = "FUZZ_SEED", "FUZZ_CASES", "FUZZ_CASE"
DEFAULT_SEED, RANDOM_SEED = "1", "random"
#: What `time.time()` answers while a case is checked, so no result depends on the day it runs.
FROZEN_TIME = 1_700_000_100.0

_ODD_TEXT = ("", " ", "0", "-1", "nan", "true", "null", "..", "../..", "C:\\", "\\\\host\\share", "CON", "a b",
             "é漢字\U0001f600", "\u202e", "\ud800", "\x00", "\r\n", "%s", "{}", "http://[", "9" * 40,
             "9" * 5000, "x" * 20_000, "::", "app::web")
_ODD_NUMBERS = (0, 1, -1, 80, 8100, 65535, 65536, 2**31, 2**32, 2**32 + 4, 2**63, 2**70, -(2**70),
                0.5, -0.0, 1e308, float("inf"), float("-inf"), float("nan"))


def junk(rng: random.Random, depth: int = 0) -> Any:
    """One value of any JSON kind, leaning to the ones that break readers."""
    kind = rng.randrange(8 if depth < 3 else 6)
    if kind == 0:
        return rng.choice((None, True, False))
    if kind in (1, 2):
        return rng.choice(_ODD_NUMBERS)
    if kind in (3, 4, 5):
        return rng.choice(_ODD_TEXT)
    if kind == 6:
        return [junk(rng, depth + 1) for _ in range(rng.randrange(4))]
    return {rng.choice(_ODD_TEXT): junk(rng, depth + 1) for _ in range(rng.randrange(4))}


def mutate(rng: random.Random, document: Any, changes: int = 3) -> Any:
    """A copy of a well-formed document with up to `changes` places replaced, removed or added."""
    result = copy.deepcopy(document)
    for _ in range(rng.randrange(1, changes + 1)):
        places = list(_places(result))
        if not places or rng.random() < 0.03:
            return junk(rng)
        holder, key = rng.choice(places)
        action = rng.randrange(6)
        if action == 0:
            del holder[key]
        elif action == 1 and isinstance(holder, list):
            holder.append(copy.deepcopy(holder[key]))
        else:
            holder[key] = junk(rng)
    return result


def _places(value: Any) -> Any:
    """Every (container, key) inside `value`."""
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in list(items):
        yield value, key
        yield from _places(item)


def damage(rng: random.Random, data: bytes) -> bytes:
    """A file's bytes cut short, flipped, padded, repeated or replaced."""
    action = rng.randrange(7)
    at = rng.randrange(len(data) + 1)
    if action == 0:
        return data[:at]
    if action == 1 and data:
        return data[:at] + bytes([rng.randrange(256)]) + data[at + 1:]
    if action == 2:
        return data[:at] + bytes(rng.randrange(256) for _ in range(rng.randrange(1, 9))) + data[at:]
    if action == 3:
        return data[:at] + rng.choice((b"[", b'{"a":', b"<a>")) * rng.choice((3, 200, 60_000)) + data[at:]
    if action == 4:
        return data + data[at:]
    if action == 5:
        return data.decode("utf-8", "replace").encode(rng.choice(("utf-16", "utf-8-sig", "cp1252")), "replace")
    return data


@functools.cache
def _drawn_seed() -> str:
    """One new seed for the whole process, so every test of a random run replays with the same number."""
    return str(secrets.randbits(32))


class FuzzCase(unittest.TestCase):
    def fuzz(self, runs: int, make: Callable[[random.Random], Any], check: Callable[[Any], None]) -> None:
        """Runs `check` on `runs` generated inputs; a failure names the input and the command that repeats it."""
        only = os.environ.get(CASE_VARIABLE)
        total = int(os.environ.get(CASES_VARIABLE) or runs)
        seed = self.seed()
        if SEED_VARIABLE in os.environ or CASES_VARIABLE in os.environ:  # said before the run: a hang replays too
            print(f"fuzz: {SEED_VARIABLE}={seed} {CASES_VARIABLE}={total} {self.id()}", file=sys.stderr, flush=True)
        with mock.patch("time.time", return_value=FROZEN_TIME):
            for number in [int(only)] if only else range(total):
                value = make(self.generator(seed, number))
                try:
                    check(value)
                except Exception as error:  # noqa: BLE001 - every failure is re-raised with what reproduces it
                    raise AssertionError(
                        f"{type(error).__name__}: {error}\nseed {seed}, case {number}\ninput: {ascii(value)[:2000]}"
                        f"\nreplay (Windows cmd): {self.replay_command(seed, number)}") from error

    @staticmethod
    def seed() -> str:
        chosen = os.environ.get(SEED_VARIABLE) or DEFAULT_SEED
        return _drawn_seed() if chosen == RANDOM_SEED else str(int(chosen))

    def generator(self, seed: str, number: int) -> random.Random:
        name = ".".join(self.id().split(".")[-2:])  # class and method: the same however the module was imported
        digest = hashlib.sha256(f"{seed}:{name}:{number}".encode()).digest()
        return random.Random(int.from_bytes(digest[:8], "big"))  # noqa: S311 - test input, replayable on purpose

    def replay_command(self, seed: str, number: int) -> str:
        settings = {SEED_VARIABLE: seed, CASES_VARIABLE: os.environ.get(CASES_VARIABLE), CASE_VARIABLE: number}
        sets = "".join(f"set {key}={value}&& " for key, value in settings.items() if value is not None)
        return f"{sets}python -m unittest tests.{self.id().removeprefix('tests.')}"
