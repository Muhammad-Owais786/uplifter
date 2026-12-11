import pytest

from dotnet_migrator.domain.enums import AutomationLevel
from dotnet_migrator.domain.target_policy import SUPPORT_MATRIX, default_target, get_target


def test_net10_is_default_and_normalized() -> None:
    assert default_target().moniker == "net10.0"
    assert get_target("10").moniker == "net10.0"
    assert get_target("NET10").moniker == "net10.0"
    assert get_target("net10.0").supported


@pytest.mark.parametrize("moniker", ["net8.0", "net9.0", "net11.0"])
def test_lifecycle_risks_require_acceptance(moniker: str) -> None:
    assert get_target(moniker).requires_risk_acceptance


def test_end_of_support_targets_are_not_recommended() -> None:
    assert not get_target("net8.0").supported
    assert not get_target("net9.0").supported


def test_unsupported_target_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported target"):
        get_target("net7.0")


def test_support_matrix_is_explicit() -> None:
    assert SUPPORT_MATRIX["class_library"] == AutomationLevel.AUTOMATED
    assert SUPPORT_MATRIX["aspnet_mvc"] == AutomationLevel.ASSESSMENT_ONLY
    assert SUPPORT_MATRIX["wcf"] == AutomationLevel.SPECIALIST
    assert SUPPORT_MATRIX["unknown"] == AutomationLevel.UNSUPPORTED
