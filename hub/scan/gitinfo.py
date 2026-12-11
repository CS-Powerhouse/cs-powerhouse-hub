"""Read-only git metadata for a working tree.

Every command here is a read. Nothing here fetches, nothing writes, nothing
takes a lock -- opening the dashboard must never disturb a repo you have open in
an editor. Each call is bounded by a timeout so one wedged repo can't stall a
scan.

Fetching is gitfetch.py's job, on its own clock: it refreshes the
remote-tracking refs that `behind` and `ahead` below are measured against, so
those counts are as fresh as its last round rather than as the last manual
fetch.
"""

from __future__ import annotations

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hub.scan.gitrun import COULD_NOT_RUN, GitCommand, GitPath

UNIT = "\x1f"

#: An abbreviated or full commit id, and nothing git could read as an option.
COMMIT_ID = re.compile(r"[0-9a-fA-F]{7,40}")


def is_commit_id(value: object) -> bool:
    """Whether `value` may be spliced into a revision range.

    The since-commit comes from a stored record, not from git. Unchecked, a
    value like `--output=<path>` made `git diff` write a file, so the callers
    below read anything else as unknown.
    """
    return isinstance(value, str) and COMMIT_ID.fullmatch(value) is not None


#: Branch labels for the two states that have no branch name.
DETACHED = "(detached)"
UNREADABLE = "(unreadable)"

#: One `status` answers the branch, the upstream counts and the dirty count.
#: `--no-optional-locks` keeps it from refreshing the index, which is a write.
STATUS = ["--no-optional-locks", "status", "--porcelain=v2", "--branch", "--untracked-files=normal"]


@dataclass(frozen=True)
class TreeStatus:
    """What one `git status --porcelain=v2 --branch` says about a tree."""

    branch: str
    upstream_counts: tuple[int, int] | None
    dirty: int

    @classmethod
    def parse(cls, completed: subprocess.CompletedProcess[str]) -> tuple[TreeStatus | None, str | None]:
        """(status, None), or (None, why git could not read the tree).

        git names an unborn branch here, reports a detached HEAD as
        `(detached)`, and exits 128 for a tree it will not open (an ownership
        check after a drive move, a corrupt index). Detached and broken used to
        be one answer, and a repository git refused was reported as detached.
        """
        if completed.returncode == COULD_NOT_RUN:
            return None, f"git could not be run ({completed.stderr})"
        if completed.returncode != 0:
            reason = (completed.stderr or "").strip().splitlines()
            return None, (reason[0] if reason else f"git exited {completed.returncode}")
        branch, counts, dirty = DETACHED, None, 0
        for line in (completed.stdout or "").splitlines():
            if line.startswith("# branch.head "):
                head = line.removeprefix("# branch.head ").strip()
                branch = DETACHED if head == "(detached)" else head
            elif line.startswith("# branch.ab "):
                ahead, behind = line.removeprefix("# branch.ab ").split()
                counts = (int(ahead.lstrip("+")), int(behind.lstrip("-")))
            elif line.strip() and not line.startswith("#"):
                dirty += 1
        return cls(branch, counts, dirty), None


