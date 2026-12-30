"""Whether npm version specs can agree on one version: `0.1.8` and `~0.1.8` do.

Shared package drift compared JS specs by spelling, so `0.8.4` against
`^0.8.4` read as a conflict though one install satisfies both (audit
11/23/2026). This reads the forms the manifests it was written against use -- an exact
version, `^`, `~`, `>=`, `>`, `<=`, `<`, optionally `v`-prefixed -- and
answers one question: is there a version every spec accepts? A spec it cannot
read (a git ref, `x`, an `||` union) makes the answer no, so an unreadable pin
is still shown rather than silently agreed with.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

#: Sixteen digits holds npm's largest number; `int` refuses text of several thousand.
_SPEC = re.compile(r"^(?P<operator>\^|~|>=|<=|>|<|=)?\s*v?(?P<version>\d{1,16}(?:\.\d{1,16}){0,2})$")

Triple = tuple[int, int, int]


def _triple(text: str) -> Triple:
    parts = [int(part) for part in text.split(".")]
    return tuple((parts + [0, 0])[:3])  # type: ignore[return-value]


@dataclass(frozen=True)
class NpmRange:
    """One spec as the half-open interval of versions it accepts."""

    lowest: Triple
    lowest_included: bool = True
    below: Triple | None = None
    highest: Triple | None = None

    @classmethod
    def parse(cls, spec: str) -> NpmRange | None:
        match = _SPEC.match((spec or "").strip())
        if match is None:
            return None
        operator, version = match.group("operator") or "=", _triple(match.group("version"))
        major, minor, patch = version
        if operator == "=":
            return cls(version, highest=version)
        if operator == "^":
            ceiling = ((major + 1, 0, 0) if major else (0, minor + 1, 0) if minor
                       else (0, 0, patch + 1))
            return cls(version, below=ceiling)
        if operator == "~":
            return cls(version, below=(major, minor + 1, 0))
        if operator in (">=", ">"):
            return cls(version, lowest_included=operator == ">=")
        if operator == "<":
            return cls((0, 0, 0), below=version)
        return cls((0, 0, 0), highest=version)   # <=

    def accepts(self, version: Triple) -> bool:
        if version < self.lowest or (version == self.lowest and not self.lowest_included):
            return False
        if self.below is not None and version >= self.below:
            return False
        return self.highest is None or version <= self.highest

    @staticmethod
    def agree(specs: Iterable[str]) -> bool:
        """True when one version satisfies every spec; False if any spec is unreadable."""
        ranges = [NpmRange.parse(spec) for spec in specs]
        if not ranges or any(found is None for found in ranges):
            return False
        candidates = {found.lowest for found in ranges} | {
            found.highest for found in ranges if found.highest is not None}
        return any(all(found.accepts(candidate) for found in ranges) for candidate in candidates)
