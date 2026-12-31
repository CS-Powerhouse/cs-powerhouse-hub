"""Detect docs that have stopped describing reality.

`mission.py` already answers "has this MISSION.md gone untouched while the code
moved on", which is a question about timestamps. `interfaces.py` answers
"do two projects describe the same contract the same way", which is a question
about declarations. Neither can see the third kind of drift, which is the one
that actually bit this week: a doc that is recently edited, internally
consistent, and simply no longer true.

Two checks, both deliberately narrow. A panel carrying a known false positive
teaches the reader to skim it, and then the real finding is skimmed too -- so
precision matters more here than coverage.

* **Broken link.** A doc links to a relative path that is not there. Links are
  used because the reader is meant to follow them, so a dead one is wrong
  whatever the surrounding prose says.

  A first version flagged any backticked path instead, and every one of its
  twenty findings across seven projects was a false positive: docs legitimately
  name files in *other* repos ("its `app/services/wordpress/staging.py`"),
  illustrative examples ("e.g. `notes/2026-08-27-block-schema.md`"), and
  conventions a project reads in others (`.claude/launch.json`). Prose about a
  path is not a claim that the path is here; a link is.
* **Aged promise.** A doc asserts something does not exist yet, and has said so
  for long enough that it probably does. One MISSION described a panel as
  "not built yet" twice, while that panel was live and being used. Its age is
  when git says the line was written, which a fresh clone keeps; the file's own
  date stands in only where git has no answer.
* **Moved section.** A doc points at a named section of another doc, or links
  to a `#fragment` of one, that no longer has it -- the file survived a split,
  the section did not. The rules for what counts are `sectionrefs.py`'s, not
  restated here.

A document is somebody else's text, so two limits hold. No link is followed out
of the repository, and none by a path that could name another machine: asking
whether `\\\\host\\share` exists contacts the host. And one project's documents
get `DOCUMENT_BUDGET_SECONDS`; whatever is left when they run out is reported as
not read, never as clean.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from hub.scan import textfile
from hub.scan.gitrun import GitCommand
from hub.scan.sectionrefs import SectionPointerCheck, without_code

MAX_FILE_BYTES = 200_000

#: How long one project's documents may take, git's blame included.
DOCUMENT_BUDGET_SECONDS = 30

#: How long a "not built yet" claim may stand before it is worth re-reading.
PROMISE_STALE_DAYS = 30

#: One file's blame walks its whole history, which in an old repository takes seconds.
BLAME_TIMEOUT_SECONDS = 15
_BLAME_HEADER = re.compile(r"^[0-9a-f]{40,64} \d+ (\d+)")

#: Phrases that assert something does not exist. Kept tight on purpose: words
#: like "planned" or "eventual" also appear in Interfaces blocks as legitimate
#: status values, and flagging those would be noise rather than drift.
PROMISE_PATTERNS = [
    r"not yet built",
    r"not built yet",
    r"not yet implemented",
    r"not implemented yet",
    r"does not exist yet",
    r"doesn.t exist yet",
    r"coming soon",
]
_PROMISE = re.compile("|".join(PROMISE_PATTERNS), re.I)

#: What comes just before a phrase that asserts nothing about this project: a case
#: being described ("a name that does not exist yet") or words being quoted.
_NOT_A_CLAIM = re.compile(r"(?:\b(?:that|which|something|whose\s+\S+)(?:\s+(?:is|are))?\s+|[\"\u201c])$", re.I)
_LEAD_IN_CHARS = 40

#: A markdown link to somewhere in this repo. Absolute URLs, mail links and
#: in-page anchors are somebody else's problem; a bare relative target is a
#: promise that the file is here.
_LINK = re.compile(r"\[[^\[\]]{0,1000}\]\(([^)\s#]{1,1000})(?:#([^)\s]{0,1000}))?\)")
_MARKDOWN_SUFFIXES = (".md", ".markdown")
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|#)", re.I)
#: A drive or a stream name, once percent escapes are undone. With a backslash, it is never a link to follow.
_DRIVE = re.compile(r"^/*[a-z]:", re.I)


class DriftDetector:
    """Reads one project's docs and reports claims that no longer hold."""

    def __init__(self, sections: SectionPointerCheck | None = None, git: GitCommand | None = None,
                 budget: float = DOCUMENT_BUDGET_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._sections = sections or SectionPointerCheck()
        self._git = git or GitCommand(BLAME_TIMEOUT_SECONDS)
        self._budget = budget
        self._clock = clock

    def detect(self, path: Path, doc_paths: dict[str, str] | None) -> list[dict[str, Any]] | None:
        findings: list[dict[str, Any]] = []
        deadline = self._clock() + self._budget

        def out_of_time() -> bool:
            return self._clock() > deadline

        unread: list[tuple[str, str]] = []
        for label, relative in sorted((doc_paths or {}).items()):
            if not str(relative).lower().endswith(".md"):
                continue
            if out_of_time():
                unread.append((label, relative))
                continue
            document = path / relative
            text = self._read(document)
            if not text:
                continue
            findings.extend(self._broken_links(path, document, label, relative, text, out_of_time))
            if not out_of_time():
                findings.extend(self._aged_promises(document, label, relative, text))
                findings.extend(self._moved_sections(document, label, relative, text, out_of_time))
            # Each step stops short once time is up, so this one was read in part at most.
            if out_of_time():
                unread.append((label, relative))
        findings.extend(self._not_read(unread))
        return findings or None

    def _not_read(self, unread: list[tuple[str, str]]) -> Iterator[dict[str, Any]]:
        for label, relative in unread:
            yield {
                "kind": "not-read",
                "doc": label,
                "doc_path": relative,
                "detail": relative,
                "why": f"not checked in full: this project's documents passed {self._budget:g}s",
            }

    @staticmethod
    def _exists_as_written(base: Path, target: str) -> bool:
        """Whether `target` exists under `base` with every name's case as written.

        Windows matches names case-insensitively and GitHub does not, so
        `exists()` passed a link to `docs/mission.md` beside `docs/MISSION.md`
        that is broken for everyone reading the repository online.
        """
        current = base
        for part in target.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                current = current.parent
                continue
            try:
                if part not in os.listdir(current):
                    return False
                current = current / part
                # A link to another machine is not opened, so it cannot be vouched for.
                if os.path.islink(current) and os.readlink(current).removeprefix("\\\\?\\").startswith(("\\\\", "UNC")):
                    return False
            except OSError:
                return False
        return True

    @staticmethod
    def _followable(target: str) -> bool:
        """Whether a link's target can be looked up at all without leaving this machine's own tree."""
        return not ("\\" in target or "\0" in target or _DRIVE.match(target))

    @staticmethod
    def _within(root: Path, path: str) -> bool:
        """Whether `path` is inside `root` once its `..` are worked out, decided on the text alone."""
        top = os.path.normcase(os.path.abspath(root))
        inside = os.path.normcase(os.path.abspath(path))
        return inside == top or inside.startswith(top.rstrip(os.sep) + os.sep)

    def _readings(self, root: Path, document: Path, target: str) -> Iterator[tuple[Path, str]]:
        """(folder, path under it) for each way a link may be read that stays inside the repository."""
        bases = (root, document.parent) if target.startswith("/") else (document.parent, root)
        for written in dict.fromkeys((target, unquote(target))):
            if not self._followable(written):
                continue
            for base in bases:
                relative = written.lstrip("/")
                if self._within(root, os.path.join(base, relative)):
                    yield base, relative

    def _leads_outside(self, root: Path, document: Path, target: str) -> bool:
        """A well-formed link to somewhere above the repository: not this check's to judge."""
        return self._followable(unquote(target)) and not any(self._readings(root, document, target))

    def _broken_links(self, root: Path, document: Path, label: str, relative: str, text: str,
                      out_of_time: Callable[[], bool]) -> Iterator[dict[str, Any]]:
        seen: set[tuple[str, str]] = set()
        missing: set[str] = set()
        prose = without_code(text)
        for match in _LINK.finditer(text):
            if out_of_time():
                return
            target, fragment = match.group(1).strip(), match.group(2) or ""
            # A link with a fragment is often an example of one, so it counts only outside code.
            if match.group(2) is not None:
                if prose[match.start()] != "[":
                    continue
                target = target.split("?", 1)[0]
            if not target or _EXTERNAL.match(target) or (target, fragment) in seen:
                continue
            seen.add((target, fragment))
            if self._leads_outside(root, document, target):
                continue
            found = self._linked_file(root, document, target)
            if found is None:
                if target in missing or self._is_site_route(root, target):
                    continue
                missing.add(target)
                yield {
                    "kind": "broken-link",
                    "doc": label,
                    "doc_path": relative,
                    "detail": target,
                    "why": "linked from this doc, nothing there to open",
                }
            elif (found.suffix.lower() in _MARKDOWN_SUFFIXES and found.is_file()
                  and not self._sections.has_anchor(found, fragment)):
                line = text.count("\n", 0, match.start()) + 1
                yield {
                    "kind": "moved-section",
                    "doc": label,
                    "doc_path": relative,
                    "detail": f"{target}#{fragment} (line {line})",
                    "why": "points at a section that file no longer has",
                }

    def _linked_file(self, root: Path, document: Path, target: str) -> Path | None:
        """What a link opens: beside the document, which is what a reader's click does, or from the root."""
        for base, written in self._readings(root, document, target):
            if self._exists_as_written(base, written):
                return base / written
        return None

    @staticmethod
    def _is_site_route(root: Path, target: str) -> bool:
        """A root-relative link in a site's doc names a page, not a file.

        Every site's DESIGN_SYSTEM.md links `/design-system`, its live page, and
        this reported all six as broken because it looked for a file at the
        repository root. An Astro page is `src/pages/<route>` as a folder or a
        `.astro`/`.md` file; a static asset is under `public/`.
        """
        if not target.startswith("/") or target.startswith("//") or not DriftDetector._followable(unquote(target)):
            return False
        route = target.strip("/").split("#", 1)[0].split("?", 1)[0]
        if not route:
            return True
        if ".." in route.split("/"):
            return False
        pages = root / "src" / "pages" / route
        return (pages.is_dir() or pages.with_suffix(".astro").is_file()
                or pages.with_suffix(".md").is_file() or (root / "public" / route).exists())

    def _aged_promises(self, document: Path, label: str, relative: str, text: str) -> Iterator[dict[str, Any]]:
        """The claim that has stood longest, so a newer one in the same doc never hides it."""
        matches = [match for match in _PROMISE.finditer(text)
                   if not _NOT_A_CLAIM.search(text[max(0, match.start() - _LEAD_IN_CHARS):match.start()])]
        if not matches:
            return
        try:
            modified = document.stat().st_mtime
        except OSError:
            return
        written = self._line_dates(document)
        dated = [(written.get(text.count("\n", 0, match.start()) + 1, modified), match) for match in matches]
        since, match = min(dated, key=lambda pair: pair[0])
        age_days = (time.time() - since) / 86400
        if age_days < PROMISE_STALE_DAYS:
            return
        yield {
            "kind": "aged-promise",
            "doc": label,
            "doc_path": relative,
            "detail": match.group(0),
            "why": f"still says this after {int(age_days)} days",
        }

    def _line_dates(self, document: Path) -> dict[int, float]:
        """When each line was written, by git's account; an uncommitted line counts as written now.

        Empty for a file git does not track, outside a repository, or when git does not answer.
        """
        # --no-textconv: a repository's own config must not get a program run by a scan.
        blame = self._git.output(document.parent, ["blame", "--line-porcelain", "--no-textconv", "--", document.name],
                                 strip=False)
        written: dict[int, float] = {}
        line = 0
        for row in (blame or "").split("\n"):
            header = _BLAME_HEADER.match(row)
            if header:
                line = int(header.group(1))
            elif row.startswith("author-time "):
                written[line] = float(row.split()[1])
        return written

    def _moved_sections(self, document: Path, label: str, relative: str, text: str,
                        out_of_time: Callable[[], bool]) -> Iterator[dict[str, Any]]:
        for pointer in self._sections.broken(document, text, out_of_time):
            yield {
                "kind": "moved-section",
                "doc": label,
                "doc_path": relative,
                "detail": f'{pointer.target}, "{pointer.section}" (line {pointer.line})',
                "why": "points at a section that file no longer has",
            }

    @staticmethod
    def _read(candidate: Path) -> str | None:
        return textfile.read_text(candidate, MAX_FILE_BYTES)


def drift_report(projects: Iterable[dict[str, Any]], hidden: Iterable[str] = ()) -> dict[str, Any]:
    """Build the Drift panel payload: docs that no longer describe reality.

    Self-clearing like every other panel here -- a row disappears when the doc
    is corrected or the file it names comes back, with no separate checklist to
    keep in sync.
    """
    hidden = set(hidden)
    rows = []
    for project in projects:
        if project.get("id") in hidden or project.get("archived"):
            continue
        findings = project.get("drift")
        if not findings:
            continue
        rows.append({
            "id": project.get("id"),
            "name": project.get("name"),
            "group": project.get("group"),
            "path": project.get("path"),
            "findings": findings,
            # This check compares prose against files on disk, so it reads the
            # working tree rather than the base branch -- see docsource.py.
            # The row says so when the tree is parked somewhere else.
            "doc_source": project.get("doc_source"),
        })
    rows.sort(key=lambda row: (-len(row["findings"]), row["name"] or ""))
    return {"rows": rows, "total": sum(len(row["findings"]) for row in rows)}
