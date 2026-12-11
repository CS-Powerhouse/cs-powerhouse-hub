"""Which directory entries a scan walk descends into.

`is_dir(follow_symlinks=False)` refuses a symlink but not a Windows directory
junction, which reports as an ordinary directory. The walkers that meant not to
follow links therefore followed junctions: a junction to a sibling project made
that project's ports this one's, and one in a scan root would list a project
twice. One test, used by every walker, so the rule cannot drift between them.
"""

from __future__ import annotations

import os
import re
from pathlib import Path


def is_own_directory(entry: os.DirEntry | Path) -> bool:
    """A real directory inside this tree: not a symlink, not a junction."""
    return not entry.is_symlink() and not entry.is_junction() and entry.is_dir()


def is_linked_worktree(path: Path) -> bool:
    """A folder that is a second checkout of another repository, not a project.

    A linked worktree holds a `.git` *file* reading `gitdir: <repo>/.git/worktrees/<name>`
    where a repository holds a `.git` folder. It carries the launch manifest of
    the branch it was cut from, so scanned as a project it claimed the same
    ports as the real one and the dashboard reported a conflict between a
    project and itself (cs-powerhouse-wt-gaps, 11/05/2026). A submodule's
    `.git` file points at `.git/modules/`, so it is not matched here.
    """
    marker = Path(path) / ".git"
    try:
        if not marker.is_file():
            return False
        head = marker.read_text(encoding="utf-8", errors="replace")[:1024]
    except OSError:
        return False
    if not head.startswith("gitdir:"):
        return False
    return "/worktrees/" in head.replace("\\", "/")


#: Folders an install or a tool writes, never a project's own content.
DEPENDENCY_DIRS = frozenset({"node_modules", ".venv", "venv", "__pycache__"})

#: Files a run leaves behind rather than a person writes.
RESIDUE_SUFFIXES = frozenset({".log"})

#: A worktree leftover's name: `wt` set off by `-` or `_` at either end or both
#: (`_wt-pw1`, `site-studio-wt-boost`, `sites-csp-wt`). A name that only
#: contains the letters (`network`, `swt`) is not matched.
WORKTREE_NAME = re.compile(r"(?:^|[-_])wt(?:[-_]|$)", re.IGNORECASE)


def holds_only_residue(path: Path) -> bool:
    """A folder with no git and nothing in it but installed dependencies or logs.

    What a removed worktree leaves when something held it open: the checkout is
    gone and its `node_modules` stays, or a script's log folder outlives the
    worktree it logged. Scanned as projects they read as live code with no
    files (`app-wt-boost`, `app-wt-library`). An empty folder is not residue -- a project starts empty --
    and anything else at the top level, a dotfile included, makes it a project.
    The one empty folder that is residue is one named as a worktree leftover
    (`_wt-pw1`): a newly made project folder stays visible.
    """
    try:
        entries = list(os.scandir(path))
    except OSError:
        return False
    if not entries:
        return bool(WORKTREE_NAME.search(Path(path).name))
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                if entry.name.lower() not in DEPENDENCY_DIRS:
                    return False
            elif Path(entry.name).suffix.lower() not in RESIDUE_SUFFIXES:
                return False
        except OSError:
            return False
    return True
