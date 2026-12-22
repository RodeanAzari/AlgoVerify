"""Step 6a's check: compute PUT from an SPX options snapshot and compare it with Cboe's
published PUT (decision 0077).

    uv run python -m pipeline.put_check <snapshot> <PUT_History.csv>

For each roll date it takes the S&P 500 before 11:00 from put-call parity on the nearest
SPXW expiry at 11:00, the SPX put strike closest to but not greater than it among the
next monthly expiry's strikes, and the VWAP of that put's trades from 11:30 to 12:00 (all
trades: OPRA's sale conditions are not in the data, so spread and late trades Cboe drops
are included). The calculation starts on the first third roll date and is compared with
Cboe's PUT rebased at that close. Cboe's values after the snapshot's last session are
never read.
"""

import argparse
import bisect
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from engine.put_reference import (
    QUARTER_MONTHS,
    Day,
    Roll,
    parity_spot,
    put_index,
    select_strike,
    vwap,
)
from pipeline.marketdata.index_options import IndexOptionTables, read_snapshot
from pipeline.marketdata.put_inputs import read_daily_closes

E9 = 1e9
E3 = 1e3


@dataclass(frozen=True)
class RollDetail:
    day: date
    spot: float
    spot_expiry: date
    strike: float
    expiry: date
    price: float
    trades: int  # 0: no trade from 11:30 to 12:00, priced at the 12:00 bid


def _monthly(expiries: pd.Series, roll: date) -> pd.Series:
    """True for an SPX monthly expiring on ``roll`` (OSI dates were the Saturday after,
    to February 2015, and stay so when the Friday is a holiday)."""
    e = expiries.dt.date
    within: pd.Series = (e >= roll) & (e <= roll + timedelta(days=2))
    return within


def roll_details(t: IndexOptionTables) -> list[RollDetail]:
    rolls = sorted(d.date() for d in t.roll_trades["date"].unique())
    out = []
    for i, d in enumerate(rolls[:-1]):
        nxt = rolls[i + 1]
        q = t.quotes_1100[t.quotes_1100["date"] == pd.Timestamp(d)]
        w = q[(q["root"] == "SPXW") & q["bid_e9"].notna() & q["ask_e9"].notna()]
        w = w.assign(mid=(w["bid_e9"] + w["ask_e9"]) / 2 / E9)
        spot_expiry = min(e.date() for e in w["expiry"].unique() if e.date() >= d)
        near = w[w["expiry"] == pd.Timestamp(spot_expiry)]
        calls = near[near["right"] == "C"].set_index("strike_e3")["mid"]
        puts = near[near["right"] == "P"].set_index("strike_e3")["mid"]
        both = calls.index.intersection(puts.index)
        spot = parity_spot([(k / E3, float(calls[k]), float(puts[k])) for k in both])
        m = q[(q["root"] == "SPX") & (q["right"] == "P") & _monthly(q["expiry"], nxt)]
        strike = select_strike(spot, sorted(m["strike_e3"].unique() / E3))
        tr = t.roll_trades[
            (t.roll_trades["date"] == pd.Timestamp(d))
            & (t.roll_trades["root"] == "SPX")
            & (t.roll_trades["right"] == "P")
            & (t.roll_trades["strike_e3"] == round(strike * E3))
            & _monthly(t.roll_trades["expiry"], nxt)
        ]
        if tr.empty:
            # Cboe's fallback: the last bid before 12:00, the record stamped 12:00.
            n = t.quotes_1200[t.quotes_1200["date"] == pd.Timestamp(d)]
            put = n[
                (n["root"] == "SPX")
                & (n["right"] == "P")
                & (n["strike_e3"] == round(strike * E3))
                & _monthly(n["expiry"], nxt)
            ]
            if len(put) != 1 or pd.isna(put["bid_e9"].iloc[0]):
                raise ValueError(f"no trade and no single 12:00 bid for the {strike} put on {d}")
            price = int(put["bid_e9"].iloc[0]) / E9
        else:
            price = vwap(list(zip(tr["price_e9"] / E9, tr["size"], strict=True)))
        out.append(RollDetail(d, spot, spot_expiry, strike, nxt, price, len(tr)))
    return out


