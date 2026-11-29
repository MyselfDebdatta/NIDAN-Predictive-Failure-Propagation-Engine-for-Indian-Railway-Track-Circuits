"""Frozen frontend contract: the 7-day risk key must serialize as ``h7d``, not ``h7D``."""

from __future__ import annotations

from pydantic import ValidationError

from app.models.alerts import RiskScores


def test_risk_scores_serializes_h7d_and_accepts_both_field_name_and_alias() -> None:
    by_name = RiskScores(h24=0.1, h72=0.2, h7d=0.3, eceZone=0.01)
    assert by_name.h7d == 0.3

    dumped = by_name.model_dump(by_alias=True, mode="json")
    assert set(dumped) == {"h24", "h72", "h7d", "eceZone"}
    assert "h7D" not in dumped
    assert dumped["h7d"] == 0.3

    by_alias = RiskScores.model_validate({"h24": 0.1, "h72": 0.2, "h7d": 0.3, "eceZone": 0.01})
    assert by_alias.h7d == 0.3
    assert by_alias.model_dump(by_alias=True, mode="json") == dumped


def test_risk_scores_still_enforces_range_and_horizon_agnostic_validation() -> None:
    try:
        RiskScores(h24=0.1, h72=0.2, h7d=1.1, eceZone=0.01)
    except ValidationError:
        pass
    else:  # pragma: no cover - regression guard
        raise AssertionError("h7d above 1.0 must still fail validation")
