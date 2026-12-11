"""Open GitHub issue counts per project, cached so the scan stays offline.

Every other signal here comes off the local disk, and the scan is fast because
of it. Issue counts cannot be: they are only knowable by asking GitHub. So they
are fetched on their own budget, cached in the data folder, and read from that
cache when a page renders. A scan with a warm cache makes no network calls at
all, and a scan with no network still produces a full snapshot -- the counts
just keep the age they already had.

Two things this deliberately does not use.

`open_issues_count` from the repo API **counts pull requests as issues**, which
is the field most code reaches for and it is wrong for this. And the search
API, which does answer `is:issue` exactly, is rate-limited at **thirty requests
a minute** -- a whole-portfolio refresh asked for nearly twice that, so roughly
a third of the repos came back rate-limited on every pass.

So the count is now the length of the list. `gh issue list` already excludes
pull requests, already had to be called to show the issues themselves, and runs
on the ordinary five-thousand-an-hour budget rather than the search one.
Counting its rows removes two search calls per repo and, more importantly,
removes the possibility of the number disagreeing with the list underneath it
-- which it did: the dashboard showed `1` above thirty-four listed issues,
because a rate-limited count kept its stale value while the list refreshed
fine.

Three limits worth stating. A repo with Issues *disabled* answers 0, which is
indistinguishable here from a repo with none open. A PR count says nothing
about whose PR it is or whether it is a draft. And a count taken from a capped
list is a floor rather than a total -- `truncated` says so, because a list
silently missing its tail reads as complete.

The *folder* name is never assumed to be the repo name: a checkout named
`tool-showcase` can live at `<owner>/tool`, and guessing gets it wrong. The slug is parsed out
of the configured remote, which is the only thing that knows.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from sturdykit.quiet import NO_WINDOW

from hub.data.jsondocument import JsonDocument

_log = logging.getLogger(__name__)

#: How long a count stays good. Fifteen minutes rather than the hour it was:
#: an issue filed and then looked for is the case that matters, and an hour of
#: a newly-filed issue being absent reads as the dashboard being broken rather
#: than as a cache doing its job. Affordable only because the counts came off
#: the search API first -- two search calls a repo was already over budget
#: hourly, and four times an hour would have been four times the failures.
TTL_SECONDS = 900

#: Per-repo call budget. A hung network must not hold a scan open.
QUERY_TIMEOUT = 15

#: GitHub is rate-limited and the whole portfolio is asked at once, so the pool
#: stays small; thirteen repos at four at a time is about two seconds.
MAX_PARALLEL = 4

#: How many issues are listed per repo. Well above anything on this drive; the
#: cap exists so a repo with hundreds cannot bloat the cache or the payload.
LIST_LIMIT = 100

#: Everything a cache entry is expected to carry. An entry missing any of them
#: is due regardless of its age, so a field added here backfills by itself on
#: the next scan rather than waiting for each repo's count to expire.
#: `items_ok` rather than `items`: a repo whose listing failed has no items,
#: and a missing-field rule keyed on `items` would put it back in the queue on
#: every single scan -- the exact retry loop stamping `checked_at` on a failure
#: exists to prevent. `items_ok` is written either way, so one attempt settles
#: it until the count's own budget expires.
REFRESHABLE_FIELDS = ("open", "prs", "visibility", "items_ok")

#: `git@github.com:owner/repo.git`, `https://github.com/owner/repo.git`,
#: `ssh://git@github.com/owner/repo`. Anything not on github.com is not asked.
_REMOTE = re.compile(
    r"github\.com[:/]+(?P<owner>[^/\s]+)/(?P<repo>[^/\s]+?)(?:\.git)?/?$", re.I)


def slug_from_remote(remote: str | None) -> str | None:
    return IssueFetcher.slug_from_remote(remote)


def issues_url(slug: str) -> str:
    return IssueFetcher.issues_url(slug)


def pulls_url(slug: str) -> str:
    return IssueFetcher.pulls_url(slug)


def _list(slug: str, kind: str, fields: tuple[str, ...], limit: int = LIST_LIMIT):
    return IssueFetcher.list_entities(slug, kind, fields, limit=limit)


def _items(slug: str, limit: int = LIST_LIMIT):
    return IssueFetcher.items(slug, limit=limit)


def _counts(slug: str):
    return IssueFetcher.counts(slug)


def _visibility(slug: str) -> str | None:
    return IssueFetcher.visibility(slug)


def _missing_fields(entry: dict | None) -> list[str]:
    return IssueFetcher.missing_fields(entry)


def refresh(slugs: list[str], cache: IssueCache, now: float | None = None, ttl: int = TTL_SECONDS) -> dict:
    return IssueFetcher.refresh(slugs, cache, now=now, ttl=ttl)


def visibility_map(projects: list[dict], cache: IssueCache, hidden: Iterable[str] = ()) -> dict[str, str]:
    return IssueReporter.visibility_map(projects, cache, hidden=hidden)


def issues_report(projects: list[dict], cache: IssueCache, hidden: Iterable[str] = ()) -> dict:
    return IssueReporter.report(projects, cache, hidden=hidden)


def slugs_for(projects: list[dict], hidden: Iterable[str] = ()) -> list[str]:
    return IssueReporter.slugs_for(projects, hidden=hidden)


class IssueCache:
    """Persistent `slug -> {open, prs, visibility, checked_at, error}`.

    Two jobs write it (the scan and Refresh issues), so a change is merged
    per repository under the file's lock rather than written whole from an
    earlier read: written whole, the slower job put back what the faster one
    had just replaced.
    """

    def __init__(self, path: Path):
        self._document = JsonDocument(Path(path), {})

    def read(self) -> dict:
        data = self._document.read()
        return data if isinstance(data, dict) else {}

    def write(self, data: dict) -> dict:
        """Replace the whole cache; for tests and a deliberate reset."""
        return self._save(lambda _old: dict(data))

    def merge(self, entries: dict) -> dict:
        """Replace only the repositories in `entries`; answer the whole cache."""
        return self._save(lambda old: {**(old if isinstance(old, dict) else {}), **entries})

    def _save(self, change: Callable[[Any], dict]) -> dict:
        # A cache that cannot be written must never break a scan: it is
        # logged, and the next look simply asks GitHub again.
        try:
            return self._document.update(change)
        except OSError:
            _log.warning("issue cache %s not written", self._document.path, exc_info=True)
            return change(self.read())

    def stale(self, slugs: Iterable[str], now: float | None = None, ttl: int = TTL_SECONDS) -> list[str]:
        """Which of `slugs` have no answer, or one older than the budget."""
        now = time.time() if now is None else now
        data = self.read()
        due = []
        for slug in slugs:
            entry = data.get(slug)
            if not entry or (now - (entry.get("checked_at") or 0)) >= ttl:
                due.append(slug)
        return due


class IssueFetcher:
    """Queries and manages GitHub issue and pull request metrics."""

    @classmethod
    def slug_from_remote(cls, remote: str | None) -> str | None:
        """`owner/repo` for a GitHub remote, or None for anything else."""
        if not remote:
            return None
        match = _REMOTE.search(remote.strip())
        if not match:
            return None
        return f"{match.group('owner')}/{match.group('repo')}"

    @classmethod
    def issues_url(cls, slug: str) -> str:
        return f"https://github.com/{slug}/issues"

    @classmethod
    def pulls_url(cls, slug: str) -> str:
        """Where the open pull requests are."""
        return f"https://github.com/{slug}/pulls"

    @classmethod
    def list_entities(cls, slug: str, kind: str, fields: tuple[str, ...], limit: int = LIST_LIMIT):
        """Open `issue` or `pr` rows for one repo, or `(None, why)` if unknown."""
        try:
            completed = subprocess.run(
                ["gh", kind, "list", "--repo", slug, "--state", "open",
                 "--limit", str(limit), "--json", ",".join(fields)],
                capture_output=True, text=True, timeout=QUERY_TIMEOUT,
                encoding="utf-8", errors="replace",
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            return None, "gh unavailable"
        if completed.returncode != 0:
            detail = (completed.stderr or "").strip().splitlines()
            return None, (detail[-1][:120] if detail else "query failed")
        try:
            rows = json.loads(completed.stdout or "[]")
        except ValueError:
            return None, "unreadable list"
        if not isinstance(rows, list):
            return None, "unreadable list"
        return [row for row in rows if isinstance(row, dict)], None

    @classmethod
    def items(cls, slug: str, limit: int = LIST_LIMIT):
        """The open issues themselves, so the dashboard can list them."""
        rows, error = _list(slug, "issue", ("number", "title", "labels", "createdAt", "updatedAt", "url", "parent"), limit)
        if rows is None:
            return None, error
        return [{
            "number": row.get("number"),
            "title": str(row.get("title") or ""),
            "labels": [str(label.get("name")) for label in (row.get("labels") or [])
                       if isinstance(label, dict) and label.get("name")],
            "created_at": str(row.get("createdAt") or ""),
            "updated_at": str(row.get("updatedAt") or ""),
            "url": str(row.get("url") or ""),
            "parent": cls.open_parent(slug, row.get("parent")),
        } for row in rows], None

    @classmethod
    def open_parent(cls, slug: str, parent: Any) -> int | None:
        """The parent issue's number, when it is open and in this same repo.

        A sub-issue is nested under its parent in the list, so a parent the
        list cannot show -- closed, or filed in another repository -- would
        leave the child hanging under nothing. Those children stay top level.
        """
        if not isinstance(parent, dict) or parent.get("state") != "OPEN":
            return None
        if f"github.com/{slug}/issues/".lower() not in str(parent.get("url") or "").lower():
            return None
        number = parent.get("number")
        return number if isinstance(number, int) else None

    @classmethod
    def counts(cls, slug: str) -> dict[str, Any]:
        """Both counts and the issue list for one repo, as one unit of work."""
        items, items_error = _items(slug)
        prs, prs_error = _list(slug, "pr", ("number",))
        return {
            "open": None if items is None else len(items),
            "prs": None if prs is None else len(prs),
            "items": items,
            "error": items_error or prs_error,
        }

    @classmethod
    def visibility(cls, slug: str) -> str | None:
        """PUBLIC or PRIVATE for one repo, or None if it cannot be determined."""
        try:
            completed = subprocess.run(
                ["gh", "repo", "view", slug, "--json", "visibility", "--jq", ".visibility"],
                capture_output=True, text=True, timeout=QUERY_TIMEOUT,
                encoding="utf-8", errors="replace",
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if completed.returncode != 0:
            return None
        return (completed.stdout or "").strip().upper() or None

    @classmethod
    def missing_fields(cls, entry: dict | None) -> list[str]:
        """Which expected fields this cache entry has never been given."""
        entry = entry or {}
        if entry.get("error"):
            return []
        return [field for field in REFRESHABLE_FIELDS if entry.get(field) is None]

    @classmethod
    def refresh(cls, slugs: list[str], cache: IssueCache, now: float | None = None, ttl: int = TTL_SECONDS) -> dict:
        """Fetch counts for whichever slugs are stale, and fold them into the cache."""
        data = cache.read()
        due = list(dict.fromkeys(
            cache.stale(slugs, now=now, ttl=ttl)
            + [s for s in slugs if _missing_fields(data.get(s))]
        ))
        if not due:
            return data
        stamp = time.time() if now is None else now
        fresh: dict[str, dict] = {}

        def fetch(slug: str) -> tuple[dict, str | None]:
            # Visibility rides in the pool beside the counts: asked one repo at
            # a time after them, it added about 33 s of serial `gh` calls.
            return _counts(slug), _visibility(slug)

        with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
            for slug, (counts, seen) in zip(due, pool.map(fetch, due), strict=True):
                entry = dict(data.get(slug) or {})
                entry["checked_at"] = stamp
                entry["error"] = counts["error"]
                for field in ("open", "prs", "items"):
                    if counts.get(field) is not None:
                        entry[field] = counts[field]
                entry["items_ok"] = counts.get("items") is not None
                if seen:
                    entry["visibility"] = seen
                fresh[slug] = entry
        return cache.merge(fresh)


class IssueReporter:
    """Formats issue caches into dashboard reports and visibility mappings."""

    @classmethod
    def visibility_map(cls, projects: list[dict], cache: IssueCache, hidden: Iterable[str] = ()) -> dict[str, str]:
        """`project id -> "PUBLIC" | "PRIVATE"` for everything the cache knows."""
        data = cache.read()
        found = {}
        hidden_set = set(hidden)
        for project in projects:
            if project.get("id") in hidden_set or project.get("archived"):
                continue
            slug = slug_from_remote((project.get("git") or {}).get("remote"))
            if not slug:
                continue
            seen = (data.get(slug) or {}).get("visibility")
            if seen:
                found[project["id"]] = seen
        return found

    @classmethod
    def report(cls, projects: list[dict], cache: IssueCache, hidden: Iterable[str] = ()) -> dict:
        """Per-project issue counts and the open issues themselves."""
        hidden_set = set(hidden)
        data = cache.read()
        by_project = {}
        repos = {}
        total = 0
        for project in projects:
            if project.get("id") in hidden_set or project.get("archived"):
                continue
            slug = slug_from_remote((project.get("git") or {}).get("remote"))
            if not slug:
                continue
            entry = data.get(slug) or {}
            count = entry.get("open")
            by_project[project["id"]] = {
                "slug": slug,
                "url": issues_url(slug),
                "pulls_url": pulls_url(slug),
                "open": count,
                "prs": entry.get("prs"),
                "checked_at": entry.get("checked_at"),
                "error": entry.get("error"),
            }
            if isinstance(count, int):
                total += count
            if slug not in repos:
                items = entry.get("items")
                repos[slug] = {
                    "slug": slug,
                    "project": project.get("name"),
                    "id": project.get("id"),
                    # The group the project list shows it under: the Issues
                    # view shares that list's group pills.
                    "group": project.get("kind_group") or project.get("group"),
                    "url": issues_url(slug),
                    "open": count,
                    "checked_at": entry.get("checked_at"),
                    "error": entry.get("error"),
                    "items": items or [],
                    "listed": bool(entry.get("items_ok")),
                    "truncated": bool(items) and len(items) >= LIST_LIMIT,
                }
        return {
            "projects": by_project,
            "repos_list": sorted(repos.values(), key=lambda r: (r["project"] or "", r["slug"])),
            "total": total,
            "repos": len(by_project),
        }

    @classmethod
    def slugs_for(cls, projects: list[dict], hidden: Iterable[str] = ()) -> list[str]:
        """Every GitHub slug the visible portfolio points at, de-duplicated."""
        hidden_set = set(hidden)
        found = []
        for project in projects:
            if project.get("id") in hidden_set or project.get("archived"):
                continue
            slug = slug_from_remote((project.get("git") or {}).get("remote"))
            if slug and slug not in found:
                found.append(slug)
        return found
