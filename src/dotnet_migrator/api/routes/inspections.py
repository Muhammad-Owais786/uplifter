from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from ...api.deps import CurrentPrincipal, DbSession
from ...api.schemas import SqlInspectionCreate, SqlInspectionRead
from ...db.models import SqlInspection
from ...domain.enums import InspectionStatus
from ...services.audit import record_audit
from ...services.repository import get_project

router = APIRouter(tags=["sql-inspections"])


@router.post(
    "/projects/{project_id}/sql-inspections",
    response_model=SqlInspectionRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_inspection(
    project_id: str,
    payload: SqlInspectionCreate,
    session: DbSession,
    principal: CurrentPrincipal,
) -> SqlInspection:
    project = get_project(session, principal.tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    inspection = SqlInspection(
        tenant_id=principal.tenant_id,
        project_id=project.id,
        server=payload.server,
        database=payload.database,
        connection_env_var=payload.connection_env_var,
        status=InspectionStatus.PENDING,
        read_only=True,
    )
    session.add(inspection)
    session.flush()
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="sql_inspection.created",
        resource_type="sql_inspection",
        resource_id=inspection.id,
        metadata={"server": inspection.server, "database": inspection.database},
    )
    session.commit()
    return inspection


@router.get(
    "/projects/{project_id}/sql-inspections",
    response_model=list[SqlInspectionRead],
)
def list_inspections(
    project_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
) -> list[SqlInspection]:
    project = get_project(session, principal.tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return list(
        session.scalars(
            select(SqlInspection)
            .where(
                SqlInspection.project_id == project.id,
                SqlInspection.tenant_id == principal.tenant_id,
            )
            .order_by(SqlInspection.created_at.desc())
        )
    )


@router.get("/sql-inspections/{inspection_id}", response_model=SqlInspectionRead)
def read_inspection(
    inspection_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
) -> SqlInspection:
    inspection = session.scalar(
        select(SqlInspection).where(
            SqlInspection.id == inspection_id,
            SqlInspection.tenant_id == principal.tenant_id,
        )
    )
    if inspection is None:
        raise HTTPException(status_code=404, detail="SQL inspection not found")
    return inspection
