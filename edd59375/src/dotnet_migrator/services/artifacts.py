from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings
from ..db.models import Artifact, MigrationRun


class ArtifactStore:
    def __init__(self, settings: Settings) -> None:
        self.root = settings.artifact_root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def run_directory(self, tenant_id: str, run_id: str) -> Path:
        safe_tenant = re.sub(r"[^A-Za-z0-9_.-]", "_", tenant_id)
        safe_run = re.sub(r"[^A-Za-z0-9_.-]", "_", run_id)
        path = self.root / safe_tenant / safe_run
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write_bytes(
        self,
        session: Session,
        run: MigrationRun,
        *,
        name: str,
        kind: str,
        media_type: str,
        content: bytes,
    ) -> Artifact:
        relative_path = Path(name)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise ValueError("Artifact name must be a safe relative path")
        directory = self.run_directory(run.tenant_id, run.id)
        destination = directory / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        artifact = Artifact(
            tenant_id=run.tenant_id,
            run_id=run.id,
            name=relative_path.as_posix(),
            kind=kind,
            media_type=media_type,
            relative_path=relative_path.as_posix(),
            sha256=digest,
            size_bytes=len(content),
        )
        session.add(artifact)
        session.flush()
        return artifact

    def write_json(
        self,
        session: Session,
        run: MigrationRun,
        *,
        name: str,
        kind: str,
        value: Any,
    ) -> Artifact:
        content = json.dumps(value, indent=2, sort_keys=True, default=str).encode("utf-8")
        return self.write_bytes(
            session,
            run,
            name=name,
            kind=kind,
            media_type="application/json",
            content=content,
        )

    def read(self, artifact: Artifact) -> bytes:
        directory = self.run_directory(artifact.tenant_id, artifact.run_id)
        path = (directory / artifact.relative_path).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Artifact path escapes the artifact root")
        return path.read_bytes()
