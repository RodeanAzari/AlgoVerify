"""The A1 exit strategy: a textbook NQ opening-range breakout, by hand and in LEAN.

Why it matters: A1's exit test is "a hand-coded textbook futures strategy behaves as
expected" (docs/12-owner-first.md). "As expected" is pinned three ways: hand-built days
whose fills are worked out from the rules alone; an independent Python simulation
(``engine.futures_reference``) that reads the snapshot and roll schedule directly; and
LEAN, which must agree with that simulation fill for fill, across a roll, an early
close, slippage and commission. The LEAN test needs Docker and is marked ``lean``.
"""

from dataclasses import replace
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.futures_reference import early_closes, simulate
from engine.lean_futures import LEAN_FUTURES, contracts_parameter, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, futures_session_closes, run_backtest
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

NY = ZoneInfo("America/New_York")
ROOT = "SYN_NQ"
ALGORITHM = Path(__file__).resolve().parents[2] / "engine/algorithms/nq_opening_range"
BASE = 68_000  # 17000.00 in ticks
DAY = date(2024, 2, 27)  # a regular session, March contract held


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 22)).tables


def _designed(
    tables: FuturesTables, month: int, day: date, closes: dict[time, int]
) -> FuturesTables:
    """``month``'s regular-hours bars on ``day`` made flat at BASE, except the bars
    *ending* at the given New York times, whose open, high, low and close are set."""
    b = tables.bars.copy()
    end = (b["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)
    rows = (b["month"] == month) & (end.dt.date == day) & (end.dt.time > time(9, 30))
    rows &= end.dt.time <= time(16, 0)
    b.loc[rows, ["open", "high", "low", "close"]] = BASE
    for at, price in closes.items():
        hit = rows & (end.dt.time == at)
        assert hit.sum() == 1
        b.loc[hit, ["open", "high", "low", "close"]] = price
    return replace(tables, bars=b)


def _one_day(
    tables: FuturesTables, *, slippage: int = 0, fee: str = "0"
) -> list[tuple[str, int, Decimal]]:
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    fills, _ = simulate(tables, ROOT, schedule, start=DAY, end=DAY, slippage_ticks=slippage,
                        commission=Decimal(fee))  # fmt: skip
    return [(f.time_utc.tz_convert(NY).strftime("%H:%M"), f.quantity, f.price) for f in fills]


def test_long_breakout_enters_at_the_breaking_close_and_exits_at_1545(
    tables: FuturesTables,
) -> None:
    # Range 09:31-10:00 is [BASE-4, BASE+8]; 10:07 closes at BASE+9, above it.
    bars = {time(9, 45): BASE + 8, time(9, 50): BASE - 4, time(10, 7): BASE + 9,
            time(15, 45): BASE + 20}  # fmt: skip
    t = _designed(tables, 202403, DAY, bars)
    assert _one_day(t) == [("10:07", 1, Decimal("17002.25")), ("15:45", -1, Decimal("17005.00"))]


def test_short_breakout_and_slippage_against_each_order(tables: FuturesTables) -> None:
    bars = {time(9, 45): BASE + 8, time(9, 50): BASE - 4, time(11, 0): BASE - 5,
            time(15, 45): BASE - 40}  # fmt: skip
    t = _designed(tables, 202403, DAY, bars)
    # Sell at 16998.75 less 2 ticks; buy back at 16990.00 plus 2 ticks.
    assert _one_day(t, slippage=2) == [("11:00", -1, Decimal("16998.25")),
                                       ("15:45", 1, Decimal("16990.50"))]  # fmt: skip


def test_bar_ending_at_1000_is_range_not_entry(tables: FuturesTables) -> None:
    t = _designed(tables, 202403, DAY, {time(10, 0): BASE + 9, time(10, 1): BASE + 9,
                                        time(10, 2): BASE + 10})  # fmt: skip
    # 10:00 widens the range to BASE+9; 10:01 equals it (no break); 10:02 breaks it.
    assert _one_day(t)[0] == ("10:02", 1, Decimal("17002.50"))


def test_no_entry_after_1530_and_only_one_entry(tables: FuturesTables) -> None:
    late = _designed(tables, 202403, DAY, {time(15, 31): BASE + 9})
    assert _one_day(late) == []
    last = _designed(tables, 202403, DAY, {time(15, 30): BASE + 9})
    assert _one_day(last)[0] == ("15:30", 1, Decimal("17002.25"))
    twice = _designed(tables, 202403, DAY, {time(10, 5): BASE + 1, time(10, 6): BASE - 1})
    assert [f[1] for f in _one_day(twice)] == [1, -1]  # one entry and its exit


def test_range_minutes_sets_where_the_range_ends(tables: FuturesTables) -> None:
    # 09:50 closes above everything before it. With a 15-minute range (09:31 to 09:45)
    # it is a breakout; with the textbook 30 it is inside the range and widens it.
    t = _designed(tables, 202403, DAY, {time(9, 40): BASE + 4, time(9, 50): BASE + 9,
                                        time(10, 20): BASE + 10})  # fmt: skip
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))

    def entry(minutes: int) -> tuple[str, Decimal]:
        fills, _ = simulate(t, ROOT, schedule, start=DAY, end=DAY, slippage_ticks=0,
                            commission=Decimal(0), range_minutes=minutes)  # fmt: skip
        return fills[0].time_utc.tz_convert(NY).strftime("%H:%M"), fills[0].price

    assert entry(15) == ("09:50", Decimal("17002.25"))
    assert entry(30) == ("10:20", Decimal("17002.50"))