def compute(t: IndexOptionTables, start_level: float) -> tuple[list[Day], list[RollDetail]]:
    details = roll_details(t)
    first = next(r for r in details if r.expiry.month in QUARTER_MONTHS)
    sessions = [d.date() for d in t.sessions["date"] if d.date() >= first.day]
    last_roll = details[-1].expiry
    sessions = [d for d in sessions if d <= last_roll]
    rolls = {r.day: Roll(r.strike, r.expiry, r.price) for r in details if r.day >= first.day}
    soq = {
        e.date(): float(v)
        for e, v in zip(t.settlements["expiry"], t.settlements["set_value"], strict=True)
    }
    bill_days = [d.date() for d in t.bill_rates["date"]]
    bill_vals = list(
        zip(t.bill_rates["r4w"].astype(float), t.bill_rates["r13w"].astype(float), strict=True)
    )

    def rates(d: date) -> tuple[float, float]:
        i = bisect.bisect_right(bill_days, d) - 1
        if i < 0 or (d - bill_days[i]).days > 7:
            raise ValueError(f"no bill rate within a week before {d}")
        return bill_vals[i]

    q = t.close_quotes[(t.close_quotes["root"] == "SPX") & (t.close_quotes["right"] == "P")]
    by_day: dict[tuple[date, int], list[tuple[date, int | None, int | None]]] = {}
    for d, k, e, bid, ask in zip(
        q["date"], q["strike_e3"], q["expiry"], q["bid_e9"], q["ask_e9"], strict=True
    ):
        by_day.setdefault((d.date(), int(k)), []).append(
            (e.date(), None if pd.isna(bid) else int(bid), None if pd.isna(ask) else int(ask))
        )

    def put_mid(d: date, expiry: date, strike: float) -> float:
        rows = [
            (b, a)
            for e, b, a in by_day.get((d, round(strike * E3)), [])
            if expiry <= e <= expiry + timedelta(days=2)
        ]
        if len(rows) != 1:
            raise ValueError(f"{len(rows)} closing quotes for the {expiry} {strike} put on {d}")
        bid, ask = rows[0]
        if bid is None or ask is None:
            # No two-sided close (20 days in 2013-2024): Cboe takes the last bid and ask
            # before 4:00 p.m., which the 16:00 record alone cannot give. The day is left
            # unpriced (NaN level); the mid feeds no state, so no other day changes.
            return math.nan
        return (bid + ask) / 2 / E9

    if last_roll in soq and sessions[-1] == last_roll:
        sessions = sessions[:-1]  # the last roll's new put is not in the data
    return put_index(sessions, rolls, soq, rates, put_mid, start_level), details


def compare(days: Sequence[Day], cboe: dict[date, float]) -> dict[str, float]:
    """Our index against Cboe's, both rebased at the first day; unpriced days are left out
    and counted."""
    common = [d for d in days if d.date in cboe and not math.isnan(d.level)]
    if len(common) < 2:
        raise ValueError("too few common days")
    ours = np.array([d.level for d in common]) / common[0].level
    theirs = np.array([cboe[d.date] for d in common]) / cboe[common[0].date]
    r_ours, r_theirs = np.diff(np.log(ours)), np.diff(np.log(theirs))
    years = (common[-1].date - common[0].date).days / 365.25
    return {
        "days": len(common),
        "missing_in_cboe": sum(d.date not in cboe for d in days),
        "unpriced_days": sum(math.isnan(d.level) for d in days),
        "final_ratio": float(ours[-1] / theirs[-1]),
        "max_abs_level_gap": float(np.max(np.abs(ours / theirs - 1))),
        "annual_return_ours": float(ours[-1] ** (1 / years) - 1),
        "annual_return_cboe": float(theirs[-1] ** (1 / years) - 1),
        "tracking_error_annualised": float(np.std(r_ours - r_theirs, ddof=1) * math.sqrt(252)),
        "daily_return_gap_max": float(np.max(np.abs(r_ours - r_theirs))),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pipeline.put_check")
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("put_history", type=Path)
    args = parser.parse_args(argv)
    snap = read_snapshot(args.snapshot)
    cboe = {
        d: float(v)
        for d, v in read_daily_closes(args.put_history, "PUT").items()
        if d <= snap.as_of
    }
    days, details = compute(snap.tables, 100.0)
    for k, v in compare(days, cboe).items():
        print(f"{k}: {v}")
    print(
        f"rolls: {len(details)}, spot from SPXW expiring the roll day: "
        f"{sum(r.spot_expiry == r.day for r in details)}"
    )
    for d in days:
        if math.isnan(d.level):
            print(f"unpriced, no two-sided close for the held put: {d.date} {d.strike}")
    for r in details:
        if r.trades == 0:
            print(f"no trade 11:30-12:00, priced at the 12:00 bid: {r.day} {r.strike} {r.price}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
