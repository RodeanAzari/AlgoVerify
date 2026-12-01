"""Gate 02, baseline: the strategy against random entries (docs/03, decision 0019).

Each trade keeps its symbol, direction, position value, holding period in sessions, and
whether it entered and exited at the open or the close. A draw moves every trade's entry
to a session chosen uniformly from those where the whole holding period fits inside
the backtest window and the security's listed life. The statistic is the one-sided
p-value of the strategy's total net P&L among the draws, p = (k + 1) / (n + 1), where k
counts draws at or above it (decision 0010).

The strategy's own trades are repriced by the same code as the draws, from the
snapshot's as-traded prices:

- value V = shares x entry price;
- shares change on each split with an ex-date after the entry session, up to and
  including the exit session; a cash dividend with an ex-date in that interval is
  received on a long position and paid on a short;
- cost is ``per_side_bps`` on the entry value and on the exit value.

Fills are matched to the snapshot by New York date and exact price: the session's open,
or the close of the latest session on or before that date (LEAN dates a delisting sale
the next day). A trade runs from flat to flat; a fill through zero closes one and opens
the next. Adding to or reducing an open position raises: it is not supported yet. A
position open at the end is valued at the window's last close. The window is the
session-close equity's first to last session (decision 0018).

Details hold counts only: P&L and prices are strategy content and vendor data.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt
import pandas as pd

from engine.runner import Fill, RunOutput
from pipeline.gates.runner import Gate, Measurement
from pipeline.marketdata.snapshot import SnapshotTables

N_DRAWS = 10_000
OPEN, CLOSE = 0, 1
_NEW_YORK = ZoneInfo("America/New_York")
_E4 = 10_000

Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Security:
    """One security's priced sessions, with cumulative corporate actions."""

    dates: list[date]
    days: npt.NDArray[np.datetime64]  # the same dates, for searching
    prices_e4: npt.NDArray[np.int64]  # (n, 2): as-traded open and close
    split: Floats  # shares held at session i per share held before the first session
    dividends: Floats  # cumulative dividend through session i, per share held before it
    split_ratios: dict[int, Fraction]  # session index -> ratio_to / ratio_from


@dataclass(frozen=True)
class Trade:
    security_id: str
    sign: int  # +1 long, -1 short
    shares: Fraction  # at entry, positive
    entry: tuple[int, int]  # (session index in the security's dates, OPEN or CLOSE)
    exit: tuple[int, int]
    open_at_end: bool


def _security(tables: SnapshotTables, security_id: str) -> Security:
    p = tables.prices[tables.prices["security_id"] == security_id].sort_values("date")
    stamps = pd.DatetimeIndex(p["date"])
    dates = [d.date() for d in stamps]

    def index(ex: pd.Timestamp) -> int:
        i = int(stamps.searchsorted(ex))
        if i == len(stamps) or stamps[i] != ex:
            raise ValueError(f"{security_id}: corporate action off a priced session")
        return i

    ratio = np.ones(len(dates))
    split_ratios: dict[int, Fraction] = {}
    s = tables.splits[tables.splits["security_id"] == security_id]
    for ex, to, frm in zip(s["ex_date"], s["ratio_to"], s["ratio_from"], strict=True):
        i = index(ex)
        split_ratios[i] = split_ratios.get(i, Fraction(1)) * Fraction(int(to), int(frm))
        ratio[i] *= int(to) / int(frm)
    split = np.cumprod(ratio)

    paid = np.zeros(len(dates))
    d = tables.dividends[tables.dividends["security_id"] == security_id]
    for ex, amount in zip(d["ex_date"], d["amount_e4"], strict=True):
        paid[index(ex)] += int(amount) / _E4
    prices = p[["open_e4", "close_e4"]].to_numpy(dtype=np.int64)
    days = np.array(dates, dtype="datetime64[D]")
    return Security(dates, days, prices, split, np.cumsum(paid * split), split_ratios)


def _ny_date(fill: Fill) -> date:
    utc = datetime.fromisoformat(fill.time_utc.replace("Z", "+00:00"))
    return utc.astimezone(_NEW_YORK).date()


_Listings = dict[str, list[tuple[str, date, date | None]]]


def _listings(tables: SnapshotTables) -> _Listings:
    """symbol -> (security_id, listed_on, delisted_on) for every security that used it."""
    out: _Listings = {}
    s = tables.securities
    for sid, sym, on, off in zip(s["security_id"], s["symbol"], s["listed_on"],
                                 s["delisted_on"], strict=True):  # fmt: skip
        out.setdefault(str(sym), []).append(
            (str(sid), on.date(), None if pd.isna(off) else off.date())
        )
    return out


def _security_id(listings: _Listings, symbol: str, day: date) -> str:
    ids = [
        sid
        for sid, on, off in listings.get(symbol, [])
        if on <= day and (off is None or day <= off)
    ]
    if len(ids) != 1:
        raise ValueError(f"fill symbol matches {len(ids)} securities on {day}")
    return ids[0]


def _point(sec: Security, fill: Fill, day: date) -> tuple[int, int]:
    price_e4 = fill.price * _E4
    i = int(np.searchsorted(sec.days, np.datetime64(day), "right")) - 1
    if i >= 0 and sec.dates[i] == day and price_e4 == int(sec.prices_e4[i, OPEN]):
        return i, OPEN
    if i >= 0 and price_e4 == int(sec.prices_e4[i, CLOSE]):
        return i, CLOSE
    raise ValueError(f"fill on {day} is not at a session's open or close")


