from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./var/dotnet-migrator.db"
    artifact_root: Path = Path("./var/artifacts")
    workspace_root: Path = Path("./var/workspaces")
    execution_mode: str = "development"
    dotnet_cli: str = "dotnet"
    msbuild_cli: str = ""
    nuget_cli: str = "nuget"
    git_cli: str = "git"
    api_keys: dict[str, str] = Field(default_factory=dict)
    default_tenant: str = "dev"
    worker_poll_seconds: float = 2.0
    command_timeout_seconds: int = 900
    max_capture_bytes: int = 2_000_000
    max_upload_bytes: int = Field(default=25_000_000, gt=0)
    max_upload_extracted_bytes: int = Field(default=100_000_000, gt=0)
    max_upload_entries: int = Field(default=5_000, gt=0)
    max_upload_compression_ratio: int = Field(default=100, gt=0)
    worker_heartbeat_seconds: float = Field(default=5.0, gt=0)
    worker_stale_seconds: float = Field(default=20.0, gt=0)
    allowed_git_hosts: list[str] = Field(default_factory=list)
    allowed_local_source_roots: list[Path] = Field(default_factory=list)
    cors_origins: list[str] = Field(default_factory=list)
    sqlserver_driver: str = "ODBC Driver 18 for SQL Server"

    @field_validator("api_keys", mode="before")
    @classmethod
    def parse_api_keys(cls, value: object) -> object:
        if isinstance(value, str):
            return json.loads(value or "{}")
        return value

    @field_validator(
        "allowed_git_hosts",
        "allowed_local_source_roots",
        "cors_origins",
        mode="before",
    )
    @classmethod
    def split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("execution_mode")
    @classmethod
    def validate_execution_mode(cls, value: str) -> str:
        if value not in {"development", "isolated", "production"}:
            raise ValueError("execution_mode must be development, isolated, or production")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
