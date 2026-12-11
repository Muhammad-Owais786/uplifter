from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..db.models import AuditEvent


def record_audit(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str,
    metadata: dict[str, Any] | None = None,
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
