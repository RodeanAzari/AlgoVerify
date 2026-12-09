"""Independent simulation of ``engine/algorithms/nq_opening_range`` (A1 exit test).

It reads the futures snapshot and the roll schedule directly and shares no code with
the LEAN algorithm, so agreement fill for fill shows LEAN traded the contracts, prices,
times and costs we meant (the stock equivalent is ``engine/reference.py``).

Rules, as in the algorithm's header: per regular session not skipped, on the scheduled
contract, the opening range is the high and low of the bars ending 09:31 to 09:30 plus
``range_minutes`` (10:00 at the textbook 30) New York; the first bar ending after the
range and up to 15:30 whose close breaks the range sends a market order for one
contract; the position is closed by a market order at 15:45. A market order fills at the
open of the contract's next bar that traded, the first ending after the bar it was
placed on (after 15:45 for the close), plus or minus the slippage, and is timed at that
bar's end (decision 0054). An entry whose bar would end after 15:45 is cancelled by the
close and never fills; one ending at 15:45 fills, then the close. Each contract traded
pays the commission.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pandas as pd

from pipeline.marketdata.futures import FuturesTables

NY = ZoneInfo("America/New_York")
RANGE_START, LAST_ENTRY, EXIT = time(9, 30), time(15, 30), time(15, 45)
REGULAR_CLOSE = time(17, 0)


@dataclass(frozen=True)
class RefFill:
    time_utc: pd.Timestamp
    month: int
    quantity: int
    price: Decimal


def early_closes(tables: FuturesTables, calendar: str) -> list[date]:
    """Sessions that close before 17:00 New York; the strategy does not trade them."""
    s = tables.sessions[tables.sessions["calendar"] == calendar]
    local = s["close"].dt.tz_convert(NY)
    return [d.date() for d, t in zip(s["date"], local, strict=True) if t.time() != REGULAR_CLOSE]


def simulate(
    tables: FuturesTables,
    root: str,
    schedule: pd.DataFrame,
    *,
    start: date,
    end: date,
    slippage_ticks: int,
    commission: Decimal,
    range_minutes: int = 30,
) -> tuple[list[RefFill], Decimal]:
    """Fills and total commission of the opening-range breakout from ``start`` to ``end``."""
    range_end = (datetime.combine(date.min, RANGE_START) + timedelta(minutes=range_minutes)).time()
    roots = tables.roots.set_index("root")
    tick = Decimal(str(roots.loc[root, "tick_size"]))
    slip = tick * slippage_ticks
    skip = set(early_closes(tables, str(roots.loc[root, "calendar"])))
    held = dict(zip((d.date() for d in schedule["date"]), schedule["month"], strict=True))
    bars = tables.bars[tables.bars["root"] == root]
    end_local = (bars["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)
    bars = bars.assign(end=end_local, day=end_local.dt.date, at=end_local.dt.time)

    fills: list[RefFill] = []
    for day, month in held.items():
        if not start <= day <= end or day in skip:
            continue
        b = bars[(bars["month"] == month) & (bars["day"] == day)]
        opening = b[(b["at"] > RANGE_START) & (b["at"] <= range_end)]
        if opening.empty:
            continue
        high, low = int(opening["high"].max()), int(opening["low"].min())
        later = b[(b["at"] > range_end) & (b["at"] <= LAST_ENTRY)]
        trigger = later[(later["close"] > high) | (later["close"] < low)]
        if trigger.empty:
            continue
        signal = trigger.iloc[0]
        side = 1 if signal["close"] > high else -1
        entry = _next_bar(b, signal["at"])
        if entry["at"] > EXIT:
            continue  # cancelled by the close at 15:45
        fills.append(_fill(entry, int(month), side, tick, slip))
        fills.append(_fill(_next_bar(b, EXIT), int(month), -side, tick, slip))
    return fills, commission * len(fills)


def _next_bar(day_bars: pd.DataFrame, after: time) -> pd.Series:
    later = day_bars[day_bars["at"] > after]
    if later.empty:
        raise ValueError("no bar after an order on its day: the fill cannot be priced")
    return later.iloc[0]


def _fill(bar: pd.Series, month: int, quantity: int, tick: Decimal, slip: Decimal) -> RefFill:
    price = Decimal(int(bar["open"])) * tick + quantity * slip
    return RefFill(bar["end"].tz_convert("UTC"), month, quantity, price)
