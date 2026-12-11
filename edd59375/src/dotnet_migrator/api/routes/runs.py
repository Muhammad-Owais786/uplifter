from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from ...api.deps import CurrentPrincipal, DbSession
from ...api.schemas import (
    ArtifactRead,
    MigrationRunCreate,
    MigrationRunRead,
    RunDetail,
    RunEventRead,
    RunRejectRequest,
)
from ...db.models import MigrationRun
from ...domain.enums import RunStatus
from ...domain.target_policy import get_target
from ...services.artifacts import ArtifactStore
from ...services.audit import record_audit
from ...services.orchestrator import ensure_run_stages
from ...services.repository import add_event, get_project, get_run

router = APIRouter(tags=["runs"])


@router.post(
    "/projects/{project_id}/runs",
    response_model=MigrationRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_run(
    project_id: str,
    payload: MigrationRunCreate,
    session: DbSession,
    principal: CurrentPrincipal,
) -> MigrationRun:
    project = get_project(session, principal.tenant_id, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        get_target(payload.target_framework)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    run = MigrationRun(
        tenant_id=principal.tenant_id,
        project_id=project.id,
        target_framework=payload.target_framework,
        strategy=payload.strategy,
        risk_accepted=payload.risk_accepted,
        requested_by=principal.actor,
        status=RunStatus.QUEUED,
    )
    session.add(run)
    session.flush()
    ensure_run_stages(session, run)
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="run.created",
        resource_type="migration_run",
        resource_id=run.id,
        metadata={"target_framework": run.target_framework, "strategy": run.strategy},
    )
    session.commit()
    return run


@router.get("/runs", response_model=list[MigrationRunRead])
def list_runs(
    session: DbSession,
    principal: CurrentPrincipal,
    project_id: str | None = None,
) -> list[MigrationRun]:
    query = select(MigrationRun).where(MigrationRun.tenant_id == principal.tenant_id)
    if project_id:
        if get_project(session, principal.tenant_id, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        query = query.where(MigrationRun.project_id == project_id)
    return list(session.scalars(query.order_by(MigrationRun.created_at.desc())))


@router.get("/runs/{run_id}", response_model=RunDetail)
def read_run(run_id: str, session: DbSession, principal: CurrentPrincipal) -> MigrationRun:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    return run


@router.get("/runs/{run_id}/events", response_model=list[RunEventRead])
def read_events(run_id: str, session: DbSession, principal: CurrentPrincipal) -> list:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    return list(run.events)


@router.get("/runs/{run_id}/artifacts", response_model=list[ArtifactRead])
def list_artifacts(run_id: str, session: DbSession, principal: CurrentPrincipal) -> list:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    return list(run.artifacts)


@router.get("/runs/{run_id}/artifacts/{artifact_id}/content")
def download_artifact(
    run_id: str,
    artifact_id: str,
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
) -> Response:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    artifact = next((item for item in run.artifacts if item.id == artifact_id), None)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    store: ArtifactStore = request.app.state.artifact_store
    try:
        content = store.read(artifact)
    except OSError as exc:
        raise HTTPException(status_code=410, detail="Artifact content is unavailable") from exc
    return Response(
        content=content,
        media_type=artifact.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{artifact.name.rsplit("/", 1)[-1]}"'
        },
    )


@router.post("/runs/{run_id}/cancel", response_model=MigrationRunRead)
def cancel_run(
    run_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
) -> MigrationRun:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    if run.status != RunStatus.QUEUED:
        raise HTTPException(status_code=409, detail="Only queued runs can be cancelled")
    run.status = RunStatus.CANCELLED
    run.finished_at = datetime.now(UTC)
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="run.cancelled",
        resource_type="migration_run",
        resource_id=run.id,
    )
    session.commit()
    return run


@router.post("/runs/{run_id}/approve", response_model=MigrationRunRead)
def approve_run(
    run_id: str,
    session: DbSession,
    principal: CurrentPrincipal,
) -> MigrationRun:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    if run.status != RunStatus.AWAITING_REVIEW:
        raise HTTPException(status_code=409, detail="Run is not awaiting human review")
    if not run.validation or not run.validation.get("compiler_gates_passed"):
        raise HTTPException(status_code=409, detail="Compiler/test gates have not passed")
    run.status = RunStatus.APPROVED
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="run.approved",
        resource_type="migration_run",
        resource_id=run.id,
        metadata={"approval_scope": "runtime_database_deployment_review"},
    )
    session.commit()
    return run


@router.post("/runs/{run_id}/reject", response_model=MigrationRunRead)
def reject_run(
    run_id: str,
    payload: RunRejectRequest,
    session: DbSession,
    principal: CurrentPrincipal,
) -> MigrationRun:
    run = get_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Migration run not found")
    if run.status != RunStatus.AWAITING_REVIEW:
        raise HTTPException(status_code=409, detail="Run is not awaiting human review")
    run.status = RunStatus.REJECTED
    run.current_stage = "human_review"
    run.finished_at = datetime.now(UTC)
    run.lease_owner = None
    run.lease_expires_at = None
    run.result_summary = {
        **(run.result_summary or {}),
        "human_approval_required": True,
        "review_status": "rejected",
        "rejection_reason": payload.reason,
    }
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor=principal.actor,
        action="run.rejected",
        resource_type="migration_run",
        resource_id=run.id,
        metadata={"reason": payload.reason},
    )
    add_event(
        session,
        run,
        level="warning",
        message=f"Migration rejected during human review: {payload.reason}",
    )
    return run
