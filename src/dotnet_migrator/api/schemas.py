from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..domain.enums import ProjectSourceKind


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_kind: ProjectSourceKind
    source_location: str = Field(min_length=1, max_length=2048)
    source_ref: str = Field(default="", max_length=255)
    description: str = Field(default="", max_length=4000)

    @field_validator("source_location")
    @classmethod
    def strip_source_location(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("source_location cannot be empty")
        return value


class ProjectRead(ORMModel):
    id: str
    tenant_id: str
    name: str
    source_kind: str
    source_location: str
    source_ref: str
    description: str
    created_at: datetime
    updated_at: datetime


class MigrationRunCreate(BaseModel):
    target_framework: str = "net10.0"
    strategy: str = "preserve"
    risk_accepted: bool = False

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, value: str) -> str:
        if value not in {"preserve", "side_by_side", "bottom_up", "top_down"}:
            raise ValueError("Unsupported migration strategy")
        return value


class RunRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Rejection reason cannot be empty")
        return value


class PreflightResponse(BaseModel):
    project: ProjectRead
    target: dict[str, Any]
    assessment: dict[str, Any]
    plan: dict[str, Any]
    readiness: dict[str, Any]
    package_findings: list[dict[str, Any]]
    technology_findings: list[dict[str, Any]]


class MigrationRunRead(ORMModel):
    id: str
    tenant_id: str
    project_id: str
    target_framework: str
    strategy: str
    status: str
    current_stage: str
    risk_accepted: bool
    requested_by: str
    assessment: dict[str, Any] | None
    plan: dict[str, Any] | None
    validation: dict[str, Any] | None
    result_summary: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunDetail(MigrationRunRead):
    stages: list[StageRead]
    artifacts: list[ArtifactRead]


class StageRead(ORMModel):
    id: int
    sequence: int
    name: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    detail: dict[str, Any] | None


class ArtifactRead(ORMModel):
    id: str
    name: str
    kind: str
    media_type: str
    sha256: str
    size_bytes: int
    created_at: datetime


class RunEventRead(ORMModel):
    id: int
    sequence: int
    level: str
    message: str
    data: dict[str, Any] | None
    created_at: datetime


class SqlInspectionCreate(BaseModel):
    server: str = Field(min_length=1, max_length=255)
    database: str = Field(min_length=1, max_length=255)
    connection_env_var: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Z_][A-Z0-9_]*$",
    )


class SqlInspectionRead(ORMModel):
    id: str
    tenant_id: str
    project_id: str
    server: str
    database: str
    connection_env_var: str
    status: str
    read_only: bool
    summary: dict[str, Any] | None
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class AuditEventRead(ORMModel):
    id: int
    tenant_id: str
    actor: str
    action: str
    resource_type: str
    resource_id: str
    details: dict[str, Any] | None = Field(
        default=None,
        validation_alias="metadata_info",
        serialization_alias="metadata",
    )
    created_at: datetime


class MessageResponse(BaseModel):
    message: str
