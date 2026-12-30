"""Pointers to a named section of another doc that the doc no longer has.

`drift.py`'s broken-link check covers a link to a *file*. The commoner drift
points at a *section*: `(PRACTICES.md, "Issue tracking for large
work")`, or "`## Doc health check` in PRACTICES.md". The file is still there, so
nothing looked broken, while the section had moved to another file in a split.
A review on 09/25/2026 found such pointers in the Hub's own docs and in agent
rulebooks; none had been reported.

Deliberately narrow, for the reason drift.py gives: a panel with a known false
positive teaches the reader to skim it.

* Three shapes count: a file name followed by a quoted section name, a file
  name within a few words of a backticked `## Heading`, and a Markdown link
  with a `#fragment`. Prose that merely mentions a file is not a pointer.
* A link's fragment must be an anchor GitHub gives the target: a heading's
  slug, numbered when the heading repeats, or an HTML `id` or `name`.
* A quoted name resolves if it matches a heading or a bold lead phrase, or if
  the words appear anywhere in the target, since a quotation of a sentence is
  not a claim about a heading. A `## Heading` pointer must match a heading.
* A target this check cannot find or read is skipped, not flagged. A heading
  that survives as a one-line "moved to" stub counts as present: it costs the
  reader one hop, which is what the stub is for.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from urllib.parse import unquote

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
#: A fenced block or an HTML comment, then a code span: text a reader sees as written, not as Markdown.
_BLOCKS = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)|<!--.*?-->", re.M | re.S)
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)", re.S)
#: An ATX heading, also inside a quote or a list item, or the underline that makes the lines above one.
_ATX = re.compile(r"^[ \t]*(?:(?:>|[-*+]|\d+\.)[ \t]+)*#{1,6}(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$")
_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_HTML_ANCHOR = re.compile(r"<[a-zA-Z][^<>]*?\s(?:id|name)\s*=\s*[\"']([^\"']+)[\"']")
_IMAGE = re.compile(r"!\[[^\]]*\](?:\([^)]*\)|\[[^\]]*\])")
_LINK_TEXT = re.compile(r"\[([^\]]*)\](?:\([^)]*\)|\[[^\]]*\])")
_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")
_UNDERSCORE_EMPHASIS = re.compile(r"(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)")
_EMOJI_NAME = re.compile(r":[a-z0-9_+-]+:")
#: A fragment that names lines of a file or a run of text on the page, not a section.
_NOT_A_SECTION = re.compile(r"^(?:l\d+(?:c\d+)?(?:-l\d+(?:c\d+)?)?$|:~:)")


def _normalize(text: str) -> str:
    """Case, markup, dash style and trailing punctuation are not part of a section's name.

    A heading typed with an em dash and a pointer typed with `--` name the same
    section; plain-text docs write the one, rendered headings the other.
    """
    text = text.replace("—", "--").replace("–", "--")
    return re.sub(r"\s+", " ", _MARKUP.sub("", text)).strip().lower().rstrip(".:,")


def _blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def without_code(text: str) -> str:
    """The text with code and comments blanked out, every position and line kept."""
    return _CODE_SPAN.sub(_blank, _BLOCKS.sub(_blank, text))


class HeadingAnchors:
    """The `#fragment`s GitHub offers on a rendered Markdown file."""

    def __init__(self, text: str) -> None:
        self._text = _BLOCKS.sub(_blank, text)

    def all(self) -> set[str]:
        anchors: set[str] = set()
        repeats: dict[str, int] = {}
        for heading in self._headings():
            rendered = self._rendered(heading)
            slug = self._slug(rendered)
            numbered = slug
            while numbered in anchors:
                repeats[slug] = repeats.get(slug, 0) + 1
                numbered = f"{slug}-{repeats[slug]}"
            anchors.add(numbered)
            # `:rocket:` is drawn as a picture, which leaves no letters in the anchor.
            anchors.add(self._slug(_EMOJI_NAME.sub("", rendered)))
        explicit = _HTML_ANCHOR.findall(_CODE_SPAN.sub(_blank, self._text))
        return anchors | {name.lower().removeprefix("user-content-") for name in explicit}

    def _headings(self) -> list[str]:
        found: list[str] = []
        paragraph: list[str] = []
        for line in self._text.split("\n"):
            line = line.rstrip("\r")
            atx = _ATX.match(line)
            if atx:
                found.append(atx.group(1) or "")
                paragraph = []
            elif paragraph and _UNDERLINE.match(line):
                found.append(" ".join(paragraph))
                paragraph = []
            elif line.strip():
                paragraph.append(line.strip())
            else:
                paragraph = []
        return found

    @staticmethod
    def _rendered(heading: str) -> str:
        """The heading as a reader sees it. Code keeps its underscores and angle brackets."""
        code: list[str] = []

        def hold(match: re.Match[str]) -> str:
            code.append(match.group(2).strip())
            return f"\x00{len(code) - 1}\x00"

        text = _CODE_SPAN.sub(hold, heading)
        text = _LINK_TEXT.sub(r"\1", _IMAGE.sub("", text))
        text = _UNDERSCORE_EMPHASIS.sub(r"\2", html.unescape(_TAG.sub("", text)))
        return re.sub("\x00(\\d+)\x00", lambda match: code[int(match.group(1))], text).strip()

    @staticmethod
    def _slug(text: str) -> str:
        kept = (c for c in text.lower()
                if c in " -" or unicodedata.category(c)[0] in "LMN" or unicodedata.category(c) == "Pc")
        return "".join(kept).replace(" ", "-")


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
        self._text = text

    @cached_property
    def _anchors(self) -> set[str]:
        return HeadingAnchors(self._text).all()

    def has_anchor(self, fragment: str) -> bool:
        wanted = unquote(fragment).lower().removeprefix("user-content-")
        return not wanted or bool(_NOT_A_SECTION.match(wanted)) or wanted in self._anchors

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
        self._indexes: dict[Path, tuple[tuple[int, int], SectionIndex | None]] = {}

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

    def has_anchor(self, target: Path, fragment: str) -> bool:
        """Whether a link to `target#fragment` lands. A target that cannot be read is not judged."""
        index = self._index_for(target)
        return index is None or index.has_anchor(fragment)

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
        try:
            state = target.stat()
        except OSError:
            return None
        # Read again once the file changes: this check outlives a scan, and a corrected heading must clear.
        stamp = (state.st_mtime_ns, state.st_size)
        if target not in self._indexes or self._indexes[target][0] != stamp:
            try:
                index = SectionIndex(target.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                index = None
            self._indexes[target] = (stamp, index)
        return self._indexes[target][1]
