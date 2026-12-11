"""Repo state worth noticing: work that exists in only one place, and stray scripts.

Everything here is already visible if you go and look at each repository. The
point of a panel is that nobody does, so a branch carrying the only copy of a
fortnight's work sits unnoticed until the disk it lives on matters.

The hard part is not finding these -- git hands them over -- it is refusing to
report the ones that are simply what working looks like. A dirty tree at four in
the afternoon is a session in progress, not a problem, and a panel that says so
every day is a panel nobody reads by Friday. So every git finding here except
one is gated on the repository having gone **quiet**: uncommitted or unpushed
work is only a finding once nothing has touched the project for
`QUIET_DAYS`. That is the same fourteen-day boundary `DESIGN_SYSTEM.md` already
uses to call a project active, reused rather than invented so the two views
agree about what "recent" means.

The exception is having no remote at all, which is a standing property of a
repository rather than a moment in one, and is worth stating whenever it is
true.

Read-only, like everything else here: this reports that a branch is unpushed,
it does not push it.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from hub.identity import FLAGS_MISSING_WORKTREE_IGNORE
from hub.scan.gitinfo import DETACHED

#: How long a project must go untouched before its unfinished state stops being
#: "in progress" and starts being "forgotten". Matches the active/idle boundary
#: in DESIGN_SYSTEM.md.
QUIET_DAYS = 14

#: Branch names treated as a project's trunk. Anything else checked out and
#: left is usually a branch someone forgot to come back from.
TRUNK_BRANCHES = {"main", "master", "trunk", "develop"}

#: PRACTICES.md ("Script placement") requires an index beside the scripts, one row per script,
#: updated in the same change that adds one. A `scripts/` directory with no
#: README is the one placement rule that can be checked without guessing at
#: what counts as a script -- see the note in `HygieneDetector`.
SCRIPTS_DIRECTORY = "scripts"
SCRIPTS_INDEX = "README.md"


#: The one line that keeps `git add -A` from committing a worktree as a
#: gitlink. Checked in `.gitignore` specifically, not with `git check-ignore`:
#: the point is whether the rule *travels with a clone*, and check-ignore
#: happily reports a match from `.git/info/exclude` or a global excludes file,
#: neither of which does. Every repository on this drive looked protected by
#: that measure and none was.
WORKTREE_IGNORE = ".claude/worktrees"

#: Rules that keep worktrees out of the index, once a leading `/` or `**/` and
#: a trailing `/`, `/*` or `/**` are taken off.
_WORKTREE_RULES = {".claude", WORKTREE_IGNORE}


def _ignores_worktrees(text: str) -> bool:
    """Whether a .gitignore has a live rule covering `.claude/worktrees`.

    A substring test counted `# TODO: add .claude/worktrees/` as covered and
    missed `.claude/`, which covers it.
    """
    for line in text.splitlines():
        rule = line.strip()
        if not rule or rule.startswith(("#", "!")):
            continue
        rule = rule.removeprefix("/").removeprefix("**/")
        for suffix in ("/**", "/*", "/"):
            rule = rule.removesuffix(suffix)
        if rule in _WORKTREE_RULES:
            return True
    return False


class HygieneDetector:
    """The filesystem half: what a project's own layout says about it.

    Two checks. The tempting third -- an executable script left in the project
    root, which PRACTICES.md forbids -- cannot be done mechanically without a
    pile of false positives: `manage.py`, `setup.py`, `conftest.py`,
    `server.py` and every `run.bat` are legitimate roots, and a Python
    package's root modules are not scripts at all. Guessing would fill this
    panel with rows that are wrong, which is how a panel stops being read. An
    index that is simply absent is not a guess, and neither is a missing line
    in a file that is right there.
    """

    def detect(self, path: Path) -> list[dict[str, Any]] | None:
        found = []
        found.extend(self._scripts(path) or [])
        found.extend(self._worktree_ignore(path) or [])
        return found or None

    @staticmethod
    def _worktree_ignore(path: Path) -> list[dict[str, Any]] | None:
        """Does this repository's own .gitignore cover worktrees?

        A git worktree holds a `.git` *file*, so an untracked one under
        `.claude/worktrees/` is staged by `git add -A` as an embedded
        repository: a gitlink pointing at nothing that reviews as a one-line
        diff. Only a committed rule prevents it everywhere the repo is cloned.
        """
        if not FLAGS_MISSING_WORKTREE_IGNORE:
            return None            # this edition's users have no `.claude/worktrees/` to protect
        if not (path / ".git").exists():
            return None            # not a repository; nothing to ignore with
        ignore = path / ".gitignore"
        try:
            text = ignore.read_text(encoding="utf-8", errors="replace") if ignore.is_file() else ""
        except OSError:
            return None
        if _ignores_worktrees(text):
            return None
        return [{
            "kind": "worktree-ignore-missing",
            "detail": f"no `{WORKTREE_IGNORE}/` in .gitignore",
            "why": "an untracked worktree is staged by `git add -A` as a gitlink; "
                   "info/exclude and global excludes do not travel with a clone",
        }]

    @staticmethod
    def _scripts(path: Path) -> list[dict[str, Any]] | None:
        scripts = path / SCRIPTS_DIRECTORY
        try:
            if not scripts.is_dir():
                return None
            has_index = (scripts / SCRIPTS_INDEX).is_file()
            count = sum(1 for entry in scripts.rglob("*") if entry.is_file())
        except OSError:
            return None
        if has_index or not count:
            return None
        return [{
            "kind": "scripts-unindexed",
            "detail": f"scripts/ holds {count} file{'s' if count != 1 else ''}, "
                      f"with no scripts/README.md",
            "why": "the index is where someone finds out a script already exists",
        }]


def _age_days(value: str | None) -> float | None:
    """Days since an ISO timestamp, or None if it cannot be read."""
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        return None
    return (time.time() - stamp.timestamp()) / 86400


def _quiet_days(project: dict[str, Any]) -> float | None:
    """How long since anything in this project changed on disk."""
    modified = max(project.get("touched_at") or 0, project.get("modified_at") or 0)
    if not modified:
        return None
    return (time.time() - modified) / 86400


def _git_findings(project: dict[str, Any], git: dict[str, Any], quiet: float | None) -> Iterator[dict[str, Any]]:
    """Findings drawn from the git record the scan already collected."""
    if git.get("unreadable"):
        # Nothing else below can be judged: an unreadable repository has no
        # remote, upstream or branch to report, only the reason it is unread.
        yield {
            "kind": "unreadable",
            "detail": f"git could not read it: {git['unreadable']}",
            "why": "every git signal for it is missing, which is not the same as clean",
        }
        return
    is_quiet = quiet is not None and quiet >= QUIET_DAYS

    if not git.get("remote"):
        yield {
            "kind": "no-remote",
            "detail": "no origin remote",
            "why": "every commit here exists on this machine and nowhere else",
        }
    elif not git.get("has_upstream"):
        # Also a standing property, and a quiet one: with no upstream, `git
        # push` on its own fails and this panel could not see how far ahead the
        # branch was until it learned to fall back to `origin/<branch>`.
        yield {
            "kind": "no-upstream",
            "detail": f"`{git.get('branch') or 'HEAD'}` tracks nothing",
            "why": "a bare `git push` will not work, and nothing reports how far "
                   "ahead this branch is",
        }

    ahead = git.get("ahead") or 0
    if ahead:
        carried = _age_days(git.get("oldest_ahead_at"))
        # Unpushed work is judged on its own age, not the project's. A repo
        # committed to today can still be carrying something from last month,
        # and that is the case worth surfacing.
        if carried is not None and carried >= QUIET_DAYS:
            yield {
                "kind": "unpushed",
                "detail": f"{ahead} commit{'s' if ahead != 1 else ''} unpushed, "
                          f"oldest {int(carried)} days old",
                "why": "carried on one machine long enough that losing it would cost something",
            }

    if "dirty" in git and git["dirty"] is None:
        yield {
            "kind": "uncommitted",
            "detail": "git status failed, so uncommitted work is unknown",
            "why": "a tree that cannot be read cannot be shown to be clean",
        }
    elif (git.get("dirty") or 0) and is_quiet:
        yield {
            "kind": "uncommitted",
            "detail": f"{git['dirty']} uncommitted change"
                      f"{'s' if git['dirty'] != 1 else ''}, untouched for {int(quiet)} days",
            "why": "a session that was interrupted rather than finished",
        }

    branch = (git.get("branch") or "").strip()
    if branch and branch.lower() not in TRUNK_BRANCHES and is_quiet:
        label = "detached HEAD" if branch == DETACHED else f"left on `{branch}`"
        yield {
            "kind": "off-trunk",
            "detail": f"{label}, untouched for {int(quiet)} days",
            "why": "whatever is here is not on the trunk, and may not be anywhere else",
        }


def hygiene_report(projects: list[dict[str, Any]], hidden: Iterable[str] = ()) -> dict[str, Any]:
    """Build the Repo hygiene panel: state worth noticing, noise left out.

    Self-clearing like every other panel here -- a row goes when the work is
    pushed, committed, or the project is picked up again.
    """
    hidden = set(hidden)
    rows = []
    for project in projects:
        if project.get("id") in hidden or project.get("archived"):
            continue
        git = project.get("git")
        findings = []
        if git:
            quiet = _quiet_days(project)
            findings.extend(_git_findings(project, git, quiet))
        findings.extend(project.get("hygiene") or [])
        if not findings:
            continue
        rows.append({
            "id": project.get("id"),
            "name": project.get("name"),
            "group": project.get("group"),
            "path": project.get("path"),
            "branch": (git or {}).get("branch"),
            "findings": findings,
        })
    rows.sort(key=lambda row: (-len(row["findings"]), row["name"] or ""))
    counts = {}
    for row in rows:
        for finding in row["findings"]:
            counts[finding["kind"]] = counts.get(finding["kind"], 0) + 1
    return {
        "rows": rows,
        "total": sum(len(row["findings"]) for row in rows),
        "kinds": counts,
        "quiet_days": QUIET_DAYS,
    }
