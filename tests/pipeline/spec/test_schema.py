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

from pipeline.spec.schema import Section, Spec, Universe, spec_hash, with_parameter_values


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
    universe = Spec.model_validate(data).universe
    assert isinstance(universe, Universe) and universe.symbols == ["SPY"]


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


# spec_hash of futures_example() under the schema as committed before decision 0074.
PRE_0074_FUTURES_EXAMPLE_HASH = (
    "f7fa5bef316ed40bc05998c5a4d069eacda400586b42f2ad4f4af2b691ac0b4a"  # pragma: allowlist secret
)


def futures_example() -> dict[str, Any]:
    """The A1 exit strategy (decision 0026) as a spec: NQ opening-range breakout."""
    data = example()
    data["name"] = "NQ 30-minute opening-range breakout"
    data["universe"] = {
        "root": "SYN_NQ",
        "roll": {"rule": "sessions_before_last_trade", "sessions": 8},
    }
    data["signal"] = {"range_minutes": 30, "breakout": "close_outside_range"}
    data["entry"] = {"first_break_after": "10:00", "last_entry": "15:30", "contracts": 1}
    data["exit"] = {"at": "15:45"}
    data["weighting"] = {"scheme": "fixed_contracts"}
    data["index_changes"] = "not_applicable"
    data["costs"] = {"slippage_ticks": 1, "commission_per_contract": "2.25"}
    data["parameters"] = {"range_minutes": {"value": 30, "range": [15, 60]}}
    return data


def test_futures_spec_validates_with_its_roll_rule() -> None:
    spec = Spec.model_validate(futures_example())
    assert spec.universe.model_dump() == {
        "root": "SYN_NQ",
        "roll": {"rule": "sessions_before_last_trade", "sessions": 8},
    }
    assert spec.costs.model_dump(mode="json") == {
        "slippage_ticks": 1,
        "commission_per_contract": "2.25",
    }
    volume = futures_example()
    volume["universe"]["roll"] = {"rule": "volume_crossover"}
    Spec.model_validate(volume)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["universe"].pop("roll"), "roll"),  # no default roll rule
        (lambda d: d["universe"].update(roll={"rule": "open_interest"}), "rule"),
        (lambda d: d["universe"]["roll"].pop("sessions"), "sessions"),
        (lambda d: d["universe"]["roll"].update(sessions=-1), "sessions"),
        (lambda d: d["universe"]["roll"].update(extra=1), "extra"),
        (lambda d: d["universe"].update(root="nq"), "root"),
        (lambda d: d["universe"].update(root="_6E"), "root"),
        (lambda d: d["universe"]["roll"].update(months=[]), "months"),
        (lambda d: d["universe"]["roll"].update(months=[0, 3]), "months"),
        (lambda d: d["universe"]["roll"].update(months=[3, 13]), "months"),
        (lambda d: d["universe"]["roll"].update(months=[6, 3]), "months"),
        (lambda d: d["universe"]["roll"].update(months=[3, 3]), "months"),
        (lambda d: d["universe"].update(contract="202403"), "contract"),  # closed envelope
        (lambda d: d.update(costs={"per_side_bps": 10}), "futures"),  # stock costs
        (lambda d: d["costs"].update(slippage_ticks=-1), "slippage_ticks"),
        (lambda d: d["costs"].update(commission_per_contract="-1"), "commission"),
    ],
)
def test_bad_futures_specs_are_refused(change: Any, message: str) -> None:
    data = futures_example()
    change(data)
    with pytest.raises(ValidationError, match=message):
        Spec.model_validate(data)


def test_stock_universe_with_futures_costs_is_refused() -> None:
    with pytest.raises(ValidationError, match="futures"):
        Spec.model_validate(
            with_change("costs", {"slippage_ticks": 1, "commission_per_contract": 2})
        )


