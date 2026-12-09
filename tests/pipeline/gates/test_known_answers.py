"""Gate 01 on known answers (pipeline/gates/known_answers.py; decision 0050).

Why each test matters: gate 01 is the only check that the owner's code trades as the
owner's written rules say, so its two halves must each be exactly right. The case data
must be the prices the owner wrote down (a keypoint is the close of the bar ending at
that New York minute, straight lines between, half-up rounding to the tick, an open gap
only where stated) or the expected trades were worked out on different prices. The
statistic must be 1 only when every trade matches on time, quantity and price, and must
fall for a missing, extra or mispriced trade. A case file that cannot show the code
trades is an error, never a pass.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from engine.runner import Fill, RunOutput
from pipeline.futures_trial import opening_range_spec
from pipeline.gates.futures import futures_gates
from pipeline.gates.known_answers import (
    KnownAnswerCase,
    KnownAnswerRun,
    KnownAnswers,
    case_parameters,
    case_tables,
    gate_01,
    known_answers_hash,
    load_known_answers,
)
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.synthetic_futures import generate
from pipeline.runs import GateInputs, TrialHistory

TEMPLATE = Path(__file__).resolve().parents[3] / "engine/known_answers/nq_opening_range.json"
CONTRACT = {"month": 202406, "last_trade": "2024-06-21"}
ROOTS = generate(np.random.default_rng(0), date(2024, 3, 4), date(2024, 3, 6)).tables.roots
BASE = 68_000  # 17000.00 in 0.25 ticks


def _answers(*cases: dict[str, Any]) -> KnownAnswers:
    return KnownAnswers.model_validate({"format": 1, "contract": CONTRACT, "cases": cases})


def _case(prices: list[list[str]], day: str = "2024-03-05", **extra: Any) -> dict[str, Any]:
    return {"sessions": [{"date": day, "prices": prices}], "trades": [], **extra}


def _trade(time: str, qty: int, price: str) -> dict[str, Any]:
    return {"time": time, "quantity": qty, "price": price}


def _bars(prices: list[list[str]], day: str = "2024-03-05") -> pd.DataFrame:
    a = _answers(_case(prices, day))
    bars = case_tables(a.cases[0], a.contract, "SYN_NQ", ROOTS).bars
    return bars.set_index("time")


def _at(bars: pd.DataFrame, utc: str) -> pd.Series:
    row = bars.loc[pd.Timestamp(utc)]
    assert isinstance(row, pd.Series)
    return row


def test_a_keypoint_is_the_close_of_the_bar_ending_at_that_new_york_minute() -> None:
    # 17000.00 at 10:00 to 17001.00 at 10:04, New York (EST, UTC-5): one tick a minute.
    bars = _bars([["10:00", "17000.00"], ["10:04", "17001.00"]])
    # The bar ending 10:00 starts 09:59 New York, 14:59 UTC.
    closes = [int(_at(bars, f"2024-03-05 {m}Z")["close"]) for m in
              ("14:58", "14:59", "15:00", "15:01", "15:02", "15:03", "15:04")]  # fmt: skip
    assert closes == [BASE, BASE, BASE + 1, BASE + 2, BASE + 3, BASE + 4, BASE + 4]
    bar = _at(bars, "2024-03-05 15:01Z")  # ends 10:02: opens at the previous close
    assert (bar["open"], bar["high"], bar["low"]) == (BASE + 1, BASE + 2, BASE + 1)
    # Flat before the first keypoint and after the last; a bar every minute of the
    # CMES session, 18:00 New York the day before to 17:00, at volume 1,000.
    assert bars.index[0] == pd.Timestamp("2024-03-04 23:00Z")
    assert bars.index[-1] == pd.Timestamp("2024-03-05 21:59Z")
    assert len(bars) == 23 * 60
    assert set(bars["close"].iloc[:10]) == {BASE} and set(bars["close"].iloc[-10:]) == {BASE + 4}
    assert set(bars["volume"]) == {1000}
    first = bars.iloc[0]
    assert first["open"] == first["close"]  # the session's first bar opens at its close


def test_lines_round_half_up_to_the_tick() -> None:
    up = _bars([["10:00", "17000.00"], ["10:02", "17000.25"]])
    down = _bars([["10:00", "17000.25"], ["10:02", "17000.00"]])
    # Halfway is half a tick both ways; half up gives 17000.25 both times.
    assert _at(up, "2024-03-05 15:00Z")["close"] == BASE + 1
    assert _at(down, "2024-03-05 15:00Z")["close"] == BASE + 1
    third = _bars([["10:00", "17000.00"], ["10:03", "17000.25"]])  # 1/3 and 2/3 of a tick
    assert [int(_at(third, f"2024-03-05 15:0{m}Z")["close"]) for m in (0, 1)] == [BASE, BASE + 1]


def test_a_third_price_is_the_bars_open() -> None:
    bars = _bars([["09:29", "17000.00"], ["09:30", "16990.00"], ["09:31", "17000.00", "17000.00"]])
    spike, after = _at(bars, "2024-03-05 14:29Z"), _at(bars, "2024-03-05 14:30Z")
    assert (spike["open"], spike["low"], spike["close"]) == (BASE, BASE - 40, BASE - 40)
    assert (after["open"], after["low"], after["high"]) == (BASE, BASE, BASE)  # a gap


def test_new_york_time_follows_daylight_saving() -> None:
    # 11 March 2024 is after the change: 09:31 New York is 13:31 UTC.
    bars = _bars([["09:30", "17000.00"], ["09:31", "17001.00"]], day="2024-03-11")
    assert _at(bars, "2024-03-11 13:30Z")["close"] == BASE + 4
    assert _at(bars, "2024-03-11 13:29Z")["close"] == BASE
    assert bars.index[0] == pd.Timestamp("2024-03-10 22:00Z")  # 18:00 EDT on Sunday


def test_the_case_tables_use_the_trials_root_and_one_contract() -> None:
    a = _answers(_case([["10:00", "17000.00"]]))
    t = case_tables(a.cases[0], a.contract, "SYN_NQ", ROOTS)
    assert t.roots.to_dict("records") == ROOTS.to_dict("records")
    assert t.contracts["month"].tolist() == [202406]
    assert t.contracts["last_trade"].tolist() == [pd.Timestamp("2024-06-21")]
    assert set(t.bars["month"]) == {202406}
    assert t.sessions["date"].tolist() == [pd.Timestamp("2024-03-05")]


@pytest.mark.parametrize(
    ("case", "match"),
    [
        (_case([["10:00", "17000.10"]]), "tick grid"),
        (_case([["17:01", "17000.00"]]), "not a bar end"),
        (_case([["10:00", "17000.00"]], day="2024-03-09"), "not a CMES session"),
    ],
)
def test_case_data_that_cannot_be_built_is_refused(case: dict[str, Any], match: str) -> None:
    a = _answers(case)
    with pytest.raises(ValueError, match=match):
        case_tables(a.cases[0], a.contract, "SYN_NQ", ROOTS)


def test_an_unknown_root_is_refused() -> None:
    a = _answers(_case([["10:00", "17000.00"]]))
    with pytest.raises(ValueError, match="root"):
        case_tables(a.cases[0], a.contract, "ES", ROOTS)


@pytest.mark.parametrize(
    "bad",
    [
        _case([["10:00", "17000.00"], ["09:59", "17000.00"]]),  # times fall
        _case([["10:00", "17000.00"], ["10:00", "17001.00"]]),  # a time twice
        _case([["9:30", "17000.00"]]),
        _case([["10:00", "17000.00"]], trades=[_trade("2024-03-05T10:00", 0, "1")]),
        _case([["10:00", "17000.00"]], trades=[_trade("2024-03-05 10:00", 1, "1")]),
        {
            "sessions": [
                {"date": "2024-03-06", "prices": [["10:00", "1"]]},
                {"date": "2024-03-05", "prices": [["10:00", "1"]]},
            ],
            "trades": [],
        },
        _case([["10:00", "17000.00"]], extra_field=1),
    ],
)
def test_a_malformed_case_file_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _answers(bad)


def test_case_parameters_change_only_what_the_trial_has_and_the_window_wins() -> None:
    case = KnownAnswerCase.model_validate(
        _case([["10:00", "1"]], parameters={"range_minutes": "15", "start": "1999-01-01"})
    )
    trial = {"range_minutes": "30", "start": "2024-01-02", "cash": "1"}
    window = {"start": "2024-03-05"}
    assert case_parameters(trial, case, window) == {"range_minutes": "15",
                                                    "start": "2024-03-05", "cash": "1"}  # fmt: skip
    odd = KnownAnswerCase.model_validate(_case([["10:00", "1"]], parameters={"rnage": "15"}))
    with pytest.raises(ValueError, match="rnage"):
        case_parameters(trial, odd, window)


def _fill(i: int, utc: str, qty: str, price: str) -> Fill:
    return Fill(i, "NQ M24", utc, Decimal(qty), Decimal(price))


EXPECTED = [_trade("2024-03-05T10:11", 1, "17002.25"), _trade("2024-03-05T15:45", -1, "17009.75")]
# LEAN reports times in UTC and quantities with a decimal point.
RIGHT = [_fill(1, "2024-03-05T15:11:00Z", "1.0", "17002.25"),
         _fill(2, "2024-03-05T20:45:00Z", "-1.0", "17009.750")]  # fmt: skip


def _measure(expected: list[dict[str, Any]], fills: list[Fill]) -> tuple[Decimal | None, Any]:
    a = _answers(_case([["10:00", "17000.00"]], trades=expected))
    m = gate_01(a, [KnownAnswerRun(0, {}, RunOutput(fills, [], ""))]).measure()
    assert m.statistic == "trade_list_match"
    return m.value, m.details


@pytest.mark.parametrize(
    ("fills", "value", "matched"),
    [
        (RIGHT, Decimal(1), 2),
        ([RIGHT[0], _fill(2, "2024-03-05T20:45:00Z", "-1", "17009.50")], Decimal(1) / 3, 1),
        ([RIGHT[0], _fill(2, "2024-03-05T20:46:00Z", "-1", "17009.75")], Decimal(1) / 3, 1),
        ([RIGHT[0], _fill(2, "2024-03-05T20:45:00Z", "-2", "17009.75")], Decimal(1) / 3, 1),
        ([RIGHT[0]], Decimal(1) / 2, 1),  # a missing trade
        ([*RIGHT, _fill(3, "2024-03-05T20:50:00Z", "1", "17000")], Decimal(2) / 3, 2),  # extra
        ([], Decimal(0), 0),
        ([_fill(1, "2024-03-05T10:11:00Z", "1", "17002.25"), RIGHT[1]], Decimal(1) / 3, 1),
    ],
)
def test_trade_list_match_by_hand(fills: list[Fill], value: Decimal, matched: int) -> None:
    got, details = _measure(EXPECTED, fills)
    assert got == value
    assert details["cases"] == [{"expected": 2, "produced": len(fills), "matched": matched}]


def test_each_trade_is_matched_once() -> None:
    twice = [EXPECTED[0], EXPECTED[0]]
    assert _measure(twice, [RIGHT[0]])[0] == Decimal(1) / 2
    assert _measure([EXPECTED[0]], [RIGHT[0], RIGHT[0]])[0] == Decimal(1) / 2


def test_matches_add_up_across_cases_and_the_hash_names_the_case_file() -> None:
    a = _answers(_case([["10:00", "1"]], trades=EXPECTED),
                 _case([["10:00", "1"]], day="2024-03-06", trades=[]))  # fmt: skip
    runs = [KnownAnswerRun(0, {}, RunOutput(RIGHT, [], "")),
            KnownAnswerRun(1, {}, RunOutput([RIGHT[0]], [], ""))]  # fmt: skip
    m = gate_01(a, runs).measure()
    assert m.value == Decimal(2) / 3  # 2 matched of 3 in either list
    assert m.details["known_answers_hash"] == known_answers_hash(a)
    assert m.details["cases"] == [{"expected": 2, "produced": 2, "matched": 2},
                                  {"expected": 0, "produced": 1, "matched": 0}]  # fmt: skip


def test_cases_expecting_no_trade_or_a_wrong_run_count_are_errors() -> None:
    a = _answers(_case([["10:00", "1"]]))
    nothing = gate_01(a, [KnownAnswerRun(0, {}, RunOutput([], [], ""))])
    # Even when the code trades: an error, not a fail, since the cases show nothing.
    traded = gate_01(a, [KnownAnswerRun(0, {}, RunOutput(RIGHT, [], ""))])
    two = _answers(_case([["10:00", "1"]], trades=EXPECTED), _case([["10:00", "1"]]))
    short = gate_01(two, [KnownAnswerRun(0, {}, RunOutput(RIGHT, [], ""))])
    for gate in (nothing, traded, short):
        verdict = run_gates([gate], load_thresholds(3), mode=Mode.STANDARD,
                            applies=lambda _g: True)  # fmt: skip
        assert verdict.results[0].result is Outcome.ERROR


def test_the_owners_mark_passes_only_a_full_match() -> None:
    a = _answers(_case([["10:00", "1"]], trades=EXPECTED))
    for fills, outcome in ((RIGHT, Outcome.PASS), (RIGHT[:1], Outcome.FAIL)):
        gate = gate_01(a, [KnownAnswerRun(0, {}, RunOutput(fills, [], ""))])
        verdict = run_gates([gate], load_thresholds(3), mode=Mode.STANDARD,
                            applies=lambda _g: True)  # fmt: skip
        assert verdict.results[0].result is outcome


def test_the_futures_builder_adds_gate_01_only_for_a_trial_with_cases() -> None:
    tables = generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 2, 23)).tables
    params = {"root": "SYN_NQ", "lean_future": "NQ", "cash": "100000"}
    build = futures_gates(opening_range_spec(), params)
    out = RunOutput([], [(0, Decimal(1))], "")
    a = _answers(_case([["10:00", "1"]], trades=EXPECTED))
    runs = [KnownAnswerRun(0, {}, RunOutput(RIGHT, [], ""))]
    gates = build(GateInputs(out, TrialHistory(1, ()), (), tables, 0, known_answers=a,
                             known_answer_runs=runs))  # fmt: skip
    assert [g.id for g in gates] == ["00", "01", "02", "03", "04", "05", "06", "07", "08"]
    assert gates[1].measure().value == 1
    bare = build(GateInputs(out, TrialHistory(1, ()), (), tables, 0))
    assert "01" not in [g.id for g in bare]


def test_the_templates_cases_load_and_build() -> None:
    a = load_known_answers(TEMPLATE)
    assert [len(c.trades) for c in a.cases] == [2, 2, 4]
    for case in a.cases:
        t = case_tables(case, a.contract, "SYN_NQ", ROOTS)
        assert len(t.sessions) == len(case.sessions)
