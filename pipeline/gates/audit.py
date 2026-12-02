"""Gate 00, data and spec audit, for futures trials (docs/03, decision 0029).

Statistic: independent trades, the number of sessions in which the strategy went from
flat to holding a position (owner, 2 Dec 2026). Fills at the same time are applied
together, so a roll done in one minute does not look flat. Several trades in one
session count once; a position held over several sessions counts once.

Checks (marks in the thresholds config):

- ``full_calendar_years``: calendar years whose first and last sessions both lie in
  the backtest window (the session-close equity's first to last session, decision
  0018). A year's first and last sessions come from exchange_calendars for the root's
  calendar, which the exchange publishes in advance, so this is not market data.
- ``lookahead_trade_match``: for each look-ahead rerun (``runs.LookaheadRun``), the
  fills up to the cut session's close must be the same in the full run and the rerun,
  in the same order: time, contract, quantity and price. The value is the smallest,
  over the reruns, of the share of fills that agree before the first difference; 1
  means identical. A trial without reruns cannot be checked and raises.

Reported in details: the number of parameters the spec declares and the independent
trades per parameter (docs/03 "Parameter count"), and for each rerun the fill counts.
Survivorship: a futures snapshot keeps every contract, expired ones included (0022).
Details hold counts and cut dates only: no prices, parameters or trades.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

import exchange_calendars
import pandas as pd

from engine.runner import Fill, RunOutput
from pipeline.gates.runner import Gate, Measurement
from pipeline.ledger.canonical import JSONValue
from pipeline.marketdata.futures import FuturesTables
from pipeline.runs import LookaheadRun

_Key = tuple[pd.Timestamp, str, Decimal, Decimal]


def _ordered(fills: Sequence[Fill]) -> list[Fill]:
    return sorted(fills, key=lambda f: (pd.Timestamp(f.time_utc), f.order_id))


def _session_index(opens: pd.DatetimeIndex, closes: pd.DatetimeIndex, t: pd.Timestamp) -> int:
    """The session with open < t <= close."""
    i = int(opens.searchsorted(t, "left")) - 1
    if i < 0 or t > closes[i]:
        raise ValueError("a time falls outside the root's sessions")
    return i


def independent_trades(fills: Sequence[Fill], sessions: pd.DataFrame) -> int:
    """Sessions in which the strategy went from flat to holding a position."""
    s = sessions.sort_values("date")
    opens, closes = pd.DatetimeIndex(s["open"]), pd.DatetimeIndex(s["close"])
    held: dict[str, Decimal] = {}
    entered: set[int] = set()
    by_time: dict[pd.Timestamp, list[Fill]] = {}
    for f in _ordered(fills):
        by_time.setdefault(pd.Timestamp(f.time_utc), []).append(f)
    for t, group in by_time.items():
        was_flat = not any(held.values())
        for f in group:
            held[f.symbol] = held.get(f.symbol, Decimal(0)) + f.quantity
        if was_flat and any(held.values()):
            entered.add(_session_index(opens, closes, t))
    return len(entered)


def full_calendar_years(first: date, last: date, calendar: str) -> int:
    """Calendar years whose first and last sessions both lie in [first, last]."""
    cal = exchange_calendars.get_calendar(
        calendar, start=f"{first.year}-01-01", end=f"{last.year}-12-31"
    )
    labels = pd.DatetimeIndex(cal.sessions)
    full = 0
    for year in range(first.year, last.year + 1):
        days = labels[labels.year == year]
        if len(days) and first <= days[0].date() and days[-1].date() <= last:
            full += 1
    return full


def _key(f: Fill) -> _Key:
    return (pd.Timestamp(f.time_utc), f.symbol, f.quantity, f.price)


def lookahead_match(
    output: RunOutput, run: LookaheadRun, cut_close: pd.Timestamp
) -> tuple[Decimal, dict[str, JSONValue]]:
    """Share of fills up to ``cut_close`` that agree before the first difference."""
    full = [_key(f) for f in _ordered(output.fills) if pd.Timestamp(f.time_utc) <= cut_close]
    cut = [_key(f) for f in _ordered(run.output.fills)]
    agree = 0
    for a, b in zip(full, cut, strict=False):
        if a != b:
            break
        agree += 1
    longest = max(len(full), len(cut))
    share = Decimal(1) if longest == 0 else Decimal(agree) / Decimal(longest)
    return share, {
        "cut": run.cut.isoformat(),
        "fills_full_run": len(full),
        "fills_rerun": len(cut),
        "fills_agreeing": agree,
    }


def measure_audit(
    output: RunOutput,
    lookahead: Sequence[LookaheadRun],
    tables: FuturesTables,
    root: str,
    n_parameters: int,
) -> Measurement:
    """Gate 00's statistic and checks. Raises if they cannot be measured."""
    if not output.equity:
        raise ValueError("no equity: the backtest window is unknown")
    if not lookahead:
        raise ValueError("no look-ahead reruns: the trial was run without them")
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise ValueError("root is not in the snapshot")
    calendar = str(roots.loc[root, "calendar"])
    s = tables.sessions[tables.sessions["calendar"] == calendar].sort_values("date")
    close_of = dict(zip((d.date() for d in s["date"]), s["close"], strict=True))
    by_close = {int(c.timestamp()): d.date() for d, c in zip(s["date"], s["close"], strict=True)}
    try:
        first, last = by_close[output.equity[0][0]], by_close[output.equity[-1][0]]
    except KeyError as exc:
        raise ValueError("equity is not stamped at session closes") from exc

    trades = independent_trades(output.fills, s)
    years = full_calendar_years(first, last, calendar)
    shares: list[Decimal] = []
    reruns: list[JSONValue] = []
    for run in lookahead:
        if run.cut not in close_of:
            raise ValueError("a look-ahead cut is not a session")
        share, detail = lookahead_match(output, run, close_of[run.cut])
        shares.append(share)
        reruns.append(detail)
    per_parameter: JSONValue = (
        None
        if n_parameters == 0
        else str((Decimal(trades) / n_parameters).quantize(Decimal("0.01")))
    )
    return Measurement(
        "independent_trades",
        Decimal(trades),
        {
            "parameters": n_parameters,
            "independent_trades_per_parameter": per_parameter,
            "lookahead_reruns": reruns,
        },
        {"full_calendar_years": Decimal(years), "lookahead_trade_match": min(shares)},
    )


def gate_00_futures(
    output: RunOutput,
    lookahead: Sequence[LookaheadRun],
    tables: FuturesTables,
    root: str,
    n_parameters: int,
) -> Gate:
    """Gate 00 for one futures run, for a gate builder passed to ``run_trial``."""
    return Gate("00", lambda: measure_audit(output, lookahead, tables, root, n_parameters))
