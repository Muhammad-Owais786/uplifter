from __future__ import annotations


class MigratorError(Exception):
    code = "migrator_error"


class ValidationError(MigratorError):
    code = "validation_error"


class NotFoundError(MigratorError):
    code = "not_found"


class SourceAccessError(MigratorError):
    code = "source_access_error"


class UnsafeSourceError(SourceAccessError):
    code = "unsafe_source"


class CommandTimeoutError(MigratorError):
    code = "command_timeout"


class RuleError(MigratorError):
    code = "rule_error"


class SqlInspectionError(MigratorError):
    code = "sql_inspection_error"
