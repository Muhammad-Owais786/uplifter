from __future__ import annotations

import shutil
from pathlib import Path

from dotnet_migrator.db.models import MigrationRun, Project
from dotnet_migrator.domain.enums import RunStatus, StageStatus
from dotnet_migrator.services.orchestrator import MigrationOrchestrator, ensure_run_stages
from dotnet_migrator.services.repository import claim_next_run

ROOT = Path(__file__).parents[1]


def queued_run(session, settings, source: Path, *, target: str = "net10.0") -> MigrationRun:
    project = Project(
        tenant_id="tenant-a",
        name="Legacy",
        source_kind="local",
        source_location=str(source),
        source_ref="",
        description="",
    )
    session.add(project)
    session.flush()
    run = MigrationRun(
        tenant_id="tenant-a",
        project_id=project.id,
        target_framework=target,
        strategy="preserve",
        status=RunStatus.QUEUED,
        current_stage="queued",
    )
    session.add(run)
    session.flush()
    ensure_run_stages(session, run)
    session.commit()
    return run


def test_ensure_run_stages_uses_orm_objects_and_is_idempotent(settings, database) -> None:
    _engine, factory = database
    with factory() as session:
        run = queued_run(session, settings, ROOT / "examples" / "LegacyClassLibrary")
        ensure_run_stages(session, run)
        assert len(run.stages) == 6
        assert all(isinstance(stage.name, str) for stage in run.stages)


def test_assessment_only_source_blocks_without_running_compiler(settings, database) -> None:
    _engine, factory = database
    orchestrator = MigrationOrchestrator(settings, factory)

    def unexpected_baseline(*_args, **_kwargs):
        raise AssertionError("Assessment-only sources must not reach compiler validation")

    orchestrator.validator.capture_baseline = unexpected_baseline  # type: ignore[method-assign]
    with factory() as session:
        run = queued_run(session, settings, ROOT / "examples" / "LegacyAspNetMvc")
        run_id = run.id
    with factory() as session:
        claimed = claim_next_run(session, "worker-test")
        assert claimed is not None

    orchestrator.execute(run_id, worker_id="worker-test")

    with factory() as session:
        result = session.get(MigrationRun, run_id)
        assert result.status == RunStatus.BLOCKED, result.error
        assert result.assessment["automation_level"] == "assessment_only"
        assert result.validation is None
        assert any(
            stage.name == "planning" and stage.status == StageStatus.BLOCKED
            for stage in result.stages
        )


def test_automated_pipeline_validates_original_then_target(settings, database) -> None:
    source = settings.workspace_root.parent / "legacy-source"
    shutil.copytree(ROOT / "examples" / "LegacyClassLibrary", source)
    _engine, factory = database
    orchestrator = MigrationOrchestrator(settings, factory)
    calls: list[tuple[str, bool]] = []

    def capture_baseline(original: Path, _assessment, *, artifact_directory: Path):
        calls.append(
            (
                "baseline",
                "TargetFrameworkVersion" in (original / "LegacyClassLibrary.csproj").read_text(),
            )
        )
        artifact_directory.mkdir(parents=True, exist_ok=True)
        return {
            "gates": [],
            "compiler_gates_passed": True,
            "required_failures": [],
            "failed_tests": [],
        }

    def validate(target: Path, _assessment, *, baseline, **_kwargs):
        calls.append(
            (
                "target",
                "<TargetFramework>net10.0</TargetFramework>"
                in (target / "LegacyClassLibrary.csproj").read_text(),
            )
        )
        assert baseline["compiler_gates_passed"] is True
        return {
            "compiler_gates_passed": True,
            "required_failures": [],
            "gates": [],
            "completion_claim": "Compiler gates passed; human approval required.",
        }

    orchestrator.validator.capture_baseline = capture_baseline  # type: ignore[method-assign]
    orchestrator.validator.validate = validate  # type: ignore[method-assign]
    with factory() as session:
        run = queued_run(session, settings, source)
        run_id = run.id
    with factory() as session:
        assert claim_next_run(session, "worker-test") is not None

    orchestrator.execute(run_id, worker_id="worker-test")

    assert calls == [("baseline", True), ("target", True)]
    with factory() as session:
        result = session.get(MigrationRun, run_id)
        assert result.status == RunStatus.AWAITING_REVIEW
        assert result.result_summary["human_approval_required"] is True
        assert result.result_summary["production_database_writes"] is False
        assert {artifact.name for artifact in result.artifacts} >= {
            "assessment.json",
            "plan.json",
            "baseline-validation.json",
            "migration.diff",
            "validation.json",
            "migration-report.json",
        }


def test_net11_requires_explicit_risk_acceptance(settings, database) -> None:
    _engine, factory = database
    orchestrator = MigrationOrchestrator(settings, factory)
    with factory() as session:
        run = queued_run(
            session,
            settings,
            ROOT / "examples" / "LegacyClassLibrary",
            target="net11.0",
        )
        run_id = run.id
    with factory() as session:
        assert claim_next_run(session, "worker-test") is not None

    orchestrator.execute(run_id, worker_id="worker-test")

    with factory() as session:
        result = session.get(MigrationRun, run_id)
        assert result.status == RunStatus.BLOCKED, result.error
        assert "risk acceptance" in result.events[-1].message