def test_commission_is_per_contract_per_fill(tables: FuturesTables) -> None:
    t = _designed(tables, 202403, DAY, {time(10, 5): BASE + 1})
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    _, fees = simulate(t, ROOT, schedule, start=DAY, end=DAY, slippage_ticks=0,
                       commission=Decimal("2.25"))  # fmt: skip
    assert fees == Decimal("4.50")


def test_trades_the_scheduled_contract_after_the_roll(tables: FuturesTables) -> None:
    day = date(2024, 3, 6)  # June is held from 5 March
    t = _designed(tables, 202406, day, {time(10, 5): BASE + 1})
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    fills, _ = simulate(t, ROOT, schedule, start=day, end=day, slippage_ticks=0,
                        commission=Decimal(0))  # fmt: skip
    assert {f.month for f in fills} == {202406}


def test_early_closes_are_found_and_not_traded(tables: FuturesTables) -> None:
    assert early_closes(tables, "CMES") == [date(2024, 2, 19)]  # Presidents' Day
    t = _designed(tables, 202403, date(2024, 2, 19), {})
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    fills, _ = simulate(t, ROOT, schedule, start=date(2024, 2, 19), end=date(2024, 2, 19),
                        slippage_ticks=0, commission=Decimal(0))  # fmt: skip
    assert fills == []


def test_contracts_parameter_lists_the_held_contract_and_each_roll(tables: FuturesTables) -> None:
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    text = contracts_parameter(tables, ROOT, schedule, date(2024, 2, 13), date(2024, 3, 21))
    assert text == "2024-02-13:2024-03-15,2024-03-05:2024-06-21"
    assert contracts_parameter(tables, ROOT, schedule, date(2024, 3, 6), date(2024, 3, 7)) == (
        "2024-03-06:2024-06-21"
    )


@pytest.mark.lean
@pytest.mark.parametrize("minutes", [30, 15])
def test_lean_agrees_with_the_reference_fill_for_fill(
    tables: FuturesTables, tmp_path: Path, minutes: int
) -> None:
    start, end = date(2024, 2, 13), date(2024, 3, 21)  # the March roll and Presidents' Day
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    cme = write_lean_futures(
        tables, ROOT, LEAN_FUTURES["NQ"], tmp_path / "data", margin=(20_000, 18_000)
    )
    params = {
        "start": start.isoformat(), "end": end.isoformat(), "cash": "1000000",
        "range_minutes": str(minutes),
        "slippage_ticks": "1", "commission": "2.25",
        "contracts": contracts_parameter(tables, ROOT, schedule, start, end),
        "skip": ",".join(d.isoformat() for d in early_closes(tables, "CMES") if start <= d <= end),
    }  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    ref, fees = simulate(tables, ROOT, schedule, start=start, end=end, slippage_ticks=1,
                         commission=Decimal("2.25"), range_minutes=minutes)  # fmt: skip
    expiry = {202403: "NQ15H24", 202406: "NQ21M24"}
    got = [(pd.Timestamp(f.time_utc), f.symbol, f.quantity, f.price) for f in out.fills]
    want = [(r.time_utc, expiry[r.month], Decimal(r.quantity), r.price) for r in ref]
    assert len(want) > 30
    assert {w[1] for w in want} == {"NQ15H24", "NQ21M24"}  # trades both sides of the roll
    assert got == want
    pnl = sum((-r.quantity * r.price * 20 for r in ref), Decimal(0))
    assert out.equity[-1][1] == 1_000_000 + pnl - fees
    # One equity close per CME session of the window, the last one the final equity.
    s = tables.sessions
    window = s[(s["date"].dt.date >= start) & (s["date"].dt.date <= end)]
    sessions = [(d.date(), c) for d, c in zip(window["date"], window["close"], strict=True)]
    closes = futures_session_closes(out, sessions).equity
    assert [t for t, _ in closes] == [int(c.timestamp()) for _, c in sessions]
    assert closes[-1][1] == out.equity[-1][1]
