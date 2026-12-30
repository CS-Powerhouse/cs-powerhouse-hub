"""The one way the scan modules read a project file as text or JSON.

Eight modules carried their own copy of the same four lines, and none of them
stripped a byte-order mark. Windows PowerShell 5.1 and Notepad write one, and
with it `json.loads` refuses the file outright and a `^#` heading pattern
misses line 1: a site's `site.json` lost its first port, a `package.json` read
as missing its scripts, a README lost its title. `utf-8-sig` reads a file with
or without the mark identically.

Never raises: an absent, unreadable or oversized file is None, which every
caller already treats as "not declared".
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ENCODING = "utf-8-sig"


def read_text(path: Path, max_bytes: int | None = None) -> str | None:
    """The file's text, or None when it is absent, unreadable or over `max_bytes`."""
    try:
        if max_bytes is not None and path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding=ENCODING, errors="replace")
    except OSError:
        return None


def read_json(path: Path, max_bytes: int | None = None) -> Any:
    """The file parsed as JSON, or None when it cannot be read or is not JSON."""
    text = read_text(path, max_bytes)
    if not text:
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):  # RecursionError: nested too deeply to read
        return None
