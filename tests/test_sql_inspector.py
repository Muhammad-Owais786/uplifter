from __future__ import annotations

import inspect
import json
import re
import sys
from datetime import datetime, timedelta
from types import ModuleType
from typing import Any

import pytest

from dotnet_migrator.domain.errors import SqlInspectionError as DomainSqlInspectionError
from dotnet_migrator.services import sql_inspector
from dotnet_migrator.services.sql_inspector import inspect_sql_server

DRIVER = "ODBC Driver 18 for SQL Server"
CREDENTIAL = "s3cr3t;value"
CONNECTION_STRING = (
    f"DRIVER={{{DRIVER}}};Server=localhost;Database=CatalogDemo;"
    f"UID=inspector_user;PWD={{{CREDENTIAL}}};"
)
EXPECTED_KEYS = [
    "server",
    "database",
    "read_only",
    "inspected_at",
    "summary",
    "tables",
    "views",
    "procedures",
    "functions",
    "triggers",
    "synonyms",
    "user_defined_types",
    "dependencies",
]


class FakePyodbcError(Exception):
    def __init__(self, message: str, native: int = 208, sqlstate: str = "42S02") -> None:
        super().__init__(native, sqlstate, message)


class FakeCursor:
    def __init__(
        self,
        rows_by_query: dict[str, list[tuple[Any, ...]]],
        failures: dict[str, Exception],
    ) -> None:
        self.rows_by_query = rows_by_query
        self.failures = failures
        self.executed: list[str] = []
        self.rows: list[tuple[Any, ...]] = []
        self.closed = False

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        query_name = next(
            (name for name, query in sql_inspector._CATALOG_QUERIES.items() if query == sql),
            None,
        )
        if query_name is None:
            raise AssertionError("A non-allowlisted SQL statement was executed")
        if query_name in self.failures:
            raise self.failures[query_name]
        self.rows = list(self.rows_by_query.get(query_name, []))

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.rows)

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(
        self,
        rows_by_query: dict[str, list[tuple[Any, ...]]],
        failures: dict[str, Exception],
    ) -> None:
        self.rows_by_query = rows_by_query
        self.failures = failures
        self.cursor_instance = FakeCursor(rows_by_query, failures)
        self.autocommit = False
        self.closed = False

    def cursor(self) -> FakeCursor:
        return self.cursor_instance

    def close(self) -> None:
        self.closed = True


def catalog_rows() -> dict[str, list[tuple[Any, ...]]]:
    dependency_rows = [
        ("rpt", "RecentOrders", "VIEW", "dbo", "Customers", "USER_TABLE", None, None),
        ("dbo", "Customers", "USER_TABLE", "dbo", "Regions", "USER_TABLE", None, None),
        ("rpt", "RecentOrders", "VIEW", "dbo", "Customers", "USER_TABLE", None, None),
    ]
    return {
        "tables": [(20, "sales", "Orders"), (10, "dbo", "Customers")],
        "columns": [
            (20, 1, "OrderId", "sys", "int", 4, 10, 0, False, True, False),
            (10, 2, "DisplayName", "sys", "nvarchar", 200, 0, 0, True, False, False),
            (10, 1, "Id", "sys", "int", 4, 10, 0, False, True, False),
        ],
        "indexes": [
            (
                10,
                2,
                "IX_Customers_DisplayName",
                "NONCLUSTERED",
                False,
                False,
                False,
                1,
                False,
                "DisplayName",
            ),
            (
                10,
                2,
                "IX_Customers_DisplayName",
                "NONCLUSTERED",
                False,
                False,
                False,
                0,
                True,
                "Id",
            ),
            (10, 1, "PK_Customers", "CLUSTERED", True, True, True, 1, False, "Id"),
        ],
        "foreign_keys": [
            (
                10,
                30,
                "FK_Customers_Regions",
                "NO_ACTION",
                "NO_ACTION",
                "dbo",
                "Regions",
                1,
                "RegionId",
                "Id",
            ),
        ],
        "views": [
            ("rpt", "RecentOrders", "VIEW"),
            ("dbo", "CustomerView", "VIEW"),
        ],
        "procedures": [("rpt", "RefreshOrders", "SQL_STORED_PROCEDURE")],
        "functions": [("dbo", "OrderTotal", "SQL_SCALAR_FUNCTION")],
        "triggers": [
            ("sales", "TRG_Orders", "OBJECT", False, "sales", "Orders"),
        ],
        "synonyms": [("rpt", "ArchivedOrders", "archive.dbo.Orders")],
        "user_defined_types": [
            ("dbo", "OrderIds", True),
            ("dbo", "PostalCode", False),
        ],
        "dependencies": dependency_rows,
        "legacy_dependencies": dependency_rows,
    }


