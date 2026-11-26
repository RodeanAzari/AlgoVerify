"""Adjusted prices, derived from as-traded prices and corporate actions.

Backward adjustment, the convention of CRSP and most vendors: the latest price is left
as traded, and every price before an action's ex-date is multiplied by that action's
factor.

- Split of ``ratio_to`` new shares for ``ratio_from`` old: factor ``ratio_from / ratio_to``.
- Cash dividend ``D`` with previous close ``C``: factor ``1 - D / C``.

Adjusted prices are for returns only. They depend on actions that happened later, so a
signal computed on them sees the future (docs/07-coding-standards.md). Signals use
as-traded prices.
"""

import numpy as np
import pandas as pd

from pipeline.marketdata.snapshot import SnapshotTables

E4 = 10_000.0


def action_factors(tables: SnapshotTables) -> pd.DataFrame:
    """One row per (security_id, ex_date) with the product of that day's action factors."""
    splits = tables.splits.assign(factor=tables.splits["ratio_from"] / tables.splits["ratio_to"])[
        ["security_id", "ex_date", "factor"]
    ]

    p = tables.prices.sort_values(["security_id", "date"])
    prev_close = pd.Series(
        p.groupby("security_id")["close_e4"].shift(1).to_numpy(),
        index=pd.MultiIndex.from_frame(p[["security_id", "date"]]),
    )
    d = tables.dividends
    prev = prev_close.reindex(pd.MultiIndex.from_frame(d[["security_id", "ex_date"]]))
    dividends = d.assign(factor=1.0 - d["amount_e4"].to_numpy() / prev.to_numpy())[
        ["security_id", "ex_date", "factor"]
    ]

    both = pd.concat([splits, dividends], ignore_index=True)
    return both.groupby(["security_id", "ex_date"])["factor"].prod().reset_index()


def adjusted_close(tables: SnapshotTables) -> pd.DataFrame:
    """``security_id, date, close_e4, adj_close`` for every price row.

    ``adj_close`` is in dollars: the as-traded close times the product of the factors of
    every action with an ex-date after that row's date.
    """
    p = tables.prices[["security_id", "date", "close_e4"]].sort_values(["security_id", "date"])
    factors = action_factors(tables).rename(columns={"ex_date": "date"})
    p = p.merge(factors, on=["security_id", "date"], how="left")
    p["factor"] = p["factor"].fillna(1.0)  # no action that day: neutral factor, not missing data

    # Product of factors strictly after each row: reverse cumulative product, shifted.
    def after(f: pd.Series) -> pd.Series:
        rev = f.to_numpy()[::-1]
        suffix = np.cumprod(rev)[::-1]
        return pd.Series(np.append(suffix[1:], 1.0), index=f.index)

    cum = p.groupby("security_id", group_keys=False)["factor"].apply(after)
    p["adj_close"] = p["close_e4"] / E4 * cum
    return p[["security_id", "date", "close_e4", "adj_close"]].reset_index(drop=True)
