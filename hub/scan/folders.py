"""Folder names no scan walks into, whoever is walking.

A dependency folder, a virtual environment or a build output holds someone else's code, or
this repository's copied out. Its repositories are not the person's, and its documents
describe that other code. One list, so the repository scan and the documents check
cannot disagree about what counts.
"""

from __future__ import annotations

SKIPPED_NAMES = frozenset({"node_modules", "venv", ".venv", "__pycache__", "vendor", "dist", "build"})
