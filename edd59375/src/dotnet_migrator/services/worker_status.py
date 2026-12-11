from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from ..config import Settings


class WorkerHeartbeatStore:
    def __init__(self, settings: Settings) -> None:
        self.root = settings.workspace_root.resolve() / "worker-heartbeats"
        self.stale_seconds = settings.worker_stale_seconds

    def write(
        self,
        *,
        worker_id: str,
        hostname: str,
        status: str,
        active_run_id: str | None,
    ) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", worker_id)
        destination = self.root / f"{safe_id}.json"
        temporary = self.root / f".{safe_id}.{uuid4().hex}.tmp"
        payload = {
            "worker_id": worker_id,
            "hostname": hostname,
            "status": status,
            "active_run_id": active_run_id,
            "last_seen": datetime.now(UTC).isoformat(),
        }
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        temporary.replace(destination)

    def list_workers(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        workers: list[dict[str, Any]] = []
        for path in self.root.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                last_seen = datetime.fromisoformat(payload["last_seen"])
                if last_seen.tzinfo is None:
                    last_seen = last_seen.replace(tzinfo=UTC)
                age = (datetime.now(UTC) - last_seen).total_seconds()
                payload["stale"] = age > self.stale_seconds
                payload["available"] = not payload["stale"] and payload["status"] != "stopped"
                workers.append(payload)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(workers, key=lambda item: item["last_seen"], reverse=True)

    def summary(self) -> dict[str, Any]:
        workers = self.list_workers()
        available = [worker for worker in workers if worker["available"]]
        return {
            "available": bool(available),
            "last_seen": max((worker["last_seen"] for worker in available), default=None),
            "workers": workers,
        }
