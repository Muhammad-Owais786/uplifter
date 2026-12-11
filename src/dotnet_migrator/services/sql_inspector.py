from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Any

from ..domain.errors import SqlInspectionError

__all__ = ["SqlInspectionError", "inspect_sql_server"]

_ENV_VAR_PATTERN = re.compile(r"[A-Z_][A-Z0-9_]*\Z")
_DRIVER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _().-]{0,127}\Z")
_LOGIN_TIMEOUT_SECONDS = 5
_MAX_TABLES = 2_000
_MAX_COLUMNS = 50_000
_MAX_INDEXES = 20_000
_MAX_FOREIGN_KEYS = 20_000
_MAX_OBJECTS = 5_000
_MAX_DEPENDENCIES = 20_000

_REQUIRED_CONNECTION_KEYWORDS = {
    "LOGINTIMEOUT": "Login Timeout",
    "APPLICATIONINTENT": "ApplicationIntent",
    "ENCRYPT": "Encrypt",
    "TRUSTSERVERCERTIFICATE": "TrustServerCertificate",
}
_REQUIRED_CONNECTION_VALUES = {
    "LOGINTIMEOUT": "5",
    "APPLICATIONINTENT": "ReadOnly",
    "ENCRYPT": "yes",
    "TRUSTSERVERCERTIFICATE": "no",
}

