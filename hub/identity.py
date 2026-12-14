"""What this edition calls itself, in the page and where the operating system can see it.

The one thing that has to differ between two editions of this program running on one
machine is the name their kernel objects carry, or each would claim the other's job
objects. So that name lives here, apart from the code the editions have in common.
"""

#: The product's name, as the page and the console show it.
PRODUCT_NAME = "CS Powerhouse Hub"

#: This release's version. `pyproject.toml` carries the same number (a test holds them equal), because the
#: installer and the package builder read it there and the running app cannot count on that file being present.
VERSION = "0.1.2"

#: Prefix of every named job object (`hub/process/winjob.py`). Changing it orphans
#: the jobs of services already running, so it is fixed for the life of an edition.
JOB_NAME_PREFIX = r"Local\cs-powerhouse-hub-"

#: Whether hygiene reports a repository whose .gitignore lacks `.claude/worktrees/`. Off here: a stranger's repositories have no `.claude`, so the line would be noise.
FLAGS_MISSING_WORKTREE_IGNORE = False
