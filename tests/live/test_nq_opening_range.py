"""The live NQ opening-range version (decision 0052, A4 step 2, piece 4).

Why it matters: paper and live trading run this version, not LEAN. Reconciliation
(gate 11) compares paper fills with a LEAN rerun, so if the two versions decide
differently, every deployment fails reconciliation, or worse, trades a strategy that
was never tested. So it must make the same trades as ``engine/futures_reference.py``,
which LEAN matches fill for fill (``tests/engine/test_futures_reference.py``).

The replay below feeds the strategy one bar at a time, as the runner will, and fills
its orders the way the backtest models a broker: at the open of the contract's next
traded bar, plus slippage (decision 0054). The clock passes each minute before the bar
ending at the next one is handed over, as in LEAN's time steps.
"""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.futures_reference import early_closes, simulate
from live.bars import MinuteBar
from live.broker import Contract
from live.nq_opening_range import CloseOut, OpeningRange, Order
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

NY = ZoneInfo("America/New_York")
ROOT = "SYN_NQ"
TICK = Decimal("0.25")
MINUTE = timedelta(minutes=1)
START, END = date(2024, 2, 13), date(2024, 3, 21)
Fill = tuple[pd.Timestamp, int, int, Decimal]


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 22)).tables


def _strategy(tables: FuturesTables, minutes: int = 30) -> OpeningRange:
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    held = {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)}
    held = {d: m for d, m in held.items() if START <= d <= END}
    return OpeningRange(ROOT, held, set(early_closes(tables, "CMES")), minutes)


def replay(tables: FuturesTables, strategy: OpeningRange, slippage_ticks: int) -> list[Fill]:
    """The strategy fed every bar in time order, its orders filled as in the backtest."""
    slip = TICK * slippage_ticks
    waiting: list[tuple[Contract, int, datetime]] = []  # orders and when they were sent
    position: dict[Contract, int] = {}
    fills: list[Fill] = []
    bars = tables.bars[tables.bars["root"] == ROOT].sort_values(["time", "month"])
    columns = [bars[c].tolist() for c in ("time", "month", "open", "high", "low", "close")]
    for at, month, o, h, lo, c, v in zip(*columns, bars["volume"].tolist(), strict=True):
        bar = MinuteBar(ROOT, int(month), at.to_pydatetime(), int(o), int(h), int(lo), int(c),
                        int(v), 12)  # fmt: skip
        end = bar.time + MINUTE
        close = strategy.on_time(end - MINUTE)
        if isinstance(close, CloseOut):
            waiting = [w for w in waiting if w[0] != close.contract]
            if position.get(close.contract, 0):
                waiting.append((close.contract, -position[close.contract], end - MINUTE))
        contract = Contract(ROOT, bar.month)
        for w in [w for w in waiting if w[0] == contract and w[2] < end]:
            waiting.remove(w)
            side = 1 if w[1] > 0 else -1
            price = bar.open * TICK + side * slip
            fills.append((pd.Timestamp(end), bar.month, w[1], price))
            position[contract] = position.get(contract, 0) + w[1]
        order = strategy.on_bar(bar)
        if order is not None:
            waiting.append((order.contract, order.quantity, end))
    assert all(p == 0 for p in position.values())
    return fills


def reference(tables: FuturesTables, slippage_ticks: int, minutes: int = 30) -> list[Fill]:
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    fills, _ = simulate(tables, ROOT, schedule, start=START, end=END,
                        slippage_ticks=slippage_ticks, commission=Decimal(0),
                        range_minutes=minutes)  # fmt: skip
    return [(f.time_utc, f.month, f.quantity, f.price) for f in fills]


@pytest.mark.parametrize(("minutes", "slippage"), [(30, 1), (15, 0), (45, 2)])
def test_makes_the_same_trades_as_the_reference(
    tables: FuturesTables, minutes: int, slippage: int
) -> None:
    # Five weeks of synthetic NQ across the March roll and Presidents' Day.
    expected = reference(tables, slippage, minutes)
    assert len(expected) >= 40
    assert {f[1] for f in expected} == {202403, 202406}
    assert replay(tables, _strategy(tables, minutes), slippage) == expected


@pytest.mark.parametrize("seed", [2, 3, 4])
def test_makes_the_same_trades_when_minutes_go_without_trades(
    tables: FuturesTables, seed: int
) -> None:
    # A quarter of all bars removed at random: ranges, signals and fills move to the
    # bars that did trade, and some entries meet the 15:45 close unfilled.
    rng = np.random.default_rng(seed)
    thin = replace(tables, bars=tables.bars[rng.random(len(tables.bars)) > 0.25])
    expected = reference(thin, 1)
    assert len(expected) >= 40
    assert replay(thin, _strategy(thin), 1) == expected


def _at_1530(tables: FuturesTables, quiet_until: time) -> FuturesTables:
    """27 Feb made flat, with a breakout on the bar ending 15:30 and no March trades
    from then until ``quiet_until``."""
    b = tables.bars.copy()
    end = (b["time"] + MINUTE).dt.tz_convert(NY)
    day = (b["month"] == 202403) & (end.dt.date == DAY)
    flat = day & (end.dt.time > time(9, 30)) & (end.dt.time <= time(16, 0))
    b.loc[flat, ["open", "high", "low", "close"]] = 68_000
    b.loc[day & (end.dt.time == time(15, 30)), ["open", "high", "low", "close"]] = 68_009
    quiet = day & (end.dt.time > time(15, 30)) & (end.dt.time < quiet_until)
    b.loc[day & (end.dt.time == quiet_until), "open"] = 68_002
    return replace(tables, bars=b[~quiet])


