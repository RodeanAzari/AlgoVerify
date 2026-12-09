"""Deployment config (decision 0051).

Why it matters: risk limits are checked before every order, so they must come from one
versioned file the deployment records, be exact whole numbers, and never be a
pass-through for anything odd (a zero limit would refuse nothing useful or everything).
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from live.config import load_live_config

GOOD = {
    "version": 7,
    "note": "test",
    "paper_trading_days": 30,
    "risk_set_by_owner": False,
    "risk": {"max_position": 2, "max_daily_loss": 1500, "max_open_orders": 3},
}


def _write(tmp_path: Path, name: str, body: object) -> Path:
    (tmp_path / f"{name}.json").write_text(json.dumps(body))
    return tmp_path


def test_version_1_is_paper_only_with_the_documented_paper_period() -> None:
    config = load_live_config(1)
    assert config.paper_trading_days == 30  # docs/10-open-decisions.md
    assert config.risk_set_by_owner is False  # the owner has not set limits yet


def test_limits_reach_the_guard_under_its_parameter_names(tmp_path: Path) -> None:
    config = load_live_config(7, _write(tmp_path, "7", GOOD))
    assert config.risk.parameters() == {
        "risk_max_position": "2",
        "risk_max_daily_loss": "1500",
        "risk_max_open_orders": "3",
    }


def test_a_file_numbered_wrongly_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="declares version 7"):
        load_live_config(8, _write(tmp_path, "8", GOOD))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_position", 0),
        ("max_daily_loss", 0),
        ("max_open_orders", 0),
        ("max_position", -1),
        ("max_daily_loss", 1500.5),
        ("max_daily_loss", "1500"),
        ("max_position", True),
    ],
)
def test_a_limit_that_is_not_a_positive_whole_number_is_refused(
    tmp_path: Path, field: str, value: object
) -> None:
    body = {**GOOD, "risk": {**GOOD["risk"], field: value}}  # type: ignore[dict-item]
    with pytest.raises(ValidationError):
        load_live_config(7, _write(tmp_path, "7", body))


@pytest.mark.parametrize("missing", ["paper_trading_days", "risk_set_by_owner", "risk"])
def test_a_missing_field_is_refused(tmp_path: Path, missing: str) -> None:
    body = {k: v for k, v in GOOD.items() if k != missing}
    with pytest.raises(ValidationError):
        load_live_config(7, _write(tmp_path, "7", body))


def test_an_unknown_field_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_live_config(7, _write(tmp_path, "7", {**GOOD, "max_leverage": 2}))


def test_the_hash_changes_with_any_limit(tmp_path: Path) -> None:
    a = load_live_config(7, _write(tmp_path, "7", GOOD))
    body = {**GOOD, "risk": {**GOOD["risk"], "max_daily_loss": 1501}}  # type: ignore[dict-item]
    b = load_live_config(7, _write(tmp_path, "7", body))
    assert a.hash != b.hash