class GitReader:
    """Extracts branch, last commit, working-tree and upstream state."""

    def __init__(self, timeout: float = 10.0) -> None:
        self._command = GitCommand(timeout)

    def read(self, path: GitPath) -> dict[str, Any] | None:
        """Return a metadata dict, or None if `path` is not a git working tree.

        Three commands, run at once: on this machine each git process costs
        about 120 ms to start, and the seven this used to run one after another
        made a project's git row the slowest part of its scan.
        """
        if not (Path(path) / ".git").exists():
            return None

        with ThreadPoolExecutor(max_workers=3) as pool:
            status = pool.submit(self._git, path, STATUS)
            commit = pool.submit(self._run, path, ["log", "-1", f"--format=%h{UNIT}%cI{UNIT}%s{UNIT}%an"])
            remote = pool.submit(self._run, path, ["remote", "get-url", "origin"])
        completed = status.result()
        if completed.returncode == COULD_NOT_RUN:
            # Once more, alone: three git processes at once on a busy disk can
            # time out where one would not, and a timeout here blanks the row.
            completed = self._git(path, STATUS)
        tree, problem = TreeStatus.parse(completed)
        if problem:
            # Every read below would fail the same way and come back as None,
            # which reads as a clean repo with no remote and nothing ahead:
            # the quiet direction. Say so once instead.
            return {"branch": UNREADABLE, "unreadable": problem, "dirty": 0,
                    "ahead": 0, "behind": 0, "has_upstream": False, "remote": None,
                    "hash": None, "committed_at": None, "subject": None, "author": None}
        info = {
            "branch": tree.branch,
            "hash": None,
            "committed_at": None,
            "subject": None,
            "author": None,
            "dirty": tree.dirty,
            "ahead": 0,
            "behind": 0,
            "has_upstream": False,
            "remote": remote.result(),
        }
        parts = (commit.result() or "").split(UNIT)
        if len(parts) == 4:
            info["hash"], info["committed_at"], info["subject"], info["author"] = parts

        if tree.upstream_counts:
            against, counts = "@{u}", tree.upstream_counts
        else:
            against, counts = self._namesake(path, tree.branch)
        if counts:
            info["ahead"], info["behind"] = counts
            info["has_upstream"] = against == "@{u}"
            info["compared_to"] = against
        if info["ahead"]:
            info["oldest_ahead_at"] = self._oldest_unpushed(path, against)
        return info

    def _namesake(self, path: GitPath, branch: str | None) -> tuple[str | None, tuple[int, int] | None]:
        """(`origin/<branch>`, (ahead, behind)) for a branch with no upstream, else (None, None).

        A branch with no upstream configured has no counts in `status`, and
        taking that as "nothing to push" is badly wrong in the quiet direction
        -- a branch carrying eight unpushed commits would report zero,
        because nobody had ever run `push -u`. Measuring
        against `origin/<branch>` recovers the real count; `has_upstream` still
        records that the branch is not actually tracking, which is worth knowing
        on its own since a bare `git push` will not work there.
        """
        if not branch or branch == DETACHED:
            return None, None
        candidate = f"origin/{branch}"
        tracking = self._run(path, ["rev-list", "--left-right", "--count", f"{candidate}...HEAD"])
        pieces = (tracking or "").split()
        if len(pieces) == 2 and all(p.isdigit() for p in pieces):
            return candidate, (int(pieces[1]), int(pieces[0]))
        return None, None

    def _oldest_unpushed(self, path: GitPath, against: str | None) -> str | None:
        """When the earliest un-pushed commit was made, as an ISO string.

        `ahead` alone cannot tell mid-session work from work that has been
        sitting on one machine for weeks, and those want opposite treatment:
        the first is normal and the second is the only copy of something. Reads
        the last-fetched remote ref, like the count itself -- nothing here
        touches the network.
        """
        if not against:
            return None
        output = self._run(path, ["log", "--format=%cI", f"{against}..HEAD"])
        if not output:
            return None
        return output.splitlines()[-1].strip() or None

    def recent_commits(self, path: GitPath, since_hash: str | None = None,
                       limit: int = 25) -> list[dict[str, str]]:
        """Commits since `since_hash`, or the last `limit` commits if unknown; none for a malformed id."""
        if since_hash and not is_commit_id(since_hash):
            return []
        args = ["log", "--no-merges", f"--format=%h{UNIT}%cI{UNIT}%s"]
        args.append(f"{since_hash}..HEAD" if since_hash else f"-{limit}")
        output = self._run(path, args)
        if not output:
            return []
        commits = []
        for line in output.splitlines()[:limit]:
            parts = line.split(UNIT)
            if len(parts) == 3:
                commits.append({"hash": parts[0], "at": parts[1], "subject": parts[2]})
        return commits

    def diff_summary(self, path: GitPath, since_hash: str | None = None, max_lines: int = 80) -> str:
        """A --stat of what actually moved. Commit subjects lie; file lists don't."""
        if since_hash and not is_commit_id(since_hash):
            return ""
        if since_hash:
            args = ["diff", "--stat", "--stat-width=100", f"{since_hash}..HEAD"]
        else:
            args = ["show", "--stat", "--stat-width=100", "--format=", "HEAD"]
        output = self._run(path, args) or ""
        lines = [line for line in output.splitlines() if line.strip()]
        return "\n".join(lines[:max_lines])

    def working_tree_summary(self, path: GitPath, max_lines: int = 40) -> str:
        """Uncommitted work -- often the most current signal of what's in flight."""
        output = self._run(path, ["diff", "--stat", "--stat-width=100", "HEAD"]) or ""
        lines = [line for line in output.splitlines() if line.strip()]
        return "\n".join(lines[:max_lines])

    def last_substantial_touch(self, path: GitPath, relative: str, min_changed_lines: int = 3,
                               max_commits: int = 20) -> dict[str, str] | None:
        """Hash + date of the most recent commit touching `relative` whose diff to
        that file is not trivial -- at least `min_changed_lines` added or removed.

        A plain "last commit touching this file" made a staleness check gameable
        by accident: a mission file could go a month between real edits, then
        a rename commit changed exactly one line in a "Related projects"
        reference -- enough to reset the clock to "just touched", while
        the substantive claims in the file's body never got re-read or corrected.
        A reference-only edit is real activity and a legitimate thing to commit;
        it is just not evidence that anyone re-verified the file still describes
        reality, which is the only thing a staleness check is trying to measure.

        One `git log --numstat` for the whole window, not a `git log` followed by
        a `git show` per commit. The per-commit version cost up to `max_commits`
        extra process spawns for every project on every scan, on Windows, on the
        auto-refresh path -- to compute
        counts that `git log` will emit itself. Same answer, one subprocess.

        Returns the newest commit meeting the threshold, falling back to the
        newest touching commit if every one in the window is trivial: a small
        file only ever edited in small increments should still resolve to
        something rather than reading as never touched.
        """
        output = self._run(
            path,
            ["log", f"-{max_commits}", "--numstat", f"--format=%h{UNIT}%cI", "--", relative],
        )
        if not output:
            return None

        commits: list[dict[str, Any]] = []
        for line in output.splitlines():
            if UNIT in line:
                head, _, tail = line.partition(UNIT)
                commits.append({"hash": head, "committed_at": tail, "changed": 0})
                continue
            if not commits:
                continue
            # `<added>	<removed>	<path>`. A binary file reports "-" for both
            # and a merge reports nothing at all; neither is a line count, so
            # neither contributes.
            cols = line.split("	")
            if len(cols) >= 2 and cols[0].isdigit() and cols[1].isdigit():
                commits[-1]["changed"] += int(cols[0]) + int(cols[1])

        if not commits:
            return None
        for commit in commits:
            if commit["changed"] >= min_changed_lines:
                return {"hash": commit["hash"], "committed_at": commit["committed_at"]}
        return {"hash": commits[0]["hash"], "committed_at": commits[0]["committed_at"]}

    def commits_since(self, path: GitPath, since_hash: str) -> int | None:
        """Non-merge commit count strictly after `since_hash` on HEAD, or None."""
        if not is_commit_id(since_hash):
            return None
        output = self._run(path, ["rev-list", "--count", "--no-merges", f"{since_hash}..HEAD"])
        if output is None:
            return None
        try:
            return int(output)
        except ValueError:
            return None

    def _run(self, path: GitPath, args: list[str]) -> str | None:
        """Run one git command in `path`; return trimmed stdout or None."""
        return self._command.output(path, args)

    def _git(self, path: GitPath, args: list[str]) -> subprocess.CompletedProcess[str]:
        return self._command.spawn(path, args)
