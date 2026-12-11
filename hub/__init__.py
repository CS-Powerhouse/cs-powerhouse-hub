"""CS Powerhouse Hub: a local control panel for one machine's dev services and git repositories."""

from pathlib import Path

#: The folder this checkout runs from; the page's files are served from `static/` under it.
REPO_ROOT = Path(__file__).resolve().parents[1]
