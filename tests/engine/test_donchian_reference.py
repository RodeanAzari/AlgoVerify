"""Donchian trend following (decision 0076): by hand, in the reference and in LEAN.

Why it matters: the rule decides when a strategy is in the market for days or weeks, so a
wrong comparison (>= for >), a channel that includes today's close, a position not
carried across a roll, or a fill priced off the wrong bar changes every result. Expected
fills below are worked out from the rules alone on days where every bar of a contract
has the same price, so a close and the next bar's open are both that day's price. The
LEAN test needs Docker and is marked ``lean``.
"""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.donchian_reference import simulate, target
from engine.lean_futures import LEAN_FUTURES, contracts_parameter, write_lean_futures
from engine.runner import (
    CLOSED_DATES,
    FUTURES_CME_MOUNT,
    MISSING_SESSIONS,
    futures_session_closes,
    run_backtest,
)
from pipeline.futures_trial import closed_dates
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

ROOT = "SYN_NQ"
ALGORITHM = Path(__file__).resolve().parents[2] / "engine/algorithms/donchian_trend"
TICK = Decimal("0.25")
MARCH, JUNE = 202403, 202406


@pytest.mark.parametrize(
    ("position", "closes", "wanted"),
    [
        (0, [100, 100, 100, 101], 1),  # above the 3 before: buy
        (0, [100, 100, 100, 100], 0),  # equal to the high is not a breakout
        (0, [100, 100, 100, 99], -1),  # below the 3 before: sell
        (0, [100, 100, 101], 0),  # only 2 closes before it: no entry
        (1, [100, 104, 105, 103], 0),  # under the low of the 2 before (104): exit
        (1, [100, 104, 105, 104], 1),  # equal to that low: hold
        (1, [104, 105, 103, 102], -1),  # under the low of the 3 before: reverse
        (1, [103], 1),  # too few closes to exit: hold
        (-1, [101, 97, 96, 98], 0),  # over the high of the 2 before (97): cover
        (-1, [96, 97, 98, 99], 1),  # over the high of the 3 before: reverse
        (-1, [101, 97, 96, 96], -1),  # neither: hold
        (0, [], 0),
        (1, [], 1),
    ],
)
def test_the_donchian_rule(position: int, closes: list[int], wanted: int) -> None:
    assert target(position, closes, entry_days=3, exit_days=2) == wanted


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 22)).tables


def _sessions(tables: FuturesTables) -> pd.DataFrame:
    return tables.sessions.sort_values("open").reset_index(drop=True)


def _designed(tables: FuturesTables, prices: list[int]) -> FuturesTables:
    """Every bar of March on session ``i`` priced ``prices[i]``, June 40 ticks higher; the
    sessions after the list keep its last price."""
    s = _sessions(tables)
    b = tables.bars.copy()
    end = b["time"] + pd.Timedelta(minutes=1)
    i = np.searchsorted(s["open"].to_numpy(), end.to_numpy(), "left") - 1
    p = np.array(prices + [prices[-1]] * (len(s) - len(prices)))[i]
    for month, offset in ((MARCH, 0), (JUNE, 40)):
        rows = (b["month"] == month).to_numpy()
        for col in ("open", "high", "low", "close"):
            b.loc[rows, col] = p[rows] + offset
    return replace(tables, bars=b)


def _run(tables: FuturesTables, start: int, end: int, n: int = 3, m: int = 2,
         slippage: int = 1) -> list[tuple[int, int, int, Decimal, int]]:  # fmt: skip
    """(session index, month, quantity, price, minutes after the session's open) of
    each fill."""
    s = _sessions(tables)
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    fills, fees = simulate(tables, ROOT, schedule, start=s["date"][start].date(),
                           end=s["date"][end].date(), entry_days=n, exit_days=m,
                           warmup_days=30, slippage_ticks=slippage,
                           commission=Decimal("2"))  # fmt: skip
    assert fees == Decimal(2) * sum(abs(f.quantity) for f in fills)
    out = []
    for f in fills:
        k = int(s["open"].searchsorted(f.time_utc)) - 1
        assert f.time_utc <= s["close"][k]
        minutes = int((f.time_utc - s["open"][k]) / pd.Timedelta(minutes=1))
        out.append((k, f.month, f.quantity, f.price, minutes))
    return out


