"""Readers for the documents this app writes, that clean a wrong inner shape instead of raising.

`JsonDocument` already answers the default for a file that is not JSON or is the wrong
kind of container. What it cannot know is what a *record* inside should look like, and
a hand-edit that left valid JSON with a string where a record belongs stopped start-up
or answered 500 to every page load. Each reader here keeps the records the code can use
and drops the rest, so a damaged entry reads as "not known" and the next scan or start
writes it again. Nothing is rewritten by a read; the cleaned copy reaches the disk only
when something else writes the document.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hub.data.jsondocument import JsonDocument
from hub.scan.issues import IssueCache


def _records(section: Any, keep: Callable[[Any], bool] = lambda _record: True) -> dict[str, Any]:
    """The entries of a mapping whose value passes `keep`; an empty one for anything that is not a mapping."""
    return {key: value for key, value in section.items() if keep(value)} if isinstance(section, dict) else {}


#: The first number no Windows process id or TCP port can reach.
_PID_LIMIT, _PORT_LIMIT = 2**32, 2**16


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite(value: Any) -> Any:
    """`value` with every NaN and infinity, at any depth, as None: a browser cannot read them back."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    return [_finite(item) for item in value] if isinstance(value, list) else value


def _whole(value: Any, limit: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < limit


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _typed(record: dict[str, Any], keep: Callable[[Any], bool], *fields: str) -> dict[str, Any]:
    """`record` with each named field that fails `keep` replaced by None; a missing one stays missing."""
    return {key: None if key in fields and not keep(value) else value for key, value in record.items()}


def _text(value: Any) -> bool:
    return isinstance(value, str)


def _mapping(value: Any) -> bool:
    return isinstance(value, dict)


def _port(value: Any) -> bool:
    return _whole(value, _PORT_LIMIT)


def _has_pid(record: Any) -> bool:
    return isinstance(record, dict) and _whole(record.get("pid"), _PID_LIMIT)


def _dated(record: Any) -> bool:
    return isinstance(record, dict) and (record.get("crashed_at") is None or _number(record["crashed_at"]))


def _launch(record: dict[str, Any]) -> dict[str, Any]:
    return _typed(_typed(record, _number, "started_at"), _port, "port")


def supervised(document: Any) -> dict[str, Any]:
    """running / crashed / last_exit / held, each a mapping of well-formed records."""
    document = document if isinstance(document, dict) else {}
    return {**document,
            "running": {key: _launch(record) for key, record in _records(document.get("running"), _has_pid).items()},
            "crashed": _records(document.get("crashed"), _dated),
            "last_exit": _records(document.get("last_exit"), _mapping),
            "held": _records(document.get("held"), _number)}


def _list(value: Any, keep: Callable[[Any], bool]) -> list[Any]:
    return [item for item in value if keep(item)] if isinstance(value, list) else []


def _git(git: Any) -> dict[str, Any] | None:
    if not isinstance(git, dict):
        return None
    return _typed(_typed(git, _text, "remote", "branch", "hash", "unreadable", "oldest_ahead_at"),
                  _count, "dirty", "ahead")


def _narrowed(record: dict[str, Any], clean: Callable[[Any], Any], *fields: str) -> dict[str, Any]:
    """`record` with each named field it holds passed through `clean`; a field it lacks stays absent."""
    return {key: clean(value) if key in fields else value for key, value in record.items()}


def _service(service: dict[str, Any]) -> dict[str, Any]:
    cleaned = _typed(_typed(service, _port, "port"), _text, "executable", "path", "cwd", "url", "health")
    if not _text(cleaned.get("name", "")):
        del cleaned["name"]  # absent, so a reader's own default applies
    return _narrowed(cleaned, lambda args: _list(args, _text), "args")


def _is_service(service: Any) -> bool:
    return isinstance(service, dict) and _text(service.get("id"))


def _pin(pin: Any) -> bool:
    return isinstance(pin, dict) and all(_text(pin.get(field)) for field in ("ecosystem", "name", "spec", "file"))


def _finding(finding: Any) -> bool:
    return isinstance(finding, dict) and _text(finding.get("kind"))


def _secret(finding: Any) -> bool:
    return (isinstance(finding, dict) and all(_text(finding.get(key)) for key in ("path", "kind", "variable", "where"))
            and _count(finding.get("line")))


def _secrets(record: Any) -> dict[str, Any] | None:
    """A repository's secret findings; None, "not looked at", for anything else, so it never reads as clean."""
    if not (isinstance(record, dict) and isinstance(record.get("findings"), list)):
        return None
    return {**record, "findings": _list(record["findings"], _secret),
            "more": record["more"] if _count(record.get("more")) else 0,
            "missed": _records(record.get("missed"), _count)}


def _project(project: Any) -> dict[str, Any] | None:
    """One scanned repository the page can draw, or None."""
    if not isinstance(project, dict):
        return None
    if not all(_text(project.get(field)) for field in ("id", "name", "path")):
        return None
    cleaned = _typed(_typed(project, _number, "modified_at", "touched_at"), _text, "group", "kind_group")
    cleaned = _narrowed(cleaned, lambda pins: _list(pins, _pin), "pins")
    cleaned = _narrowed(cleaned, lambda found: _list(found, _finding), "hygiene", "drift")
    cleaned = _narrowed(cleaned, _secrets, "secrets")
    return {**cleaned,
            "git": _git(project.get("git")),
            "services": [_service(service) for service in _list(project.get("services"), _is_service)]}


def snapshot(document: Any) -> dict[str, Any]:
    document = _typed(document if isinstance(document, dict) else {}, _number, "generated_at")
    projects = document.get("projects")
    cleaned = [_project(project) for project in projects] if isinstance(projects, list) else []
    return {**document, "projects": [project for project in cleaned if project is not None]}


def issue_entries(cache: Any) -> dict[str, Any]:
    """slug -> entry, each entry a mapping whose age, counts and listed issues have the shape the page draws."""
    entries = {}
    for slug, entry in (cache.items() if isinstance(cache, dict) else []):
        if not isinstance(entry, dict):
            continue
        entry = _typed(entry, _count, "open", "prs")
        entries[slug] = {**_narrowed(entry, lambda items: _list(items, _mapping), "items"),
                         "open": entry.get("open"),
                         "checked_at": entry["checked_at"] if _number(entry.get("checked_at")) else 0}
    return entries


class ShapedDocument(JsonDocument):
    """A `JsonDocument` whose `read` (and so `update`) answers the cleaned copy."""

    def __init__(self, path: Path, default: Any, clean: Callable[[Any], Any]) -> None:
        super().__init__(path, default)
        self._clean = clean

    def _parse(self, text: str) -> Any:
        try:
            return super()._parse(text)
        except RecursionError as error:  # reported as damage, so a save keeps a copy of the file first
            raise ValueError(f"{self.path} is nested too deeply to read") from error

    def read(self) -> Any:
        try:
            document = _finite(super().read())
        except RecursionError:  # nested deeper than can be followed: as unreadable as any other damage
            document = self._fresh_default()
        return self._clean(document)


class ShapedIssueCache(IssueCache):
    """The issue cache, read through `issue_entries`."""

    def read(self) -> dict:
        try:
            return issue_entries(_finite(super().read()))
        except RecursionError:
            return {}
