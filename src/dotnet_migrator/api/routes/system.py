from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from ... import __version__
from ...api.deps import CurrentPrincipal, DbSession
from ...api.schemas import ProjectRead
from ...db.models import MigrationRun, Project
from ...domain.target_policy import TARGET_FRAMEWORKS
from ...services.system_info import SystemInfoService
from ...services.worker_status import WorkerHeartbeatStore

router = APIRouter(tags=["system"])


@router.get("/overview")
def overview(
    request: Request,
    session: DbSession,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    tenant_id = principal.tenant_id
    project_count = session.scalar(
        select(func.count()).select_from(Project).where(Project.tenant_id == tenant_id)
    )
    run_count = session.scalar(
        select(func.count()).select_from(MigrationRun).where(MigrationRun.tenant_id == tenant_id)
    )

    def count_runs(*statuses: str) -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(MigrationRun)
                .where(MigrationRun.tenant_id == tenant_id, MigrationRun.status.in_(statuses))
            )
            or 0
        )

    recent_projects = list(
        session.scalars(
            select(Project)
            .where(Project.tenant_id == tenant_id)
            .order_by(Project.created_at.desc())
            .limit(5)
        )
    )
    recent_runs = list(
        session.scalars(
            select(MigrationRun)
            .where(MigrationRun.tenant_id == tenant_id)
            .order_by(MigrationRun.created_at.desc())
            .limit(8)
        )
    )
    project_names = {project.id: project.name for project in recent_projects}
    for run in recent_runs:
        if run.project_id not in project_names:
            project = session.scalar(
                select(Project).where(
                    Project.id == run.project_id,
                    Project.tenant_id == tenant_id,
                )
            )
            project_names[run.project_id] = project.name if project else "Unknown project"
    blocked_runs = list(
        session.scalars(
            select(MigrationRun)
            .where(MigrationRun.tenant_id == tenant_id, MigrationRun.status == "blocked")
            .order_by(MigrationRun.created_at.desc())
            .limit(10)
        )
    )
    important_blockers = []
    for run in blocked_runs:
        if run.project_id not in project_names:
            project = session.scalar(
                select(Project).where(
                    Project.id == run.project_id,
                    Project.tenant_id == tenant_id,
                )
            )
            project_names[run.project_id] = project.name if project else "Unknown project"
        assessment = run.assessment or {}
        findings = assessment.get("blockers") or []
        if not findings and assessment.get("automation_level") != "automated":
            findings = [
                {
                    "code": "APP001",
                    "message": assessment.get("recommended_action", "Specialist review required."),
                    "path": ".",
                }
            ]
        for finding in findings[:2]:
            important_blockers.append(
                {
                    "run_id": run.id,
                    "project_name": project_names.get(run.project_id, "Unknown project"),
                    **finding,
                }
            )
    try:
        session.execute(text("SELECT 1"))
        database_health = "ok"
    except SQLAlchemyError:
        session.rollback()
        database_health = "unavailable"
    worker = WorkerHeartbeatStore(request.app.state.settings).summary()
    return {
        "health": {"api": "ok", "database": database_health},
        "worker": worker,
        "counts": {
            "projects": int(project_count or 0),
            "runs": int(run_count or 0),
            "approved": count_runs("approved"),
            "awaiting_review": count_runs("awaiting_review"),
            "failed_or_blocked": count_runs("failed", "blocked"),
            "active": count_runs("queued", "running"),
        },
        "recent_projects": [ProjectRead.model_validate(project) for project in recent_projects],
        "recent_runs": [
            {
                "id": run.id,
                "project_id": run.project_id,
                "project_name": project_names[run.project_id],
                "target_framework": run.target_framework,
                "status": run.status,
                "current_stage": run.current_stage,
                "created_at": run.created_at,
                "finished_at": run.finished_at,
            }
            for run in recent_runs
        ],
        "targets": _targets(),
        "important_blockers": important_blockers[:8],
    }


@router.get("/system/status")
def system_status(request: Request, _principal: CurrentPrincipal) -> dict[str, Any]:
    settings = request.app.state.settings
    toolchain = SystemInfoService(settings, request.app.state.orchestrator.runner).toolchain()
    return {
        "api": {
            "status": "ok",
            "version": __version__,
            "execution_mode": settings.execution_mode,
        },
        "worker": WorkerHeartbeatStore(settings).summary(),
        "toolchain": toolchain,
        "limitations": toolchain["limitations"],
    }


@router.get("/providers")
def providers(request: Request, _principal: CurrentPrincipal) -> dict[str, Any]:
    settings = request.app.state.settings
    toolchain = SystemInfoService(settings, request.app.state.orchestrator.runner).toolchain()
    return SystemInfoService(settings, request.app.state.orchestrator.runner).providers(toolchain)


def _targets() -> list[dict[str, Any]]:
    return [
        {
            "moniker": target.moniker,
            "version": target.version,
            "channel": target.channel,
            "supported": target.supported,
            "support_ends": target.support_ends.isoformat(),
            "recommended": target.recommended,
            "requires_risk_acceptance": target.requires_risk_acceptance,
            "note": target.note,
        }
        for target in TARGET_FRAMEWORKS
    ]
