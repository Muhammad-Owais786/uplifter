from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from ..domain.assessment import PackageReference, ProjectInventory, SourceAssessment
from ..domain.enums import AppModel, AutomationLevel
from ..domain.errors import ValidationError
from ..domain.target_policy import SUPPORT_MATRIX

_IGNORED_DIRECTORIES = {".git", "bin", "obj", "packages", ".vs", "node_modules"}
_STANDARD_IMPORTS = {
    "Microsoft.CSharp.targets",
    "Microsoft.Common.props",
    "Microsoft.Common.targets",
    "Microsoft.NET.Sdk",
    "Microsoft.NET.Sdk.Web",
    "Microsoft.NET.Sdk.WindowsDesktop",
}
_BUSINESS_LOGIC_PATTERNS = (
    ("Payroll", re.compile(r"\b(payroll|salary|wages?|overtime)\b", re.IGNORECASE)),
    ("Tax withholding", re.compile(r"\b(tax|withholding|deduction)\b", re.IGNORECASE)),
    ("Attendance", re.compile(r"\b(attendance|timesheet|leave balance)\b", re.IGNORECASE)),
    (
        "Financial posting",
        re.compile(r"\b(general ledger|journal entr|financial posting)\b", re.IGNORECASE),
    ),
    ("Invoice calculation", re.compile(r"\b(invoice|billing calculation)\b", re.IGNORECASE)),
    (
        "Employee entitlements",
        re.compile(r"\b(entitlement|benefit calculation|grants?)\b", re.IGNORECASE),
    ),
    (
        "Reporting",
        re.compile(r"\b(report generator|reporting logic|generate report)\b", re.IGNORECASE),
    ),
)


def assess_source(root: Path) -> SourceAssessment:
    project_paths = sorted(path for path in root.rglob("*.csproj") if not _is_ignored(path, root))
    solution_paths = sorted(path for path in root.rglob("*.sln") if not _is_ignored(path, root))
    source_paths = sorted(
        path
        for extension in ("*.cs", "*.vb", "*.config", "*.sql", "*.razor", "*.cshtml")
        for path in root.rglob(extension)
        if not _is_ignored(path, root)
    )
    source_text = "\n".join(_read_text(path) for path in source_paths)
    business_logic_findings = _scan_business_logic(source_paths, root)
    sql_usage = bool(
        re.search(
            r"\b(SqlConnection|SqlCommand|Dapper|FromSql|ExecuteSqlRaw|SqlDataAdapter)\b",
            source_text,
        )
    )
    ef_usage = bool(
        re.search(r"\b(DbContext|EntityFramework|Microsoft\.EntityFrameworkCore)\b", source_text)
    )
    projects = [_inspect_project(path, root, sql_usage, ef_usage) for path in project_paths]
    detected_models = sorted({project.app_model for project in projects})
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    if not projects:
        blockers.append(
            {
                "code": "SRC001",
                "message": "No C# or VB.NET project files were found.",
                "path": ".",
            }
        )

    for project in projects:
        for com_reference in project.com_references:
            blockers.append(
                {
                    "code": "REF001",
                    "message": f"COM reference requires specialist migration: {com_reference}",
                    "path": project.path,
                }
            )
        for binary in project.loose_binaries:
            blockers.append(
                {
                    "code": "REF002",
                    "message": (
                        f"Loose binary requires a compatible package or vendor build: {binary}"
                    ),
                    "path": project.path,
                }
            )
        for import_path in project.custom_imports:
            warnings.append(
                {
                    "code": "MSB001",
                    "message": f"Custom MSBuild import must be reviewed: {import_path}",
                    "path": project.path,
                }
            )
        if project.app_model in {AppModel.ASPNET_WEB_FORMS, AppModel.WCF}:
            blockers.append(
                {
                    "code": "APP001",
                    "message": f"{project.app_model} is not an automated MVP migration path.",
                    "path": project.path,
                }
            )

    if ef_usage:
        warnings.append(
            {
                "code": "EF001",
                "message": (
                    "Entity Framework usage detected. EF6-to-EF-Core requires behavioral review."
                ),
                "path": ".",
            }
        )
    if sql_usage:
        warnings.append(
            {
                "code": "SQL001",
                "message": (
                    "SQL Server usage detected. Attach a read-only catalog inspection "
                    "when available."
                ),
                "path": ".",
            }
        )

    if business_logic_findings:
        warnings.append(
            {
                "code": "BIZ001",
                "message": (
                    "Potential business-logic areas were identified. Behavioral equivalence "
                    "requires dedicated tests and human review."
                ),
                "path": ".",
            }
        )

    automation = _aggregate_automation(detected_models)
    if automation == AutomationLevel.AUTOMATED:
        action = "Run deterministic conversion and compiler-backed validation."
    elif automation == AutomationLevel.ASSESSMENT_ONLY:
        action = "Produce a specialist-reviewed migration plan; do not claim automated completion."
    elif automation == AutomationLevel.SPECIALIST:
        action = "Route to a specialist migration track."
    else:
        action = "Source is outside the supported automation boundary."

    return SourceAssessment(
        projects=projects,
        source_files=len(source_paths),
        solution_files=[path.relative_to(root).as_posix() for path in solution_paths],
        detected_app_models=detected_models,
        sql_usage=sql_usage,
        entity_framework_usage=ef_usage,
        blockers=blockers,
        warnings=warnings,
        automation_level=automation.value,
        recommended_action=action,
        business_logic_findings=business_logic_findings,
    )


