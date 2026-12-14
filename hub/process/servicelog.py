"""Per-service log files under the hub's data directory.

Output goes to a file rather than through a pipe to the hub, and that is a
correctness requirement rather than a convenience. A detached child writing to
a pipe whose read end belongs to the hub dies of a broken pipe the moment the
hub exits -- which would silently undo the whole point of children that
outlive their control plane. A file handle the child owns has no such coupling,
and has the side benefit that a restarted hub can still read what a service
logged before the restart.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO, Any

from sturdykit.atomic_file import AtomicFile

from hub.process import lognoise

MAX_TAIL_BYTES = 64_000

# How far back one page of `tail_lines` will read looking for enough useful
# lines before giving up and returning what it found. Health-probe noise can
# run to thousands of consecutive lines -- 3,008 of one 3,049-line file -- so
# a page that only read a few KB would come back empty and look like a log
# with nothing in it. Bounded so a pathological file cannot stall a request.
REVERSE_BLOCK_BYTES = 64_000
REVERSE_MAX_BYTES = 4_000_000
ROTATE_ABOVE_BYTES = 4_000_000

# How much of a pruned log is kept. Generous, because pruning removes the
# heartbeat first and only trims by age once that has not been enough --
# 30,135 of cs-powerhouse's 50,146 lines were heartbeat, so for most files
# this cap is never reached.
KEEP_LINES = 20_000

# A rotated `.log.1` and a leftover from an interrupted prune are both dead
# weight; nothing reads either after this long.
STALE_AFTER_SECONDS = 30 * 86_400

# At most this often. A sweep rewrites every eligible file, and running it on
# every probe tick would cost more than the noise does.
PRUNE_EVERY_SECONDS = 3_600

# Seconds waited between tries when Windows refuses to replace a log: five tries
# in under a second, not sturdykit's default ten. A refusal means a service
# started mid-sweep and holds the file, so the sweep skips it rather than waiting.
PRUNE_REPLACE_DELAYS: tuple[float, ...] = (0.2,) * 4
UNSAFE = re.compile(r"[^a-z0-9._-]+")

# How much of a service id's readable slug a log name keeps, and how much of
# its hash follows it. The hash is what makes the name unique; the slug is only
# there so a person listing the folder can tell the files apart.
SLUG_CHARS = 160
ID_HASH_CHARS = 12


class LogStore:
    """Owns the `logs/` directory and one file per service.

    `sleep` is the pause between refused replaces while pruning, injectable so a
    test can refuse every try without waiting.
    """

    def __init__(self, directory: Path, *, sleep: Callable[[float], None] = time.sleep) -> None:
        self._dir = Path(directory) / "logs"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._sleep = sleep

    @property
    def directory(self) -> Path:
        return self._dir

    def path_for(self, service_id: str) -> Path:
        """The service's own log file: a readable slug, then a hash of the exact id.

        The slug alone folded different ids into one file -- `shop::web-api`
        and `shop-web::api` both became `shop-web-api.log`, so two services
        wrote into, and rotated, each other's log. The hash keeps every id apart.
        """
        service_id = str(service_id)
        digest = hashlib.sha256(service_id.encode("utf-8")).hexdigest()[:ID_HASH_CHARS]
        return self._dir / f"{self._slug(service_id)[:SLUG_CHARS]}-{digest}.log"

    def legacy_path_for(self, service_id: str) -> Path:
        """Where a log lived before names carried a hash (0.1.1 and earlier)."""
        return self._dir / f"{self._slug(str(service_id))[:180]}.log"

    @staticmethod
    def _slug(service_id: str) -> str:
        return UNSAFE.sub("-", service_id.lower()).strip("-")

    def _readable_path(self, service_id: str) -> Path:
        """The file to read: the service's own, or the old shared name until it is moved.

        A service started before an upgrade keeps writing to the old name until
        it is restarted (it holds that file open), so the viewer reads it there.
        """
        path = self.path_for(service_id)
        legacy = self.legacy_path_for(service_id)
        return legacy if not path.exists() and legacy.exists() else path

    @staticmethod
    def _adopt_legacy(legacy: Path, path: Path) -> None:
        """Move an old-named log (and its rotation) to the new name, at launch.

        Launch is the one moment nothing holds the file (see `open_for_append`).
        If two services shared the old name, the first one launched takes the
        file, which already held both services' lines.
        """
        if path.exists() or not legacy.exists():
            return
        for old, new in ((legacy, path), (legacy.with_suffix(".log.1"), path.with_suffix(".log.1"))):
            try:
                if old.exists() and not new.exists():
                    old.rename(new)
            except OSError:
                pass

    def open_for_append(self, service_id: str) -> tuple[Path, IO[bytes]]:
        """A handle to hand to a child process as its stdout and stderr.

        Rotation happens here, at launch, and nowhere else -- which looks like
        a gap (a service running for a week grows its log unchecked) and is
        actually the only point at which it is possible. Python opens the file
        without FILE_SHARE_DELETE, so while a child holds the handle Windows
        refuses to rename it: error 32, sharing violation. Launch is the one
        moment nothing has it open. A periodic rotator would fail silently
        against every service it was written for.
        """
        path = self.path_for(service_id)
        self._adopt_legacy(self.legacy_path_for(service_id), path)
        self._rotate_if_large(path)
        return path, path.open("ab")

    @staticmethod
    def _rotate_if_large(path: Path) -> None:
        try:
            if path.stat().st_size <= ROTATE_ABOVE_BYTES:
                return
        except OSError:
            return
        previous = path.with_suffix(".log.1")
        try:
            previous.unlink(missing_ok=True)
            path.rename(previous)
        except OSError:
            pass

    # ---- pruning -------------------------------------------------------

    def prune(self, path: Path) -> int:
        """Rewrite one log without its heartbeat, keeping the newest lines.

        **Only safe on a file nothing has open**, for the same reason
        rotation is only possible at launch: Python opens these without
        FILE_SHARE_DELETE, so while a child holds the handle Windows refuses
        to replace the file -- error 32. sturdykit's byte write retries that
        for under a second (`PRUNE_REPLACE_DELAYS`) and then gives up; beyond
        that it is not worked around here, it
        is the caller's precondition, and the failure is caught rather than
        raised so a service that started mid-sweep costs a skipped file rather
        than a crashed thread.

        Returns how many lines were removed, so the sweep can report a number
        rather than claiming to have done something unquantified.
        """
        try:
            original = path.read_bytes()
        except OSError:
            return 0
        lines = original.splitlines(keepends=True)
        kept = [line for line in lines
                if not lognoise.is_noise(line.decode("utf-8", errors="replace"))]
        # Age is the second cut, not the first: dropping the heartbeat is
        # lossless in every way that matters, and truncating history is not,
        # so it only happens to a file that is still oversized without it.
        if len(kept) > KEEP_LINES:
            kept = kept[-KEEP_LINES:]
        removed = len(lines) - len(kept)
        if not removed:
            return 0
        try:
            # Bytes as read, so a line that is not UTF-8 survives the rewrite.
            AtomicFile(path, delays=PRUNE_REPLACE_DELAYS, sleep=self._sleep).write_bytes(b"".join(kept))
        except OSError:
            # Held open past the retries, or the disk said no. The original is
            # untouched and the partial file already removed.
            return 0
        return removed

    def sweep(self, held: Iterable[str] = ()) -> dict[str, int]:
        """Prune every log nothing is writing to, and delete the dead ones.

        `held` is the set of service ids the hub currently has running, whose
        files it is holding open. Everything else in the directory is fair
        game: a service the hub did not launch does not write here at all, so
        the running records are the whole of the exclusion.

        Returns `{"pruned": files, "lines": count, "deleted": files}` -- the
        sweep is silent otherwise, and a maintenance task that reports nothing
        cannot be told apart from one that never ran.
        """
        skip = {path.name for service_id in held or ()
                for path in (self.path_for(service_id), self.legacy_path_for(service_id))}
        cutoff = time.time() - STALE_AFTER_SECONDS
        pruned, lines, deleted = 0, 0, 0
        try:
            entries = list(self._dir.iterdir())
        except OSError:
            return {"pruned": 0, "lines": 0, "deleted": 0}
        for entry in entries:
            if not entry.is_file():
                continue
            try:
                modified = entry.stat().st_mtime
            except OSError:
                continue
            # A rotated copy, or a log nobody has written to in a month. The
            # live file of a service that simply has not run lately is not
            # stale -- it is the record of the last time it did -- so only
            # rotations and leftovers from the pruner itself are deleted.
            if entry.suffix in (".1", ".pruning") and modified < cutoff:
                try:
                    entry.unlink()
                    deleted += 1
                except OSError:
                    pass
                continue
            if entry.suffix != ".log" or entry.name in skip:
                continue
            removed = self.prune(entry)
            if removed:
                pruned += 1
                lines += removed
        return {"pruned": pruned, "lines": lines, "deleted": deleted}

    def read(self, service_id: str, offset: int = 0, limit: int = MAX_TAIL_BYTES) -> dict[str, Any]:
        """Return a chunk from `offset`, plus where the reader should resume.

        A negative or oversized offset resets to the tail rather than erroring:
        the file may have rotated between two polls, and a log viewer that
        breaks when that happens is worse than one that skips a little.
        """
        path = self._readable_path(service_id)
        try:
            size = path.stat().st_size
        except OSError:
            return {"text": "", "offset": 0, "size": 0}

        start = offset if 0 <= offset <= size else max(0, size - limit)
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                chunk = handle.read(limit)
        except OSError:
            return {"text": "", "offset": size, "size": size}
        return {
            "text": chunk.decode("utf-8", errors="replace"),
            "offset": start + len(chunk),
            "size": size,
        }

    @staticmethod
    def _past_carried_line(cursor: int, carry: bytes, end: int) -> int:
        """Where the next page ends when the scan cap, not the line count, ended this one.

        The cap stops with a line's head still unread: `carry` is its tail,
        never shown. Ending the next page after it brings the line back whole.
        A single line longer than the whole cap would end there again forever,
        so that one is still cut at `cursor`.
        """
        resume = cursor + len(carry)
        return resume if carry and resume < end else cursor

    def tail_lines(self, service_id: str, limit: int = 20, before: int | None = None,
                   include_noise: bool = False) -> dict[str, Any]:
        """The last `limit` useful lines ending at `before`, newest page first.

        Paged backwards rather than forwards because the question a log
        answers is "what happened most recently", and the front of a 3.4 MB
        file is the least interesting part of it. `before` is the byte offset
        this page ends at -- pass back the `next_before` of the previous page
        to walk further into the past, which is what a viewer does when it is
        scrolled to the top.

        `dropped` is the number of heartbeat lines skipped to assemble the
        page. Reported rather than swallowed: a viewer that quietly hides
        thousands of lines is misrepresenting what the log contains.
        """
        path = self._readable_path(service_id)
        try:
            size = path.stat().st_size
        except OSError:
            return {"lines": [], "next_before": 0, "exhausted": True,
                    "dropped": 0, "size": 0}

        end = size if before is None else max(0, min(int(before), size))
        lines, dropped, scanned = [], 0, 0
        cursor = end
        # Where the next page should end. Tracked separately from `cursor`,
        # which only moves in whole blocks: a page that fills in the middle of
        # a block leaves the rest of that block unread, and reporting the
        # block's start as the resume point would silently skip every line
        # between the two. That is how the first version lost 90 lines of a
        # 100-line file and then reported the file exhausted.
        stop_at = cursor
        # A line split across two blocks: the head of the block just read is
        # the tail of a line whose start is in the block before it, so it is
        # carried rather than emitted as a line of its own.
        carry = b""
        full = False
        try:
            with path.open("rb") as handle:
                while cursor > 0 and not full and scanned < REVERSE_MAX_BYTES:
                    step = min(REVERSE_BLOCK_BYTES, cursor)
                    cursor -= step
                    scanned += step
                    handle.seek(cursor)
                    block = handle.read(step) + carry
                    parts = block.split(b"\n")
                    # Where each part begins, as an absolute file offset, so a
                    # page that stops mid-block can say exactly where.
                    starts, at = [], cursor
                    for part in parts:
                        starts.append(at)
                        at += len(part) + 1
                    # The first part is incomplete unless we reached the start
                    # of the file, in which case there is nothing before it.
                    if cursor > 0:
                        carry = parts.pop(0)
                        starts.pop(0)
                    else:
                        carry = b""
                    stop_at = cursor
                    for index in range(len(parts) - 1, -1, -1):
                        text = parts[index].decode("utf-8", errors="replace").rstrip("\r")
                        if not text.strip():
                            continue
                        if not include_noise and lognoise.is_noise(text):
                            dropped += 1
                            continue
                        lines.append(text)
                        if len(lines) >= limit:
                            stop_at = starts[index]
                            full = True
                            break
        except OSError:
            return {"lines": [], "next_before": 0, "exhausted": True,
                    "dropped": 0, "size": size}
        cursor = stop_at if full else self._past_carried_line(cursor, carry, end)

        # `cursor` is where the next page should end: the start of the last
        # line shown, or the end of a line the scan cap left unread.
        lines.reverse()
        return {
            "lines": lines,
            "next_before": cursor,
            "exhausted": cursor <= 0,
            "dropped": dropped,
            "size": size,
        }
