"""Independent simulation of ``engine/algorithms/sma_crossover`` on a snapshot.

Phase 1's exit gate: a textbook strategy run by LEAN must match what the rules say it
should do. This module applies the same rules directly to the snapshot, without LEAN,
following the event order observed in LEAN (decision 0007). For each session ``d``:

1. Corporate actions with ex-date ``d`` (midnight): a split multiplies the holding by
   ``ratio_to / ratio_from`` and rescales the stored closes; a dividend pays
   ``holding * amount`` in cash. A delisting warning on the last trading session stops
   new orders.
2. An order placed at the previous close fills at ``d``'s open.
3. At ``d``'s close the signal is computed and an order may be placed. No order is
   placed on the backtest's end date, since it could never fill.
4. After the last session of a delisted security, any holding is sold at that close,
   dated the next calendar day (as LEAN reports it).

Cash is exact decimal arithmetic, as in LEAN. Signals use floats in the same order as
the algorithm so that ties break the same way.
"""

from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor

import pandas as pd

from pipeline.marketdata.snapshot import SnapshotTables

E4 = Decimal(10_000)


@dataclass(frozen=True)
class RefFill:
    day: date
    quantity: Decimal
    price: Decimal


@dataclass(frozen=True)
class RefResult:
    fills: list[RefFill]
    final_equity: Decimal
    closes: list[tuple[date, Decimal]]  # equity at each session's close while listed


def simulate_sma_crossover(
    tables: SnapshotTables,
    *,
    symbol: str,
    start: date,
    end: date,
    cash: int,
    fast: int,
    slow: int,
    lot: int,
) -> RefResult:
    sec = tables.securities[tables.securities["symbol"] == symbol]
    if len(sec) != 1:
        raise ValueError(f"symbol {symbol!r} not found exactly once")
    sid = str(sec["security_id"].iloc[0])
    delisted = bool(sec["delisted_on"].notna().iloc[0])

    all_prices = tables.prices[tables.prices["security_id"] == sid].sort_values("date")
    last_session = all_prices["date"].iloc[-1].date()
    p = all_prices[
        (all_prices["date"] >= pd.Timestamp(start)) & (all_prices["date"] <= pd.Timestamp(end))
    ]
    splits = {
        d.date(): Fraction(int(t), int(f))
        for d, t, f in zip(
            *(tables.splits[tables.splits["security_id"] == sid][c] for c in
              ("ex_date", "ratio_to", "ratio_from")),
            strict=True,
        )
    }  # fmt: skip
    dividends = {
        d.date(): Decimal(int(a)) / E4
        for d, a in zip(
            *(tables.dividends[tables.dividends["security_id"] == sid][c] for c in
              ("ex_date", "amount_e4")),
            strict=True,
        )
    }  # fmt: skip

    money = Decimal(cash)
    held = Decimal(0)
    closes: deque[float] = deque(maxlen=slow)
    pending: Decimal | None = None
    stopped = False
    fills: list[RefFill] = []
    session_equity: list[tuple[date, Decimal]] = []
    close_px = Decimal(0)

    for day_ts, open_e4, close_e4 in zip(p["date"], p["open_e4"], p["close_e4"], strict=True):
        day = day_ts.date()
        if day in splits:
            ratio = splits[day]
            new_held = held * ratio.numerator / ratio.denominator
            if new_held != new_held.to_integral_value():
                raise ValueError(f"fractional holding after split on {day}")
            held = new_held
            factor = float(1 / ratio)
            closes = deque((c * factor for c in closes), maxlen=slow)
        if day in dividends:
            money += held * dividends[day]
        if delisted and day == last_session:
            stopped = True

        if pending is not None:
            price = Decimal(int(open_e4)) / E4
            money -= pending * price
            held += pending
            fills.append(RefFill(day, pending, price))
            pending = None

        close_px = Decimal(int(close_e4)) / E4
        session_equity.append((day, money + held * close_px))
        if stopped:
            continue
        close = int(close_e4) / 10_000
        closes.append(close)
        if len(closes) < slow or day >= end:
            continue
        window = list(closes)
        fast_ma = sum(window[-fast:]) / fast
        slow_ma = sum(window) / slow
        if fast_ma > slow_ma and held == 0:
            quantity = floor(float(money) * 0.95 / close / lot) * lot
            if quantity > 0:
                pending = Decimal(quantity)
        elif fast_ma < slow_ma and held > 0:
            pending = -held

    if delisted and last_session < end and held != 0:
        money += held * close_px
        fills.append(RefFill(last_session + timedelta(days=1), -held, close_px))
        held = Decimal(0)
    return RefResult(fills, money + held * close_px, session_equity)
