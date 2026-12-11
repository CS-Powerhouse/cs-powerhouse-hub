"""When each answer on the page was last refreshed, so an old answer reads as old.

Every check here is as fresh as what it reads: the scan (repositories, hygiene, doc
drift, package pins, contested ports), the GitHub read (issues), the newest test report,
and the machine itself (services, read on every page refresh).
"""

from __future__ import annotations

from typing import Any


def last_checked(state: dict[str, Any], issue_cache: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per source: what it covers, and when it was last read (None when never)."""
    issues_at = [entry.get("checked_at") for entry in issue_cache.values() if isinstance(entry, dict)]
    reports_at = [suite["finished_at"] for suite in state.get("test_results", {}).get("suites", [])]
    return [
        {"source": "This machine", "covers": "services", "at": state.get("generated_at"),
         "how": "read on every refresh"},
        {"source": "Scan", "covers": "repositories, hygiene, doc drift, package pins, contested ports",
         "at": state.get("scanned_at"), "how": "Scan again"},
        {"source": "GitHub", "covers": "open issues", "at": max(filter(None, issues_at), default=None),
         "how": "Refresh GitHub issues"},
        {"source": "Test reports", "covers": "test results", "at": max(reports_at, default=None),
         "how": "each repository's own test run"},
    ]