# Hand-worked days: closes by session, the window's last session, and the fills as
# (session, quantity, price in ticks) with 3/2-day channels and 1 tick slippage. Session
# 4 is the start, observed only.
HAND_WORKED = [
    # 6: 104 broke the 3-day high (100): buy at 105 + 1. Session 5's 100 only equals it.
    # 8: 103 under the 2-day low (104): sell at 101 - 1. 9: 101 under the 3-day low
    # (103): sell short at 97 - 1. 12: 99 over the 2-day high (97): cover at 100 + 1.
    ([100] * 5 + [104, 105, 103, 101, 97, 96, 99, 100], 12,
     [(6, 1, 106), (8, -1, 100), (9, -1, 96), (12, 1, 101)]),
    # Ties: 8 and 9, the close equals the 2-day low (hold); 10, 103 under the 3-day low
    # (104) reverses to short at 100 - 1; 14, 99 equals the 2-day high (hold); 15, 101
    # over the 3-day high (99) reverses to long at 101 + 1.
    ([100] * 5 + [104, 105, 104, 104, 103, 100, 99, 99, 99, 101, 101], 15,
     [(6, 1, 106), (10, -2, 99), (15, 2, 102)]),
]  # fmt: skip


@pytest.mark.parametrize(("prices", "last", "fills"), HAND_WORKED)
def test_the_reference_makes_the_hand_worked_fills(
    tables: FuturesTables, prices: list[int], last: int, fills: list[tuple[int, int, int]]
) -> None:
    t = _designed(tables, prices)
    assert _run(t, 4, last) == [(k, MARCH, q, p * TICK, 2) for k, q, p in fills]


def test_entries_exits_and_reversals_fill_at_the_next_session_s_second_bar(
    tables: FuturesTables,
) -> None:
    # Closes by session: 100 to session 4, then 104, 105, 103, 101, 97, 96, 99, 100.
    # Session 4 is the start, observed only. With 3/2-day channels and 1 tick slippage:
    #   6: 104 broke the 3-day high (100): buy at session 6's price 105 + 1 tick;
    #   8: 103 under the 2-day low (104): sell at 101 - 1;
    #   9: 101 under the 3-day low (103): sell short at 97 - 1;
    #  12: 99 over the 2-day high (97): buy to cover at 100 + 1.
    prices = [100] * 5 + [104, 105, 103, 101, 97, 96, 99, 100]
    t = _designed(tables, prices)
    # Every fill is the session's second bar: the order goes in at the first.
    assert _run(t, 4, 12) == [
        (6, MARCH, 1, 106 * TICK, 2),
        (8, MARCH, -1, 100 * TICK, 2),
        (9, MARCH, -1, 96 * TICK, 2),
        (12, MARCH, 1, 101 * TICK, 2),
    ]
    # Without slippage the prices are the session's own.
    assert [f[3] for f in _run(t, 4, 12, slippage=0)] == [105 * TICK, 101 * TICK,
                                                         97 * TICK, 100 * TICK]  # fmt: skip


def test_a_position_moves_to_the_new_contract_at_the_roll(tables: FuturesTables) -> None:
    # A rising market: long from session 6 and never out. On the first session June is
    # held (8 sessions before March's last trade), March is sold and June bought at the
    # same bar, June 40 ticks higher; then June's own closes (also rising) keep it long.
    s = _sessions(tables)
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    first_june = next(i for i, d in enumerate(s["date"])
                      if schedule.set_index("date").loc[d, "month"] == JUNE)  # fmt: skip
    prices = [100] * 5 + [100 + 2 * k for k in range(1, len(s) - 4)]
    t = _designed(tables, prices)
    # The orders go in at June's first bar of the session; each fills at its own
    # contract's next traded bar (the expiring March does not trade every minute).
    b = t.bars[t.bars["time"] >= s["open"][first_june]]
    june_first = b[b["month"] == JUNE]["time"].iloc[0] + pd.Timedelta(minutes=1)

    def next_bar(month: int) -> int:
        later = b[(b["month"] == month) & (b["time"] + pd.Timedelta(minutes=1) > june_first)]
        return int((later["time"].iloc[0] + pd.Timedelta(minutes=1) - s["open"][first_june])
                   / pd.Timedelta(minutes=1))  # fmt: skip

    assert _run(t, 4, first_june + 3) == [
        (6, MARCH, 1, (prices[6] + 1) * TICK, 2),
        (first_june, MARCH, -1, (prices[first_june] - 1) * TICK, next_bar(MARCH)),
        (first_june, JUNE, 1, (prices[first_june] + 40 + 1) * TICK, next_bar(JUNE)),
    ]


