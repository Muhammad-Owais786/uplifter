from fastapi import APIRouter
from sqlalchemy import select

from ...api.deps import CurrentPrincipal, DbSession
from ...api.schemas import AuditEventRead
from ...db.models import AuditEvent

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=list[AuditEventRead])
def list_audit_events(
    session: DbSession,
    principal: CurrentPrincipal,
    limit: int = 100,
) -> list[AuditEvent]:
    bounded_limit = max(1, min(limit, 500))
    return list(
        session.scalars(
            select(AuditEvent)
            .where(AuditEvent.tenant_id == principal.tenant_id)
            .order_by(AuditEvent.created_at.desc())
            .limit(bounded_limit)
        )
    )