def test_an_entry_still_waiting_at_1545_is_cancelled_as_in_the_reference(
    tables: FuturesTables,
) -> None:
    on_day = [time(15, 45), time(15, 46)]
    for quiet_until, expected in [(time(15, 46), []), (time(15, 45), on_day)]:
        t = _at_1530(tables, quiet_until)
        fills = replay(t, _strategy(t), 0)
        assert fills == reference(t, 0)
        day = [f[0].tz_convert(NY).time() for f in fills if f[0].tz_convert(NY).date() == DAY]
        assert day == expected


DAY = date(2024, 2, 27)


def _bar(month: int, ends: str, close: int, *, high: int | None = None) -> MinuteBar:
    """A bar of ``month`` ending at ``ends`` New York on 27 Feb 2024."""
    end = datetime.combine(date(2024, 2, 27), time.fromisoformat(ends), NY)
    h = close if high is None else high
    return MinuteBar(ROOT, month, (end - MINUTE).astimezone(UTC), close, h, close, close, 1, 12)


def _one_day(**kw: object) -> OpeningRange:
    return OpeningRange(ROOT, {DAY: 202403}, set(), **kw)  # type: ignore[arg-type]


def test_breakouts_up_and_down_and_only_one_entry() -> None:
    s = _one_day()
    assert s.on_bar(_bar(202403, "09:31", 100)) is None
    assert s.on_bar(_bar(202403, "10:00", 90)) is None  # the range is [90, 100]
    assert s.on_bar(_bar(202403, "10:01", 100)) is None  # equal to the high: no break
    assert s.on_bar(_bar(202403, "10:02", 89)) == Order(Contract(ROOT, 202403), -1)
    assert s.on_bar(_bar(202403, "10:03", 120)) is None  # one entry a session
    up = _one_day()
    up.on_bar(_bar(202403, "09:45", 100))
    assert up.on_bar(_bar(202403, "15:30", 101)) == Order(Contract(ROOT, 202403), 1)
    late = _one_day()
    late.on_bar(_bar(202403, "09:45", 100))
    assert late.on_bar(_bar(202403, "15:31", 101)) is None


def test_the_range_uses_highs_and_lows_not_closes() -> None:
    s = _one_day()
    s.on_bar(_bar(202403, "09:45", 100, high=110))
    assert s.on_bar(_bar(202403, "10:10", 105)) is None  # above the close, not the high
    assert s.on_bar(_bar(202403, "10:11", 111)) == Order(Contract(ROOT, 202403), 1)


def test_no_range_no_entry_and_bars_of_other_contracts_are_ignored() -> None:
    s = _one_day()
    s.on_bar(_bar(202406, "09:45", 100))  # June is not held that day
    assert s.on_bar(_bar(202403, "10:05", 200)) is None
    assert s.on_bar(_bar(202406, "10:06", 300)) is None


def test_sessions_skipped_or_without_a_contract_are_not_traded() -> None:
    for s in (OpeningRange(ROOT, {DAY: 202403}, {DAY}), OpeningRange(ROOT, {}, set())):
        s.on_bar(_bar(202403, "09:45", 100))
        assert s.on_bar(_bar(202403, "10:05", 200)) is None
        assert s.on_time(datetime.combine(DAY, time(15, 45), NY)) is None


def test_the_close_comes_once_from_1545_new_york() -> None:
    s = _one_day()
    assert s.on_time(datetime.combine(DAY, time(15, 44, 59), NY)) is None
    # 20:45 UTC is 15:45 in New York in winter.
    assert s.on_time(datetime(2024, 2, 27, 20, 45, tzinfo=UTC)) == CloseOut(Contract(ROOT, 202403))
    assert s.on_time(datetime(2024, 2, 27, 20, 46, tzinfo=UTC)) is None
    summer = OpeningRange(ROOT, {date(2024, 6, 4): 202406}, set())
    assert summer.on_time(datetime(2024, 6, 4, 19, 44, tzinfo=UTC)) is None
    assert summer.on_time(datetime(2024, 6, 4, 19, 45, tzinfo=UTC)) is not None


def test_a_bar_handed_over_after_the_close_triggers_nothing() -> None:
    # A late feed: the bar ending 15:30 arrives after the clock passed 15:45.
    s = _one_day()
    s.on_bar(_bar(202403, "09:45", 100))
    s.on_time(datetime.combine(DAY, time(15, 45), NY))
    assert s.on_bar(_bar(202403, "15:30", 200)) is None


def test_a_new_session_starts_a_new_range() -> None:
    nxt = date(2024, 2, 28)
    s = OpeningRange(ROOT, {DAY: 202403, nxt: 202403}, set())
    s.on_bar(_bar(202403, "09:45", 100))
    s.on_bar(_bar(202403, "10:05", 101))  # entered on the 27th
    tomorrow = datetime.combine(nxt, time(9, 45), NY).astimezone(UTC) - MINUTE
    s.on_bar(MinuteBar(ROOT, 202403, tomorrow, 50, 50, 50, 50, 1, 12))
    order = s.on_bar(MinuteBar(ROOT, 202403, tomorrow + 20 * MINUTE, 51, 51, 51, 51, 1, 12))
    assert order == Order(Contract(ROOT, 202403), 1)  # above 50, though below 100


def test_bars_out_of_order_and_naive_times_are_refused() -> None:
    s = _one_day()
    s.on_bar(_bar(202403, "09:45", 100))
    with pytest.raises(ValueError, match="out of order or repeated"):
        s.on_bar(_bar(202403, "09:45", 100))
    with pytest.raises(ValueError, match="time zone"):
        s.on_time(datetime(2024, 2, 27, 15, 45))
    with pytest.raises(ValueError, match="before 15:30"):
        OpeningRange(ROOT, {}, set(), 0)
