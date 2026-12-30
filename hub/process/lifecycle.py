"""Service crash detection, alert lifecycle management, and process adoption."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

from hub.process import winjob
from hub.process.probes import was_reused

CRASH_ALERT_TTL_SECONDS: float = 30 * 60


class ProcessLifecycle:
    """Manages service crash detection, alert lifecycle, and restart adoption."""

    TTL_SECONDS = CRASH_ALERT_TTL_SECONDS

    @classmethod
    def filter_crashes(
        cls,
        crashed: dict[str, Any] | None,
        ttl_seconds: float = CRASH_ALERT_TTL_SECONDS,
    ) -> dict[str, Any]:
        """Filter crash alerts to recent ones within the TTL window."""
        cutoff = time.time() - ttl_seconds
        return {
            service_id: record for service_id, record in cls._mapping(crashed).items()
            if cls._number(cls._mapping(record).get("crashed_at")) >= cutoff
        }

    @staticmethod
    def _mapping(value: Any) -> dict[str, Any]:
        """`value` when it is an object; supervised.json is a file, so it may hold anything."""
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _number(value: Any) -> float:
        """`value` when it is a usable number, else 0."""
        try:
            return value if isinstance(value, (int, float)) and math.isfinite(value) else 0
        except OverflowError:  # a whole number too large for a float
            return 0

    @staticmethod
    def port_still_served(record: dict[str, Any], listening: dict[int, Any]) -> bool:
        """Is this record's declared port still bound by something?"""
        port = record.get("port")
        return port is not None and listening.get(port) is not None

    @classmethod
    def still_answering(cls, record: dict[str, Any], listening: dict[int, Any]) -> bool:
        """Is anything at all still standing behind this record?"""
        pid = record.get("pid")
        return ((winjob.alive(pid) and not was_reused(pid, record.get("started_at")))
                or cls.port_still_served(record, listening))

    @classmethod
    def record_exits(
        cls,
        store: Any,
        jobs: dict[str, Any],
        running: dict[str, Any],
        gone: list[tuple[str, dict[str, Any]]],
        log_tail_fn: Callable[[str], str],
        ttl_seconds: float = CRASH_ALERT_TTL_SECONDS,
    ) -> None:
        """Persist one reconciliation: what is still running, what ended."""
        data = store.supervised.read()
        when = time.time()
        crashed = cls.filter_crashes(data.get("crashed"), ttl_seconds)
        last_exit = dict(cls._mapping(data.get("last_exit")))
        for service_id, record in gone:
            tail = log_tail_fn(service_id)
            crashed[service_id] = {**record, "crashed_at": when, "log_tail": tail}
            previous = cls._mapping(last_exit.get(service_id))
            last_exit[service_id] = {
                "crashed_at": when,
                "first_at": previous.get("first_at", when),
                "count": int(cls._number(previous.get("count"))) + 1,
                "first_line": (tail or "").strip().splitlines()[0][:200]
                if (tail or "").strip() else "",
            }
            winjob.close(jobs.pop(service_id, None))
        store.supervised.write({**data, "running": running, "crashed": crashed, "last_exit": last_exit})

    @classmethod
    def clear_crash(cls, store: Any, service_id: str) -> bool:
        """Forget a crash alert in the supervised store."""
        data = store.supervised.read()
        crashed = data.get("crashed") or {}
        if service_id not in crashed:
            return False
        crashed.pop(service_id, None)
        store.supervised.write({**data, "crashed": crashed})
        return True

    @classmethod
    def reconcile_adoption(
        cls,
        records: dict[str, Any],
        listening: dict[int, Any] | None,
        described: dict[int, Any] | None,
        is_ours_fn: Callable[[dict[str, Any] | None, dict[str, Any] | None], bool],
    ) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
        """Determine which inherited records are still ours and which ended.

        `described` None means the process query could not run: nothing is
        then known to have ended, so every record is kept, as an unreadable
        port sweep already is.
        """
        if described is None:
            return dict(records), []
        kept: dict[str, Any] = {}
        ended: list[tuple[str, dict[str, Any]]] = []
        for key, record in records.items():
            if (is_ours_fn(described.get(record.get("pid")), record)
                    or listening is None or cls.port_still_served(record, listening)):
                kept[key] = record
            else:
                ended.append((key, record))
        return kept, ended
