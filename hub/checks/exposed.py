"""The Exposed secrets check: what each repository's last scan found, and what it could not read."""

from __future__ import annotations

from typing import Any

from hub.exposed.finder import NO_GIT, OUT_OF_TIME, TOO_LARGE, TOO_MANY, UNREADABLE

_MISSED_WORDS = {
    TOO_LARGE: "{} over the size limit",
    UNREADABLE: "{} that could not be read",
    OUT_OF_TIME: "{} left when the time limit ran out",
    TOO_MANY: "{} past the file limit",
}
_NO_GIT_WORDS = "git could not list the files"


def _missed_words(missed: dict[str, int]) -> str:
    if NO_GIT in missed:
        return _NO_GIT_WORDS
    return ", ".join(_MISSED_WORDS[reason].format(f"{count} file{'s' if count != 1 else ''}")
                     for reason, count in missed.items() if reason in _MISSED_WORDS)


def secrets_report(projects: list[dict[str, Any]]) -> dict[str, Any]:
    """Repositories with a finding or an unread file, and how many were read in full or not looked at."""
    rows, read_in_full, not_looked = [], 0, 0
    for project in projects:
        record = project.get("secrets")
        if record is None:
            not_looked += 1
            continue
        unread = _missed_words(record.get("missed") or {})
        if not unread:
            read_in_full += 1
        if record.get("findings") or unread:
            rows.append({"id": project.get("id"), "name": project.get("name"), "findings": record.get("findings") or [],
                         "more": record.get("more") or 0, "unread": unread})
    rows.sort(key=lambda row: (row["name"] or "").lower())
    return {"rows": rows, "read_in_full": read_in_full, "not_looked": not_looked,
            "total": sum(len(row["findings"]) + row["more"] for row in rows)}