def _inspect_project(
    path: Path,
    root: Path,
    sql_usage: bool,
    ef_usage: bool,
) -> ProjectInventory:
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as exc:
        raise ValidationError(
            f"Invalid project file {path.relative_to(root).as_posix()}: {exc}"
        ) from exc
    project_element = tree.getroot()
    properties = _properties(project_element)
    sdk_style = "Sdk" in project_element.attrib or any(
        child.tag.rsplit("}", 1)[-1] == "Sdk" for child in project_element
    )
    target_framework = properties.get("TargetFramework") or _legacy_tfm(
        properties.get("TargetFrameworkVersion", "")
    )
    output_type = properties.get("OutputType", "Library")
    packages: dict[str, PackageReference] = {}
    project_references: list[str] = []
    assembly_references: list[str] = []
    custom_imports: list[str] = []
    com_references: list[str] = []
    loose_binaries: list[str] = []

    for element in project_element.iter():
        name = element.tag.rsplit("}", 1)[-1]
        include = element.attrib.get("Include", "")
        if name == "PackageReference":
            package_name = include or element.attrib.get("Update", "")
            version = element.attrib.get("Version") or _child_text(element, "Version")
            if package_name:
                packages[package_name] = PackageReference(package_name, version, "PackageReference")
        elif name == "ProjectReference":
            if include:
                project_references.append(include.replace("\\", "/"))
        elif name == "Reference":
            assembly_name = include.split(",")[0]
            hint_path = _child_text(element, "HintPath")
            if assembly_name:
                assembly_references.append(assembly_name)
            if hint_path and not _is_framework_assembly(assembly_name):
                loose_binaries.append(hint_path.replace("\\", "/"))
        elif name == "COMReference":
            com_references.append(include or "COM")
        elif name == "Import" and element.attrib.get("Project"):
            import_name = Path(element.attrib["Project"].replace("\\", "/")).name
            if import_name not in _STANDARD_IMPORTS and "$" not in element.attrib["Project"]:
                custom_imports.append(element.attrib["Project"].replace("\\", "/"))

    packages_config = path.parent / "packages.config"
    if packages_config.is_file():
        for package in _parse_packages_config(packages_config):
            packages.setdefault(package.name, package)

    app_model = _detect_app_model(
        path,
        root,
        project_element,
        properties,
        assembly_references,
        packages,
        output_type,
    )
    return ProjectInventory(
        path=path.relative_to(root).as_posix(),
        name=path.stem,
        target_framework=target_framework,
        output_type=output_type,
        app_model=app_model.value,
        sdk_style=sdk_style,
        packages=sorted(packages.values(), key=lambda package: package.name.lower()),
        project_references=project_references,
        assembly_references=assembly_references,
        custom_imports=custom_imports,
        com_references=com_references,
        loose_binaries=loose_binaries,
        sql_usage=sql_usage,
        entity_framework_usage=ef_usage,
    )


