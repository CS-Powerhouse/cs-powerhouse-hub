"""What a task, a checklist step and an idea may hold. The page, the API and an imported file all pass through here."""

from __future__ import annotations

import math
import unicodedata
from datetime import date
from typing import Any

#: One limit for a task's title, a step and an idea, so turning an idea into a task never cuts it short.
TEXT_MAX = 500
PATH_MAX = 1000
MAX_STEPS = 100
ID_MAX = 64
STATES = ("open", "waiting", "on_hold", "done")


class WorkRefused(ValueError):
    """A change to tasks or ideas that cannot be made, with a reason to show."""


class UnknownItem(WorkRefused):
    """A task, step or idea that is not there (any more)."""


def text(value: Any, what: str, limit: int = TEXT_MAX) -> str:
    """One line of a person's text: line breaks and runs of spaces become one space."""
    if not isinstance(value, str):
        raise WorkRefused(f"{what} must be text")
    line = " ".join(value.split())
    if not line:
        raise WorkRefused(f"{what} is empty")
    if len(line) > limit:
        raise WorkRefused(f"{what} is longer than {limit} characters")
    # A control character or half of a surrogate pair cannot be stored and read back as it was typed.
    if any(unicodedata.category(character) in ("Cc", "Cs") for character in line):
        raise WorkRefused(f"{what} holds a character that cannot be stored")
    return line


def text_as_is(value: Any, what: str) -> str:
    """A folder or name kept exactly as written: two spaces in a folder's name are part of it."""
    text(value, what, PATH_MAX)
    return str(value)


def state(value: Any) -> str:
    if value not in STATES:
        raise WorkRefused(f"a task is {', '.join(STATES[:-1])} or {STATES[-1]}, not {value!r:.40}")
    return str(value)


def due(value: Any) -> str | None:
    """A day as YYYY-MM-DD, or None when there is none."""
    if value is None or value == "":
        return None
    if isinstance(value, str) and len(value) == len("2000-01-01"):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise WorkRefused("a due date is a real day written YYYY-MM-DD, or left out")


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > ID_MAX or not value.isascii() or not value.isprintable():
        raise WorkRefused("that id is not one this app gave out")
    return value


def done(value: Any) -> bool:
    if not isinstance(value, bool):
        raise WorkRefused("`done` must be true or false")
    return value


def moment(value: Any, fallback: float) -> float:
    """Seconds since 1970 from an imported file; `fallback` when the file says nothing."""
    if value is None:
        return fallback
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1e11 or not math.isfinite(value):
        raise WorkRefused("a time in the file is not a number of seconds")
    return float(value)