_CATALOG_QUERIES = {
    "tables": """
SELECT TOP (2000)
    t.object_id,
    s.name AS schema_name,
    t.name
FROM sys.tables AS t
INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id
WHERE t.is_ms_shipped = 0
ORDER BY s.name, t.name;
""",
    "columns": """
SELECT TOP (50000)
    t.object_id,
    c.column_id,
    c.name,
    ts.name AS type_schema_name,
    ty.name AS type_name,
    c.max_length,
    c.precision,
    c.scale,
    c.is_nullable,
    c.is_identity,
    c.is_computed
FROM sys.columns AS c
INNER JOIN sys.tables AS t ON t.object_id = c.object_id
INNER JOIN sys.types AS ty ON ty.user_type_id = c.user_type_id
INNER JOIN sys.schemas AS ts ON ts.schema_id = ty.schema_id
INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id
WHERE t.is_ms_shipped = 0
ORDER BY s.name, t.name, c.column_id;
""",
    "indexes": """
SELECT TOP (20000)
    t.object_id,
    i.index_id,
    i.name,
    i.type_desc,
    i.is_unique,
    i.is_primary_key,
    i.is_unique_constraint,
    ic.key_ordinal,
    ic.is_included_column,
    c.name AS column_name
FROM sys.indexes AS i
INNER JOIN sys.tables AS t ON t.object_id = i.object_id
INNER JOIN sys.index_columns AS ic
    ON ic.object_id = i.object_id AND ic.index_id = i.index_id
INNER JOIN sys.columns AS c
    ON c.object_id = ic.object_id AND c.column_id = ic.column_id
INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id
WHERE t.is_ms_shipped = 0 AND i.index_id > 0 AND i.is_hypothetical = 0
ORDER BY s.name, t.name, i.index_id, ic.key_ordinal, ic.index_column_id;
""",
    "foreign_keys": """
SELECT TOP (20000)
    fk.parent_object_id,
    fk.object_id,
    fk.name,
    fk.delete_referentialential_action_desc,
    fk.update_referentialential_action_desc,
    rs.name AS referenced_schema_name,
    rt.name AS referenced_table_name,
    fkc.constraint_column_id,
    pc.name AS column_name,
    rc.name AS referenced_column_name
FROM sys.foreign_keys AS fk
INNER JOIN sys.tables AS pt ON pt.object_id = fk.parent_object_id
INNER JOIN sys.tables AS rt ON rt.object_id = fk.referenced_object_id
INNER JOIN sys.schemas AS ps ON ps.schema_id = pt.schema_id
INNER JOIN sys.schemas AS rs ON rs.schema_id = rt.schema_id
INNER JOIN sys.foreign_key_columns AS fkc ON fkc.constraint_object_id = fk.object_id
INNER JOIN sys.columns AS pc
    ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
INNER JOIN sys.columns AS rc
    ON rc.object_id = fkc.referenced_object_id
    AND rc.column_id = fkc.referenced_column_id
WHERE fk.is_ms_shipped = 0
ORDER BY ps.name, pt.name, fk.name, fkc.constraint_column_id;
""",
    "views": """
SELECT TOP (5000)
    s.name AS schema_name,
    v.name,
    v.type_desc
FROM sys.views AS v
INNER JOIN sys.schemas AS s ON s.schema_id = v.schema_id
WHERE v.is_ms_shipped = 0
ORDER BY s.name, v.name;
""",
    "procedures": """
SELECT TOP (5000)
    s.name AS schema_name,
    p.name,
    p.type_desc
FROM sys.procedures AS p
INNER JOIN sys.schemas AS s ON s.schema_id = p.schema_id
WHERE p.is_ms_shipped = 0
ORDER BY s.name, p.name;
""",
    "functions": """
SELECT TOP (5000)
    s.name AS schema_name,
    o.name,
    o.type_desc
FROM sys.objects AS o
INNER JOIN sys.schemas AS s ON s.schema_id = o.schema_id
WHERE o.is_ms_shipped = 0 AND o.type IN ('FN', 'IF', 'TF')
ORDER BY s.name, o.name, o.type;
""",
    "triggers": """
SELECT TOP (5000)
    s.name AS schema_name,
    tr.name,
    tr.parent_class_desc,
    tr.is_disabled,
    ps.name AS parent_schema_name,
    p.name AS parent_name
FROM sys.triggers AS tr
INNER JOIN sys.schemas AS s ON s.schema_id = tr.schema_id
LEFT JOIN sys.objects AS p ON p.object_id = tr.parent_id
LEFT JOIN sys.schemas AS ps ON ps.schema_id = p.schema_id
WHERE tr.is_ms_shipped = 0
ORDER BY s.name, tr.name;
""",
    "synonyms": """
SELECT TOP (5000)
    s.name AS schema_name,
    syn.name,
    syn.base_object_name
FROM sys.synonyms AS syn
INNER JOIN sys.schemas AS s ON s.schema_id = syn.schema_id
WHERE syn.is_ms_shipped = 0
ORDER BY s.name, syn.name;
""",
    "user_defined_types": """
SELECT TOP (5000)
    s.name AS schema_name,
    ty.name,
    ty.is_table_type
FROM sys.types AS ty
INNER JOIN sys.schemas AS s ON s.schema_id = ty.schema_id
WHERE ty.is_user_defined = 1
ORDER BY s.name, ty.name;
""",
    "dependencies": """
SELECT TOP (20000)
    COALESCE(rs.name, N''),
    COALESCE(ro.name, N''),
    COALESCE(ro.type_desc, N''),
    COALESCE(vs.name, N''),
    COALESCE(vo.name, N''),
    COALESCE(vo.type_desc, N''),
    d.referenced_server_name,
    d.referenced_database_name
FROM sys.sql_expression_dependencies AS d
LEFT JOIN sys.objects AS ro ON ro.object_id = d.referencing_id
LEFT JOIN sys.objects AS vo ON vo.object_id = d.referenced_id
LEFT JOIN sys.schemas AS rs ON rs.schema_id = ro.schema_id
LEFT JOIN sys.schemas AS vs ON vs.schema_id = vo.schema_id
ORDER BY rs.name, ro.name, ro.type_desc, vs.name, vo.name, vo.type_desc,
    d.referenced_server_name, d.referenced_database_name;
""",
    "legacy_dependencies": """
SELECT TOP (20000)
    COALESCE(rs.name, N''),
    COALESCE(ro.name, N''),
    COALESCE(ro.type_desc, N''),
    COALESCE(vs.name, N''),
    COALESCE(vo.name, N''),
    COALESCE(vo.type_desc, N''),
    d.referenced_server_name,
    d.referenced_database_name
FROM sys.sql_dependencies AS d
LEFT JOIN sys.objects AS ro ON ro.object_id = d.referencing_id
LEFT JOIN sys.objects AS vo ON vo.object_id = d.referenced_id
LEFT JOIN sys.schemas AS rs ON rs.schema_id = ro.schema_id
LEFT JOIN sys.schemas AS vs ON vs.schema_id = vo.schema_id
ORDER BY rs.name, ro.name, ro.type_desc, vs.name, vo.name, vo.type_desc,
    d.referenced_server_name, d.referenced_database_name;
""",
}


def _canonical_keyword(key: str) -> str:
    return re.sub(r"[\s_-]+", "", key).upper()


