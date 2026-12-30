"""Finished or forgotten git work: branches already merged and never deleted, and stashes nobody came back to.

Read only: it names what is there, and deleting it stays with the person.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

from hub.scan.gitrun import GitCommand, GitDidNotAnswer
from hub.scan.hygiene import QUIET_DAYS, TRUNK_BRANCHES

GIT_TIMEOUT_SECONDS = 15
#: How many branch names a finding spells out before it only counts the rest.
NAMED_BRANCHES = 5
_SECONDS_PER_DAY = 86400
#: One line per branch: its name, when its last commit was made, and the worktree it is open in, if any.
_BRANCH_FORMAT = "--format=%(refname:short)%09%(committerdate:unix)%09%(worktreepath)"


class LeftoverWork:
    """What a repository still holds that its owner is done with, or has forgotten."""

    def __init__(self, git: GitCommand | None = None) -> None:
        self._git = git or GitCommand(GIT_TIMEOUT_SECONDS)

    def findings(self, repository: Path) -> list[dict[str, str]]:
        """Hygiene findings, in the shape the hygiene report takes."""
        try:
            return [*self._merged_branches(repository), *self._stale_stashes(repository)]
        except GitDidNotAnswer as error:
            return [{
                "kind": "leftovers-unread",
                "detail": "git did not answer, so merged branches and stashes are unknown",
                "why": str(error),
            }]

    def _merged_branches(self, repository: Path) -> Iterator[dict[str, str]]:
        listed = self._lines(repository, ["for-each-ref", _BRANCH_FORMAT, "refs/heads"])
        branches = [line.split("\t") for line in listed]
        trunk = next((name for name, _, _ in branches if name.lower() in TRUNK_BRANCHES), None)
        if trunk is None:
            return
        merged = set(self._lines(repository, [
            "for-each-ref", "--format=%(refname:short)", f"--merged=refs/heads/{trunk}", "refs/heads"]))
        # One open in a folder is in use, and a branch made this week has not been left behind yet.
        names = [name for name, committed, worktree in branches
                 if name in merged and not worktree and name.lower() not in TRUNK_BRANCHES and self._is_old(committed)]
        if names:
            more = f" and {len(names) - NAMED_BRANCHES} more" if len(names) > NAMED_BRANCHES else ""
            yield {
                "kind": "merged-branch",
                "detail": f"{len(names)} merged branch{'es' if len(names) != 1 else ''} never deleted: "
                          f"{', '.join(names[:NAMED_BRANCHES])}{more}",
                "why": f"everything on {'them' if len(names) != 1 else 'it'} is already on {trunk}",
            }

    def _stale_stashes(self, repository: Path) -> Iterator[dict[str, str]]:
        stale = [stamp for stamp in self._lines(repository, ["stash", "list", "--format=%ct"]) if self._is_old(stamp)]
        if stale:
            yield {
                "kind": "stale-stash",
                "detail": f"{len(stale)} stash{'es' if len(stale) != 1 else ''} not picked up again, "
                          f"oldest {int(self._age_days(min(stale, key=int)))} days old",
                "why": "work set aside and forgotten; a stash is on this machine only",
            }

    def _lines(self, repository: Path, arguments: list[str]) -> list[str]:
        return (self._git.answer(repository, arguments, strip=False) or "").splitlines()

    @staticmethod
    def _age_days(stamp: str) -> float:
        return (time.time() - int(stamp)) / _SECONDS_PER_DAY

    def _is_old(self, stamp: str) -> bool:
        return self._age_days(stamp) >= QUIET_DAYS
