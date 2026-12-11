from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import select

from ...api.deps import CurrentPrincipal, DbSession
from ...api.schemas import PreflightResponse, ProjectCreate, ProjectRead
from ...db.models import Project
from ...domain.enums import ProjectSourceKind
from ...domain.target_policy import get_target
from ...services.audit import record_audit
from ...services.preflight import assess_project
from ...services.repository import get_project
from ...services.uploads import delete_project_upload, import_directory, save_project_upload

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
) -> Project:
    project = Project(
        tenant_id=principal.tenant_id,
        name=payload.name,
        source_kind=payload.source_kind.value,
        source_location=payload.source_location,
        source_ref=payload.source_ref,
        description=payload.description,
    )
    session.add(project)
    session.flush()
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="project.created",
        resource_type="project",
        resource_id=project.id,
    )
    session.commit()
    return project


@router.post("/import", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def import_project(
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
) -> Project:
    filename = file.filename or "uploaded-project.zip"
    if not filename.lower().endswith(".zip"):
        raise HTTPException(status_code=422, detail="Project source must be a ZIP archive")
    project_name = name.strip() or Path(filename).stem
    project = Project(
        tenant_id=principal.tenant_id,
        name=project_name[:200],
        source_kind=ProjectSourceKind.UPLOAD,
        source_location=str(
            import_directory(request.app.state.settings, principal.tenant_id, "pending") / "source"
        ),
        source_ref="",
        description=description[:4000],
    )
    session.add(project)
    session.flush()
    project.source_location = str(
        import_directory(request.app.state.settings, principal.tenant_id, project.id) / "source"
    )
    try:
        save_project_upload(
            file,
            settings=request.app.state.settings,
            tenant_id=principal.tenant_id,
            project_id=project.id,
        )
    except Exception:
        session.rollback()
        raise
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="project.imported",
        resource_type="project",
        resource_id=project.id,
        metadata={"filename": Path(filename).name, "source_kind": "upload"},
    )
    session.commit()
    return project


@router.get("/{project_id}/assessment", response_model=PreflightResponse)
def assess_project_source(
    project_id: str,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
    target_framework: str = "net10.0",
    strategy: str = "preserve",
    risk_accepted: bool = False,
) -> dict:
    project = get_project(session, principal.tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        target = get_target(target_framework)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if strategy not in {"preserve", "side_by_side", "bottom_up", "top_down"}:
        raise HTTPException(status_code=422, detail="Unsupported migration strategy")
    return assess_project(
        settings=request.app.state.settings,
        project=project,
        catalog=request.app.state.catalog,
        runner=request.app.state.orchestrator.runner,
        target=target,
        strategy=strategy,
        risk_accepted=risk_accepted,
    )


@router.get("", response_model=list[ProjectRead])
def list_projects(session: DbSession, principal: CurrentPrincipal) -> list[Project]:
    return list(
        session.scalars(
            select(Project)
            .where(Project.tenant_id == principal.tenant_id)
            .order_by(Project.created_at.desc())
        )
    )


@router.get("/{project_id}", response_model=ProjectRead)
def read_project(project_id: str, session: DbSession, principal: CurrentPrincipal) -> Project:
    project = get_project(session, principal.tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
) -> Response:
    project = get_project(session, principal.tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if any(run.status in {"queued", "running"} for run in project.runs):
        raise HTTPException(status_code=409, detail="Project has active migration runs")
    if project.source_kind == ProjectSourceKind.UPLOAD:
        delete_project_upload(
            settings=request.app.state.settings,
            tenant_id=principal.tenant_id,
            project_id=project.id,
            location=project.source_location,
        )
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="project.deleted",
        resource_type="project",
        resource_id=project.id,
    )
    session.delete(project)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
