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

from collections.abc import Callable
from pathlib import Path
from typing import Any

from hub.data.jsondocument import JsonDocument
from hub.scan.issues import IssueCache


def _records(section: Any, keep: Callable[[Any], bool] = lambda _record: True) -> dict[str, Any]:
    """The entries of a mapping whose value passes `keep`; an empty one for anything that is not a mapping."""
    return {key: value for key, value in section.items() if keep(value)} if isinstance(section, dict) else {}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _has_pid(record: Any) -> bool:
    return isinstance(record, dict) and isinstance(record.get("pid"), int) and not isinstance(record["pid"], bool)


def _dated(record: Any) -> bool:
    return isinstance(record, dict) and (record.get("crashed_at") is None or _number(record["crashed_at"]))


def supervised(document: Any) -> dict[str, Any]:
    """running / crashed / last_exit / held, each a mapping of well-formed records."""
    document = document if isinstance(document, dict) else {}
    return {**document,
            "running": _records(document.get("running"), _has_pid),
            "crashed": _records(document.get("crashed"), _dated),
            "last_exit": _records(document.get("last_exit"), lambda record: isinstance(record, dict)),
            "held": _records(document.get("held"), _number)}


def _project(project: Any) -> dict[str, Any] | None:
    """One scanned repository the page can draw, or None."""
    if not isinstance(project, dict):
        return None
    if not all(isinstance(project.get(field), str) for field in ("id", "name", "path")):
        return None
    services = project.get("services")
    return {**project,
            "git": project["git"] if isinstance(project.get("git"), dict) else None,
            "services": [service for service in services if isinstance(service, dict) and isinstance(service.get("id"), str)]
            if isinstance(services, list) else []}


def snapshot(document: Any) -> dict[str, Any]:
    document = document if isinstance(document, dict) else {}
    projects = document.get("projects")
    cleaned = [_project(project) for project in projects] if isinstance(projects, list) else []
    return {**document, "projects": [project for project in cleaned if project is not None]}


def issue_entries(cache: Any) -> dict[str, Any]:
    """slug -> entry, each entry a mapping whose age and count are numbers (or None)."""
    entries = {}
    for slug, entry in (cache.items() if isinstance(cache, dict) else []):
        if not isinstance(entry, dict):
            continue
        open_count = entry.get("open")
        entries[slug] = {**entry,
                         "checked_at": entry["checked_at"] if _number(entry.get("checked_at")) else 0,
                         "open": open_count if open_count is None or (isinstance(open_count, int) and not isinstance(open_count, bool)) else None}
    return entries


class ShapedDocument(JsonDocument):
    """A `JsonDocument` whose `read` (and so `update`) answers the cleaned copy."""

    def __init__(self, path: Path, default: Any, clean: Callable[[Any], Any]) -> None:
        super().__init__(path, default)
        self._clean = clean

    def read(self) -> Any:
        return self._clean(super().read())


class ShapedIssueCache(IssueCache):
    """The issue cache, read through `issue_entries`."""

    def read(self) -> dict:
        return issue_entries(super().read())