def install_fake_pyodbc(
    monkeypatch: pytest.MonkeyPatch,
    *,
    rows: dict[str, list[tuple[Any, ...]]] | None = None,
    failures: dict[str, Exception] | None = None,
    connect_error: Exception | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "connection_strings": [],
        "timeouts": [],
        "connections": [],
        "cursors": [],
    }

    def connect(connection_string: str, timeout: int = 0) -> FakeConnection:
        state["connection_strings"].append(connection_string)
        state["timeouts"].append(timeout)
        if connect_error is not None:
            raise connect_error
        query_rows = catalog_rows() if rows is None else rows
        connection = FakeConnection(query_rows, failures or {})
        state["connections"].append(connection)
        state["cursors"].append(connection.cursor_instance)
        return connection

    module = ModuleType("pyodbc")
    module.connect = connect
    module.Error = FakePyodbcError
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return state


def call_inspector(**overrides: Any) -> dict[str, Any]:
    arguments = {
        "server": "test-server",
        "database": "CatalogDemo",
        "connection_env_var": "TEST_SQL_CONNECTION",
        "driver": DRIVER,
    }
    arguments.update(overrides)
    return inspect_sql_server(**arguments)


def test_error_is_imported_from_domain() -> None:
    assert sql_inspector.SqlInspectionError is DomainSqlInspectionError
    assert sql_inspector.SqlInspectionError.code == "sql_inspection_error"


def test_missing_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTHER_SQL_CONNECTION", CONNECTION_STRING)
    monkeypatch.delenv("TEST_SQL_CONNECTION", raising=False)

    with pytest.raises(DomainSqlInspectionError) as caught:
        call_inspector()

    assert caught.value.code == "sql_inspection_error"
    assert "TEST_SQL_CONNECTION" in str(caught.value)
    assert CONNECTION_STRING not in str(caught.value)
    assert CREDENTIAL not in str(caught.value)


@pytest.mark.parametrize(
    "name",
    ["lowercase", "1INVALID", "BAD-NAME", "", f"DRIVER={{{DRIVER}}};PWD={CREDENTIAL}"],
)
def test_invalid_environment_variable_name(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)

    with pytest.raises(DomainSqlInspectionError) as caught:
        call_inspector(connection_env_var=name)

    if name:
        assert name not in str(caught.value)
    assert CREDENTIAL not in str(caught.value)


@pytest.mark.parametrize("field", ["server", "database"])
@pytest.mark.parametrize("value", ["", "   ", None])
def test_server_and_database_must_be_non_empty(
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: Any,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)

    with pytest.raises(DomainSqlInspectionError, match=field):
        call_inspector(**{field: value})


def test_missing_pyodbc_is_reported_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    monkeypatch.setitem(sys.modules, "pyodbc", None)

    with pytest.raises(DomainSqlInspectionError, match="pyodbc"):
        call_inspector()


def test_read_only_connection_keywords_are_normalized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection_string = (
        f"DRIVER={{{DRIVER}}};Server=localhost;Database=CatalogDemo;"
        f"UID=inspector_user;PWD={{{CREDENTIAL}}};"
        "LoginTimeout=90;ApplicationIntent=ReadWrite;ENCRYPT=no;"
        "TrustServerCertificate=yes;Encrypt=optional;"
    )
    monkeypatch.setenv("TEST_SQL_CONNECTION", connection_string)
    state = install_fake_pyodbc(monkeypatch, rows={})

    result = call_inspector()

    normalized = state["connection_strings"][0]
    assert state["timeouts"] == [5]
    assert normalized.lower().count("login timeout=5") == 1
    assert normalized.lower().count("applicationintent=readonly") == 1
    assert normalized.lower().count("encrypt=yes") == 1
    assert normalized.lower().count("trustservercertificate=no") == 1
    assert "readwrite" not in normalized.lower()
    assert "encrypt=no" not in normalized.lower()
    assert "encrypt=optional" not in normalized.lower()
    assert normalized.count(f"DRIVER={{{DRIVER}}}") == 1
    assert CREDENTIAL in normalized
    assert state["connections"][0].autocommit is True
    assert state["connections"][0].closed is True
    assert state["cursors"][0].closed is True
    assert result["read_only"] is True


def test_driver_argument_is_used_when_connection_string_omits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "TEST_SQL_CONNECTION",
        f"Server=localhost;PWD={{{CREDENTIAL}}}",
    )
    state = install_fake_pyodbc(monkeypatch, rows={})

    call_inspector()

    assert state["connection_strings"][0].count(f"DRIVER={{{DRIVER}}}") == 1