def test_closes_count_from_the_first_warmup_day(tables: FuturesTables) -> None:
    # Closes 100, 100, 101 on sessions 0 to 2; start at session 2, decision on session 3
    # with 2-day channels. It needs 3 closes: with warmup_days reaching session 0, 101
    # breaks the 2-day high and buys; one day shorter, session 0 is out and nothing trades.
    s = _sessions(tables)
    t = _designed(tables, [100, 100, 101, 101])
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    start = s["date"][2].date()

    def fills(warmup: int) -> list[int]:
        f, _ = simulate(t, ROOT, schedule, start=start, end=s["date"][3].date(),
                        entry_days=2, exit_days=1, warmup_days=warmup, slippage_ticks=0,
                        commission=Decimal(0))  # fmt: skip
        return [x.quantity for x in f]

    gap = (start - s["date"][0].date()).days
    assert fills(gap) == [1]
    assert fills(gap - 1) == []


@pytest.mark.lean
def test_lean_agrees_with_the_reference_fill_for_fill(
    tables: FuturesTables, tmp_path: Path
) -> None:
    s = _sessions(tables)
    # Across the March roll; the 6-day warm-up stays inside the data (from 11 February).
    start, end = s["date"][6].date(), s["date"][len(s) - 2].date()
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    cme = write_lean_futures(tables, ROOT, LEAN_FUTURES["NQ"], tmp_path / "data",
                             margin=(20_000, 18_000))  # fmt: skip
    params = {
        "start": start.isoformat(), "end": end.isoformat(), "cash": "1000000",
        "entry_days": "3", "exit_days": "2", "warmup_days": "6", "slippage_ticks": "1",
        "commission": "2.25", "lean_future": "NQ", MISSING_SESSIONS: "",
        CLOSED_DATES: ",".join(d.isoformat() for d in closed_dates(
            tables, ROOT, start - timedelta(days=6), end)),
        "contracts": contracts_parameter(tables, ROOT, schedule, start, end),
    }  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    ref, fees = simulate(tables, ROOT, schedule, start=start, end=end, entry_days=3,
                         exit_days=2, warmup_days=6, slippage_ticks=1,
                         commission=Decimal("2.25"))  # fmt: skip
    expiry = {MARCH: "NQ15H24", JUNE: "NQ21M24"}
    got = [(pd.Timestamp(f.time_utc), f.symbol, f.quantity, f.price) for f in out.fills]
    want = [(r.time_utc, expiry[r.month], Decimal(r.quantity), r.price) for r in ref]
    assert len(want) >= 5  # what this data gives; the roll and the equity checks matter
    assert {w[1] for w in want} == {"NQ15H24", "NQ21M24"}  # trades both sides of the roll
    assert got == want
    # Session-close equity: the trial's series takes LEAN's last equity sample at or
    # before the end session's close. LEAN values it as cash, plus every fill's cash
    # flow, plus any open position at its contract's last close by the sample's time,
    # less the commissions paid and the commission it would pay to close that position.
    window = s[(s["date"].dt.date >= start) & (s["date"].dt.date <= end)]
    sessions = [(d.date(), c) for d, c in zip(window["date"], window["close"], strict=True)]
    close = window["close"].iloc[-1]
    sampled = max(ts for ts, _ in out.equity if ts <= int(close.timestamp()))
    at = pd.Timestamp(sampled, unit="s", tz="UTC")
    held: dict[int, int] = {}
    for r in ref:
        held[r.month] = held.get(r.month, 0) + r.quantity
    bars = tables.bars
    marks = Decimal(0)
    for month, q in held.items():
        b = bars[(bars["month"] == month) & (bars["time"] + pd.Timedelta(minutes=1) <= at)]
        marks += q * Decimal(int(b.iloc[-1]["close"])) * TICK * 20
    to_close = Decimal("2.25") * sum(abs(q) for q in held.values())
    assert to_close > 0  # the window ends holding a position: the valuation is tested
    cash = sum((-r.quantity * r.price * 20 for r in ref), Decimal(0))
    closes = futures_session_closes(out, sessions).equity
    assert closes[-1] == (int(close.timestamp()), 1_000_000 + cash + marks - fees - to_close)


