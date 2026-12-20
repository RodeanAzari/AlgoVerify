"""The A1 exit strategy: a textbook NQ opening-range breakout, by hand and in LEAN.

Why it matters: A1's exit test is "a hand-coded textbook futures strategy behaves as
expected" (docs/12-owner-first.md). "As expected" is pinned three ways: hand-built days
whose fills are worked out from the rules alone; an independent Python simulation
(``engine.futures_reference``) that reads the snapshot and roll schedule directly; and
LEAN, which must agree with that simulation fill for fill, across a roll, an early
close, slippage and commission. The LEAN test needs Docker and is marked ``lean``.
"""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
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
from pipeline.marketdata.micro import micro_tables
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


def _without(tables: FuturesTables, month: int, day: date, ends: list[time]) -> FuturesTables:
    """``tables`` with ``month``'s bars ending at the given New York times on ``day``
    removed: the contract did not trade those minutes."""
    b = tables.bars
    end = (b["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)
    gone = (b["month"] == month) & (end.dt.date == day) & end.dt.time.isin(ends)
    assert gone.sum() == len(ends)
    return replace(tables, bars=b[~gone])


def test_long_breakout_fills_at_the_next_bars_open_and_exits_after_1545(
    tables: FuturesTables,
) -> None:
    # Range 09:31-10:00 is [BASE-4, BASE+8]; 10:07 closes at BASE+9, above it. The order
    # fills at the open of the bar ending 10:08, not at the close that triggered it.
    bars = {time(9, 45): BASE + 8, time(9, 50): BASE - 4, time(10, 7): BASE + 9,
            time(10, 8): BASE + 12, time(15, 45): BASE + 20, time(15, 46): BASE + 24}  # fmt: skip
    t = _designed(tables, 202403, DAY, bars)
    assert _one_day(t) == [("10:08", 1, Decimal("17003.00")), ("15:46", -1, Decimal("17006.00"))]


def test_short_breakout_and_slippage_against_each_order(tables: FuturesTables) -> None:
    bars = {time(9, 45): BASE + 8, time(9, 50): BASE - 4, time(11, 0): BASE - 5,
            time(11, 1): BASE - 6, time(15, 46): BASE - 40}  # fmt: skip
    t = _designed(tables, 202403, DAY, bars)
    # Sell at 16998.50 less 2 ticks; buy back at 16990.00 plus 2 ticks.
    assert _one_day(t, slippage=2) == [("11:01", -1, Decimal("16998.00")),
                                       ("15:46", 1, Decimal("16990.50"))]  # fmt: skip


def test_a_minute_without_trades_moves_the_fill_to_the_next_bar_that_traded(
    tables: FuturesTables,
) -> None:
    bars = {time(10, 7): BASE + 9, time(10, 9): BASE + 3, time(15, 48): BASE + 5}
    t = _without(_designed(tables, 202403, DAY, bars), 202403, DAY,
                 [time(10, 8), time(15, 46), time(15, 47)])  # fmt: skip
    assert _one_day(t) == [("10:09", 1, Decimal("17000.75")), ("15:48", -1, Decimal("17001.25"))]


def test_an_entry_not_filled_by_the_1545_close_is_cancelled(tables: FuturesTables) -> None:
    quiet = [(datetime.combine(DAY, time(15, 31)) + timedelta(minutes=i)).time() for i in range(15)]
    t = _without(_designed(tables, 202403, DAY, {time(15, 30): BASE + 9}), 202403, DAY, quiet)
    assert _one_day(t) == []  # the next bar ends 15:46, after the close at 15:45
    at_close = _designed(tables, 202403, DAY, {time(15, 30): BASE + 9, time(15, 45): BASE + 2})
    at_close = _without(at_close, 202403, DAY, quiet[:-1])
    # A bar ending at 15:45 itself fills the entry; the close follows at 15:46.
    assert _one_day(at_close) == [
        ("15:45", 1, Decimal("17000.50")),
        ("15:46", -1, Decimal("17000.00")),
    ]


def test_bar_ending_at_1000_is_range_not_entry(tables: FuturesTables) -> None:
    t = _designed(tables, 202403, DAY, {time(10, 0): BASE + 9, time(10, 1): BASE + 9,
                                        time(10, 2): BASE + 10})  # fmt: skip
    # 10:00 widens the range to BASE+9; 10:01 equals it (no break); 10:02 breaks it.
    assert _one_day(t)[0] == ("10:03", 1, Decimal("17000.00"))


def test_no_entry_after_1530_and_only_one_entry(tables: FuturesTables) -> None:
    late = _designed(tables, 202403, DAY, {time(15, 31): BASE + 9})
    assert _one_day(late) == []
    last = _designed(tables, 202403, DAY, {time(15, 30): BASE + 9})
    assert _one_day(last)[0] == ("15:31", 1, Decimal("17000.00"))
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

    assert entry(15) == ("09:51", Decimal("17000.00"))
    assert entry(30) == ("10:21", Decimal("17000.00"))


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
        "slippage_ticks": "1", "commission": "2.25", "lean_future": "NQ",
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


@pytest.mark.lean
def test_lean_trades_mnq_on_nq_prices_at_two_dollars_a_point(
    tables: FuturesTables, tmp_path: Path
) -> None:
    # Decision 0070: the MNQ snapshot is NQ's prices with the root renamed and the
    # multiplier 2. LEAN must fill MNQ exactly where it fills NQ, and value every point
    # at $2 with MNQ's $0.25 commission, as its own symbol properties say.
    start, end = date(2024, 2, 13), date(2024, 3, 21)
    nq = _as_nq(tables)
    mnq = micro_tables(nq, "MNQ")
    schedule = roll_schedule(mnq, "MNQ", SessionsBeforeLastTrade(8))
    cme = write_lean_futures(
        mnq, "MNQ", LEAN_FUTURES["MNQ"], tmp_path / "data", margin=(4_690, 3_417)
    )
    params = {
        "start": start.isoformat(), "end": end.isoformat(), "cash": "100000",
        "range_minutes": "30", "slippage_ticks": "1", "commission": "0.25",
        "lean_future": "MNQ",
        "contracts": contracts_parameter(mnq, "MNQ", schedule, start, end),
        "skip": ",".join(d.isoformat() for d in early_closes(mnq, "CMES") if start <= d <= end),
    }  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    ref, fees = simulate(nq, "NQ", roll_schedule(nq, "NQ", SessionsBeforeLastTrade(8)),
                         start=start, end=end, slippage_ticks=1, commission=Decimal("0.25"),
                         range_minutes=30)  # fmt: skip
    expiry = {202403: "MNQ15H24", 202406: "MNQ21M24"}
    got = [(pd.Timestamp(f.time_utc), f.symbol, f.quantity, f.price) for f in out.fills]
    want = [(r.time_utc, expiry[r.month], Decimal(r.quantity), r.price) for r in ref]
    assert len(want) > 30
    assert got == want
    assert fees == Decimal("0.25") * len(ref)
    pnl = sum((-r.quantity * r.price * 2 for r in ref), Decimal(0))
    assert pnl != 0
    assert out.equity[-1][1] == 100_000 + pnl - fees


def _as_nq(tables: FuturesTables) -> FuturesTables:
    """The synthetic SYN_NQ tables under the root name NQ, as a real snapshot has it."""

    def rename(df: pd.DataFrame) -> pd.DataFrame:
        return df.assign(root=df["root"].replace({ROOT: "NQ"}))

    return replace(tables, roots=rename(tables.roots), contracts=rename(tables.contracts),
                   bars=rename(tables.bars))  # fmt: skip


@pytest.mark.lean
def test_lean_agrees_on_minutes_without_trades_and_entries_cancelled_at_1545(
    tables: FuturesTables, tmp_path: Path
) -> None:
    # 27 Feb: the entry's and the exit's next minutes did not trade. 28 Feb: the entry's
    # next bar ends 15:45 itself. 29 Feb: it ends 15:46, after the close.
    start, end = date(2024, 2, 27), date(2024, 2, 29)
    gap, at_close, after_close = start, date(2024, 2, 28), end
    quiet = [(datetime.combine(DAY, time(15, 31)) + timedelta(minutes=i)).time() for i in range(15)]
    t = _designed(tables, 202403, gap, {time(10, 7): BASE + 9, time(10, 9): BASE + 3,
                                        time(15, 48): BASE + 5})  # fmt: skip
    t = _without(t, 202403, gap, [time(10, 8), time(15, 46), time(15, 47)])
    t = _designed(t, 202403, at_close, {time(15, 30): BASE + 9, time(15, 45): BASE + 2})
    t = _without(t, 202403, at_close, quiet[:-1])
    t = _designed(t, 202403, after_close, {time(15, 30): BASE + 9})
    t = _without(t, 202403, after_close, quiet)
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    cme = write_lean_futures(
        t, ROOT, LEAN_FUTURES["NQ"], tmp_path / "data", margin=(20_000, 18_000)
    )
    params = {
        "start": start.isoformat(), "end": end.isoformat(), "cash": "1000000",
        "range_minutes": "30", "slippage_ticks": "1", "commission": "2.25", "lean_future": "NQ",
        "contracts": contracts_parameter(t, ROOT, schedule, start, end), "skip": "",
    }  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    ref, _ = simulate(t, ROOT, schedule, start=start, end=end, slippage_ticks=1,
                      commission=Decimal("2.25"))  # fmt: skip
    got = [(pd.Timestamp(f.time_utc), f.quantity, f.price) for f in out.fills]
    want = [(r.time_utc, Decimal(r.quantity), r.price) for r in ref]
    assert [(w[0].tz_convert(NY).strftime("%d %H:%M"), int(w[1])) for w in want] == [
        ("27 10:09", 1), ("27 15:48", -1), ("28 15:45", 1), ("28 15:46", -1)
    ]  # fmt: skip
    assert got == want
