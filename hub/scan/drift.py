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
  "not built yet" twice, while that panel was live and being used.
* **Moved section.** A doc points at a named section of another doc that no
  longer has it -- the file survived a split, the section did not. The rules
  for what counts are `sectionrefs.py`'s, not restated here.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from hub.scan import textfile
from hub.scan.sectionrefs import SectionPointerCheck

MAX_FILE_BYTES = 200_000

#: How long a "not built yet" claim may stand before it is worth re-reading.
PROMISE_STALE_DAYS = 30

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

#: A markdown link to somewhere in this repo. Absolute URLs, mail links and
#: in-page anchors are somebody else's problem; a bare relative target is a
#: promise that the file is here.
_LINK = re.compile(r"\[[^\]]*\]\(([^)\s#]+)\)")
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|#)", re.I)


class DriftDetector:
    """Reads one project's docs and reports claims that no longer hold."""

    def __init__(self, sections: SectionPointerCheck | None = None) -> None:
        self._sections = sections or SectionPointerCheck()

    def detect(self, path: Path, doc_paths: dict[str, str] | None) -> list[dict[str, Any]] | None:
        findings: list[dict[str, Any]] = []
        for label, relative in sorted((doc_paths or {}).items()):
            if not str(relative).lower().endswith(".md"):
                continue
            document = path / relative
            text = self._read(document)
            if not text:
                continue
            findings.extend(self._broken_links(path, document, label, relative, text))
            findings.extend(self._aged_promises(document, label, relative, text))
            findings.extend(self._moved_sections(document, label, relative, text))
        return findings or None

    @staticmethod
    def _exists_as_written(base: Path, target: str) -> bool:
        """Whether `target` exists under `base` with every name's case as written.

        Windows matches names case-insensitively and GitHub does not, so
        `exists()` passed a link to `docs/mission.md` beside `docs/MISSION.md`
        that is broken for everyone reading the repository online.
        """
        current = base
        for part in Path(target).parts:
            if part in (".", "/", "\\"):
                continue
            if part == "..":
                current = current.parent
                continue
            try:
                if part not in os.listdir(current):
                    return False
            except OSError:
                return False
            current = current / part
        return True

    def _broken_links(self, root: Path, document: Path, label: str, relative: str,
                      text: str) -> Iterator[dict[str, Any]]:
        seen = set()
        for match in _LINK.finditer(text):
            target = match.group(1).strip()
            if not target or _EXTERNAL.match(target) or target in seen:
                continue
            seen.add(target)
            # Relative to the document, which is what a reader's click does.
            if self._exists_as_written(document.parent, target) or self._exists_as_written(root, target):
                continue
            if self._is_site_route(root, target):
                continue
            yield {
                "kind": "broken-link",
                "doc": label,
                "doc_path": relative,
                "detail": target,
                "why": "linked from this doc, nothing there to open",
            }

    @staticmethod
    def _is_site_route(root: Path, target: str) -> bool:
        """A root-relative link in a site's doc names a page, not a file.

        Every site's DESIGN_SYSTEM.md links `/design-system`, its live page, and
        this reported all six as broken because it looked for a file at the
        repository root. An Astro page is `src/pages/<route>` as a folder or a
        `.astro`/`.md` file; a static asset is under `public/`.
        """
        if not target.startswith("/") or target.startswith("//"):
            return False
        route = target.strip("/").split("#", 1)[0].split("?", 1)[0]
        if not route:
            return True
        pages = root / "src" / "pages" / route
        return (pages.is_dir() or pages.with_suffix(".astro").is_file()
                or pages.with_suffix(".md").is_file() or (root / "public" / route).exists())

    def _aged_promises(self, document: Path, label: str, relative: str, text: str) -> Iterator[dict[str, Any]]:
        match = _PROMISE.search(text)
        if not match:
            return
        try:
            age_days = (time.time() - document.stat().st_mtime) / 86400
        except OSError:
            return
        if age_days < PROMISE_STALE_DAYS:
            return
        yield {
            "kind": "aged-promise",
            "doc": label,
            "doc_path": relative,
            "detail": text[match.start():match.end()],
            "why": f"still says this after {int(age_days)} days",
        }

    def _moved_sections(self, document: Path, label: str, relative: str, text: str) -> Iterator[dict[str, Any]]:
        for pointer in self._sections.broken(document, text):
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
