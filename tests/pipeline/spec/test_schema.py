"""Spec schema: the docs/04 example validates, bad specs are refused, the hash is stable.

The example below is the textbook short-term reversal spec from docs/04-ai-layer.md.
It is a synthetic fixture, not customer content.
"""

import copy
import hashlib
import json
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from pipeline.spec.schema import Section, Spec, spec_hash


def example() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "name": "Short-term reversal, US large caps",
        "source": "plain_english",
        "universe": {"index": "SP500", "point_in_time": True, "include_delisted": True},
        "signal": {"field": "total_return", "lookback_days": 5, "rank": "ascending"},
        "entry": {"select": "bottom_decile", "when": "next_open"},
        "exit": {"after_trading_days": 5, "when": "open"},
        "weighting": {"scheme": "equal", "long_only": True},
        "index_changes": "hold_to_planned_exit",
        "costs": {"per_side_bps": 10},
        "parameters": {
            "lookback_days": {"value": 5, "range": [3, 10]},
            "bucket_pct": {"value": 10, "range": [5, 20]},
            "hold_days": {"value": 5, "range": [3, 10]},
        },
        "rationale": "Buyers are paid for absorbing forced selling.",
        "expected_behaviour": {
            "positions": 50,
            "holding_days": 5,
            "turnover_per_week": 1.0,
            "trades_per_year": 2600,
        },
        "applicable_gates": "all",
        "design_choices": [],
        "provenance": {s.value: "user_text" for s in Section},
    }


def with_change(path: str, value: Any) -> dict[str, Any]:
    """A copy of the example with one dotted path set (``None`` value deletes the key)."""
    data = copy.deepcopy(example())
    *parents, last = path.split(".")
    target = data
    for key in parents:
        target = target[key]
    if value is None:
        del target[last]
    else:
        target[last] = value
    return data


def test_docs_example_validates() -> None:
    spec = Spec.model_validate(example())
    assert spec.applies("09")
    assert len(spec.parameters) == 3


def test_hash_matches_hand_built_canonical_json() -> None:
    # Built independently of the schema: sorted keys, no spaces, the
    # turnover 1.0 stored as integer 1, the omitted symbols written as null.
    data = example()
    data["universe"]["symbols"] = None
    data["expected_behaviour"]["turnover_per_week"] = 1
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert spec_hash(Spec.model_validate(example())) == hashlib.sha256(text.encode()).hexdigest()


def test_hash_fixed_vector() -> None:
    # Pinned so any change to the spec encoding is noticed: such a change alters
    # every stored spec_hash and needs a schema_version bump and a decision record.
    # A hash, not a secret.
    # pragma: allowlist nextline secret
    expected = "8a15edd0daaab0da6fc11aa3764da78fdc85d1b653d9fdf1f862da73dbf821b4"
    assert spec_hash(Spec.model_validate(example())) == expected


def test_one_parameter_change_changes_hash() -> None:
    base = spec_hash(Spec.model_validate(example()))
    changed = spec_hash(Spec.model_validate(with_change("parameters.hold_days.value", 6)))
    assert base != changed


@pytest.mark.parametrize(
    ("a", "b"),
    [(1.0, 1), (0.5, "0.5"), (Decimal("0.50"), 0.5), (Decimal("1E+1"), 10), ("2.500", 2.5)],
)
def test_equal_numbers_hash_equally(a: object, b: object) -> None:
    left = Spec.model_validate(with_change("costs.per_side_bps", a))
    right = Spec.model_validate(with_change("costs.per_side_bps", b))
    assert spec_hash(left) == spec_hash(right)


def test_decimals_hash_as_fixed_point_strings() -> None:
    spec = Spec.model_validate(with_change("costs.per_side_bps", 1e-7))
    assert spec.model_dump(mode="json")["costs"]["per_side_bps"] == "0.0000001"


def test_round_trip_through_json_keeps_hash() -> None:
    data = with_change("parameters.bucket_pct", {"value": 7.5, "range": [5, 20.25]})
    spec = Spec.model_validate(data)
    reloaded = Spec.model_validate_json(json.dumps(spec.model_dump(mode="json")))
    assert reloaded == spec
    assert spec_hash(reloaded) == spec_hash(spec)