def test_changing_the_roll_rule_is_a_new_trial() -> None:
    a = futures_example()
    b = futures_example()
    b["universe"]["roll"]["sessions"] = 9
    assert spec_hash(Spec.model_validate(a)) != spec_hash(Spec.model_validate(b))
    assert spec_hash(Spec.model_validate(a)) == spec_hash(Spec.model_validate(futures_example()))


def test_held_months_and_fx_roots_for_cme_fx_futures() -> None:
    # Decision 0074: 6E and 6J start with a digit, and a strategy names the months it
    # holds (FX futures list thin serial months). Held months are part of the trial.
    data = futures_example()
    data["universe"] = {"root": "6E", "roll": {"rule": "volume_crossover", "months": [3, 6, 9, 12]}}
    spec = Spec.model_validate(data)
    assert spec.universe.model_dump()["roll"] == {"rule": "volume_crossover",
                                                 "months": [3, 6, 9, 12]}  # fmt: skip
    every_month = futures_example()
    every_month["universe"] = {"root": "6E", "roll": {"rule": "volume_crossover"}}
    assert spec_hash(spec) != spec_hash(Spec.model_validate(every_month))


def test_a_spec_without_held_months_keeps_its_hash() -> None:
    # Specs written before held months existed are in the ledger by hash: absent months
    # must leave the JSON, and so the hash, exactly as it was. This hash was computed
    # from the example before held months were added.
    spec = Spec.model_validate(futures_example())
    assert "months" not in json.dumps(spec.model_dump(mode="json"))
    assert spec_hash(spec) == PRE_0074_FUTURES_EXAMPLE_HASH


def test_a_chosen_setting_replaces_only_the_values() -> None:
    """A gated trial of a chosen setting runs under the spec with that setting's values
    (gate 04 checks them), so the values must change and nothing else may."""
    spec = Spec.model_validate(example())
    run = {"lookback_days": "7", "bucket_pct": "12.5", "hold_days": "3", "cash": "100000"}
    chosen = with_parameter_values(spec, run)
    assert {n: p.value for n, p in chosen.parameters.items()} == {
        "lookback_days": 7, "bucket_pct": Decimal("12.5"), "hold_days": 3,
    }  # fmt: skip
    assert {n: p.range for n, p in chosen.parameters.items()} == {
        n: p.range for n, p in spec.parameters.items()
    }
    assert chosen.model_dump(exclude={"parameters"}) == spec.model_dump(exclude={"parameters"})
    assert spec_hash(chosen) != spec_hash(spec)
    same = {"lookback_days": "5", "bucket_pct": "10", "hold_days": "5"}
    assert spec_hash(with_parameter_values(spec, same)) == spec_hash(spec)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"lookback_days": "7", "bucket_pct": "10"}, "no value"),
        ({"lookback_days": "11", "bucket_pct": "10", "hold_days": "5"}, "inside range"),
        ({"lookback_days": "x", "bucket_pct": "10", "hold_days": "5"}, "number"),
    ],
)
def test_a_chosen_setting_must_cover_every_parameter_inside_its_range(
    values: dict[str, str], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        with_parameter_values(Spec.model_validate(example()), values)


def test_the_gates_roll_by_the_spec_s_held_months() -> None:
    # Every gate builds its schedule from roll_rule(spec): held months must reach it,
    # or a 6E trial would trade serial contracts its spec excludes (decision 0074).
    from pipeline.gates.futures import roll_rule
    from pipeline.marketdata.rolls import SessionsBeforeLastTrade, VolumeCrossover

    data = futures_example()
    assert roll_rule(Spec.model_validate(data)) == SessionsBeforeLastTrade(8, None)
    data["universe"]["roll"]["months"] = [3, 6, 9, 12]
    assert roll_rule(Spec.model_validate(data)) == SessionsBeforeLastTrade(8, (3, 6, 9, 12))
    data["universe"]["roll"] = {"rule": "volume_crossover", "months": [6, 12]}
    assert roll_rule(Spec.model_validate(data)) == VolumeCrossover((6, 12))