def _split_connection_string(connection_string: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    braced = False
    quoted = False
    index = 0
    while index < len(connection_string):
        char = connection_string[index]
        if braced:
            current.append(char)
            if char == "}":
                if index + 1 < len(connection_string) and connection_string[index + 1] == "}":
                    current.append("}")
                    index += 2
                    continue
                braced = False
        elif quoted:
            current.append(char)
            if char == '"':
                quoted = False
        elif char == "{":
            braced = True
            current.append(char)
        elif char == '"':
            quoted = True
            current.append(char)
        elif char == ";":
            if current:
                parts.append("".join(current).strip())
                current = []
        else:
            current.append(char)
        index += 1
    if braced or quoted:
        raise SqlInspectionError("The SQL Server connection string is malformed.")
    if current:
        parts.append("".join(current).strip())
    return parts


def _read_only_connection_string(connection_string: str, driver: str) -> str:
    parts = _split_connection_string(connection_string)
    normalized: list[str] = []
    seen: set[str] = set()
    for part in parts:
        raw_key, separator, value = part.partition("=")
        key = _canonical_keyword(raw_key)
        if key in _REQUIRED_CONNECTION_KEYWORDS:
            if key not in seen:
                normalized.append(
                    f"{_REQUIRED_CONNECTION_KEYWORDS[key]}={_REQUIRED_CONNECTION_VALUES[key]}"
                )
                seen.add(key)
        elif key == "DRIVER":
            if key not in seen:
                driver_value = value.strip() if separator else ""
                normalized.append(part if driver_value else f"DRIVER={{{driver}}}")
                seen.add(key)
        else:
            normalized.append(part)
    for key, keyword in _REQUIRED_CONNECTION_KEYWORDS.items():
        if key not in seen:
            normalized.append(f"{keyword}={_REQUIRED_CONNECTION_VALUES[key]}")
    if "DRIVER" not in seen:
        normalized.append(f"DRIVER={{{driver}}}")
    return ";".join(normalized)


def _fetch_catalog(cursor: Any, query_name: str, limit: int) -> list[tuple[Any, ...]]:
    cursor.execute(_CATALOG_QUERIES[query_name])
    return list(cursor.fetchall())[:limit]


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _optional_text(value: Any) -> str | None:
    return None if value is None else str(value)


def _integer(value: Any) -> int | None:
    return None if value is None else int(value)


def _name_sort_key(item: dict[str, Any], *fields: str) -> tuple[tuple[str, str], ...]:
    return tuple((_text(item.get(field)).casefold(), _text(item.get(field))) for field in fields)


def _inspect_tables(cursor: Any) -> list[dict[str, Any]]:
    tables: dict[int, dict[str, Any]] = {}
    for row in _fetch_catalog(cursor, "tables", _MAX_TABLES):
        tables[int(row[0])] = {
            "schema": _text(row[1]),
            "name": _text(row[2]),
            "columns": [],
            "primary_key": [],
            "indexes": [],
            "foreign_keys": [],
        }

    for row in _fetch_catalog(cursor, "columns", _MAX_COLUMNS):
        table = tables.get(int(row[0]))
        if table is None:
            continue
        type_schema = _text(row[3])
        type_name = _text(row[4])
        table["columns"].append(
            {
                "name": _text(row[2]),
                "ordinal": _integer(row[1]),
                "data_type": (type_name if type_schema == "sys" else f"{type_schema}.{type_name}"),
                "type_schema": type_schema,
                "type_name": type_name,
                "max_length": _integer(row[5]),
                "precision": _integer(row[6]),
                "scale": _integer(row[7]),
                "is_nullable": bool(row[8]),
                "is_identity": bool(row[9]),
                "is_computed": bool(row[10]),
            }
        )

    indexes: dict[tuple[int, int], dict[str, Any]] = {}
    for row in _fetch_catalog(cursor, "indexes", _MAX_INDEXES):
        table = tables.get(int(row[0]))
        if table is None:
            continue
        key = (int(row[0]), int(row[1]))
        index = indexes.get(key)
        if index is None:
            index = {
                "name": _text(row[2]),
                "type": _text(row[3]),
                "is_unique": bool(row[4]),
                "is_primary_key": bool(row[5]),
                "is_unique_constraint": bool(row[6]),
                "columns": [],
            }
            indexes[key] = index
            table["indexes"].append(index)
        index["columns"].append(
            {
                "name": _text(row[9]),
                "ordinal": _integer(row[7]),
                "is_included": bool(row[8]),
            }
        )

    foreign_keys: dict[tuple[int, int], dict[str, Any]] = {}
    for row in _fetch_catalog(cursor, "foreign_keys", _MAX_FOREIGN_KEYS):
        table = tables.get(int(row[0]))
        if table is None:
            continue
        key = (int(row[0]), int(row[1]))
        foreign_key = foreign_keys.get(key)
        if foreign_key is None:
            foreign_key = {
                "name": _text(row[2]),
                "referenced_schema": _text(row[5]),
                "referenced_table": _text(row[6]),
                "on_delete": _text(row[3]),
                "on_update": _text(row[4]),
                "columns": [],
            }
            foreign_keys[key] = foreign_key
            table["foreign_keys"].append(foreign_key)
        foreign_key["columns"].append(
            {
                "ordinal": _integer(row[7]),
                "column": _text(row[8]),
                "referenced_column": _text(row[9]),
            }
        )

    for table in tables.values():
        table["columns"].sort(key=lambda column: (column["ordinal"], column["name"]))
        table["indexes"].sort(key=lambda index: _name_sort_key(index, "name", "type"))
        for index in table["indexes"]:
            index["columns"].sort(
                key=lambda column: (
                    column["ordinal"] == 0,
                    column["ordinal"],
                    column["name"],
                )
            )
            if index["is_primary_key"]:
                table["primary_key"].extend(
                    column["name"]
                    for column in index["columns"]
                    if not column["is_included"] and column["ordinal"] > 0
                )
        table["foreign_keys"].sort(key=lambda foreign_key: _name_sort_key(foreign_key, "name"))
        for foreign_key in table["foreign_keys"]:
            foreign_key["columns"].sort(key=lambda column: (column["ordinal"], column["column"]))
    return sorted(tables.values(), key=lambda table: _name_sort_key(table, "schema", "name"))


def _inspect_named_objects(cursor: Any, query_name: str) -> list[dict[str, Any]]:
    objects = [
        {"schema": _text(row[0]), "name": _text(row[1]), "type": _text(row[2])}
        for row in _fetch_catalog(cursor, query_name, _MAX_OBJECTS)
    ]
    return sorted(objects, key=lambda item: _name_sort_key(item, "schema", "name", "type"))


def _inspect_triggers(cursor: Any) -> list[dict[str, Any]]:
    triggers = [
        {
            "schema": _text(row[0]),
            "name": _text(row[1]),
            "parent_class": _text(row[2]),
            "is_disabled": bool(row[3]),
            "parent_schema": _optional_text(row[4]),
            "parent_name": _optional_text(row[5]),
        }
        for row in _fetch_catalog(cursor, "triggers", _MAX_OBJECTS)
    ]
    return sorted(triggers, key=lambda item: _name_sort_key(item, "schema", "name"))


def _inspect_synonyms(cursor: Any) -> list[dict[str, Any]]:
    synonyms = [
        {
            "schema": _text(row[0]),
            "name": _text(row[1]),
            "base_object_name": _optional_text(row[2]),
        }
        for row in _fetch_catalog(cursor, "synonyms", _MAX_OBJECTS)
    ]
    return sorted(synonyms, key=lambda item: _name_sort_key(item, "schema", "name"))


def _inspect_user_defined_types(cursor: Any) -> list[dict[str, Any]]:
    user_defined_types = [
        {
            "schema": _text(row[0]),
            "name": _text(row[1]),
            "type": "TABLE_TYPE" if bool(row[2]) else "TYPE",
        }
        for row in _fetch_catalog(cursor, "user_defined_types", _MAX_OBJECTS)
    ]
    return sorted(
        user_defined_types,
        key=lambda item: _name_sort_key(item, "schema", "name", "type"),
    )


def _missing_catalog_view(error: Exception) -> bool:
    for value in error.args[:2]:
        if isinstance(value, int) and value == 208:
            return True
        if isinstance(value, str) and value.upper() == "42S02":
            return True
    message = str(error).casefold()
    if "missing view" in message:
        return True
    markers = (
        "invalid object name",
        "does not exist",
        "not found",
        "could not find",
        "unavailable",
    )
    return any(marker in message for marker in markers)


def _inspect_dependencies(cursor: Any) -> list[dict[str, Any]]:
    rows: list[tuple[Any, ...]] = []
    for query_name in ("dependencies", "legacy_dependencies"):
        try:
            rows = _fetch_catalog(cursor, query_name, _MAX_DEPENDENCIES)
            break
        except Exception as error:
            if not _missing_catalog_view(error):
                raise
    dependencies: list[dict[str, Any]] = []
    seen: set[tuple[str | None, ...]] = set()
    for row in rows:
        key = tuple(_optional_text(row[index]) for index in range(8))
        if key in seen:
            continue
        seen.add(key)
        dependencies.append(
            {
                "referencing_schema": key[0],
                "referencing_name": key[1],
                "referencing_type": key[2],
                "referenced_schema": key[3],
                "referenced_name": key[4],
                "referenced_type": key[5],
                "referenced_server": key[6],
                "referenced_database": key[7],
            }
        )
    return sorted(
        dependencies,
        key=lambda item: _name_sort_key(
            item,
            "referencing_schema",
            "referencing_name",
            "referencing_type",
            "referenced_schema",
            "referenced_name",
            "referenced_type",
            "referenced_server",
            "referenced_database",
        ),
    )


def _close_quietly(resource: Any) -> None:
    if resource is not None:
        try:
            resource.close()
        except Exception:
            pass


def inspect_sql_server(
    *,
    server: str,
    database: str,
    connection_env_var: str,
    driver: str,
) -> dict:
    if not isinstance(server, str) or not server.strip():
        raise SqlInspectionError("server must be a non-empty string.")
    if not isinstance(database, str) or not database.strip():
        raise SqlInspectionError("database must be a non-empty string.")
    if not isinstance(connection_env_var, str) or not _ENV_VAR_PATTERN.fullmatch(
        connection_env_var
    ):
        raise SqlInspectionError(
            "connection_env_var must be an uppercase environment variable name."
        )
    if not isinstance(driver, str) or not _DRIVER_PATTERN.fullmatch(driver.strip()):
        raise SqlInspectionError("driver must be a non-empty ODBC driver name.")

    connection_string = os.environ.get(connection_env_var)
    if connection_string is None or not connection_string.strip():
        raise SqlInspectionError(
            f"Environment variable {connection_env_var} is not set or is empty."
        )

    try:
        import pyodbc
    except ImportError:
        raise SqlInspectionError(
            "pyodbc is required for SQL Server inspection; install the sqlserver extra."
        ) from None

    safe_connection_string = _read_only_connection_string(connection_string, driver.strip())
    inspected_at = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    connection: Any = None
    cursor: Any = None
    catalog_failed = False
    try:
        connect_failed = False
        try:
            connection = pyodbc.connect(
                safe_connection_string,
                timeout=_LOGIN_TIMEOUT_SECONDS,
            )
        except Exception:
            connect_failed = True
        if connect_failed:
            raise SqlInspectionError("Could not connect to SQL Server.")
        connection.autocommit = True
        cursor = connection.cursor()
        tables = _inspect_tables(cursor)
        views = _inspect_named_objects(cursor, "views")
        procedures = _inspect_named_objects(cursor, "procedures")
        functions = _inspect_named_objects(cursor, "functions")
        triggers = _inspect_triggers(cursor)
        synonyms = _inspect_synonyms(cursor)
        user_defined_types = _inspect_user_defined_types(cursor)
        dependencies = _inspect_dependencies(cursor)
    except SqlInspectionError:
        raise
    except Exception:
        catalog_failed = True
    finally:
        _close_quietly(cursor)
        _close_quietly(connection)
    if catalog_failed:
        raise SqlInspectionError("Could not read the SQL Server catalog.")

    return {
        "server": server.strip(),
        "database": database.strip(),
        "read_only": True,
        "inspected_at": inspected_at,
        "summary": {
            "tables": len(tables),
            "views": len(views),
            "procedures": len(procedures),
            "functions": len(functions),
            "triggers": len(triggers),
            "synonyms": len(synonyms),
            "user_defined_types": len(user_defined_types),
            "dependencies": len(dependencies),
        },
        "tables": tables,
        "views": views,
        "procedures": procedures,
        "functions": functions,
        "triggers": triggers,
        "synonyms": synonyms,
        "user_defined_types": user_defined_types,
        "dependencies": dependencies,
    }
