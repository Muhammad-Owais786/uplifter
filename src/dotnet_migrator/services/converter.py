from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from ..domain.assessment import ProjectInventory
from ..domain.errors import ValidationError
from .compatibility import CompatibilityCatalog

_PRESERVED_PROPERTIES = {
    "OutputType",
    "RootNamespace",
    "AssemblyName",
    "GenerateAssemblyInfo",
    "Deterministic",
    "LangVersion",
    "Nullable",
    "ImplicitUsings",
    "DefineConstants",
    "PlatformTarget",
    "AllowUnsafeBlocks",
    "TreatWarningsAsErrors",
    "WarningsAsErrors",
    "NoWarn",
    "GenerateDocumentationFile",
    "DocumentationFile",
    "ApplicationIcon",
    "StartupObject",
}
_FRAMEWORK_REFERENCES = {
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


class ProjectConverter:
    def __init__(self, catalog: CompatibilityCatalog) -> None:
        self.catalog = catalog

    def convert_project(
        self,
        path: Path,
        project: ProjectInventory,
        *,
        target_framework: str,
        required_packages: set[str],
    ) -> list[str]:
        if project.app_model not in {"class_library", "console"}:
            raise ValidationError(
                "Automated project conversion is limited to class libraries and consoles: "
                f"{project.path}"
            )
        root = ET.parse(path).getroot()
        properties = _properties(root)
        warnings: list[str] = []
        project_element = ET.Element("Project", {"Sdk": "Microsoft.NET.Sdk"})
        property_group = ET.SubElement(project_element, "PropertyGroup")
        ET.SubElement(property_group, "TargetFramework").text = target_framework
        for name in sorted(_PRESERVED_PROPERTIES):
            if name in properties and name != "OutputType":
                ET.SubElement(property_group, name).text = properties[name]
        output_type = properties.get("OutputType", "Library")
        ET.SubElement(property_group, "OutputType").text = output_type
        if (path.parent / "Properties" / "AssemblyInfo.cs").is_file():
            ET.SubElement(property_group, "GenerateAssemblyInfo").text = "false"
            warnings.append("Existing AssemblyInfo.cs preserved; GenerateAssemblyInfo disabled.")

        item_group = ET.SubElement(project_element, "ItemGroup")
        package_names: set[str] = {package.name for package in project.packages}
        package_names.update(required_packages)
        for package_name in sorted(package_names, key=str.lower):
            recommendation = self.catalog.recommend(package_name, target_framework)
            if recommendation["action"] == "replace":
                warnings.append(
                    f"Package {package_name} requires reviewed replacement "
                    f"{recommendation['replacement']}."
                )
                continue
            version = recommendation.get("recommended_version")
            if not version:
                existing = next(
                    (
                        package.version
                        for package in project.packages
                        if package.name == package_name
                    ),
                    "",
                )
                version = existing
            if not version:
                warnings.append(f"Package {package_name} has no known version and was not added.")
                continue
            attributes = {"Include": recommendation.get("name", package_name)}
            if recommendation.get("supported") is False:
                attributes["Version"] = version
                warnings.append(
                    f"Package {package_name} is not catalog-confirmed for {target_framework}."
                )
            else:
                attributes["Version"] = version
            ET.SubElement(item_group, "PackageReference", attributes)

        for reference in project.project_references:
            ET.SubElement(item_group, "ProjectReference", {"Include": reference})
        for reference in project.assembly_references:
            if reference in _FRAMEWORK_REFERENCES:
                continue
            ET.SubElement(item_group, "Reference", {"Include": reference})
            warnings.append(
                f"Assembly reference {reference} has no HintPath in SDK output; "
                "a package may be required."
            )
        for import_path in project.custom_imports:
            ET.SubElement(project_element, "Import", {"Project": import_path})
            warnings.append(f"Custom MSBuild import preserved for review: {import_path}")

        ET.indent(project_element, space="  ")
        rendered = ET.tostring(project_element, encoding="unicode") + "\n"
        path.write_text(rendered, encoding="utf-8", newline="")
        packages_config = path.parent / "packages.config"
        if packages_config.is_file():
            packages_config.unlink()
            warnings.append("packages.config converted to PackageReference entries.")
        return warnings


def _properties(project_element: ET.Element) -> dict[str, str]:
    values: dict[str, str] = {}
    for group in project_element:
        if group.tag.rsplit("}", 1)[-1] != "PropertyGroup":
            continue
        for element in group:
            values[element.tag.rsplit("}", 1)[-1]] = (element.text or "").strip()
    return values
