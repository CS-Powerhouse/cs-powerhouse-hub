"""Takes secret values out of anything this app is about to save or show.

The finder names a secret without its value, but the same repository is also read for its
remote address, its pins, its links, its last commit and its declared commands, and any of
those can hold one. Every such record passes through here: key shapes, private key blocks
and the credentials of an address are replaced, as are the values a command or an
environment gives to a secret-named setting.
"""

from __future__ import annotations

from typing import Any

from hub.exposed.rules import HIDDEN, is_harmless, is_secret_name, redacted

#: Where a repository or its log is: changing one would lose the thing it points at.
_PLACES = frozenset({"id", "path", "log", "service_id", "project_id"})


def redact(record: Any, field: str = "") -> Any:
    """A copy of `record` with no secret value in any of its strings; `field` is the key it sat under."""
    if field in _PLACES:
        return record
    if isinstance(record, str):
        return " ".join(_arguments(record.split(" "))) if field == "command" else redacted(record)
    if isinstance(record, dict):
        if field == "env":
            return {redacted(str(name)): _setting(str(name), value) for name, value in record.items()}
        return {redacted(key) if isinstance(key, str) else key: redact(value, str(key))
                for key, value in record.items()}
    if isinstance(record, list):
        return _arguments(record) if field == "args" else [redact(item) for item in record]
    return record


def holds_hidden(record: Any) -> bool:
    """Whether something was taken out of this record, so it can no longer be run as it stands."""
    text = str(record)
    return any(mark in text for mark in HIDDEN)


def _setting(name: str, value: Any) -> Any:
    """One `name=value` pair's value, hidden when the name says it is a secret."""
    if isinstance(value, str) and value and is_secret_name(name) and not is_harmless(name, value):
        return HIDDEN[1]
    return redact(value)


def _arguments(items: list[Any]) -> list[Any]:
    """A command's arguments, where `--token=x` and `--token x` name what follows as a secret."""
    cleaned: list[Any] = []
    named = ""
    for item in items:
        if not isinstance(item, str):
            cleaned.append(redact(item))
            named = ""
            continue
        name, equals, value = item.partition("=")
        if equals:
            cleaned.append(f"{redacted(name)}={_setting(name.lstrip('-/'), value)}")
        elif named and not item.startswith("-"):
            cleaned.append(_setting(named, item))
        else:
            cleaned.append(redacted(item))
        named = item.lstrip("-/") if item.startswith(("-", "/")) and not equals else ""
    return cleaned
