"""Which contract a live deployment trades in each session, and which sessions it skips,
from the exchange's calendar alone (decision 0052).

A backtest reads its roll schedule from a snapshot (``pipeline/marketdata/rolls.py``).
A live deployment has no snapshot of days still to come, so this builds the two tables
the rule ``SessionsBeforeLastTrade`` reads, sessions and contracts, from the CME
calendar in ``exchange_calendars`` and the root's listing pattern, and asks
``roll_schedule`` itself. The rule uses no market data, so the answer is the one the
backtest gives for the same days (tested against the owner's NQ snapshot).

Early closes are skipped, as in the backtest (``engine/futures_reference.py``).
"""

from dataclasses import dataclass
from datetime import date, timedelta

import exchange_calendars
import pandas as pd

from engine.futures_reference import early_closes
from pipeline.marketdata.futures import FuturesTables, empty_table
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule


@dataclass(frozen=True)
class Listing:
    """A root's exchange details and the contracts it lists."""

    calendar: str
    tick_size: str
    multiplier: str
    months: tuple[int, ...]  # calendar months that list a contract


# NQ: quarterly, last trade on the third Friday of the contract month (every NQ
# contract in the owner's Databento data, 2010 to 2028, agrees). MNQ lists the same
# months with the same last trading day, at $2 a point (CME's contract specifications;
# decision 0070).
LISTINGS = {
    "NQ": Listing("CMES", "0.25", "20", (3, 6, 9, 12)),
    "MNQ": Listing("CMES", "0.25", "2", (3, 6, 9, 12)),
}
_LOOKAHEAD = timedelta(days=200)  # past the next two expiries, whatever the rule
_MARGIN = timedelta(days=7)  # the calendar must open before ``start``, a weekend or not


@dataclass(frozen=True)
class Schedule:
    held: dict[date, int]  # session date -> contract month, e.g. 202603
    skip: set[date]  # sessions not traded: early closes


def third_friday(year: int, month: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(4 - first.weekday()) % 7 + 14)


def live_schedule(root: str, start: date, end: date, rule: SessionsBeforeLastTrade) -> Schedule:
    """The schedule for every session from ``start`` to ``end``."""
    tables = calendar_tables(root, start, end)
    schedule = roll_schedule(tables, root, rule)
    held = {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)}
    return Schedule(held, set(early_closes(tables, LISTINGS[root].calendar)))


def calendar_tables(root: str, start: date, end: date) -> FuturesTables:
    """A futures snapshot without bars: ``root``'s sessions from ``start`` to ``end`` and
    the contracts listed through them, from the calendar alone."""
    if root not in LISTINGS:
        raise ValueError(f"no listing known for {root}")
    if end < start:
        raise ValueError("the schedule ends before it starts")
    listing = LISTINGS[root]
    cal = exchange_calendars.get_calendar(
        listing.calendar, start=(start - _MARGIN).isoformat(), end=(end + _LOOKAHEAD).isoformat()
    )
    labels = cal.sessions_in_range(start.isoformat(), end.isoformat())
    if len(labels) == 0:
        raise ValueError(f"no {listing.calendar} session from {start} to {end}")
    sessions = pd.DataFrame({
        "calendar": pd.Series([listing.calendar] * len(labels), dtype="str"),
        "date": pd.Series(pd.DatetimeIndex(labels).as_unit("ns")),
        "open": pd.Series(pd.DatetimeIndex([cal.session_open(s) for s in labels]).as_unit("ns")),
        "close": pd.Series(pd.DatetimeIndex([cal.session_close(s) for s in labels]).as_unit("ns")),
    })  # fmt: skip
    months = [
        (y, m)
        for y in range(start.year, (end + _LOOKAHEAD).year + 1)
        for m in listing.months
        if start <= third_friday(y, m) <= end + _LOOKAHEAD
    ]
    contracts = pd.DataFrame({
        "root": pd.Series([root] * len(months), dtype="str"),
        "month": pd.Series([y * 100 + m for y, m in months], dtype="int64"),
        "first_trade": pd.Series([pd.Timestamp(start)] * len(months), dtype="datetime64[ns]"),
        "last_trade": pd.Series([pd.Timestamp(third_friday(y, m)) for y, m in months],
                                dtype="datetime64[ns]"),
    })  # fmt: skip
    roots = pd.DataFrame({
        "root": pd.Series([root], dtype="str"),
        "calendar": pd.Series([listing.calendar], dtype="str"),
        "tick_size": pd.Series([listing.tick_size], dtype="str"),
        "multiplier": pd.Series([listing.multiplier], dtype="str"),
        "currency": pd.Series(["USD"], dtype="str"),
    })  # fmt: skip
    return FuturesTables(roots, sessions, contracts, empty_table("bars"))
