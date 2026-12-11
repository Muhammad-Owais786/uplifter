from pathlib import Path

from dotnet_migrator.services.rules import RuleEngine

RULES = Path(__file__).parents[1] / "src" / "dotnet_migrator" / "data" / "rules" / "default.json"


def test_sql_rule_updates_source_and_requires_package(tmp_path: Path) -> None:
    source = tmp_path / "Repository.cs"
    source.write_text(
        "using System.Data.SqlClient;\npublic class Repository {}\n", encoding="utf-8"
    )

    result = RuleEngine(RULES).apply(tmp_path, app_models=["class_library"])

    assert "using Microsoft.Data.SqlClient;" in source.read_text(encoding="utf-8")
    assert result.changed_files == ["Repository.cs"]
    assert "SQL001" in result.applied_rules
    assert "Microsoft.Data.SqlClient" in result.required_packages


def test_binary_formatter_is_blocked_without_modification(tmp_path: Path) -> None:
    source = tmp_path / "Unsafe.cs"
    original = (
        "using System.Runtime.Serialization.Formatters.Binary;\n"
        "var formatter = new BinaryFormatter();\n"
    )
    source.write_text(original, encoding="utf-8")

    result = RuleEngine(RULES).apply(tmp_path, app_models=["console"])

    assert source.read_text(encoding="utf-8") == original
    assert [item["code"] for item in result.blockers] == ["SEC001"]


def test_rules_do_not_apply_to_other_app_models(tmp_path: Path) -> None:
    source = tmp_path / "Repository.cs"
    source.write_text("using System.Data.SqlClient;\n", encoding="utf-8")

    result = RuleEngine(RULES).apply(tmp_path, app_models=["aspnet_mvc"])

    assert result.changed_files == []
    assert result.required_packages == set()
