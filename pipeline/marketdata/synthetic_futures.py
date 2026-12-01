"""Synthetic intraday futures with every contract and a known roll (phase A1).

One root, ``SYN_NQ``, shaped like CME E-mini Nasdaq-100 (NQ, the owner's first market,
decision 0023): quarterly contracts (March, June,
September, December) that stop trading at 09:30 New York on the third Friday of the
contract month (the session before, if that Friday is not a session), on the CMES
calendar (18:00 to 17:00 New York, early closes included), 0.25 tick, $20 multiplier.
It is named SYN_NQ so synthetic data is never mistaken for NQ market data.

Price model, in ticks, for every minute of every session in the window:

    underlying_m = START_TICKS + sum of steps, each step uniform in {-2, ..., 2}
    basis(c, s)  = round(CARRY_TICKS_PER_DAY * calendar days from session s to expiry)
    close(c, m)  = underlying_m + basis(c, session of m)

so every contract follows the same walk and converges to it at expiry; a calendar
spread changes only at session boundaries. Open is the previous minute's close (the
first bar opens at its close minus its step); high and low add 0 or 1 tick.

Volume follows the usual roll: the most active contract is the nearest one whose last
trading session is more than ``ROLL_SESSIONS_BEFORE_EXPIRY`` sessions away. It has a bar
every minute. Every other contract trades thinly, and each of its minutes has a bar with
probability ``THIN_BAR_PROBABILITY``, so quiet minutes are real gaps.

``SyntheticFutures.most_active`` records the true most active contract of each session,
which a volume-based roll rule must recover. All randomness comes from the generator
passed in; the same seed and numpy version give the same data.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from importlib.metadata import version
from pathlib import Path

import exchange_calendars
import numpy as np
import pandas as pd

from pipeline.ledger.canonical import JSONValue
from pipeline.marketdata.futures import FuturesTables, write_futures_snapshot

GENERATOR_VERSION = 1
ROOT = "SYN_NQ"
CALENDAR = "CMES"
TICK_SIZE = "0.25"
MULTIPLIER = "20"
QUARTER_MONTHS = (3, 6, 9, 12)
LISTED_MONTHS = 15  # a contract lists about five quarters before it expires
EXPIRY_CUTOFF = (9, 30)  # trading stops at 09:30 New York on the last trading session
START_TICKS = 68_000  # 17000.00
CARRY_TICKS_PER_DAY = 1.4  # about 32 index points a quarter
ROLL_SESSIONS_BEFORE_EXPIRY = 8
THIN_BAR_PROBABILITY = 0.3
NY = "America/New_York"


@dataclass(frozen=True)
class SyntheticFutures:
    tables: FuturesTables
    most_active: pd.Series  # session date -> contract month (YYYYMM)


def _calendar(start: date, end: date) -> exchange_calendars.ExchangeCalendar:
    # Wide enough for listing dates before the window and expiries after it.
    return exchange_calendars.get_calendar(
        CALENDAR,
        start=(start - timedelta(days=31 * (LISTED_MONTHS + 1))).isoformat(),
        end=(end + timedelta(days=31 * (LISTED_MONTHS + 1))).isoformat(),
    )


def _session_on_or_before(cal: exchange_calendars.ExchangeCalendar, day: date) -> pd.Timestamp:
    return pd.Timestamp(cal.date_to_session(pd.Timestamp(day), direction="previous"))


def _session_on_or_after(cal: exchange_calendars.ExchangeCalendar, day: date) -> pd.Timestamp:
    return pd.Timestamp(cal.date_to_session(pd.Timestamp(day), direction="next"))


def third_friday(year: int, month: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(4 - first.weekday()) % 7 + 14)


def _contracts(
    cal: exchange_calendars.ExchangeCalendar, first: pd.Timestamp, last: pd.Timestamp
) -> pd.DataFrame:
    """Every quarterly contract whose trading life overlaps [first, last]."""
    rows = []
    for year in range(first.year - 1, last.year + 3):
        for month in QUARTER_MONTHS:
            y, m = divmod(year * 12 + month - 1 - LISTED_MONTHS, 12)
            expiry, listing = third_friday(year, month), third_friday(y, m + 1)
            if expiry < first.date() or listing > last.date():
                continue
            last_trade = _session_on_or_before(cal, expiry)
            first_trade = _session_on_or_after(cal, listing)
            if last_trade >= first and first_trade <= last:
                rows.append((year * 100 + month, first_trade, last_trade))
    return pd.DataFrame(
        {
            "root": pd.Series([ROOT] * len(rows), dtype="str"),
            "month": pd.Series([r[0] for r in rows], dtype="int64"),
            "first_trade": pd.Series([r[1] for r in rows], dtype="datetime64[ns]"),
            "last_trade": pd.Series([r[2] for r in rows], dtype="datetime64[ns]"),
        }
    )


def generate(rng: np.random.Generator, start: date, end: date) -> SyntheticFutures:
    """Every SYN_NQ contract trading in the CMES sessions from ``start`` to ``end``."""
    cal = _calendar(start, end)
    labels = pd.DatetimeIndex(cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(end)))
    if len(labels) < 2:
        raise ValueError("need at least two sessions")
    opens = pd.DatetimeIndex([cal.session_open(s) for s in labels]).tz_convert("UTC")
    closes = pd.DatetimeIndex([cal.session_close(s) for s in labels]).tz_convert("UTC")
    contracts = _contracts(cal, labels[0], labels[-1])
    all_sessions = pd.DatetimeIndex(cal.sessions)

    minutes = [
        pd.date_range(o, c, freq="1min", inclusive="left")
        for o, c in zip(opens, closes, strict=True)
    ]
    steps = rng.integers(-2, 3, size=sum(len(m) for m in minutes))
    underlying = START_TICKS + np.cumsum(steps)

    parts: list[pd.DataFrame] = []
    most_active: dict[pd.Timestamp, int] = {}
    pos = 0
    for label, times in zip(labels, minutes, strict=True):
        n = len(times)
        under = underlying[pos : pos + n]
        step = steps[pos : pos + n]
        pos += n
        live = contracts[(contracts["first_trade"] <= label) & (contracts["last_trade"] >= label)]
        sessions_left = all_sessions.searchsorted(live["last_trade"]) - all_sessions.searchsorted(
            label
        )
        active = int(live["month"].to_numpy()[sessions_left > ROLL_SESSIONS_BEFORE_EXPIRY].min())
        most_active[label] = active
        for month, last_trade in zip(live["month"], live["last_trade"], strict=True):
            days = (last_trade - label).days
            close = under + round(CARRY_TICKS_PER_DAY * days)
            keep = (
                np.ones(n, dtype=bool) if month == active else rng.random(n) < THIN_BAR_PROBABILITY
            )
            if last_trade == label:
                cutoff = pd.Timestamp(label.date(), tz=NY).replace(
                    hour=EXPIRY_CUTOFF[0], minute=EXPIRY_CUTOFF[1]
                )
                keep &= times < cutoff
            high_extra = rng.integers(0, 2, size=n)
            low_extra = rng.integers(0, 2, size=n)
            volume = (
                rng.integers(200, 2000, size=n) if month == active else rng.integers(1, 50, size=n)
            )
            open_ = close - step
            parts.append(
                pd.DataFrame(
                    {
                        "root": pd.Series([ROOT] * int(keep.sum()), dtype="str"),
                        "month": np.full(int(keep.sum()), month, dtype="int64"),
                        "time": times[keep],
                        "open": open_[keep],
                        "high": (np.maximum(open_, close) + high_extra)[keep],
                        "low": (np.minimum(open_, close) - low_extra)[keep],
                        "close": close[keep],
                        "volume": volume[keep],
                    }
                )
            )
    bars = pd.concat(parts, ignore_index=True)
    bars["time"] = bars["time"].astype("datetime64[ns, UTC]")
    for col in ("open", "high", "low", "close", "volume"):
        bars[col] = bars[col].astype("int64")
    bars = bars.sort_values(["root", "month", "time"]).reset_index(drop=True)

    tables = FuturesTables(
        roots=pd.DataFrame(
            {
                "root": pd.Series([ROOT], dtype="str"),
                "calendar": pd.Series([CALENDAR], dtype="str"),
                "tick_size": pd.Series([TICK_SIZE], dtype="str"),
                "multiplier": pd.Series([MULTIPLIER], dtype="str"),
                "currency": pd.Series(["USD"], dtype="str"),
            }
        ),
        sessions=pd.DataFrame(
            {
                "calendar": pd.Series([CALENDAR] * len(labels), dtype="str"),
                "date": pd.Series(labels.as_unit("ns")),
                "open": pd.Series(opens.as_unit("ns")),
                "close": pd.Series(closes.as_unit("ns")),
            }
        ),
        contracts=contracts,
        bars=bars,
    )
    return SyntheticFutures(tables, pd.Series(most_active, name="month"))


def build_futures_snapshot(directory: Path, *, seed: int, start: date, end: date) -> str:
    """Generate synthetic futures from ``seed`` and write them as a snapshot."""
    data = generate(np.random.default_rng(seed), start, end)
    source: dict[str, JSONValue] = {
        "kind": "synthetic",
        "generator": "synthetic_futures",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "exchange_calendars": version("exchange-calendars"),
        "numpy": version("numpy"),
    }
    last = data.tables.sessions["date"].iloc[-1].date()
    return write_futures_snapshot(directory, data.tables, as_of=last, source=source)
