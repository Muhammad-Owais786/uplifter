from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from dotnet_migrator.config import Settings
from dotnet_migrator.domain.enums import GateStatus
from dotnet_migrator.services.commands import CommandResult
from dotnet_migrator.services.scanner import assess_source
from dotnet_migrator.services.validation import ValidationService


class FakeRunner:
    def __init__(self, baseline_failures: set[str], target_failures: set[str]) -> None:
        self.baseline_failures = baseline_failures
        self.target_failures = target_failures

    def run(self, args: list[str], *, cwd: Path, **_: Any) -> CommandResult:
        if args[1] == "test":
            logger = args[args.index("--logger") + 1]
            result_path = Path(logger.split("=", 1)[1])
            result_path.parent.mkdir(parents=True, exist_ok=True)
            failures = self.baseline_failures if "original" in cwd.parts else self.target_failures
            root = ET.Element("TestRun")
            for name in failures:
                ET.SubElement(
                    root,
                    "UnitTestResult",
                    {"outcome": "Failed", "className": "Tests", "testName": name},
                )
            ET.ElementTree(root).write(result_path, encoding="utf-8")
            return CommandResult(args, 1 if failures else 0, "", "", 0.01)
        return CommandResult(args, 0, "ok", "", 0.01)


def make_tree(root: Path) -> None:
    root.mkdir()
    (root / "Library.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (root / "LibraryTests.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )


def test_baseline_is_captured_before_target_and_new_failures_block(tmp_path: Path) -> None:
    original = tmp_path / "original"
    target = tmp_path / "target"
    make_tree(original)
    make_tree(target)
    service = ValidationService(
        Settings(_env_file=None),
        FakeRunner({"KnownFailure"}, {"KnownFailure", "NewFailure"}),  # type: ignore[arg-type]
    )
    assessment = assess_source(original)

    baseline = service.capture_baseline(original, assessment, artifact_directory=tmp_path / "base")
    report = service.validate(
        target,
        assessment,
        target_framework="net10.0",
        artifact_directory=tmp_path / "validation",
        baseline=baseline,
    )

    assert baseline["failed_tests"] == ["Tests.KnownFailure"]
    assert report["test_comparison"]["new_failures"] == ["Tests.NewFailure"]
    assert not report["compiler_gates_passed"]
    assert report["required_failures"] == ["target_tests"]
    target_gate = next(gate for gate in report["gates"] if gate["name"] == "target_tests")
    assert target_gate["status"] == GateStatus.FAILED
    for name in ("target_restore", "target_build"):
        gate = next(gate for gate in report["gates"] if gate["name"] == name)
        assert gate["command"][-1] == "-p:TargetFramework=net10.0"


def test_preexisting_test_failure_does_not_create_false_regression(tmp_path: Path) -> None:
    original = tmp_path / "original"
    target = tmp_path / "target"
    make_tree(original)
    make_tree(target)
    service = ValidationService(
        Settings(_env_file=None),
        FakeRunner({"KnownFailure"}, {"KnownFailure"}),  # type: ignore[arg-type]
    )
    assessment = assess_source(original)

    baseline = service.capture_baseline(original, assessment, artifact_directory=tmp_path / "base")
    report = service.validate(
        target,
        assessment,
        target_framework="net10.0",
        artifact_directory=tmp_path / "validation",
        baseline=baseline,
    )

    assert report["compiler_gates_passed"]
    assert report["test_comparison"]["new_failures"] == []
    assert "human" in report["completion_claim"].lower()


def test_restore_failure_blocks_baseline(tmp_path: Path) -> None:
    class FailingRunner:
        def run(self, args: list[str], *, cwd: Path, **_: Any) -> CommandResult:
            return CommandResult(args, 1, "", "restore failed", 0.01)

    original = tmp_path / "original"
    make_tree(original)
    service = ValidationService(Settings(_env_file=None), FailingRunner())  # type: ignore[arg-type]
    baseline = service.capture_baseline(
        original,
        assess_source(original),
        artifact_directory=tmp_path / "base",
    )

    assert not baseline["compiler_gates_passed"]
    assert baseline["required_failures"] == ["baseline_restore", "baseline_build"]
