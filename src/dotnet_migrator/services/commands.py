from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..domain.errors import CommandTimeoutError, MigratorError


@dataclass(frozen=True)
class CommandResult:
    command: list[str]
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class CommandRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        if not args or any("\x00" in arg for arg in args):
            raise MigratorError("Invalid command")
        timeout = timeout_seconds or self.settings.command_timeout_seconds
        process_env = os.environ.copy()
        if env:
            process_env.update(env)
        process_env.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
        process_env.setdefault("DOTNET_NOLOGO", "1")
        started = time.monotonic()
        try:
            completed = subprocess.run(
                args,
                cwd=cwd,
                env=process_env,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandTimeoutError(f"Command timed out after {timeout}s: {args[0]}") from exc
        except FileNotFoundError as exc:
            raise MigratorError(f"Required executable not found: {args[0]}") from exc
        return CommandResult(
            command=args,
            exit_code=completed.returncode,
            stdout=_bounded_text(completed.stdout, self.settings.max_capture_bytes),
            stderr=_bounded_text(completed.stderr, self.settings.max_capture_bytes),
            duration_seconds=time.monotonic() - started,
        )


def _bounded_text(value: str | bytes | None, limit: int) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value[:limit].decode("utf-8", errors="replace")
    return value[:limit]
