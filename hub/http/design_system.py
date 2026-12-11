"""Whether this launch serves the design-system page, and the header entry that links to it.

One switch decides both (`Settings.design_system_page`, read from `DESIGN_SYSTEM_PAGE`): on, the page
is served at `/design-system` and the main page's header carries its "Design system" entry; off, the
page's files are not served and the entry is taken out of each page as it is served. The entry is the
element marked `data-design-system-entry`, so a page names its own entry rather than this module
guessing at its markup.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: The files that make up the design-system page; none is served while the switch is off.
PAGE_FILES = frozenset({"design-system.html", "design-system.js"})

#: The element a page marks as its "Design system" entry, with the line it sits on.
_ENTRY = re.compile(rb"[ \t]*<(\w+)\b[^>]*\bdata-design-system-entry\b[^>]*>.*?</\1>[ \t]*\r?\n?", re.S)


@dataclass(frozen=True)
class DesignSystemPage:
    """The design-system page switch, and what it does to the files served."""

    enabled: bool = True

    def serves(self, file_name: str) -> bool:
        """Whether a file in the static folder may be served: the page's own files only while on."""
        return self.enabled or file_name not in PAGE_FILES

    def render(self, file_name: str, body: bytes) -> bytes:
        """A file's body as served: an HTML page loses its "Design system" entry while off."""
        if self.enabled or not file_name.endswith(".html"):
            return body
        return _ENTRY.sub(b"", body)
