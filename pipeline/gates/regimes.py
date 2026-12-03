"""Gate 07, regimes and stress, for futures trials (docs/03, decisions 0010 and 0034).

All of it is measured on the trial's session-close equity, starting from its cash.

- **Statistic: the largest one-year share of profit.** Net P&L by calendar year of the
  session label, part years at the window's edges included; the share is the best
  year's P&L over the total. When the total is at or below zero no year carries a
  result, and the value is 1 with ``total_not_positive`` in the details, so the gate
  fails against any mark below 1 (owner, 2 Dec).
- **Named crisis periods** (versioned config, ``crises/<n>.json``), reported: P&L and
  the worst drawdown from a session-close peak, measured from the close before the
  period's first session (or the cash, at the window's start). Coverage is ``full``,
  ``partial`` (measured over the overlap) or ``not_in_window`` (no numbers).
- **Volatility regimes**, reported: each session's market volatility is the standard
  deviation of the held contract's log close-to-close returns over the 20 sessions
  before it (past data only; both closes of one contract, so rolls add no jump). Window
  sessions are split into terciles of that volatility (cut points from the window's own
  sessions: a description, not a forecast); for each, the sessions, the P&L and the
  annualised Sharpe of the strategy's session returns (null if undefined). Sessions
  without 20 priced returns before them are counted as unclassified.
- Related markets and neighbouring timeframes are not built (owner, 2 Dec); the
  details say so.

No prices or parameters appear in the details, only the strategy's own results.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from engine.runner import RunOutput
from pipeline.gates.baseline_futures import Market, closes_at, market
from pipeline.gates.runner import Gate, Measurement
from pipeline.ledger.canonical import JSONValue
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import RollRule, roll_schedule
from pipeline.stats.annualisation import annualised_sharpe

CRISES_DIR = Path(__file__).parent / "crises"
CRISIS_PERIODS_VERSION = 1
VOLATILITY_LOOKBACK = 20
NOT_BUILT = "not built (decision 0034)"


class CrisisPeriod(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    name: str = Field(min_length=1)
    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self) -> "CrisisPeriod":
        if self.end < self.start:
            raise ValueError("a crisis period ends before it starts")
        return self


class CrisisPeriods(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    version: int = Field(ge=1)
    note: str
    periods: tuple[CrisisPeriod, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _distinct(self) -> "CrisisPeriods":
        if len({p.name for p in self.periods}) != len(self.periods):
            raise ValueError("crisis period names must be distinct")
        return self


def load_crisis_periods(version: int, directory: Path = CRISES_DIR) -> CrisisPeriods:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    periods = CrisisPeriods.model_validate_json((directory / f"{version}.json").read_bytes())
    if periods.version != version:
        raise ValueError(f"{version}.json declares version {periods.version}")
    return periods


def _sessions(output: RunOutput, m: Market) -> np.ndarray:
    """Session index of each equity point; each must sit at a session close."""
    stamps = np.array([t for t, _ in output.equity], dtype=np.int64)
    closes = m.closes * 60
    idx = np.searchsorted(closes, stamps)
    if np.any(idx >= len(closes)) or np.any(closes[np.minimum(idx, len(closes) - 1)] != stamps):
        raise ValueError("an equity point is not at a session close")
    if np.any(np.diff(idx) != 1):
        raise ValueError("the equity does not cover consecutive sessions")
    return idx


def _year_share(years: list[int], pnl: list[Decimal]) -> tuple[Decimal, dict[str, JSONValue]]:
    by_year: dict[int, Decimal] = {}
    for y, p in zip(years, pnl, strict=True):
        by_year[y] = by_year.get(y, Decimal(0)) + p
    total = sum(by_year.values(), Decimal(0))
    best = max(by_year.values())
    positive = total > 0
    share = best / total if positive else Decimal(1)
    return share, {
        "years": [{"year": y, "pnl": str(v)} for y, v in sorted(by_year.items())],
        "total_pnl": str(total),
        "total_not_positive": not positive,
    }


def _drawdown(equity: list[Decimal]) -> Decimal:
    peak, worst = equity[0], Decimal(0)
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            worst = max(worst, 1 - v / peak)
    return worst


def _crises(
    labels: list[date], equity: list[Decimal], cash: Decimal, periods: CrisisPeriods
) -> list[JSONValue]:
    out: list[JSONValue] = []
    for p in periods.periods:
        inside = [i for i, d in enumerate(labels) if p.start <= d <= p.end]
        row: dict[str, JSONValue] = {"name": p.name}
        if not inside:
            row["coverage"] = "not_in_window"
            out.append(row)
            continue
        first, last = inside[0], inside[-1]
        full = labels[0] <= p.start and labels[-1] >= p.end
        base = equity[first - 1] if first > 0 else cash
        path = [base, *equity[first : last + 1]]
        row.update({"coverage": "full" if full else "partial", "sessions": len(inside),
                    "pnl": str(path[-1] - base), "max_drawdown": str(_drawdown(path))})  # fmt: skip
        out.append(row)
    return out


def market_volatility(m: Market) -> np.ndarray:
    """Per session of the calendar: the standard deviation (ddof=1) of the held
    contract's log close-to-close returns over the previous ``VOLATILITY_LOOKBACK``
    sessions, NaN where any of them is unpriced or there are too few."""
    n = len(m.closes)
    sessions = np.arange(1, n, dtype=np.int64)
    held = m.held[1:]
    offsets = m.closes - m.opens
    ok_now, now = closes_at(m, held, sessions, offsets[1:])
    ok_before, before = closes_at(m, held, sessions - 1, offsets[:-1])
    r = np.full(n, np.nan)
    ok = ok_now & ok_before
    r[1:][ok] = np.log(now[ok] / before[ok])
    vol = np.full(n, np.nan)
    k = VOLATILITY_LOOKBACK
    for i in range(k + 1, n):
        window = r[i - k : i]
        if not np.any(np.isnan(window)):
            vol[i] = float(np.std(window, ddof=1))
    return vol


def _regimes(
    sessions: np.ndarray, equity: list[Decimal], cash: Decimal, vol: np.ndarray
) -> dict[str, JSONValue]:
    prev = [cash, *equity[:-1]]
    pnl = [e - p for e, p in zip(equity, prev, strict=True)]
    ret = np.array([float(e / p - 1) for e, p in zip(equity, prev, strict=True)])
    v = vol[sessions]
    known = ~np.isnan(v)
    out: dict[str, JSONValue] = {"lookback_sessions": VOLATILITY_LOOKBACK,
                                 "unclassified_sessions": int(np.sum(~known))}  # fmt: skip
    if np.sum(known) < 3:
        out["terciles"] = None
        return out
    low, high = np.quantile(v[known], [1 / 3, 2 / 3])
    groups = {"low": known & (v <= low), "mid": known & (v > low) & (v <= high),
              "high": known & (v > high)}  # fmt: skip
    terciles: dict[str, JSONValue] = {}
    for name, mask in groups.items():
        picked = np.flatnonzero(mask)
        try:
            sharpe: str | None = repr(annualised_sharpe(ret[picked]))
        except ValueError:
            sharpe = None
        terciles[name] = {"sessions": len(picked),
                          "pnl": str(sum((pnl[i] for i in picked), Decimal(0))),
                          "sharpe_annualised": sharpe}  # fmt: skip
    out["terciles"] = terciles
    return out


def measure_regimes(
    output: RunOutput, m: Market, labels: Sequence[date], cash: Decimal, periods: CrisisPeriods
) -> Measurement:
    """Gate 07's statistic and reports for one futures run on ``m``, whose sessions
    are labelled ``labels``."""
    if not output.equity:
        raise ValueError("the run has no equity")
    idx = _sessions(output, m)
    window = [labels[i] for i in idx]
    equity = [v for _, v in output.equity]
    pnl = [e - p for e, p in zip(equity, [cash, *equity[:-1]], strict=True)]
    share, years = _year_share([d.year for d in window], pnl)
    return Measurement(
        "largest_year_profit_share",
        share,
        {
            **years,
            "crisis_periods_version": periods.version,
            "crisis_periods": _crises(window, equity, cash, periods),
            "volatility_regimes": _regimes(idx, equity, cash, market_volatility(m)),
            "related_markets": NOT_BUILT,
            "neighbouring_timeframes": NOT_BUILT,
        },
    )


def gate_07_futures(
    output: RunOutput, tables: FuturesTables, root: str, rule: RollRule, cash: Decimal
) -> Gate:
    """Gate 07 for one futures run, for a gate builder passed to ``run_trial``."""

    def measure() -> Measurement:
        m = market(tables, root, roll_schedule(tables, root, rule))
        roots = tables.roots.set_index("root")
        s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
        labels = [d.date() for d in pd.DatetimeIndex(s.sort_values("date")["date"])]
        periods = load_crisis_periods(CRISIS_PERIODS_VERSION)
        return measure_regimes(output, m, labels, cash, periods)

    return Gate("07", measure)
