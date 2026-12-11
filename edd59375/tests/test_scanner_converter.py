from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from dotnet_migrator.domain.errors import ValidationError
from dotnet_migrator.services.compatibility import CompatibilityCatalog
from dotnet_migrator.services.converter import ProjectConverter
from dotnet_migrator.services.scanner import assess_source

ROOT = Path(__file__).parents[1]
DATA = ROOT / "src" / "dotnet_migrator" / "data"


def test_examples_are_classified_honestly() -> None:
    library = assess_source(ROOT / "examples" / "LegacyClassLibrary")
    mvc = assess_source(ROOT / "examples" / "LegacyAspNetMvc")

    assert library.automation_level == "automated"
    assert library.projects[0].target_framework == "net48"
    assert library.projects[0].packages[0].name == "Newtonsoft.Json"
    assert mvc.automation_level == "assessment_only"
    assert mvc.projects[0].app_model == "aspnet_mvc"


def test_scanner_detects_sql_and_entity_framework(tmp_path: Path) -> None:
    (tmp_path / "App.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net48</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (tmp_path / "Repository.cs").write_text(
        "using System.Data.SqlClient;\n"
        "public class Repository : System.Data.Entity.DbContext {}\n"
        "var command = new SqlCommand();\n",
        encoding="utf-8",
    )

    result = assess_source(tmp_path)

    assert result.sql_usage
    assert result.entity_framework_usage
    assert any(item["code"] == "SQL001" for item in result.warnings)
    assert any(item["code"] == "EF001" for item in result.warnings)


@pytest.mark.parametrize(
    ("marker", "content", "expected_model"),
    [
        ("Default.aspx", "<%@ Page %>", "aspnet_web_forms"),
        ("Service.svc", "<%@ ServiceHost %>", "wcf"),
    ],
)
def test_web_forms_and_wcf_are_blockers(
    tmp_path: Path,
    marker: str,
    content: str,
    expected_model: str,
) -> None:
    (tmp_path / "Web.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net48</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (tmp_path / marker).write_text(content, encoding="utf-8")

    result = assess_source(tmp_path)

    assert result.automation_level == "specialist"
    assert {item["code"] for item in result.blockers} == {"APP001"}
    assert result.detected_app_models == [expected_model]


def test_converter_builds_sdk_project_and_preserves_assembly_info(tmp_path: Path) -> None:
    source = ROOT / "examples" / "LegacyClassLibrary"
    project_root = tmp_path / "library"
    shutil.copytree(source, project_root)
    assessment = assess_source(project_root)
    converter = ProjectConverter(CompatibilityCatalog(DATA / "compatibility" / "packages.json"))

    warnings = converter.convert_project(
        project_root / "LegacyClassLibrary.csproj",
        assessment.projects[0],
        target_framework="net10.0",
        required_packages=set(),
    )

    root = ET.parse(project_root / "LegacyClassLibrary.csproj").getroot()
    assert root.attrib["Sdk"] == "Microsoft.NET.Sdk"
    assert root.findtext("PropertyGroup/TargetFramework") == "net10.0"
    assert root.findtext("PropertyGroup/GenerateAssemblyInfo") == "false"
    assert root.find("ItemGroup/PackageReference").attrib["Include"] == "Newtonsoft.Json"
    assert not (project_root / "packages.config").exists()
    assert any("AssemblyInfo" in warning for warning in warnings)


def test_converter_refuses_web_projects() -> None:
    from dotnet_migrator.domain.assessment import ProjectInventory

    converter = ProjectConverter(CompatibilityCatalog(DATA / "compatibility" / "packages.json"))
    inventory = ProjectInventory(
        path="Web.csproj",
        name="Web",
        target_framework="net48",
        output_type="Library",
        app_model="aspnet_mvc",
        sdk_style=False,
    )
    with pytest.raises(ValidationError, match="limited to class libraries and consoles"):
        converter.convert_project(
            Path("Web.csproj"),
            inventory,
            target_framework="net10.0",
            required_packages=set(),
        )
