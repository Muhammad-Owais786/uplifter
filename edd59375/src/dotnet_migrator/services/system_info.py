from __future__ import annotations

import os
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..domain.errors import MigratorError
from ..domain.target_policy import TARGET_FRAMEWORKS
from .commands import CommandRunner


@dataclass(frozen=True)
class ProviderStatus:
    id: str
    name: str
    status: str
    available: bool
    note: str
    configured: bool = False


class SystemInfoService:
    def __init__(self, settings: Settings, runner: CommandRunner) -> None:
        self.settings = settings
        self.runner = runner

    def toolchain(self) -> dict[str, Any]:
        error = ""
        try:
            result = self.runner.run(
                [self.settings.dotnet_cli, "--list-sdks"],
                cwd=Path.cwd(),
                timeout_seconds=30,
            )
            succeeded = result.succeeded
            output = result.stdout
        except MigratorError as exc:
            succeeded = False
            output = ""
            error = str(exc)
        sdks: list[str] = []
        if succeeded:
            for line in output.splitlines():
                match = re.match(r"^(\d+\.\d+\.\d+)\s+\[", line.strip())
                if match:
                    sdks.append(match.group(1))
        targets = {}
        for target in TARGET_FRAMEWORKS:
            required_major = int(target.version)
            targets[target.moniker] = {
                "sdk_available": any(int(sdk.split(".", 1)[0]) >= required_major for sdk in sdks),
                "policy_supported": target.supported,
                "requires_risk_acceptance": target.requires_risk_acceptance,
            }
        limitations = []
        if not succeeded:
            limitations.append(
                error or "The .NET SDK could not be queried; compiler validation is unavailable."
            )
        if self.settings.execution_mode != "isolated":
            limitations.append(
                "Local execution is not a container sandbox. Run only authorized projects with "
                "restricted credentials and network access."
            )
        return {
            "dotnet_available": succeeded and bool(sdks),
            "sdks": sdks,
            "targets": targets,
            "limitations": limitations,
        }

    def providers(self, toolchain: dict[str, Any]) -> dict[str, Any]:
        native = [
            ProviderStatus(
                "deterministic-engine",
                "Uplifter deterministic engine",
                "available",
                True,
                "Local scanning, planning, supported conversion, validation, and artifacts.",
            ),
            ProviderStatus(
                "dotnet-sdk",
                ".NET SDK / MSBuild",
                "available" if toolchain["dotnet_available"] else "unavailable",
                toolchain["dotnet_available"],
                "Used for real restore, build, and test gates.",
            ),
        ]
        for provider_id, name, executable in (
            ("git", "Git", self.settings.git_cli),
            ("nuget", "NuGet CLI", self.settings.nuget_cli),
            ("msbuild", "MSBuild CLI", self.settings.msbuild_cli),
        ):
            configured = bool(executable) and shutil.which(executable) is not None
            native.append(
                ProviderStatus(
                    provider_id,
                    name,
                    "available" if configured else "not_detected",
                    configured,
                    "Detected locally; no external service is contacted by this adapter.",
                    configured,
                )
            )
        external = [
            self._external_provider(
                "openai",
                "OpenAI API",
                "OPENAI_API_KEY",
                "No authorized adapter is enabled. Source code is never sent automatically.",
            ),
            self._external_provider(
                "gemini",
                "Google Gemini API",
                "GEMINI_API_KEY",
                "No authorized adapter is enabled. Source code is never sent automatically.",
            ),
            ProviderStatus(
                "copilot",
                "GitHub Copilot modernization",
                "external_workflow",
                False,
                "Use Microsoft's documented upgrade assistance inside an authorized IDE.",
            ),
            ProviderStatus(
                "aws-transform",
                "AWS Transform for .NET",
                "external_service",
                False,
                "Separate AWS service; no direct Uplifter integration is enabled.",
            ),
            ProviderStatus(
                "try-convert",
                "try-convert",
                "external_cli",
                False,
                "Not bundled. The deterministic engine does not invoke third-party converters.",
            ),
        ]
        return {
            "native": [asdict(item) for item in native],
            "external": [asdict(item) for item in external],
            "consent_required": True,
            "source_code_sent": False,
        }

    @staticmethod
    def _external_provider(
        provider_id: str,
        name: str,
        environment_variable: str,
        note: str,
    ) -> ProviderStatus:
        configured = bool(os.environ.get(environment_variable))
        return ProviderStatus(
            provider_id,
            name,
            "configuration_detected" if configured else "not_configured",
            False,
            note,
            configured,
        )
