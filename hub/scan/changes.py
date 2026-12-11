"""Compare two snapshots and describe what moved.

This is the "what changed since I last looked" panel. Because the dashboard
rescans on open rather than on a schedule, the previous snapshot is whenever you
last opened it -- which is exactly the window you want summarised.
"""

from __future__ import annotations

from typing import Any


class ChangeSet:
    """A structured diff between two portfolio snapshots."""

    @staticmethod
    def between(previous: Any, current: Any) -> dict[str, Any]:
        """What was added, removed and updated going from `previous` to `current`."""
        old = ChangeSet._index(previous)
        new = ChangeSet._index(current)

        added = [new[key]["name"] for key in new.keys() - old.keys()]
        removed = [old[key]["name"] for key in old.keys() - new.keys()]
        updated = []

        for key in new.keys() & old.keys():
            reasons = ChangeSet._reasons(old[key], new[key])
            if reasons:
                updated.append({"name": new[key]["name"], "path": new[key]["path"], "reasons": reasons})

        return {
            "since": previous.get("generated_at") if isinstance(previous, dict) else None,
            "added": sorted(added),
            "removed": sorted(removed),
            "updated": sorted(updated, key=lambda item: item["name"].lower()),
        }

    @staticmethod
    def _reasons(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
        reasons = []
        old_git = before.get("git") or {}
        new_git = after.get("git") or {}

        if old_git.get("hash") != new_git.get("hash") and new_git.get("hash"):
            reasons.append(f"new commit {new_git['hash']}")
        if old_git.get("branch") != new_git.get("branch") and new_git.get("branch"):
            reasons.append(f"branch -> {new_git['branch']}")

        old_dirty = old_git.get("dirty", 0)
        new_dirty = new_git.get("dirty", 0)
        # None is a status that could not be read: no comparison to make.
        if None not in (old_dirty, new_dirty) and new_dirty != old_dirty:
            reasons.append(f"working tree {old_dirty} -> {new_dirty} changed files")

        if not reasons and (after.get("modified_at") or 0) > (before.get("modified_at") or 0):
            reasons.append("files touched")
        return reasons

    @staticmethod
    def _index(snapshot: Any) -> dict[str, dict[str, Any]]:
        if not isinstance(snapshot, dict):
            return {}
        return {item["id"]: item for item in snapshot.get("projects", []) if "id" in item}
