from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..domain.errors import RuleError


class CompatibilityCatalog:
    def __init__(self, path: Path) -> None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuleError(f"Unable to load compatibility catalog: {path}") from exc
        self.version = payload["catalog_version"]
        self.packages: dict[str, dict[str, Any]] = payload["packages"]

    def lookup(self, package: str) -> dict[str, Any] | None:
        for name, entry in self.packages.items():
            if name.lower() == package.lower():
                return {"name": name, **entry}
        return None

    def recommend(self, package: str, target: str) -> dict[str, Any]:
        entry = self.lookup(package)
        if entry is None:
            return {
                "name": package,
                "known": False,
                "action": "review",
                "note": (
                    "Package is not in the local catalog. Restore/build validation is required."
                ),
            }
        supported = target in entry.get("supported_targets", [])
        replacement = entry.get("replacement")
        return {
            "name": entry["name"],
            "known": True,
            "supported": supported,
            "recommended_version": entry.get("recommended"),
            "replacement": replacement,
            "action": "replace" if replacement else ("keep" if supported else "review"),
            "note": entry.get("note", ""),
        }
