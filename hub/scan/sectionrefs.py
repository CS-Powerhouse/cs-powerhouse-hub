"""Pointers to a named section of another doc that the doc no longer has.

`drift.py`'s broken-link check covers a link to a *file*. The commoner drift
points at a *section*: `(PRACTICES.md, "Issue tracking for large
work")`, or "`## Doc health check` in PRACTICES.md". The file is still there, so
nothing looked broken, while the section had moved to another file in a split.
A review on 09/25/2026 found such pointers in the Hub's own docs and in agent
rulebooks; none had been reported.

Deliberately narrow, for the reason drift.py gives: a panel with a known false
positive teaches the reader to skim it.

* Only two shapes count: a file name followed by a quoted section name, and a
  file name within a few words of a backticked `## Heading`. Prose that merely
  mentions a file is not a pointer.
* A quoted name resolves if it matches a heading or a bold lead phrase, or if
  the words appear anywhere in the target, since a quotation of a sentence is
  not a claim about a heading. A `## Heading` pointer must match a heading.
* A target this check cannot find or read is skipped, not flagged. A heading
  that survives as a one-line "moved to" stub counts as present: it costs the
  reader one hop, which is what the stub is for.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

#: A path prefix is part of the name: `gcp/README.md` is not the README beside the
#: document, and dropping it sent the check to the wrong file (09/26/2026).
_FILE = r"((?:[\w.-]+/)*[A-Z][A-Z_]+\.md)"
#: `NAME.md`, "Section" -- also `NAME.md`'s "Section" and `NAME.md`, section "X".
_QUOTED = re.compile(
    r"`?\b" + _FILE + r"`?(?:'s)?\s*[,:]?\s*(?:section\s+)?[\"“]([^\"”\n]{3,90})[\"”]"
)
#: "`## Heading` in NAME.md" and "NAME.md's `## Heading`". Only a joining word or
#: possessive may link them: allowing any words between let a heading pair with
#: the next file named in the sentence rather than the one it belongs to.
_HEADING_BEFORE = re.compile(r"`#{2,6} ([^`\n]{3,90})`\s+(?:in|of|from)\s+`?\b" + _FILE)
_HEADING_AFTER = re.compile(r"`?\b" + _FILE + r"`?(?:'s|,)?\s+`#{2,6} ([^`\n]{3,90})`")
_HEADING_LINE = re.compile(r"^#{1,6}\s+(.*)$", re.M)
_BOLD = re.compile(r"\*\*([^*\n]{3,200})\*\*")
_MARKUP = re.compile(r"[`*_“”\"'’]")


def _normalize(text: str) -> str:
    """Case, markup, dash style and trailing punctuation are not part of a section's name.

    A heading typed with an em dash and a pointer typed with `--` name the same
    section; plain-text docs write the one, rendered headings the other.
    """
    text = text.replace("—", "--").replace("–", "--")
    return re.sub(r"\s+", " ", _MARKUP.sub("", text)).strip().lower().rstrip(".:,")


@dataclass(frozen=True)
class SectionPointer:
    """One reference from a document to a named section of another."""

    target: str
    section: str
    line: int
    heading_only: bool


class SectionIndex:
    """What a target document offers to be pointed at: headings, bold leads, body."""

    def __init__(self, text: str) -> None:
        self._headings = [_normalize(h) for h in _HEADING_LINE.findall(text)]
        self._leads = [_normalize(b) for b in _BOLD.findall(text)]
        self._body = _normalize(text)

    def has(self, pointer: SectionPointer) -> bool:
        wanted = _normalize(pointer.section)
        if any(h == wanted or h.startswith(wanted) for h in self._headings):
            return True
        if pointer.heading_only:
            return False
        return any(wanted in label for label in self._leads) or wanted in self._body


class SectionPointerCheck:
    """Reports section pointers whose target document has no such section.

    `search_roots` are the directories a bare file name falls back to after the
    pointing document's own folder, its parent and its `docs/` -- in practice
    the standing files, which is where most pointers on this drive lead.
    """

    def __init__(self, search_roots: tuple[Path, ...] = ()) -> None:
        self._search_roots = search_roots
        self._indexes: dict[Path, SectionIndex | None] = {}

    @staticmethod
    def pointers(text: str) -> list[SectionPointer]:
        found = []
        for match in _QUOTED.finditer(text):
            found.append(SectionPointer(match.group(1), match.group(2),
                                        text.count("\n", 0, match.start()) + 1, False))
        for pattern, file_group, section_group in ((_HEADING_BEFORE, 2, 1),
                                                   (_HEADING_AFTER, 1, 2)):
            for match in pattern.finditer(text):
                found.append(SectionPointer(match.group(file_group),
                                            match.group(section_group),
                                            text.count("\n", 0, match.start()) + 1, True))
        return found

    def broken(self, document: Path, text: str) -> list[SectionPointer]:
        broken = []
        for pointer in self.pointers(text):
            index = self._index_for(self._resolve(pointer.target, document))
            if index is not None and not index.has(pointer):
                broken.append(pointer)
        return broken

    def _resolve(self, name: str, document: Path) -> Path | None:
        here = document.parent
        for folder in (here, here.parent, here / "docs", *self._search_roots):
            candidate = folder / name
            if candidate.is_file():
                return candidate
        return None

    def _index_for(self, target: Path | None) -> SectionIndex | None:
        if target is None:
            return None
        if target not in self._indexes:
            try:
                self._indexes[target] = SectionIndex(target.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                self._indexes[target] = None
        return self._indexes[target]
