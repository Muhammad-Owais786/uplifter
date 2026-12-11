from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dotnet_migrator.api.app import create_app
from dotnet_migrator.config import Settings
from dotnet_migrator.db.models import Base


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url="sqlite:///:memory:",
        artifact_root=tmp_path / "artifacts",
        workspace_root=tmp_path / "workspaces",
        execution_mode="development",
        allowed_local_source_roots=[],
        allowed_git_hosts=[],
        cors_origins=[],
    )


@pytest.fixture
def database(settings: Settings):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield engine, factory
    engine.dispose()


@pytest.fixture
def client(settings: Settings, database):
    _engine, factory = database
    application = create_app(settings, session_factory=factory, initialize_schema=False)
    from fastapi.testclient import TestClient

    with TestClient(application) as test_client:
        yield test_client
