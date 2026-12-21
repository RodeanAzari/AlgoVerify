"""Independent simulation of ``engine/algorithms/donchian_trend`` (decision 0076).

It reads the futures snapshot and the roll schedule directly and shares no code with the
LEAN algorithm, so agreement fill for fill shows LEAN traded the contracts, prices, times
and costs we meant. Trade dates come from the snapshot's session table here; the
algorithm derives them from the time of day (17:00 New York), and decision 0076 records
that the two agree on every bar of the development data.

Rules, as in the algorithm's header: closes count from trade dates on or after ``start``
less ``warmup_days`` calendar days; a contract's close on a trade date is its last
bar's close. On each session after ``start`` up to ``end``, at the first bar of the
contract the schedule holds, an open position on another contract is moved to this one
and the Donchian rule sets the position from this contract's closes on earlier dates.
Each order fills at the open of its contract's next bar, plus or minus the slippage,
timed at that bar's end; each contract traded pays the commission.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd

from pipeline.marketdata.futures import FuturesTables


@dataclass(frozen=True)
class RefFill:
    time_utc: pd.Timestamp
    month: int
    quantity: int
    price: Decimal


def target(position: int, closes: list[int], entry_days: int, exit_days: int) -> int:
    """The position after the latest close, ``closes[-1]``, given the earlier ones."""
    if not closes:
        return position
    c, prior = closes[-1], closes[:-1]
    up = len(prior) >= entry_days and c > max(prior[-entry_days:])
    down = len(prior) >= entry_days and c < min(prior[-entry_days:])
    out_long = len(prior) >= exit_days and c < min(prior[-exit_days:])
    out_short = len(prior) >= exit_days and c > max(prior[-exit_days:])
    if position == 0:
        return 1 if up else -1 if down else 0
    if position == 1:
        return -1 if down else 0 if out_long else 1
    return 1 if up else 0 if out_short else -1


def simulate(
    tables: FuturesTables,
    root: str,
    schedule: pd.DataFrame,
    *,
    start: date,
    end: date,
    entry_days: int,
    exit_days: int,
    warmup_days: int,
    slippage_ticks: int,
    commission: Decimal,
) -> tuple[list[RefFill], Decimal]:
    """Fills and total commission of the Donchian rule from ``start`` to ``end``."""
    roots = tables.roots.set_index("root")
    tick = Decimal(str(roots.loc[root, "tick_size"]))
    slip = slippage_ticks
    s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
    s = s.sort_values("open").reset_index(drop=True)
    bars = tables.bars[tables.bars["root"] == root].sort_values("time")
    ends = bars["time"] + pd.Timedelta(minutes=1)
    i = np.searchsorted(s["open"].to_numpy(), ends.to_numpy(), "left") - 1
    if (i < 0).any() or (ends.to_numpy() > s["close"].to_numpy()[i]).any():
        raise ValueError("a bar outside the calendar's sessions")
    bars = bars.assign(end=ends, day=s["date"].dt.date.to_numpy()[i])
    first_day = start - timedelta(days=warmup_days)
    bars = bars[(bars["day"] >= first_day) & (bars["day"] <= end)]
    closes: dict[int, list[tuple[date, int]]] = {}
    last = bars.groupby(["month", "day"], sort=True)["close"].last().reset_index()
    for m, d, c in zip(last["month"], last["day"], last["close"], strict=True):
        closes.setdefault(int(m), []).append((d, int(c)))
    by_contract = {int(str(m)): g for m, g in bars.groupby("month")}
    held = {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)}

    fills: list[RefFill] = []
    position, on = 0, 0
    for day in sorted(d for d in held if start < d <= end):
        month = held[day]
        today = by_contract.get(month)
        today = None if today is None else today[today["day"] == day]
        if today is None or today.empty:
            continue
        at = today["end"].iloc[0]
        orders: list[tuple[int, int]] = []
        current = position if on == month else 0
        if position != 0 and on != month:
            orders.append((on, -position))
        earlier = [c for d, c in closes.get(month, []) if d < day]
        wanted = target(current, earlier, entry_days, exit_days)
        if wanted != current:
            orders.append((month, wanted - current))
        for m, q in orders:
            fills.append(_fill(by_contract[m], at, m, q, tick, slip))
        position, on = wanted, month
    return fills, commission * sum(abs(f.quantity) for f in fills)


def _fill(bars: pd.DataFrame, after: pd.Timestamp, month: int, quantity: int,
          tick: Decimal, slip: int) -> RefFill:  # fmt: skip
    later = bars[bars["end"] > after]
    if later.empty:
        raise ValueError("no bar after an order: the fill cannot be priced")
    bar = later.iloc[0]
    side = 1 if quantity > 0 else -1
    price = (Decimal(int(bar["open"])) + side * slip) * tick
    return RefFill(bar["end"], month, quantity, price)
