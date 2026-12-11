from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class PackageReference:
    name: str
    version: str
    source: str


@dataclass
class ProjectInventory:
    path: str
    name: str
    target_framework: str
    output_type: str
    app_model: str
    sdk_style: bool
    packages: list[PackageReference] = field(default_factory=list)
    project_references: list[str] = field(default_factory=list)
    assembly_references: list[str] = field(default_factory=list)
    custom_imports: list[str] = field(default_factory=list)
    com_references: list[str] = field(default_factory=list)
    loose_binaries: list[str] = field(default_factory=list)
    sql_usage: bool = False
    entity_framework_usage: bool = False


@dataclass
class SourceAssessment:
    projects: list[ProjectInventory]
    source_files: int
    solution_files: list[str]
    detected_app_models: list[str]
    sql_usage: bool
    entity_framework_usage: bool
    blockers: list[dict[str, str]]
    warnings: list[dict[str, str]]
    automation_level: str
    recommended_action: str
    business_logic_findings: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)
