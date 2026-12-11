from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..config import Settings
from ..db.models import Project
from ..domain.assessment import SourceAssessment
from ..domain.enums import ProjectSourceKind
from ..domain.errors import SourceAccessError, UnsafeSourceError
from ..domain.target_policy import TargetFramework
from .commands import CommandRunner
from .compatibility import CompatibilityCatalog
from .planner import create_migration_plan
from .scanner import assess_source
from .source import SourceManager, _reject_symlinks
from .uploads import import_directory

_TECHNOLOGIES = {
    "class_library": ("Class library", "automated", "Supported deterministic project conversion."),
    "console": ("Console application", "automated", "Supported deterministic project conversion."),
    "aspnet_mvc": (
        "ASP.NET MVC 5",
        "assessment_only",
        "Requires an ASP.NET Core hosting and UI migration plan.",
    ),
    "aspnet_web_api": (
        "ASP.NET Web API",
        "assessment_only",
        "Requires endpoint, routing, and compatibility review.",
    ),
    "aspnet_web_forms": (
        "ASP.NET Web Forms",
        "specialist",
        "Requires a specialist UI and event-model migration.",
    ),
    "aspnet_core": (
        "ASP.NET Core",
        "assessment_only",
        "Already modern; framework/provider upgrade needs runtime review.",
    ),
    "razor_pages": (
        "Razor Pages",
        "assessment_only",
        "Requires routing, model binding, and runtime review.",
    ),
    "blazor": ("Blazor", "assessment_only", "Requires component, hosting, and render-mode review."),
    "windows_service": (
        "Windows Service",
        "assessment_only",
        "Requires worker-service hosting and lifecycle review.",
    ),
    "xamarin": (
        "Xamarin",
        "assessment_only",
        "Requires a .NET MAUI or native-platform migration decision.",
    ),
    "wcf": (
        "Windows Communication Foundation",
        "specialist",
        "Requires CoreWCF, gRPC, or REST feature-parity review.",
    ),
    "wpf": (
        "Windows Presentation Foundation",
        "assessment_only",
        "Requires Windows desktop runtime and UI review.",
    ),
    "winforms": (
        "Windows Forms",
        "assessment_only",
        "Requires Windows desktop runtime and UI review.",
    ),
    "unknown": (
        "Unknown project",
        "unsupported",
        "No safe automated migration path was identified.",
    ),
}


def assess_project(
    *,
    settings: Settings,
    project: Project,
    catalog: CompatibilityCatalog,
    runner: CommandRunner,
    target: TargetFramework,
    strategy: str = "preserve",
    risk_accepted: bool = False,
) -> dict[str, Any]:
    with _project_source(settings, project, runner) as source_root:
        assessment = assess_source(source_root)
    plan = create_migration_plan(
        assessment,
        target,
        strategy=strategy,
        risk_accepted=risk_accepted,
    )
    package_findings = []
    for inventory in assessment.projects:
        for package in inventory.packages:
            recommendation = catalog.recommend(package.name, target.moniker)
            package_findings.append(
                {
                    "project": inventory.path,
                    "package": package.name,
                    "version": package.version,
                    "known": recommendation["known"],
                    "supported": recommendation.get("supported"),
                    "action": recommendation["action"],
                    "replacement": recommendation.get("replacement"),
                    "note": recommendation.get("note", ""),
                }
            )
    technology_findings = [
        {
            "technology": _TECHNOLOGIES.get(model, _TECHNOLOGIES["unknown"])[0],
            "automation_level": _TECHNOLOGIES.get(model, _TECHNOLOGIES["unknown"])[1],
            "message": _TECHNOLOGIES.get(model, _TECHNOLOGIES["unknown"])[2],
        }
        for model in assessment.detected_app_models
    ]
    readiness = _readiness(assessment, package_findings)
    return {
        "project": project,
        "target": {
            "moniker": target.moniker,
            "channel": target.channel,
            "supported": target.supported,
            "support_ends": target.support_ends.isoformat(),
            "recommended": target.recommended,
            "requires_risk_acceptance": target.requires_risk_acceptance,
            "note": target.note,
        },
        "assessment": assessment.to_dict(),
        "plan": plan,
        "readiness": readiness,
        "package_findings": package_findings,
        "technology_findings": technology_findings,
    }


@contextmanager
def _project_source(
    settings: Settings,
    project: Project,
    runner: CommandRunner,
) -> Iterator[Path]:
    location = Path(project.source_location).expanduser()
    if project.source_kind == ProjectSourceKind.GIT:
        settings.workspace_root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(
            prefix="preflight-",
            dir=settings.workspace_root.resolve(),
        ) as temporary:
            prepared = SourceManager(settings, runner).prepare(
                kind=project.source_kind,
                location=project.source_location,
                ref=project.source_ref,
                destination=Path(temporary),
            )
            yield prepared.path
        return
    source = location.resolve()
    if not source.is_dir():
        raise SourceAccessError("Project source directory is no longer available.")
    if project.source_kind == ProjectSourceKind.LOCAL:
        if settings.allowed_local_source_roots and not any(
            source.is_relative_to(root.resolve()) for root in settings.allowed_local_source_roots
        ):
            raise UnsafeSourceError("Local source is outside the configured allowlist.")
    elif project.source_kind == ProjectSourceKind.UPLOAD:
        expected = import_directory(settings, project.tenant_id, project.id)
        if not source.is_relative_to(expected):
            raise UnsafeSourceError("Uploaded source is outside its tenant workspace.")
    else:
        raise SourceAccessError(f"Unsupported source kind: {project.source_kind}")
    _reject_symlinks(source)
    yield source


def _readiness(
    assessment: SourceAssessment,
    package_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    blockers = len(assessment.blockers)
    warnings = len(assessment.warnings)
    unknown_packages = sum(not finding["known"] for finding in package_findings)
    non_automated = sum(
        project.app_model not in {"class_library", "console"} for project in assessment.projects
    )
    score = max(
        0, 100 - (25 * blockers) - (20 * non_automated) - (5 * unknown_packages) - (3 * warnings)
    )
    if blockers or non_automated or assessment.automation_level != "automated":
        status = "blocked"
    elif warnings or assessment.business_logic_findings:
        status = "review"
    else:
        status = "ready"
    return {
        "status": status,
        "score": score,
        "formula": (
            "100 - 25×blockers - 20×non-automated projects - 5×unknown packages "
            "- 3×warnings; minimum 0"
        ),
        "blocking_findings": blockers,
        "warnings": warnings,
        "non_automated_projects": non_automated,
    }
