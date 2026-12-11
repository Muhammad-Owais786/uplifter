from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .enums import AutomationLevel


@dataclass(frozen=True)
class TargetFramework:
    moniker: str
    version: str
    channel: str
    supported: bool
    support_ends: date
    recommended: bool
    requires_risk_acceptance: bool
    note: str


TARGET_FRAMEWORKS = (
    TargetFramework(
        moniker="net8.0",
        version="8",
        channel="LTS",
        supported=False,
        support_ends=date(2026, 11, 10),
        recommended=False,
        requires_risk_acceptance=True,
        note="End of support. Use only with explicit customer acceptance or extended support.",
    ),
    TargetFramework(
        moniker="net9.0",
        version="9",
        channel="STS",
        supported=False,
        support_ends=date(2026, 11, 10),
        recommended=False,
        requires_risk_acceptance=True,
        note="End of support. Use only with explicit customer acceptance or extended support.",
    ),
    TargetFramework(
        moniker="net10.0",
        version="10",
        channel="LTS",
        supported=True,
        support_ends=date(2028, 11, 10),
        recommended=True,
        requires_risk_acceptance=False,
        note="Default production target.",
    ),
    TargetFramework(
        moniker="net11.0",
        version="11",
        channel="STS",
        supported=True,
        support_ends=date(2028, 11, 10),
        recommended=False,
        requires_risk_acceptance=True,
        note="Supported STS target. Customer must accept the shorter support lifecycle.",
    ),
)


def get_target(moniker: str) -> TargetFramework:
    normalized = moniker.lower().removeprefix("net").removesuffix(".0")
    for target in TARGET_FRAMEWORKS:
        if target.moniker == f"net{normalized}.0":
            return target
    raise ValueError(f"Unsupported target framework: {moniker}")


def default_target() -> TargetFramework:
    return next(target for target in TARGET_FRAMEWORKS if target.recommended)


SUPPORT_MATRIX = {
    "class_library": AutomationLevel.AUTOMATED,
    "console": AutomationLevel.AUTOMATED,
    "aspnet_mvc": AutomationLevel.ASSESSMENT_ONLY,
    "aspnet_web_api": AutomationLevel.ASSESSMENT_ONLY,
    "aspnet_web_forms": AutomationLevel.SPECIALIST,
    "aspnet_core": AutomationLevel.ASSESSMENT_ONLY,
    "razor_pages": AutomationLevel.ASSESSMENT_ONLY,
    "blazor": AutomationLevel.ASSESSMENT_ONLY,
    "windows_service": AutomationLevel.ASSESSMENT_ONLY,
    "xamarin": AutomationLevel.ASSESSMENT_ONLY,
    "wcf": AutomationLevel.SPECIALIST,
    "wpf": AutomationLevel.ASSESSMENT_ONLY,
    "winforms": AutomationLevel.ASSESSMENT_ONLY,
    "unknown": AutomationLevel.UNSUPPORTED,
}
