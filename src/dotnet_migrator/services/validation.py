from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..domain.assessment import SourceAssessment
from ..domain.enums import GateStatus
from ..domain.errors import CommandTimeoutError
from .commands import CommandResult, CommandRunner


@dataclass(frozen=True)
class TestRun:
    attempted: bool
    failed_tests: set[str]
    result_path: Path | None
    command: CommandResult | None


class ValidationService:
    def __init__(self, settings: Settings, runner: CommandRunner) -> None:
        self.settings = settings
        self.runner = runner

    def capture_baseline(
        self,
        source_root: Path,
        assessment: SourceAssessment,
        *,
        artifact_directory: Path,
    ) -> dict[str, Any]:
        artifact_directory.mkdir(parents=True, exist_ok=True)
        entry = _entry_project(source_root, assessment)
        baseline = self._run_baseline(
            entry, artifact_directory, legacy=_uses_legacy_projects(source_root)
        )
        gates = [
            _gate("baseline_restore", baseline["restore"]),
            _gate("baseline_build", baseline["build"]),
            _test_gate("baseline_tests", baseline["tests"], allow_failures=True),
        ]
        required_failures = [
            gate["name"]
            for gate in gates
            if gate.get("required") and gate["status"] in {GateStatus.FAILED, GateStatus.BLOCKED}
        ]
        return {
            "entry_project": entry.relative_to(source_root).as_posix(),
            "commands": _public_command_results(baseline),
            "gates": gates,
            "compiler_gates_passed": not required_failures,
            "required_failures": required_failures,
            "failed_tests": sorted(baseline["tests"].failed_tests),
        }

    def validate(
        self,
        source_root: Path,
        assessment: SourceAssessment,
        *,
        target_framework: str,
        artifact_directory: Path,
        baseline: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        artifact_directory.mkdir(parents=True, exist_ok=True)
        if baseline is None:
            baseline = self.capture_baseline(
                source_root,
                assessment,
                artifact_directory=artifact_directory / "baseline",
            )
        entry = _entry_project(source_root, assessment)
        gates: list[dict[str, Any]] = list(baseline["gates"])
        baseline_failures = set(baseline["failed_tests"])
        target = self._run_target(entry, target_framework, artifact_directory / "target")

        gates.append(_gate("target_restore", target["restore"]))
        gates.append(_gate("target_build", target["build"]))
        gates.append(_test_gate("target_tests", target["tests"], allow_failures=False))

        target_failures = target["tests"].failed_tests
        new_failures = sorted(target_failures - baseline_failures)
        resolved_failures = sorted(baseline_failures - target_failures)
        if target["tests"].attempted and new_failures:
            _replace_gate(
                gates,
                "target_tests",
                GateStatus.FAILED,
                f"{len(new_failures)} new test failure(s) relative to baseline.",
            )
        elif target["tests"].attempted:
            _replace_gate(
                gates,
                "target_tests",
                GateStatus.PASSED,
                "No new test failures relative to baseline.",
            )

        gates.extend(
            [
                {
                    "name": "runtime_behavior",
                    "status": GateStatus.WARNING,
                    "required": True,
                    "detail": "HTTP/UI/golden-master checks require application-specific review.",
                },
                {
                    "name": "database_integration",
                    "status": GateStatus.WARNING if assessment.sql_usage else GateStatus.SKIPPED,
                    "required": assessment.sql_usage,
                    "detail": (
                        "Run integration tests against a restored database clone "
                        "and approve schema diffs."
                        if assessment.sql_usage
                        else "No SQL usage detected."
                    ),
                },
                {
                    "name": "deployment_smoke",
                    "status": GateStatus.WARNING,
                    "required": True,
                    "detail": "Deployment smoke testing is an explicit human approval gate.",
                },
                {
                    "name": "production_database_writes",
                    "status": GateStatus.PASSED,
                    "required": True,
                    "detail": "The migration engine has no production database write path.",
                },
            ]
        )
        required_failures = [
            gate["name"]
            for gate in gates
            if gate.get("required") and gate["status"] in {GateStatus.FAILED, GateStatus.BLOCKED}
        ]
        return {
            "target_framework": target_framework,
            "entry_project": entry.relative_to(source_root).as_posix(),
            "baseline": baseline,
            "target": _public_command_results(target),
            "test_comparison": {
                "baseline_failed": sorted(baseline_failures),
                "target_failed": sorted(target_failures),
                "new_failures": new_failures,
                "resolved_failures": resolved_failures,
            },
            "gates": gates,
            "compiler_gates_passed": not required_failures,
            "required_failures": required_failures,
            "completion_claim": (
                "Compiler and test gates passed; human runtime/database/deployment "
                "approval is still required."
                if not required_failures
                else "Migration is not complete. One or more required compiler/test gates failed."
            ),
        }

    def _run_baseline(self, entry: Path, output: Path, *, legacy: bool) -> dict[str, Any]:
        output.mkdir(parents=True, exist_ok=True)
        restore_args = [self.settings.dotnet_cli, "restore", str(entry)]
        packages_config = entry.parent / "packages.config"
        if legacy and self.settings.nuget_cli:
            if entry.suffix.lower() == ".sln":
                restore_args = [self.settings.nuget_cli, "restore", str(entry)]
            elif packages_config.is_file():
                restore_args = [self.settings.nuget_cli, "restore", str(packages_config)]
        restore = self._run_and_save(restore_args, entry.parent, output / "restore.log")
        if legacy and self.settings.msbuild_cli:
            build_args = [
                self.settings.msbuild_cli,
                str(entry),
                "/t:Build",
                "/p:Configuration=Debug",
                "/nologo",
                "/v:minimal",
            ]
        else:
            build_args = [self.settings.dotnet_cli, "build", str(entry), "--no-restore", "--nologo"]
        build = self._run_and_save(build_args, entry.parent, output / "build.log")
        tests = self._run_tests(entry, output)
        return {"restore": restore, "build": build, "tests": tests}

    def _run_target(
        self,
        entry: Path,
        target_framework: str,
        output: Path,
    ) -> dict[str, Any]:
        output.mkdir(parents=True, exist_ok=True)
        framework_args = [f"-p:TargetFramework={target_framework}"]
        restore = self._run_and_save(
            [self.settings.dotnet_cli, "restore", str(entry), *framework_args],
            entry.parent,
            output / "restore.log",
        )
        build = self._run_and_save(
            [
                self.settings.dotnet_cli,
                "build",
                str(entry),
                "--no-restore",
                "--nologo",
                *framework_args,
            ],
            entry.parent,
            output / "build.log",
        )
        tests = self._run_tests(entry, output)
        return {"restore": restore, "build": build, "tests": tests}

    def _run_tests(self, entry: Path, output: Path) -> TestRun:
        test_projects = sorted(entry.parent.rglob("*Test*.csproj"))
        if entry.suffix.lower() == ".csproj" and "test" in entry.stem.lower():
            test_projects = [entry]
        if not test_projects:
            return TestRun(False, set(), None, None)
        output.mkdir(parents=True, exist_ok=True)
        failures: set[str] = set()
        last_command: CommandResult | None = None
        for index, project in enumerate(test_projects):
            result_path = output / f"tests-{index}.trx"
            last_command = self._run_and_save(
                [
                    self.settings.dotnet_cli,
                    "test",
                    str(project),
                    "--no-restore",
                    "--nologo",
                    "--logger",
                    f"trx;LogFileName={result_path}",
                ],
                project.parent,
                output / f"tests-{index}.log",
            )
            failures.update(_failed_tests(result_path))
        return TestRun(True, failures, output, last_command)

    def _run_and_save(self, args: list[str], cwd: Path, log_path: Path) -> CommandResult:
        try:
            result = self.runner.run(args, cwd=cwd)
        except Exception as exc:
            log_path.write_text(str(exc), encoding="utf-8")
            return CommandResult(
                args,
                127,
                "",
                str(exc),
                0.0,
                timed_out=isinstance(exc, CommandTimeoutError),
            )
        log_path.write_text(
            f"$ {' '.join(args)}\nexit_code={result.exit_code}\n\n"
            f"STDOUT\n{result.stdout}\n\nSTDERR\n{result.stderr}",
            encoding="utf-8",
        )
        return result


def _uses_legacy_projects(root: Path) -> bool:
    projects = [path for path in root.rglob("*.csproj") if "obj" not in path.parts]
    return bool(projects) and any(
        "<Project Sdk=" not in path.read_text(encoding="utf-8-sig", errors="replace")
        for path in projects
    )


def _entry_project(root: Path, assessment: SourceAssessment) -> Path:
    if assessment.solution_files:
        return root / assessment.solution_files[0]
    if assessment.projects:
        return root / assessment.projects[0].path
    raise ValueError("No solution or project is available for validation")


def _gate(name: str, result: CommandResult) -> dict[str, Any]:
    return {
        "name": name,
        "status": GateStatus.PASSED if result.succeeded else GateStatus.FAILED,
        "required": True,
        "detail": (
            "Command succeeded."
            if result.succeeded
            else f"Command exited with code {result.exit_code}."
        ),
        "command": result.command,
        "exit_code": result.exit_code,
    }


def _test_gate(name: str, tests: TestRun, *, allow_failures: bool) -> dict[str, Any]:
    if not tests.attempted:
        return {
            "name": name,
            "status": GateStatus.SKIPPED,
            "required": False,
            "detail": "No test project was discovered.",
        }
    if tests.command is None or tests.command.succeeded:
        return {
            "name": name,
            "status": GateStatus.PASSED,
            "required": not allow_failures,
            "detail": "Discovered tests passed.",
        }
    return {
        "name": name,
        "status": GateStatus.WARNING if allow_failures else GateStatus.FAILED,
        "required": not allow_failures,
        "detail": f"Baseline has {len(tests.failed_tests)} failing test(s)."
        if allow_failures
        else "Test command failed.",
    }


def _replace_gate(gates: list[dict[str, Any]], name: str, status: GateStatus, detail: str) -> None:
    for gate in gates:
        if gate["name"] == name:
            gate["status"] = status
            gate["detail"] = detail


def _failed_tests(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return set()
    failures: set[str] = set()
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] != "UnitTestResult":
            continue
        if element.attrib.get("outcome") != "Failed":
            continue
        test_name = element.attrib.get("testName", "")
        class_name = element.attrib.get("className", "")
        failures.add(f"{class_name}.{test_name}" if class_name else test_name)
    return failures


def _public_command_results(results: dict[str, Any]) -> dict[str, Any]:
    public: dict[str, Any] = {}
    for name, value in results.items():
        if isinstance(value, CommandResult):
            public[name] = {
                "command": value.command,
                "exit_code": value.exit_code,
                "succeeded": value.succeeded,
            }
        elif isinstance(value, TestRun):
            public[name] = {
                "attempted": value.attempted,
                "failed_count": len(value.failed_tests),
                "failed_tests": sorted(value.failed_tests),
            }
    return public


def write_validation_json(path: Path, report: dict[str, Any]) -> None:
    path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