def _split_between(sec: Security, after: int, through: int) -> Fraction:
    """Shares at session ``through`` per share held at session ``after``."""
    r = Fraction(1)
    for i, f in sec.split_ratios.items():
        if after < i <= through:
            r *= f
    return r


def trades_from_fills(
    fills: Sequence[Fill], tables: SnapshotTables, last_session: date
) -> tuple[list[Trade], dict[str, Security]]:
    """Round trips from fills, flat to flat per security. Raises on anything else."""
    securities: dict[str, Security] = {}
    trades: list[Trade] = []
    # security_id -> (sign, entry shares, entry point, shares now, session of last fill)
    open_: dict[str, tuple[int, Fraction, tuple[int, int], Fraction, int]] = {}
    listings = _listings(tables)
    ordered = sorted(fills, key=lambda f: (_ny_date(f), f.order_id))
    for fill in ordered:
        day = _ny_date(fill)
        sid = _security_id(listings, fill.symbol, day)
        if sid not in securities:
            securities[sid] = _security(tables, sid)
        sec = securities[sid]
        point = _point(sec, fill, day)
        qty = Fraction(fill.quantity)
        if sid in open_:
            sign, shares, entry, held, last = open_.pop(sid)
            held *= _split_between(sec, last, point[0])
            after = held + qty
            if after != 0 and (after > 0) == (held > 0):
                raise ValueError("adding to or reducing an open position is not supported")
            trades.append(Trade(sid, sign, shares, entry, point, open_at_end=False))
            qty = after
        if qty != 0:
            sign = 1 if qty > 0 else -1
            open_[sid] = (sign, abs(qty), point, qty, point[0])
    for sid, (sign, shares, entry, _, _) in open_.items():
        sec = securities[sid]
        if last_session not in sec.dates:
            raise ValueError("an open position's security has no price on the last session")
        end = (sec.dates.index(last_session), CLOSE)
        trades.append(Trade(sid, sign, shares, entry, end, open_at_end=True))
    return trades, securities


def _pnl(
    sec: Security, trade: Trade, value: Floats, a: npt.NDArray[np.int64], cost: float
) -> Floats:
    """Net P&L of ``trade``'s position value entered at sessions ``a`` (vectorised)."""
    (_, ka), h, kb = trade.entry, trade.exit[0] - trade.entry[0], trade.exit[1]
    b = a + h
    entry_price = sec.prices_e4[a, ka] / _E4
    exit_price = sec.prices_e4[b, kb] / _E4
    shares = value / entry_price
    exit_value = shares * sec.split[b] / sec.split[a] * exit_price
    dividends = shares / sec.split[a] * (sec.dividends[b] - sec.dividends[a])
    gross: Floats = trade.sign * (exit_value + dividends - value)
    net: Floats = gross - cost * (value + exit_value)
    return net


def trade_value(sec: Security, trade: Trade) -> float:
    """Position value at entry: shares times the entry price."""
    return float(trade.shares) * int(sec.prices_e4[trade.entry]) / _E4


def trade_net_pnl(sec: Security, trade: Trade, per_side_bps: Decimal) -> float:
    """Net P&L of the trade as it happened, by the same code as the draws."""
    a = np.array([trade.entry[0]])
    cost = float(per_side_bps) / 10_000
    return float(_pnl(sec, trade, np.array([trade_value(sec, trade)]), a, cost)[0])


def measure_random_entries(
    output: RunOutput,
    tables: SnapshotTables,
    per_side_bps: Decimal,
    rng: np.random.Generator,
    n_draws: int = N_DRAWS,
) -> Measurement:
    """p-value of the strategy's total net P&L among random-entry draws. Raises if it
    cannot run (no equity, no trades, a fill that does not match the data)."""
    if not output.equity:
        raise ValueError("no equity: the backtest window is unknown")
    first, last = (datetime.fromtimestamp(t, UTC).astimezone(_NEW_YORK).date()
                   for t in (output.equity[0][0], output.equity[-1][0]))  # fmt: skip
    trades, securities = trades_from_fills(output.fills, tables, last)
    if not trades:
        raise ValueError("no trades to compare with random entries")
    cost = float(per_side_bps) / 10_000

    strategy = 0.0
    draws = np.zeros(n_draws)
    for trade in trades:
        sec = securities[trade.security_id]
        a = trade.entry[0]
        value = trade_value(sec, trade)
        lo = int(np.searchsorted(sec.days, np.datetime64(first), "left"))
        hi = int(np.searchsorted(sec.days, np.datetime64(last), "right")) - 1
        latest = hi - (trade.exit[0] - a)
        if not lo <= a <= latest:
            raise ValueError("a trade lies outside the backtest window")
        strategy += trade_net_pnl(sec, trade, per_side_bps)
        starts = rng.integers(lo, latest + 1, size=n_draws)
        draws += _pnl(sec, trade, np.full(n_draws, value), starts, cost)

    at_or_above = int(np.count_nonzero(draws >= strategy))
    return Measurement(
        "p_value_vs_random_entries",
        Decimal(at_or_above + 1) / Decimal(n_draws + 1),
        {
            "n_trades": len(trades),
            "n_draws": n_draws,
            "n_draws_at_or_above": at_or_above,
            "positions_open_at_end": sum(t.open_at_end for t in trades),
            "per_side_bps": str(per_side_bps),
        },
    )


def gate_02(
    output: RunOutput, tables: SnapshotTables, per_side_bps: Decimal, rng: np.random.Generator
) -> Gate:
    """Gate 02 for one run, for a gate builder passed to ``run_trial``."""
    return Gate("02", lambda: measure_random_entries(output, tables, per_side_bps, rng))
