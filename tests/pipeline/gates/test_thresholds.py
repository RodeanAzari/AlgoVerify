"""The thresholds config (CLAUDE.md rule 3, docs/03 "Thresholds config").

Why it matters: pass marks decide verdicts, so they must be exact (no floats), explicit
about whether they are published, and impossible to load in a malformed or ambiguous
form. A draft result must be labelled as one wherever its version is recorded.
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pipeline.gates.thresholds import GateThreshold, Op, load_thresholds

GOOD: dict[str, Any] = {
    "version": 2,
    "published": True,
    "published_at": "2027-01-15",
    "note": "n",
    "gates": {
        "00": {"statistic": "independent_trades", "op": ">=", "mark": "300"},
        "08": {"statistic": "drawdown_p05_p95", "op": "report"},
    },
}


def _write(tmp_path: Path, data: dict[str, Any], name: str = "2.json") -> Path:
    (tmp_path / name).write_text(json.dumps(data))
    return tmp_path


def test_shipped_version_1_is_an_unpublished_draft_of_the_docs_marks() -> None:
    t = load_thresholds(1)
    assert not t.published and t.published_at is None
    assert t.label == "1-draft"
    assert sorted(t.gates) == [f"{g:02d}" for g in range(9)]
    # Spot-check against the illustrative marks in docs/03.
    assert (t.gates["00"].op, t.gates["00"].mark) == (Op.GE, "300")
    assert (t.gates["06"].op, t.gates["06"].mark) == (Op.GE, "0.95")
    assert (t.gates["03"].op, t.gates["03"].mark) == (Op.GT, "0")
    assert t.gates["08"].op is Op.REPORT


def test_version_2_holds_the_owners_marks() -> None:
    # Pinned to decision 0010. Changing a mark means a new version, never an edit here.
    t = load_thresholds(2)
    assert t.label == "2-draft"
    assert {g: (th.statistic, th.op.value, th.mark) for g, th in t.gates.items()} == {
        "00": ("independent_trades", ">=", "200"),
        "01": ("trade_list_match", ">=", "1"),
        "02": ("p_value_vs_random_entries", "<=", "0.05"),
        "03": ("sharpe_at_2x_cost", ">", "0"),
        "04": ("profitable_neighbours_share", ">=", "0.7"),
        "05": ("probability_of_backtest_overfitting", "<=", "0.3"),
        "06": ("deflated_sharpe", ">=", "0.95"),
        "07": ("largest_year_profit_share", "<=", "0.5"),
        "08": ("drawdown_p05_p95", "report", None),
    }
    # Gate 00's checks (decision 0029): 0010's five full years and the owner's look-ahead
    # match. Only gate 00 has checks.
    assert [(c.statistic, c.op.value, c.mark) for c in t.gates["00"].checks] == [
        ("full_calendar_years", ">=", "5"),
        ("lookahead_trade_match", ">=", "1"),
    ]
    assert all(not th.checks for g, th in t.gates.items() if g != "00")


def test_checks_must_be_distinct_comparisons() -> None:
    check = {"statistic": "years", "op": ">=", "mark": "5"}
    for bad, match in [
        ({"statistic": "s", "op": "report", "checks": [check]}, "report gate takes no checks"),
        ({"statistic": "s", "op": ">=", "mark": "1",
          "checks": [{"statistic": "years", "op": "report"}]}, "check needs a comparison"),
        ({"statistic": "s", "op": ">=", "mark": "1",
          "checks": [check, check]}, "distinct"),
        ({"statistic": "years", "op": ">=", "mark": "1", "checks": [check]}, "distinct"),
        ({"statistic": "s", "op": ">=", "mark": "1",
          "checks": [{"statistic": "years", "op": ">=", "mark": 5}]}, "string"),
    ]:  # fmt: skip
        with pytest.raises(ValueError, match=match):
            GateThreshold.model_validate_json(json.dumps(bad))


def test_published_version_is_labelled_by_its_number(tmp_path: Path) -> None:
    assert load_thresholds(2, _write(tmp_path, GOOD)).label == "2"


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"gates": {"06": {"statistic": "s", "op": ">=", "mark": 0.95}}}, "str"),
        ({"gates": {"06": {"statistic": "s", "op": ">=", "mark": "1e-2"}}}, "pattern"),
        ({"gates": {"06": {"statistic": "s", "op": ">=", "mark": "NaN"}}}, "pattern"),
        ({"gates": {"06": {"statistic": "s", "op": ">="}}}, "needs a mark"),
        ({"gates": {"08": {"statistic": "d", "op": "report", "mark": "1"}}}, "needs a mark"),
        ({"gates": {"06": {"statistic": "deflated_sharpe", "op": "=>", "mark": "1"}}}, "op"),
        ({"gates": {"12": {"statistic": "x", "op": ">=", "mark": "1"}}}, "12"),
        ({"published": "true"}, "bool"),
        ({"published_at": None}, "published_at"),
        ({"published": False}, "published_at"),
        ({"extra": 1}, "extra"),
        ({"version": 3}, "declares version 3"),
    ],
)
def test_malformed_configs_are_refused(tmp_path: Path, change: dict[str, Any], match: str) -> None:
    with pytest.raises((ValidationError, ValueError), match=match):
        load_thresholds(2, _write(tmp_path, GOOD | change))


def test_missing_version_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_thresholds(9, tmp_path)


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [
        (">=", "0.95", True), (">=", "0.9499999999", False), (">=", "0.96", True),
        (">", "0.95", False), (">", "0.9500000001", True),
        ("<=", "0.95", True), ("<=", "0.9500000001", False),
        ("<", "0.95", False), ("<", "0.94", True),
        (">=", "-1", False), ("<", "-1", True),
    ],
)  # fmt: skip
def test_comparison_at_and_around_the_mark(op: str, value: str, expected: bool) -> None:
    t = GateThreshold(statistic="s", op=Op(op), mark="0.95")
    assert t.passes(Decimal(value)) is expected


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "sNaN"])
def test_comparison_refuses_non_finite_values(value: str) -> None:
    with pytest.raises(ValueError, match="finite"):
        GateThreshold(statistic="s", op=Op.GE, mark="0").passes(Decimal(value))


def test_report_has_no_comparison() -> None:
    with pytest.raises(ValueError, match="comparison"):
        GateThreshold(statistic="s", op=Op.REPORT).passes(Decimal(1))
