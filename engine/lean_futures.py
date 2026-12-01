"""Convert a futures snapshot (decision 0022) to LEAN's CME futures data folder.

Every contract of one root is written, so a backtest trades real contracts and rolls
between them by its own rule (decision 0024). The folder is mounted read-only at
``/Lean/Data/future/cme`` (``engine.runner.FUTURES_CME_MOUNT``), hiding the image's
licensed data.

Layout, from LEAN's futures readme and checked against LEAN in the tests:

    minute/<ticker>/YYYYMMDD_trade.zip   one entry per contract with bars on that UTC
                                         date: YYYYMMDD_<ticker>_minute_trade_<YYYYMM>.csv
                                         rows: ms after midnight UTC, open, high, low,
                                         close, volume
    minute/<ticker>/YYYYMMDD_quote.zip          empty: the data has no quotes
    minute/<ticker>/YYYYMMDD_openinterest.zip   empty: the data has no open interest
    margins/<TICKER>.csv                 date,initial,maintenance, as given by the caller

LEAN asks for quote and open-interest files for every contract it trades, and the
runner fails a run on any file LEAN cannot find. The snapshot holds trades only (the
owner chose trade bars with a stated slippage, decision 0025), so those files are
written empty: they say "none", which is true, rather than inventing quotes. LEAN then
fills market orders from trade bars, and costs come from the strategy template.

A contract with no bars on a date has no entry that day; LEAN then has no price for it
and holds a market order until the contract next trades. That is what the market did,
so it is not hidden: the template reports late fills.
"""

import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline.marketdata.futures import FuturesTables

_FIXED_ZIP_TIME = (2024, 1, 1, 0, 0, 0)  # same bytes on every run


@dataclass(frozen=True)
class LeanFuture:
    """What LEAN's own symbol properties say about a ticker. The snapshot must agree,
    or LEAN would value positions differently from the data."""

    ticker: str  # LEAN's lower-case ticker, e.g. "nq"
    tick_size: str
    multiplier: str


LEAN_FUTURES = {"NQ": LeanFuture("nq", "0.25", "20")}


class ConversionError(ValueError):
    """The snapshot cannot be written in LEAN's format as it stands."""


def _zip(path: Path, entries: dict[str, list[str]]) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for name, lines in entries.items():
            info = zipfile.ZipInfo(name, _FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, "\n".join(lines) + "\n")


def price_text(ticks: int, tick_size: Decimal) -> str:
    """An exact decimal price: 68001 ticks of 0.25 -> '17000.25'."""
    return format(Decimal(ticks) * tick_size, "f")


def write_lean_futures(
    tables: FuturesTables,
    root: str,
    lean: LeanFuture,
    out: Path,
    *,
    margin: tuple[int, int],
) -> Path:
    """Write every contract of ``root`` under ``out``; returns the folder to mount.

    ``margin`` is the (initial, maintenance) margin per contract in dollars that LEAN
    uses for buying power. The snapshot does not hold margins, so the caller states
    them and the run records them.
    """
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise ConversionError(f"unknown root {root}")
    if (roots.loc[root, "tick_size"], roots.loc[root, "multiplier"]) != (
        lean.tick_size,
        lean.multiplier,
    ):
        raise ConversionError(f"{root} tick size or multiplier differs from LEAN's {lean.ticker}")
    contracts = tables.contracts[tables.contracts["root"] == root]
    # LEAN names entries by the expiry's year and month. NQ expires in its contract
    # month; a root that expires earlier (crude oil, say) needs its own naming check.
    expiry_month = contracts["last_trade"].dt.year * 100 + contracts["last_trade"].dt.month
    if (expiry_month != contracts["month"]).any():
        raise ConversionError(f"{root}: a contract expires outside its contract month")
    initial, maintenance = margin
    if not 0 < maintenance <= initial:
        raise ConversionError("margin must satisfy 0 < maintenance <= initial")

    bars = tables.bars[tables.bars["root"] == root]
    if bars.empty:
        raise ConversionError(f"{root} has no bars")
    tick = Decimal(lean.tick_size)
    cme = out / "cme"
    minute = cme / "minute" / lean.ticker
    minute.mkdir(parents=True)
    utc_day = bars["time"].dt.floor("D")
    for day, rows in bars.groupby(utc_day):
        stamp = pd.Timestamp(day).strftime("%Y%m%d")
        entries: dict[str, list[str]] = {}
        for month, r in rows.groupby("month"):
            ms = (r["time"] - pd.Timestamp(day)) // pd.Timedelta(milliseconds=1)
            entries[f"{stamp}_{lean.ticker}_minute_trade_{month}.csv"] = [
                f"{t},{price_text(o, tick)},{price_text(h, tick)},{price_text(lo, tick)},"
                f"{price_text(c, tick)},{v}"
                for t, o, h, lo, c, v in zip(
                    ms, r["open"], r["high"], r["low"], r["close"], r["volume"], strict=True
                )
            ]
        _zip(minute / f"{stamp}_trade.zip", entries)
    # LEAN asks for these on every calendar day of the backtest and one either side.
    first: date = utc_day.min().date()
    last: date = utc_day.max().date()
    for day in pd.date_range(first - pd.Timedelta(days=1), last + pd.Timedelta(days=1)):
        stamp = day.strftime("%Y%m%d")
        _zip(minute / f"{stamp}_quote.zip", {})
        _zip(minute / f"{stamp}_openinterest.zip", {})
    margins = cme / "margins"
    margins.mkdir()
    (margins / f"{lean.ticker.upper()}.csv").write_text(
        f"date,initial,maintenance\n20000101,{initial},{maintenance}\n"
    )
    return cme


def contracts_parameter(
    tables: FuturesTables, root: str, schedule: pd.DataFrame, start: date, end: date
) -> str:
    """The roll schedule from ``start`` to ``end`` as the algorithm parameter
    ``contracts``: ``first-session:expiry`` for the contract held on ``start`` and for
    each roll after it, comma-separated. LEAN identifies a contract by its expiry."""
    expiry = (
        tables.contracts[tables.contracts["root"] == root]
        .set_index("month")["last_trade"]
        .to_dict()
    )
    window = schedule[(schedule["date"].dt.date >= start) & (schedule["date"].dt.date <= end)]
    if window.empty:
        raise ConversionError("the schedule has no session in the backtest window")
    changes = window[window["month"] != window["month"].shift()]
    return ",".join(
        f"{d.strftime('%Y-%m-%d')}:{expiry[m].strftime('%Y-%m-%d')}"
        for d, m in zip(changes["date"], changes["month"], strict=True)
    )
