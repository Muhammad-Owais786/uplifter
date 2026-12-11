from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Artifact, AuditEvent, MigrationRun, Project, RunEvent, SqlInspection


def get_project(session: Session, tenant_id: str, project_id: str) -> Project | None:
    return session.scalar(
        select(Project).where(Project.id == project_id, Project.tenant_id == tenant_id)
    )


def get_run(session: Session, tenant_id: str, run_id: str) -> MigrationRun | None:
    return session.scalar(
        select(MigrationRun).where(MigrationRun.id == run_id, MigrationRun.tenant_id == tenant_id)
    )


def claim_next_run(
    session: Session, worker_id: str, lease_seconds: int = 900
) -> MigrationRun | None:
    now = datetime.now(UTC)
    run = session.scalar(
        select(MigrationRun)
        .where(
            (MigrationRun.status == "queued")
            | (
                (MigrationRun.status == "running")
                & (
                    (MigrationRun.lease_expires_at.is_(None))
                    | (MigrationRun.lease_expires_at < now)
                )
            )
        )
        .order_by(MigrationRun.created_at)
        .limit(1)
    )
    if run is None:
        return None
    run.status = "running"
    run.lease_owner = worker_id
    run.lease_expires_at = now + timedelta(seconds=lease_seconds)
    run.started_at = run.started_at or now
    run.current_stage = "claimed"
    session.commit()
    return run


def renew_lease(
    session: Session, run: MigrationRun, worker_id: str, lease_seconds: int = 900
) -> None:
    if run.lease_owner != worker_id:
        raise PermissionError("Migration run lease is owned by another worker")
    run.lease_expires_at = datetime.now(UTC) + timedelta(seconds=lease_seconds)
    session.commit()


def next_event_sequence(session: Session, run_id: str) -> int:
    current = session.scalar(
        select(RunEvent.sequence)
        .where(RunEvent.run_id == run_id)
        .order_by(RunEvent.sequence.desc())
        .limit(1)
    )
    return (current or 0) + 1


def add_event(
    session: Session,
    run: MigrationRun,
    *,
    level: str,
    message: str,
    data: dict | None = None,
) -> None:
    session.add(
        RunEvent(
            run_id=run.id,
            sequence=next_event_sequence(session, run.id),
            level=level,
            message=message,
            data=data,
        )
    )
    session.commit()


def list_artifacts(session: Session, tenant_id: str, run_id: str) -> list[Artifact]:
    return list(
        session.scalars(
            select(Artifact)
            .where(Artifact.tenant_id == tenant_id, Artifact.run_id == run_id)
            .order_by(Artifact.created_at)
        )
    )


def claim_next_inspection(
    session: Session,
    worker_id: str,
    lease_seconds: int = 900,
) -> SqlInspection | None:
    now = datetime.now(UTC)
    inspection = session.scalar(
        select(SqlInspection)
        .where(
            (SqlInspection.status == "pending")
            | (
                (SqlInspection.status == "running")
                & (
                    (SqlInspection.lease_expires_at.is_(None))
                    | (SqlInspection.lease_expires_at < now)
                )
            )
        )
        .order_by(SqlInspection.created_at)
        .limit(1)
    )
    if inspection is None:
        return None
    inspection.status = "running"
    inspection.lease_owner = worker_id
    inspection.lease_expires_at = now + timedelta(seconds=lease_seconds)
    session.commit()
    return inspection


def create_audit_event(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str,
    metadata: dict | None = None,
) -> None:
    session.add(
        AuditEvent(
            tenant_id=tenant_id,
            actor=actor,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            metadata_info=metadata,
        )
    )


def new_worker_id() -> str:
    return f"{uuid4()}@{os_hostname()}"


def os_hostname() -> str:
    import socket

    return socket.gethostname()
