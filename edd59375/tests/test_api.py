from __future__ import annotations

from dotnet_migrator.db.models import MigrationRun
from dotnet_migrator.domain.enums import RunStatus
from dotnet_migrator.services.artifacts import ArtifactStore

TENANT_A = {"X-API-Key": "key-a", "X-Actor": "alice"}
TENANT_B = {"X-API-Key": "key-b", "X-Actor": "bob"}


def configure_keys(settings) -> None:
    settings.api_keys = {"key-a": "tenant-a", "key-b": "tenant-b"}


def create_project(client, headers: dict[str, str], name: str = "Library") -> dict:
    response = client.post(
        "/projects",
        headers=headers,
        json={
            "name": name,
            "source_kind": "local",
            "source_location": "examples/LegacyClassLibrary",
            "description": "test project",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_health_and_readiness(client) -> None:
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").json()["status"] == "ready"


def test_api_key_is_required_when_configured(client, settings) -> None:
    configure_keys(settings)
    assert client.get("/projects").status_code == 401


def test_projects_and_runs_are_tenant_scoped(client, settings) -> None:
    configure_keys(settings)
    project = create_project(client, TENANT_A)

    assert client.get("/projects", headers=TENANT_B).json() == []
    assert client.get(f"/projects/{project['id']}", headers=TENANT_B).status_code == 404
    response = client.post(
        f"/projects/{project['id']}/runs",
        headers=TENANT_B,
        json={"target_framework": "net10.0"},
    )
    assert response.status_code == 404


def test_run_stages_events_cancel_and_audit(client, settings) -> None:
    configure_keys(settings)
    project = create_project(client, TENANT_A)
    response = client.post(
        f"/projects/{project['id']}/runs",
        headers=TENANT_A,
        json={"target_framework": "net10.0", "strategy": "preserve"},
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]

    detail = client.get(f"/runs/{run_id}", headers=TENANT_A).json()
    assert [stage["name"] for stage in detail["stages"]] == [
        "source",
        "assessment",
        "planning",
        "transformation",
        "validation",
        "reporting",
    ]
    assert all(stage["status"] == "pending" for stage in detail["stages"])
    assert client.get(f"/runs/{run_id}/events", headers=TENANT_A).json() == []

    cancelled = client.post(f"/runs/{run_id}/cancel", headers=TENANT_A)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == RunStatus.CANCELLED
    assert client.post(f"/runs/{run_id}/cancel", headers=TENANT_A).status_code == 409

    audit = client.get("/audit", headers=TENANT_A).json()
    assert audit[0]["action"] == "run.cancelled"
    assert "metadata" in audit[0]


def test_unsupported_target_and_sql_env_var_are_validated(client, settings) -> None:
    configure_keys(settings)
    project = create_project(client, TENANT_A)
    assert (
        client.post(
            f"/projects/{project['id']}/runs",
            headers=TENANT_A,
            json={"target_framework": "net7.0"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/projects/{project['id']}/sql-inspections",
            headers=TENANT_A,
            json={
                "server": "localhost",
                "database": "app",
                "connection_env_var": "password; DROP TABLE users",
            },
        ).status_code
        == 422
    )


def test_sql_inspection_accepts_only_environment_variable_name(client, settings) -> None:
    configure_keys(settings)
    project = create_project(client, TENANT_A)
    response = client.post(
        f"/projects/{project['id']}/sql-inspections",
        headers=TENANT_A,
        json={
            "server": "localhost",
            "database": "app",
            "connection_env_var": "SQL_CONNECTION",
        },
    )
    assert response.status_code == 202
    payload = response.json()
    assert payload["read_only"] is True
    assert payload["status"] == "pending"
    assert "connection_string" not in payload


def test_artifact_download_is_run_scoped(client, settings, database) -> None:
    configure_keys(settings)
    _engine, factory = database
    project = create_project(client, TENANT_A)
    run = client.post(
        f"/projects/{project['id']}/runs",
        headers=TENANT_A,
        json={"target_framework": "net10.0"},
    ).json()
    with factory() as session:
        migration_run = session.get(MigrationRun, run["id"])
        artifact = ArtifactStore(settings).write_bytes(
            session,
            migration_run,
            name="reports/result.json",
            kind="report",
            media_type="application/json",
            content=b'{"status":"ok"}',
        )
        session.commit()
        artifact_id = artifact.id

    response = client.get(
        f"/runs/{run['id']}/artifacts/{artifact_id}/content",
        headers=TENANT_A,
    )
    assert response.status_code == 200
    assert response.content == b'{"status":"ok"}'
    assert (
        client.get(
            f"/runs/{run['id']}/artifacts/{artifact_id}/content",
            headers=TENANT_B,
        ).status_code
        == 404
    )