def test_symbols_universe() -> None:
    data = with_change(
        "universe", {"symbols": ["SPY"], "point_in_time": True, "include_delisted": False}
    )
    assert Spec.model_validate(data).universe.symbols == ["SPY"]


def test_listed_gates_only_apply() -> None:
    data = with_change(
        "applicable_gates",
        [{"gate": "00", "reason": "always"}, {"gate": "03", "reason": "costs matter"}],
    )
    spec = Spec.model_validate(data)
    assert spec.applies("03")
    assert not spec.applies("04")


INVALID: list[tuple[str, Any]] = [
    ("schema_version", 2),
    ("name", ""),
    ("source", "vibes"),
    ("unexpected_field", "x"),
    ("universe.point_in_time", None),
    ("universe.symbols", ["SPY"]),  # both index and symbols
    ("universe.index", None),  # neither
    ("universe.extra", 1),
    ("universe", {"symbols": ["SPY", "SPY"], "point_in_time": True, "include_delisted": False}),
    ("universe", {"symbols": [], "point_in_time": True, "include_delisted": False}),
    ("signal", {}),
    ("signal", {"Lookback": 5}),  # key not snake_case
    ("signal", {"lookback": {"nested": 1}}),
    ("signal", {"lookback": float("nan")}),
    ("index_changes", "Hold To Exit"),
    ("costs.per_side_bps", -1),
    ("costs.per_side_bps", True),
    ("costs.per_side_bps", float("inf")),
    ("costs.per_side_bps", "10bps"),
    ("costs.per_side_bps", "1e2"),
    ("costs.per_side_bps", "0.5\n"),
    ("parameters.hold_days.value", 11),  # outside range
    ("parameters.hold_days.value", 2),
    ("parameters.hold_days.range", [10, 3]),
    ("parameters.hold_days.range", [5, 5]),
    ("parameters.hold_days.range", [3]),
    ("rationale", ""),
    ("expected_behaviour.positions", 0),
    ("expected_behaviour.trades_per_year", 0),
    ("expected_behaviour.holding_days", 0),
    ("expected_behaviour.holding_days", None),
    ("applicable_gates", "some"),
    ("applicable_gates", []),
    ("applicable_gates", [{"gate": "12", "reason": "x"}]),
    ("applicable_gates", [{"gate": "3", "reason": "x"}]),
    ("applicable_gates", [{"gate": "03", "reason": ""}]),
    ("applicable_gates", [{"gate": "03", "reason": "a"}, {"gate": "03", "reason": "b"}]),
    ("provenance.rationale", None),  # every section needs a label
    ("provenance.rationale", "needs_answer"),
    ("provenance.rationale", "answer"),  # answer with no design choice recorded
    ("provenance.not_a_section", "default"),
    ("design_choices", [{"question": "When?"}]),
]


@pytest.mark.parametrize(("path", "value"), INVALID)
def test_invalid_specs_are_refused(path: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        Spec.model_validate(with_change(path, value))


@pytest.mark.parametrize("value", [3, 10])
def test_parameter_value_on_range_edge_is_accepted(value: int) -> None:
    spec = Spec.model_validate(with_change("parameters.hold_days.value", value))
    assert spec.parameters["hold_days"].value == value


def test_answer_with_design_choice_is_accepted() -> None:
    data = with_change("provenance.rationale", "answer")
    data["design_choices"] = [{"question": "Why should it work?", "answer": "Liquidity."}]
    assert Spec.model_validate(data).provenance[Section.RATIONALE] == "answer"


def test_spec_is_frozen() -> None:
    spec = Spec.model_validate(example())
    with pytest.raises(ValidationError):
        spec.name = "renamed"  # type: ignore[misc]


@given(
    value=st.decimals(min_value=-(10**6), max_value=10**6, allow_nan=False, places=6),
    width=st.decimals(min_value=Decimal("0.000001"), max_value=10**6, places=6),
)
def test_parameter_round_trip_property(value: Decimal, width: Decimal) -> None:
    data = with_change(
        "parameters.lookback_days", {"value": value, "range": [value - width, value + width]}
    )
    spec = Spec.model_validate(data)
    reloaded = Spec.model_validate_json(json.dumps(spec.model_dump(mode="json")))
    assert spec_hash(reloaded) == spec_hash(spec)
    assert reloaded.parameters["lookback_days"].value == value
