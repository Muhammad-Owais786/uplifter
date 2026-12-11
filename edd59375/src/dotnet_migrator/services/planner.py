from __future__ import annotations

from typing import Any

from ..domain.assessment import SourceAssessment
from ..domain.target_policy import TargetFramework


def create_migration_plan(
    assessment: SourceAssessment,
    target: TargetFramework,
    *,
    strategy: str,
    risk_accepted: bool,
) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = [
        {
            "sequence": 1,
            "name": "Capture baseline",
            "owner": "engine",
            "acceptance": "Legacy restore/build/test results are recorded before modification.",
        },
        {
            "sequence": 2,
            "name": "Review assessment blockers",
            "owner": "engine+human",
            "acceptance": (
                "Every blocker has a disposition; unsupported projects are not converted."
            ),
        },
        {
            "sequence": 3,
            "name": "Apply deterministic transformations",
            "owner": "engine",
            "acceptance": "Only supported project models are changed; all changes are diffable.",
        },
        {
            "sequence": 4,
            "name": "Validate target",
            "owner": "engine",
            "acceptance": (
                "Target restore/build succeeds and no new tests fail relative to baseline."
            ),
        },
        {
            "sequence": 5,
            "name": "Review runtime and database behavior",
            "owner": "human",
            "acceptance": "HTTP/UI/golden-master and restored-database integration checks pass.",
        },
        {
            "sequence": 6,
            "name": "Approve deployment and rollback",
            "owner": "human",
            "acceptance": "Deployment smoke test and rollback plan are approved.",
        },
    ]
    if assessment.entity_framework_usage:
        tasks.insert(
            4,
            {
                "sequence": 4,
                "name": "Review EF provider and behavioral differences",
                "owner": "human",
                "acceptance": (
                    "EF6-to-EF-Core mapping, queries, transactions and migrations are reviewed."
                ),
            },
        )
    if assessment.business_logic_findings:
        tasks.insert(
            4,
            {
                "sequence": 4,
                "name": "Review business-logic behavior",
                "owner": "human",
                "acceptance": (
                    "Payroll, tax, attendance, financial, invoice, entitlement, or reporting "
                    "behavior is covered by characterization tests and human review."
                ),
            },
        )
    project_files = [project.path for project in assessment.projects]
    all_files = sorted(set(project_files + assessment.solution_files))
    blocker_files = sorted({item.get("path", ".") for item in assessment.blockers})
    task_details = {
        "Capture baseline": (
            all_files,
            "Record unchanged restore/build/test evidence without modifying source.",
            "low",
            True,
            False,
        ),
        "Review assessment blockers": (
            blocker_files,
            "Resolve or explicitly accept each blocker before any conversion.",
            "high",
            False,
            True,
        ),
        "Apply deterministic transformations": (
            project_files,
            "Rewrite only supported project files and deterministic API references.",
            "medium",
            assessment.automation_level == "automated",
            assessment.automation_level != "automated",
        ),
        "Review EF provider and behavioral differences": (
            project_files,
            "Review EF mappings, queries, transactions, and provider behavior.",
            "high",
            False,
            True,
        ),
        "Review business-logic behavior": (
            sorted({item["path"] for item in assessment.business_logic_findings}),
            "Add characterization tests and obtain human sign-off; no equivalence is assumed.",
            "high",
            False,
            True,
        ),
        "Validate target": (
            all_files,
            "Restore/build/test the transformed target and compare failures with baseline.",
            "medium",
            True,
            False,
        ),
        "Review runtime and database behavior": (
            all_files,
            "Exercise application behavior against a restored, non-production database clone.",
            "high",
            False,
            True,
        ),
        "Approve deployment and rollback": (
            [],
            "Approve deployment smoke tests and a documented rollback procedure.",
            "high",
            False,
            True,
        ),
    }
    for task in tasks:
        affected, expected, risk, automated, manual = task_details[task["name"]]
        task.update(
            {
                "description": task["acceptance"],
                "affected_files": affected,
                "expected_change": expected,
                "risk": risk,
                "automation_supported": automated,
                "manual_review_required": manual,
            }
        )
    for index, task in enumerate(tasks, start=1):
        task["sequence"] = index
    return {
        "strategy": strategy,
        "target_framework": target.moniker,
        "target_channel": target.channel,
        "target_supported": target.supported,
        "risk_acceptance_required": target.requires_risk_acceptance,
        "risk_accepted": risk_accepted,
        "automation_level": assessment.automation_level,
        "recommended_action": assessment.recommended_action,
        "tasks": tasks,
        "human_approval_required": True,
        "production_database_writes_allowed": False,
        "architecture_preserved": strategy == "preserve",
        "business_logic_equivalence_claimed": False,
    }