def test_the_algorithm_s_trade_date_rule_is_cme_s() -> None:
    # The algorithm's own rule, read from its source: CME sessions end at 17:00 New York
    # and the next opens at 18:00, so a bar ending after 17:00 is the next trade date.
    namespace: dict[str, object] = {}
    source = (ALGORITHM / "main.py").read_text()
    start = source.index("SESSION_END = ")
    body = source[source.index("def trade_date") : source.index("class NextOpenFill")]
    exec("from datetime import date, datetime, time, timedelta\n"  # noqa: S102
         + source[start:source.index("\n", start)] + "\n" + body, namespace)  # fmt: skip
    trade_date = namespace["trade_date"]
    assert callable(trade_date)
    friday = date(2024, 3, 1)
    assert trade_date(datetime(2024, 3, 1, 17, 0)) == friday  # the session's last bar
    assert trade_date(datetime(2024, 3, 1, 0, 0)) == friday  # midnight is mid-session
    assert trade_date(datetime(2024, 3, 3, 18, 1)) == date(2024, 3, 4)  # Sunday evening
    assert trade_date(datetime(2024, 3, 4, 17, 1)) == date(2024, 3, 5)
    assert trade_date(datetime(2024, 3, 4, 23, 59)) == date(2024, 3, 5)
    assert trade_date(datetime(2024, 3, 1, 0, 0) + timedelta(hours=9, minutes=31)) == friday


@pytest.mark.lean
@pytest.mark.parametrize(("prices", "last", "fills"), HAND_WORKED)
def test_lean_trades_the_hand_worked_days(
    tables: FuturesTables, tmp_path: Path, prices: list[int], last: int,
    fills: list[tuple[int, int, int]],
) -> None:  # fmt: skip
    # LEAN must make exactly the hand-worked fills, ties included.
    t = _designed(tables, prices)
    s = _sessions(t)
    start, end = s["date"][4].date(), s["date"][last].date()
    warmup = (start - s["date"][0].date()).days
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    cme = write_lean_futures(t, ROOT, LEAN_FUTURES["NQ"], tmp_path / "data",
                             margin=(20_000, 18_000))  # fmt: skip
    params = {
        "start": start.isoformat(), "end": end.isoformat(), "cash": "1000000",
        "entry_days": "3", "exit_days": "2", "warmup_days": str(warmup),
        "slippage_ticks": "1", "commission": "2.25", "lean_future": "NQ",
        MISSING_SESSIONS: "",
        CLOSED_DATES: ",".join(d.isoformat() for d in closed_dates(
            t, ROOT, start - timedelta(days=warmup), end)),
        "contracts": contracts_parameter(t, ROOT, schedule, start, end),
    }  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    got = [(pd.Timestamp(f.time_utc), int(f.quantity), f.price) for f in out.fills]
    two = pd.Timedelta(minutes=2)
    assert got == [(s["open"][k] + two, q, p * TICK) for k, q, p in fills]


def test_closed_dates_are_the_days_with_no_session_on_them_or_the_next() -> None:
    # CME's 2024 calendar: Good Friday (29 March) has no session and neither has the
    # Saturday after, so no data file can exist for it. Thursday 28 March is a session;
    # Sunday 31 March holds Monday's evening open; Saturdays are never asked for.
    t = generate(np.random.default_rng(1), date(2024, 3, 18), date(2024, 4, 12)).tables
    assert closed_dates(t, ROOT, date(2024, 3, 25), date(2024, 4, 5)) == [date(2024, 3, 29)]
    # The day before the first is included: a history request starts the evening before.
    assert closed_dates(t, ROOT, date(2024, 3, 30), date(2024, 4, 5)) == [date(2024, 3, 29)]
    assert closed_dates(t, ROOT, date(2024, 3, 31), date(2024, 4, 5)) == []