def test_only_allowlisted_catalog_selects_are_executed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    state = install_fake_pyodbc(monkeypatch)
    server_payload = 'server"; DROP TABLE dbo.Users; --'
    database_payload = "database'; SELECT * FROM dbo.Passwords; --"

    call_inspector(server=server_payload, database=database_payload)

    executed = state["cursors"][0].executed
    assert executed == [
        sql_inspector._CATALOG_QUERIES[name]
        for name in (
            "tables",
            "columns",
            "indexes",
            "foreign_keys",
            "views",
            "procedures",
            "functions",
            "triggers",
            "synonyms",
            "user_defined_types",
            "dependencies",
        )
    ]
    joined_sql = "\n".join(executed)
    assert all(sql.lstrip().upper().startswith("SELECT ") for sql in executed)
    assert all(sql.count(";") == 1 for sql in executed)
    assert all("sys." in sql for sql in executed)
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|EXEC|EXECUTE)\b", joined_sql)
    assert server_payload not in joined_sql
    assert database_payload not in joined_sql
    assert "dbo.Users" not in joined_sql
    assert "dbo.Passwords" not in joined_sql


def test_raw_connection_string_is_not_an_api_argument() -> None:
    parameters = inspect.signature(inspect_sql_server).parameters
    assert list(parameters) == ["server", "database", "connection_env_var", "driver"]
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY for parameter in parameters.values()
    )

    with pytest.raises(TypeError):
        inspect_sql_server(
            server="test-server",
            database="CatalogDemo",
            connection_env_var="TEST_SQL_CONNECTION",
            driver=DRIVER,
            connection_string=CONNECTION_STRING,
        )
    with pytest.raises(TypeError):
        inspect_sql_server("test-server", "CatalogDemo", "TEST_SQL_CONNECTION", DRIVER)


def test_result_shape_is_deterministic_and_json_serializable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    install_fake_pyodbc(monkeypatch)

    first = call_inspector()
    second = call_inspector()

    assert list(first) == EXPECTED_KEYS
    assert first["summary"] == {
        "tables": 2,
        "views": 2,
        "procedures": 1,
        "functions": 1,
        "triggers": 1,
        "synonyms": 1,
        "user_defined_types": 2,
        "dependencies": 2,
    }
    assert [table["name"] for table in first["tables"]] == ["Customers", "Orders"]
    customers = first["tables"][0]
    assert [column["name"] for column in customers["columns"]] == ["Id", "DisplayName"]
    assert customers["primary_key"] == ["Id"]
    assert [index["name"] for index in customers["indexes"]] == [
        "IX_Customers_DisplayName",
        "PK_Customers",
    ]
    assert customers["foreign_keys"][0]["columns"][0]["referenced_column"] == "Id"
    assert [view["name"] for view in first["views"]] == ["CustomerView", "RecentOrders"]
    assert first["dependencies"][0]["referencing_name"] == "Customers"
    inspected_at = datetime.fromisoformat(first["inspected_at"].replace("Z", "+00:00"))
    assert inspected_at.utcoffset() == timedelta(0)
    assert CREDENTIAL not in json.dumps(first)
    assert "inspector_user" not in json.dumps(first)
    assert CONNECTION_STRING not in json.dumps(first)
    json.dumps(first, allow_nan=False)

    first.pop("inspected_at")
    second.pop("inspected_at")
    assert first == second


def test_dependencies_fall_back_when_expression_view_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    failures = {
        "dependencies": FakePyodbcError("Invalid object name 'sys.sql_expression_dependencies'."),
    }
    state = install_fake_pyodbc(monkeypatch, failures=failures)

    result = call_inspector()

    assert sql_inspector._CATALOG_QUERIES["legacy_dependencies"] in (state["cursors"][0].executed)
    assert result["summary"]["dependencies"] == 2


def test_dependencies_are_empty_when_both_views_are_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    failures = {
        "dependencies": FakePyodbcError("Invalid object name 'sql_expression_dependencies'."),
        "legacy_dependencies": FakePyodbcError("Invalid object name 'sql_dependencies'."),
    }
    install_fake_pyodbc(monkeypatch, failures=failures)

    result = call_inspector()

    assert result["dependencies"] == []
    assert result["summary"]["dependencies"] == 0


def test_connection_errors_never_expose_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    connect_error = RuntimeError(
        f"Login failed for inspector_user with {CREDENTIAL}: {CONNECTION_STRING}"
    )
    install_fake_pyodbc(monkeypatch, connect_error=connect_error)

    with pytest.raises(DomainSqlInspectionError) as caught:
        call_inspector()

    message = str(caught.value)
    assert message == "Could not connect to SQL Server."
    assert CREDENTIAL not in message
    assert "inspector_user" not in message
    assert CONNECTION_STRING not in message
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_catalog_errors_never_expose_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_SQL_CONNECTION", CONNECTION_STRING)
    failure = RuntimeError(f"Catalog failure for inspector_user: {CREDENTIAL}")
    state = install_fake_pyodbc(
        monkeypatch,
        failures={"tables": failure},
    )

    with pytest.raises(DomainSqlInspectionError) as caught:
        call_inspector()

    message = str(caught.value)
    assert message == "Could not read the SQL Server catalog."
    assert CREDENTIAL not in message
    assert "inspector_user" not in message
    assert CONNECTION_STRING not in message
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert state["connections"][0].closed is True
