"""The command a declared service really runs, when the saved record has had a secret taken out."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hub.exposed.redact import holds_hidden
from hub.services.manifest import LaunchManifest


class RunnableServices:
    """Answers a service record that can be started, reading `launch.json` again only when it has to."""

    def __init__(self, manifest: LaunchManifest | None = None) -> None:
        self._manifest = manifest or LaunchManifest()

    def every(self, services: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each service as it can be run, or as saved when it cannot: what a running process is compared with."""
        return [self.of(service) or service for service in services]

    def of(self, service: dict[str, Any]) -> dict[str, Any] | None:
        """`service` as it can be run; None when its `launch.json` no longer declares it."""
        if not holds_hidden(service):
            return service
        for declaration in self._manifest.declarations(Path(service["path"])):
            declared = declaration.as_service(service["project_id"], service["project"], service["path"])
            if declared["id"] == service["id"]:
                return declared
        return None
