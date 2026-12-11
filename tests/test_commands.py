from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dotnet_migrator.config import Settings
from dotnet_migrator.domain.errors import CommandTimeoutError, MigratorError
from dotnet_migrator.services.commands import CommandRunner


def test_command_runner_uses_argument_list_and_measures_duration(tmp_path: Path) -> None:
    runner = CommandRunner(Settings(_env_file=None))

    result = runner.run(
        [sys.executable, "-c", "import sys; print(sys.argv[1])", "value; echo injected"],
        cwd=tmp_path,
    )

    assert result.succeeded
    assert result.stdout.strip() == "value; echo injected"
    assert result.duration_seconds >= 0


def test_command_runner_rejects_null_bytes(tmp_path: Path) -> None:
    runner = CommandRunner(Settings(_env_file=None))
    with pytest.raises(MigratorError, match="Invalid command"):
        runner.run(["bad\x00argument"], cwd=tmp_path)


def test_command_runner_reports_timeout(tmp_path: Path) -> None:
    runner = CommandRunner(Settings(_env_file=None, command_timeout_seconds=1))
    with pytest.raises(CommandTimeoutError, match="timed out"):
        runner.run([sys.executable, "-c", "import time; time.sleep(5)"], cwd=tmp_path)
