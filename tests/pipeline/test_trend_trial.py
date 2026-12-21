"""The Donchian trend trial's setup (decision 0076).

Why it matters: a trial runs what its parameters say, so a window whose warm-up starts
before the data, a roll rule that differs from the decision, an exit channel longer than
the entry one at some grid point, or a known-answer file whose trades LEAN does not make
would each make the trial measure something other than the strategy. The known-answer
check runs LEAN (Docker) and is marked ``lean``.
"""

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import CLOSED_DATES, FUTURES_CME_MOUNT, MISSING_SESSIONS, run_backtest
from pipeline.gates.known_answers import (
    case_parameters,
    case_tables,
    expected_keys,
    load_known_answers,
    produced_keys,
)
from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.synthetic_futures import generate
from pipeline.spec.schema import SessionsBeforeLastTradeRoll, spec_hash
from pipeline.trend_trial import (
    ALGORITHM,
    KNOWN_ANSWERS,
    MARKETS,
    RefusedError,
    TrendMarket,
    donchian_spec,
    donchian_window,
    plan,
    warmup_days,
    window,
)

ROOT = "SYN_NQ"
SYN = TrendMarket(Path("unused"), 8, [3, 6, 9, 12])
HOLDOUT = HoldoutWindows(version=1, note="test", starts={ROOT: date(2024, 3, 11)})


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    # Long enough for the 200-day warm-up and a window of a few weeks.
    return generate(np.random.default_rng(2), date(2023, 7, 3), date(2024, 3, 8)).tables


def test_each_market_rolls_as_decided() -> None:
    # Decision 0076: physically delivered FX holds the quarterlies and rolls 5 sessions
    # before the last trade; cash-settled crypto rolls every month, 3 before.
    for root, sessions, months in (("6E", 5, [3, 6, 9, 12]), ("6J", 5, [3, 6, 9, 12]),
                                   ("MBT", 3, None), ("MET", 3, None)):  # fmt: skip
        roll = donchian_spec(root).universe.roll  # type: ignore[union-attr]
        assert isinstance(roll, SessionsBeforeLastTradeRoll)
        assert (roll.sessions, roll.months) == (sessions, months)
    assert set(MARKETS) == {"6E", "6J", "MBT", "MET"}


def test_the_spec_s_parameters_and_their_ranges() -> None:
    spec = donchian_spec("6E")
    assert {k: (p.value, p.range) for k, p in spec.parameters.items()} == {
        "entry_days": (55, (40, 100)), "exit_days": (20, (10, 30)),
    }  # fmt: skip
    assert spec_hash(donchian_spec("6E", 60, 20)) != spec_hash(spec)
    assert spec_hash(donchian_spec("6J")) != spec_hash(spec)
    for bad in ((39, 20), (101, 20), (55, 9), (55, 31)):
        with pytest.raises(RefusedError, match="must be within"):
            donchian_spec("6E", *bad)
    # The warm-up covers the longest entry channel the spec allows, twice over in days.
    assert warmup_days() == 200


def test_the_window_starts_where_the_warmup_lies_inside_the_data(tables: FuturesTables) -> None:
    days = sorted(d.date() for d in tables.sessions["date"])
    first, last = window(tables, HOLDOUT, ROOT)
    assert first == next(d for d in days if d >= days[0] + timedelta(days=201))
    assert last == days[-1]
    too_early = days[days.index(first) - 1]
    with pytest.raises(RefusedError, match="warm-up would start before the data"):
        window(tables, HOLDOUT, ROOT, too_early)
    assert window(tables, HOLDOUT, ROOT, days[-3]) == (days[-3], last)


