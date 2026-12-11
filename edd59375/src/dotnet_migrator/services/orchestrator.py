from __future__ import annotations

import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..db.models import MigrationRun, Project, RunStage, SqlInspection
from ..domain.enums import AutomationLevel, RunStatus, StageStatus
from ..domain.target_policy import get_target
from .artifacts import ArtifactStore
from .commands import CommandRunner
from .compatibility import CompatibilityCatalog
from .converter import ProjectConverter
from .diffing import create_diff
from .planner import create_migration_plan
from .repository import add_event, renew_lease
from .rules import RuleEngine
from .scanner import assess_source
from .source import SourceManager, create_run_workspace
from .validation import ValidationService

_STAGES = (
    "source",
    "assessment",
    "planning",
    "transformation",
    "validation",
    "reporting",
)


class MigrationOrchestrator:
    def __init__(
        self,
        settings: Settings,
        session_factory: object,
        *,
        data_directory: Path | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.data_directory = data_directory or Path(__file__).parents[1] / "data"
        self.runner = CommandRunner(settings)
        self.source_manager = SourceManager(settings, self.runner)
        self.catalog = CompatibilityCatalog(self.data_directory / "compatibility" / "packages.json")
        self.rule_engine = RuleEngine(self.data_directory / "rules" / "default.json")
        self.converter = ProjectConverter(self.catalog)
        self.validator = ValidationService(settings, self.runner)
        self.artifacts = ArtifactStore(settings)

    def execute(self, run_id: str, *, worker_id: str) -> None:
        with self.session_factory() as session:
            run = session.get(MigrationRun, run_id)
            if run is None:
                return
            if run.lease_owner != worker_id:
                return
            project = session.get(Project, run.project_id)
            if project is None:
                self._fail(session, run, "Project no longer exists.")
                return
            workspace = create_run_workspace(
                self.settings.workspace_root,
                run.tenant_id,
                run.id,
                reset=True,
            )
            with self._lease_heartbeat(run.id, worker_id):
                try:
                    self._execute_stages(session, run, project, workspace, worker_id)
                except Exception as exc:
                    self._fail(session, run, f"{type(exc).__name__}: {exc}")

    @contextmanager
    def _lease_heartbeat(self, run_id: str, worker_id: str) -> Iterator[None]:
        stop = threading.Event()
        interval = max(5.0, min(60.0, self.settings.command_timeout_seconds / 3))

        def renew() -> None:
            while not stop.wait(interval):
                with self.session_factory() as heartbeat_session:
                    heartbeat_run = heartbeat_session.get(MigrationRun, run_id)
                    if (
                        heartbeat_run is not None
                        and heartbeat_run.lease_owner == worker_id
                        and heartbeat_run.status == RunStatus.RUNNING
                    ):
                        renew_lease(heartbeat_session, heartbeat_run, worker_id)

        thread = threading.Thread(target=renew, name=f"lease-{run_id}", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=2)

    def _execute_stages(
        self,
        session: Session,
        run: MigrationRun,
        project: Project,
        workspace: Path,
        worker_id: str,
    ) -> None:
        self._start_stage(session, run, "source")
        prepared = self.source_manager.prepare(
            kind=project.source_kind,
            location=project.source_location,
            ref=project.source_ref,
            destination=workspace,
        )
        original = workspace / "original"
        shutil.copytree(
            prepared.path,
            original,
            symlinks=False,
            ignore=shutil.ignore_patterns(".git", "bin", "obj", "packages", ".vs"),
        )
        add_event(
            session,
            run,
            level="info",
            message="Source snapshot prepared.",
            data={"commit": prepared.commit},
        )
        self._finish_stage(session, run, "source", StageStatus.PASSED)

        self._start_stage(session, run, "assessment")
        renew_lease(session, run, worker_id)
        assessment = assess_source(original)
        latest_inspection = session.scalar(
            select(SqlInspection)
            .where(
                SqlInspection.project_id == project.id,
                SqlInspection.tenant_id == run.tenant_id,
                SqlInspection.status == "completed",
            )
            .order_by(SqlInspection.completed_at.desc())
            .limit(1)
        )
        if latest_inspection is not None:
            run.assessment = assessment.to_dict()
            run.assessment["sql_inspection"] = latest_inspection.summary
        else:
            run.assessment = assessment.to_dict()
        session.commit()
        self.artifacts.write_json(
            session, run, name="assessment.json", kind="assessment", value=run.assessment
        )
        session.commit()
        add_event(
            session,
            run,
            level="info",
            message="Source assessment completed.",
            data={
                "automation_level": assessment.automation_level,
                "projects": len(assessment.projects),
            },
        )
        self._finish_stage(session, run, "assessment", StageStatus.PASSED)

        self._start_stage(session, run, "planning")
        target = get_target(run.target_framework)
        plan = create_migration_plan(
            assessment,
            target,
            strategy=run.strategy,
            risk_accepted=run.risk_accepted,
        )
        run.plan = plan
        session.commit()
        self.artifacts.write_json(session, run, name="plan.json", kind="plan", value=plan)
        session.commit()
        if target.requires_risk_acceptance and not run.risk_accepted:
            self._block(
                session,
                run,
                "planning",
                f"Target {target.moniker} requires explicit lifecycle risk acceptance.",
            )
            return
        self._finish_stage(session, run, "planning", StageStatus.PASSED)

        if assessment.automation_level != AutomationLevel.AUTOMATED or assessment.blockers:
            reason = (
                "Source requires a specialist/assessment-only migration track."
                if assessment.automation_level != AutomationLevel.AUTOMATED
                else "Source contains blockers that prevent safe automated conversion."
            )
            self.artifacts.write_json(
                session,
                run,
                name="blockers.json",
                kind="assessment",
                value=assessment.blockers,
            )
            session.commit()
            self._block(session, run, "planning", reason)
            return

        baseline_directory = workspace / "baseline-validation"
        baseline = self.validator.capture_baseline(
            original,
            assessment,
            artifact_directory=baseline_directory,
        )
        self.artifacts.write_json(
            session,
            run,
            name="baseline-validation.json",
            kind="validation",
            value=baseline,
        )
        self._write_log_artifacts(session, run, baseline_directory, "baseline-logs")
        session.commit()
        if not baseline["compiler_gates_passed"]:
            self._block(
                session,
                run,
                "planning",
                "The unchanged legacy source did not pass baseline restore/build gates.",
            )
            return

        self._start_stage(session, run, "transformation")
        renew_lease(session, run, worker_id)
        rule_result = self.rule_engine.apply(
            prepared.path,
            app_models=assessment.detected_app_models,
        )
        if rule_result.blockers:
            self.artifacts.write_json(
                session,
                run,
                name="rule-blockers.json",
                kind="assessment",
                value=rule_result.blockers,
            )
            session.commit()
            self._block(
                session, run, "transformation", "Deterministic rules found unsupported APIs."
            )
            return
        conversion_warnings: list[dict[str, str]] = []
        for inventory in assessment.projects:
            project_path = prepared.path / inventory.path
            warnings = self.converter.convert_project(
                project_path,
                inventory,
                target_framework=run.target_framework,
                required_packages=rule_result.required_packages,
            )
            conversion_warnings.extend(
                {"path": inventory.path, "message": warning} for warning in warnings
            )
        diff = create_diff(original, prepared.path)
        self.artifacts.write_bytes(
            session,
            run,
            name="migration.diff",
            kind="diff",
            media_type="text/x-diff",
            content=diff.encode("utf-8"),
        )
        self.artifacts.write_json(
            session,
            run,
            name="transformation.json",
            kind="transformation",
            value={
                "changed_files": rule_result.changed_files,
                "applied_rules": sorted(set(rule_result.applied_rules)),
                "required_packages": sorted(rule_result.required_packages),
                "warnings": conversion_warnings,
            },
        )
        session.commit()
        add_event(session, run, level="info", message="Deterministic transformation completed.")
        self._finish_stage(session, run, "transformation", StageStatus.PASSED)

        self._start_stage(session, run, "validation")
        renew_lease(session, run, worker_id)
        report = self.validator.validate(
            prepared.path,
            assessment,
            target_framework=run.target_framework,
            artifact_directory=workspace / "validation",
            baseline=baseline,
        )
        run.validation = report
        run.result_summary = {
            "compiler_gates_passed": report["compiler_gates_passed"],
            "required_failures": report["required_failures"],
            "human_approval_required": True,
            "production_database_writes": False,
            "architecture_preserved": run.strategy == "preserve",
            "business_logic_review_required": bool(assessment.business_logic_findings),
            "business_logic_equivalence_claimed": False,
        }
        session.commit()
        self.artifacts.write_json(
            session, run, name="validation.json", kind="validation", value=report
        )
        self._write_log_artifacts(session, run, workspace / "validation", "logs")
        session.commit()
        if not report["compiler_gates_passed"]:
            self._block(
                session,
                run,
                "validation",
                "One or more required compiler/test gates failed. See validation.json.",
            )
            return
        self._finish_stage(session, run, "validation", StageStatus.PASSED)

        self._start_stage(session, run, "reporting")
        summary = {
            "run_id": run.id,
            "project": project.name,
            "target_framework": run.target_framework,
            "status": RunStatus.AWAITING_REVIEW,
            "assessment": {
                "automation_level": assessment.automation_level,
                "blockers": assessment.blockers,
                "warnings": assessment.warnings,
                "business_logic_findings": assessment.business_logic_findings,
                "architecture_preserved": run.strategy == "preserve",
            },
            "validation": run.result_summary,
            "completion_claim": report["completion_claim"],
            "next_action": (
                "Human review of runtime behavior, database integration, deployment and rollback."
            ),
        }
        self.artifacts.write_json(
            session, run, name="migration-report.json", kind="report", value=summary
        )
        session.commit()
        run.status = RunStatus.AWAITING_REVIEW
        run.current_stage = "human_review"
        run.finished_at = datetime.now(UTC)
        run.lease_owner = None
        run.lease_expires_at = None
        self._finish_stage(session, run, "reporting", StageStatus.PASSED)
        add_event(
            session, run, level="info", message="Compiler gates passed. Human review is required."
        )

    def _write_log_artifacts(
        self,
        session: Session,
        run: MigrationRun,
        directory: Path,
        prefix: str,
    ) -> None:
        for log_path in sorted(directory.rglob("*.log")):
            self.artifacts.write_bytes(
                session,
                run,
                name=f"{prefix}/{log_path.relative_to(directory).as_posix()}",
                kind="log",
                media_type="text/plain",
                content=log_path.read_bytes(),
            )

    def _start_stage(self, session: Session, run: MigrationRun, name: str) -> None:
        run.current_stage = name
        for stage in run.stages:
            if stage.name == name:
                stage.status = StageStatus.RUNNING
                stage.started_at = datetime.now(UTC)
        session.commit()
        add_event(session, run, level="info", message=f"Stage started: {name}")

    def _finish_stage(
        self,
        session: Session,
        run: MigrationRun,
        name: str,
        status: StageStatus,
    ) -> None:
        for stage in run.stages:
            if stage.name == name:
                stage.status = status
                stage.finished_at = datetime.now(UTC)
        session.commit()
        add_event(session, run, level="info", message=f"Stage finished: {name} ({status})")

    def _block(self, session: Session, run: MigrationRun, stage: str, reason: str) -> None:
        run.status = RunStatus.BLOCKED
        run.current_stage = stage
        run.finished_at = datetime.now(UTC)
        run.lease_owner = None
        run.lease_expires_at = None
        self._finish_stage(session, run, stage, StageStatus.BLOCKED)
        add_event(session, run, level="warning", message=reason)

    def _fail(self, session: Session, run: MigrationRun, reason: str) -> None:
        run.status = RunStatus.FAILED
        run.current_stage = run.current_stage or "failed"
        run.error = reason
        run.finished_at = datetime.now(UTC)
        run.lease_owner = None
        run.lease_expires_at = None
        session.commit()
        add_event(session, run, level="error", message=reason)


def ensure_run_stages(session: Session, run: MigrationRun) -> None:
    existing = {stage.name for stage in run.stages}
    for sequence, name in enumerate(_STAGES, start=1):
        if name not in existing:
            run.stages.append(
                RunStage(
                    name=name,
                    sequence=sequence,
                    status=StageStatus.PENDING,
                )
            )
    session.commit()
