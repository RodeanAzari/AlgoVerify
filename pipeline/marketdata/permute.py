"""Permuted futures markets for gate 06's permutation test (decision 0033).

The Monte Carlo permutation test for trading systems (T. Masters, 2018, "Permutation
and Randomization Tests for Trading System Development"): rebuild the market from its
own price changes in a random order, so any order a strategy could exploit is gone while
the changes themselves, their sizes and the overall drift are kept.

Each contract of the root is permuted on its own, with draws from the generator in
contract order. A bar's change is split into its gap (open less the previous bar's
close) and its body (high, low and close less its own open, kept together so every bar
stays a valid bar):

- bodies are shuffled across all bars but the first;
- gaps of bars that open a session (the overnight change) are shuffled among themselves,
  and gaps inside a session among themselves, so a session's open still carries an
  overnight-sized move.

The first bar, bar times and volumes are unchanged. Prices stay integer ticks, and each
contract ends at its real final close. The spread between contracts is not preserved,
since each is permuted separately. A permuted price at or below zero raises.
"""

from dataclasses import replace

import numpy as np
import pandas as pd

from pipeline.marketdata.futures import FuturesTables

_PRICES = ["open", "high", "low", "close"]


def _permute_contract(
    bars: pd.DataFrame, session: np.ndarray, rng: np.random.Generator
) -> pd.DataFrame:
    o, h, lo, c = (bars[k].to_numpy(dtype=np.int64) for k in _PRICES)
    n = len(bars)
    if n < 2:
        return bars
    gap = o[1:] - c[:-1]
    opens = session[1:] != session[:-1]
    for mask in (opens, ~opens):
        idx = np.flatnonzero(mask)
        gap[idx] = gap[idx][rng.permutation(len(idx))]
    order = 1 + rng.permutation(n - 1)
    high, low, close = (h - o)[order], (lo - o)[order], (c - o)[order]

    new_c = np.empty(n, dtype=np.int64)
    new_c[0] = c[0]
    new_c[1:] = c[0] + np.cumsum(gap + close)
    new_o = np.empty(n, dtype=np.int64)
    new_o[0] = o[0]
    new_o[1:] = new_c[:-1] + gap
    out = bars.copy()
    out["open"], out["close"] = new_o, new_c
    out.loc[out.index[1:], "high"] = new_o[1:] + high
    out.loc[out.index[1:], "low"] = new_o[1:] + low
    if (out["low"] <= 0).any():
        raise ValueError("a permuted price is at or below zero")
    return out


def permute_futures(tables: FuturesTables, root: str, rng: np.random.Generator) -> FuturesTables:
    """``tables`` with ``root``'s bars permuted, contract by contract; other roots are
    unchanged. Bars are assigned to sessions of the root's calendar (open <= start of the
    minute < close)."""
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise ValueError("root is not in the snapshot")
    s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
    closes = np.sort(pd.DatetimeIndex(s["close"]).asi8)
    mine = tables.bars["root"] == root
    parts = [tables.bars[~mine]]
    for _, bars in tables.bars[mine].sort_values(["month", "time"]).groupby("month", sort=True):
        t = pd.DatetimeIndex(bars["time"]).asi8
        parts.append(_permute_contract(bars, np.searchsorted(closes, t, side="right"), rng))
    permuted = pd.concat(parts).sort_values(["root", "month", "time"]).reset_index(drop=True)
    return replace(tables, bars=permuted)  # indices, if any, are kept as they are