def test_the_window_is_refused_at_the_holdout_or_with_a_session_missing(
    tables: FuturesTables,
) -> None:
    reaching = HoldoutWindows(version=1, note="test", starts={ROOT: date(2024, 3, 1)})
    with pytest.raises(RefusedError, match="reaches the holdout"):
        window(tables, reaching, ROOT)
    with pytest.raises(RefusedError, match="no holdout window"):
        window(tables, HoldoutWindows(version=1, note="test", starts={}), ROOT)
    first, _ = window(tables, HOLDOUT, ROOT)
    b = tables.bars
    days = sorted(d.date() for d in tables.sessions["date"])
    lost = days[days.index(first) + 3]  # a session in the window the vendor lost
    ny, utc = b["time"].dt.tz_convert("America/New_York").dt.date, b["time"].dt.date
    gone = (ny == lost) | (utc == lost)
    holed = FuturesTables(tables.roots, tables.sessions, tables.contracts, b[~gone])
    with pytest.raises(RefusedError, match="have no bars"):
        window(holed, HOLDOUT, ROOT)


def test_the_plan_derives_every_parameter_and_keeps_exit_shorter_than_entry(
    tables: FuturesTables,
) -> None:
    p = plan(tables, HOLDOUT, root=ROOT, strategy_id="t", cash=100_000,
             margin=(5_000, 4_000), seed=7, market=SYN,
             known_answers=KNOWN_ANSWERS / "donchian_6e.json")  # fmt: skip
    first, last = window(tables, HOLDOUT, ROOT)
    params = p.parameters
    assert (params["start"], params["end"]) == (first.isoformat(), last.isoformat())
    assert (params["entry_days"], params["exit_days"], params["warmup_days"]) == ("55", "20", "200")
    assert params["commission"] == "2.25"  # SYN_NQ has no IBKR rate: the default
    assert (params["cash"], params["margin_initial"], params["margin_maintenance"]) == (
        "100000", "5000", "4000")  # fmt: skip
    assert params["root"] == params["lean_future"] == ROOT
    assert params["contracts"] and params[MISSING_SESSIONS] == ""
    assert params[CLOSED_DATES]  # the warm-up spans Thanksgiving and Christmas 2023
    assert all(int(g["exit_days"]) < int(g["entry_days"]) for g in p.grid + p.neighbours)
    assert {g["warmup_days"] for g in p.grid + p.neighbours} == {"200"}
    with pytest.raises(RefusedError, match="maintenance at most initial"):
        plan(tables, HOLDOUT, root=ROOT, strategy_id="t", cash=100_000, margin=(4_000, 5_000),
             seed=7, market=SYN)  # fmt: skip


ROOTS = {  # the contract terms LEAN's symbol properties give (decision 0074)
    "MBT": ("5", "0.1"),
    "MET": ("0.5", "0.1"),
    "6E": ("0.00005", "125000"),
    "6J": ("0.0000005", "12500000"),
}


@pytest.mark.lean
@pytest.mark.parametrize("root", sorted(ROOTS))
def test_lean_makes_every_known_answer_trade(root: str, tmp_path: Path) -> None:
    # Gate 01's cases (decision 0050) are worked out by hand; LEAN must make exactly
    # their trades with the trial's own code, or gate 01 would fail a correct strategy.
    tick, multiplier = ROOTS[root]
    roots = pd.DataFrame({"root": [root], "calendar": ["CMES"], "tick_size": [tick],
                          "multiplier": [multiplier], "currency": ["USD"]})  # fmt: skip
    roots = roots.astype("str")
    answers = load_known_answers(KNOWN_ANSWERS / f"donchian_{root.lower()}.json")
    spec = donchian_spec(root)
    trial = {"cash": "100000", "slippage_ticks": "1", "commission": "0", "entry_days": "55",
             "exit_days": "20", "warmup_days": "200", "root": root, "lean_future": root,
             "margin_initial": "5000", "margin_maintenance": "4000", "start": "", "end": "",
             "contracts": "", MISSING_SESSIONS: "", CLOSED_DATES: ""}  # fmt: skip
    for i, case in enumerate(answers.cases):
        t = case_tables(case, answers.contract, root, roots)
        w = donchian_window(t, spec, start=case.sessions[0].date, end=case.sessions[-1].date,
                            warmup=0)  # fmt: skip
        params = case_parameters(trial, case, w)
        cme = write_lean_futures(t, root, LEAN_FUTURES[root], tmp_path / f"d{i}",
                                 margin=(5_000, 4_000))  # fmt: skip
        out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                           work=tmp_path / f"r{i}", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
        assert produced_keys(out) == expected_keys(case), f"case {i}"
