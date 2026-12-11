"""Ports more than one declared service would listen on.

Two services declaring one port cannot both run: whichever starts second fails, or
worse, a test aimed at one reaches the other. A row leaves the moment a manifest moves
one of them, since it is read from the last scan.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def contested_ports(projects: list[dict[str, Any]]) -> dict[str, Any]:
    """{"rows": [{"port", "claims": [{"project", "service"}]}], "total"} for every port declared twice or more."""
    claims: dict[int, list[dict[str, str]]] = defaultdict(list)
    for project in projects:
        for service in project.get("services") or []:
            port = service.get("port")
            if port:
                claims[port].append({"project": project.get("name") or "", "service": service.get("name") or ""})
    rows = [{"port": port, "claims": sorted(found, key=lambda claim: (claim["project"], claim["service"]))}
            for port, found in sorted(claims.items()) if len(found) > 1]
    return {"rows": rows, "total": len(rows)}