def _detect_app_model(
    path: Path,
    root: Path,
    project_element: ET.Element,
    properties: dict[str, str],
    assembly_references: list[str],
    packages: dict[str, PackageReference],
    output_type: str,
) -> AppModel:
    project_xml = ET.tostring(project_element, encoding="unicode")
    if "PresentationFramework" in project_xml or properties.get("UseWPF") == "true":
        return AppModel.WPF
    if "System.Windows.Forms" in project_xml or properties.get("UseWindowsForms") == "true":
        return AppModel.WINFORMS
    if "System.ServiceModel" in project_xml or any(
        (path.parent / name).exists() for name in ("Service.svc", "Service.svc.cs")
    ):
        return AppModel.WCF
    if any(path.parent.rglob("*.aspx")):
        return AppModel.ASPNET_WEB_FORMS
    if any((path.parent / name).exists() for name in ("Global.asax", "Web.config")):
        if "System.Web.Mvc" in project_xml or "Microsoft.AspNet.Mvc" in project_xml:
            return AppModel.ASPNET_MVC
        if "System.Web.Http" in project_xml or "Microsoft.AspNet.WebApi" in project_xml:
            return AppModel.ASPNET_WEB_API
        if "System.Web" in project_xml or any(path.parent.rglob("*.aspx")):
            return AppModel.ASPNET_WEB_FORMS
    if "Xamarin" in project_xml:
        return AppModel.XAMARIN
    if "Microsoft.AspNetCore.Components" in project_xml or any(path.parent.rglob("*.razor")):
        return AppModel.BLAZOR
    if "System.ServiceProcess" in project_xml or "ServiceBase" in project_xml:
        return AppModel.WINDOWS_SERVICE
    if _has_razor_page_directive(path.parent):
        return AppModel.RAZOR_PAGES
    if (
        "Microsoft.NET.Sdk.Web" in project_xml
        or "Microsoft.AspNetCore" in project_xml
        or "Microsoft.NET.Sdk.Razor" in project_xml
    ):
        return AppModel.ASPNET_CORE
    if any("System.Web" in reference for reference in assembly_references):
        return AppModel.ASPNET_WEB_FORMS
    if any("System.Web.Mvc" in reference for reference in assembly_references):
        return AppModel.ASPNET_MVC
    if any("System.Web.Http" in reference for reference in assembly_references):
        return AppModel.ASPNET_WEB_API
    if output_type.lower() == "exe":
        return AppModel.CONSOLE
    return AppModel.CLASS_LIBRARY


def _aggregate_automation(models: list[str]) -> AutomationLevel:
    if not models:
        return AutomationLevel.UNSUPPORTED
    levels = [SUPPORT_MATRIX.get(model, AutomationLevel.UNSUPPORTED) for model in models]
    priority = [
        AutomationLevel.UNSUPPORTED,
        AutomationLevel.SPECIALIST,
        AutomationLevel.ASSESSMENT_ONLY,
        AutomationLevel.AUTOMATED,
    ]
    return max(levels, key=priority.index)


def _legacy_tfm(version: str) -> str:
    match = re.fullmatch(r"v(\d+)\.(\d+)", version)
    if not match:
        return ""
    return f"net{match.group(1)}{match.group(2)}"


def _properties(project_element: ET.Element) -> dict[str, str]:
    values: dict[str, str] = {}
    for group in project_element:
        if group.tag.rsplit("}", 1)[-1] != "PropertyGroup":
            continue
        for element in group:
            values[element.tag.rsplit("}", 1)[-1]] = (element.text or "").strip()
    return values


def _child_text(element: ET.Element, name: str) -> str:
    for child in element:
        if child.tag.rsplit("}", 1)[-1] == name:
            return (child.text or "").strip()
    return ""


def _scan_business_logic(source_paths: list[Path], root: Path) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for path in source_paths:
        if path.suffix.lower() not in {".cs", ".vb"}:
            continue
        for line_number, line in enumerate(_read_text(path).splitlines(), start=1):
            for category, pattern in _BUSINESS_LOGIC_PATTERNS:
                match = pattern.search(line)
                if match is None:
                    continue
                findings.append(
                    {
                        "category": category,
                        "path": path.relative_to(root).as_posix(),
                        "line": str(line_number),
                        "keyword": match.group(0),
                    }
                )
                break
            if len(findings) >= 100:
                return findings
    return findings


def _has_razor_page_directive(directory: Path) -> bool:
    return any(
        re.search(r"(?m)^\s*@page\b", _read_text(path)) for path in directory.rglob("*.cshtml")
    )


def _parse_packages_config(path: Path) -> list[PackageReference]:
    root = ET.parse(path).getroot()
    packages: list[PackageReference] = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] != "package":
            continue
        name = element.attrib.get("id", "")
        version = element.attrib.get("version", "")
        if name:
            packages.append(PackageReference(name, version, "packages.config"))
    return packages


def _is_framework_assembly(name: str) -> bool:
    return name in {
        "System",
        "System.Core",
        "System.Data",
        "System.Xml",
        "System.Xml.Linq",
        "System.Configuration",
        "System.Runtime.Serialization",
        "Microsoft.CSharp",
        "System.Numerics",
    }


def _is_ignored(path: Path, root: Path) -> bool:
    return any(part in _IGNORED_DIRECTORIES for part in path.relative_to(root).parts[:-1])


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
