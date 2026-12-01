"""Phase A0 sample: a futures backtest from one command (docs/12-owner-first.md).

``make sample-futures`` writes synthetic minute bars for one ES contract, runs
``engine/algorithms/futures_sample`` in the LEAN sandbox and prints what it traded. It
checks that the final equity equals the starting cash plus the P&L of its fills.

The data is synthetic: a seeded random walk on ES's 0.25 tick, on the CME equity
futures sessions of ``exchange_calendars`` (18:00 to 17:00 New York, early closes
included). No market or vendor has been chosen (docs/10); none of it is market data.

Layout, from LEAN's futures data readme, under the folder mounted at
``/Lean/Data/future/cme``:

    minute/es/YYYYMMDD_trade.zip   one entry, YYYYMMDD_es_minute_trade_202403.csv
                                   rows: ms since midnight UTC, open, high, low, close,
                                   volume; the file date is the UTC date (LEAN's data
                                   time zone for CME futures is UTC)
    minute/es/YYYYMMDD_quote.zip   rows: ms, bid OHLC, bid size, ask OHLC, ask size
    minute/es/YYYYMMDD_openinterest.zip   rows: ms, open interest
    margins/ES.csv                 date,initial,maintenance: synthetic values; the
                                   image's own margin files are hidden by the mount
"""

import argparse
import sys
import tempfile
import zipfile
from collections.abc import Sequence
from datetime import UTC, date
from decimal import Decimal
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd

from engine.runner import FUTURES_CME_MOUNT, RunOutput, run_backtest

ALGORITHM = Path(__file__).resolve().parent / "algorithms/futures_sample"
CONTRACT_MONTH = "202403"  # ES March 2024, expiring 15 March 2024
START, END = date(2024, 1, 2), date(2024, 2, 29)
CASH = 1_000_000
MULTIPLIER = 50  # ES: $50 per index point (LEAN's symbol properties)
SEED = 0
_FIXED_ZIP_TIME = (2024, 1, 1, 0, 0, 0)  # same bytes on every run


def _price(ticks: int) -> str:
    """Quarter-point ticks as an exact decimal string: 19201 -> '4800.25'."""
    return f"{ticks // 4}.{(ticks % 4) * 25:02d}"


def minute_bars(rng: np.random.Generator, start: date, end: date) -> pd.DataFrame:
    """Synthetic trade bars, one per minute of every CME session in [start, end].

    Columns: ``time`` (UTC, bar start), ``open``, ``high``, ``low``, ``close`` in ticks
    and ``volume``. Each bar opens at the previous close.
    """
    cal = xc.get_calendar("CMES", start=pd.Timestamp(start) - pd.Timedelta(days=7))
    times = [
        pd.date_range(cal.session_open(s), cal.session_close(s), freq="1min", inclusive="left")
        for s in cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(end))
    ]
    stamps = pd.DatetimeIndex(np.concatenate([t.tz_convert(UTC) for t in times]))
    n = len(stamps)
    steps = rng.integers(-2, 3, size=n)
    close = 19_200 + np.cumsum(steps)  # 4800.00
    open_ = close - steps
    high = np.maximum(open_, close) + rng.integers(0, 2, size=n)
    low = np.minimum(open_, close) - rng.integers(0, 2, size=n)
    volume = rng.integers(50, 500, size=n)
    return pd.DataFrame({"time": stamps, "open": open_, "high": high, "low": low,
                         "close": close, "volume": volume})  # fmt: skip


def _zip(path: Path, entry_name: str, lines: list[str]) -> None:
    entry = zipfile.ZipInfo(entry_name, _FIXED_ZIP_TIME)
    entry.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(entry, "\n".join(lines) + "\n")


def write_lean_futures(bars: pd.DataFrame, root: Path) -> Path:
    """Write ``bars`` as LEAN CME futures data under ``root``; returns the folder to
    mount at ``/Lean/Data/future/cme``.

    LEAN asks for trade, quote and open-interest files, and any missing file fails the
    run (``engine.runner``). Quotes: bid at the trade price, ask one tick above, so a
    market buy pays one tick. Open interest: one row a day, for every calendar day from
    the first bar's date to the day after the last, which is what LEAN requests.
    """
    cme = root / "cme"
    minute = cme / "minute/es"
    minute.mkdir(parents=True)
    contract = f"es_minute_{{}}_{CONTRACT_MONTH}.csv"
    for day, rows in bars.groupby(bars["time"].dt.date):
        stamp = day.strftime("%Y%m%d")
        midnight = pd.Timestamp(day, tz=UTC)
        ms = [int((t - midnight).total_seconds() * 1000) for t in rows["time"]]
        ohlc = list(zip(rows["open"], rows["high"], rows["low"], rows["close"], strict=True))
        trades = [f"{t},{','.join(_price(x) for x in bar)},{v}"
                  for t, bar, v in zip(ms, ohlc, rows["volume"], strict=True)]  # fmt: skip
        quotes = [f"{t},{','.join(_price(x) for x in bar)},{v // 10 + 1},"
                  f"{','.join(_price(x + 1) for x in bar)},{v // 10 + 1}"
                  for t, bar, v in zip(ms, ohlc, rows["volume"], strict=True)]  # fmt: skip
        _zip(minute / f"{stamp}_trade.zip", f"{stamp}_{contract.format('trade')}", trades)
        _zip(minute / f"{stamp}_quote.zip", f"{stamp}_{contract.format('quote')}", quotes)
    first, last = bars["time"].dt.date.min(), bars["time"].dt.date.max()
    for day in pd.date_range(first, last + pd.Timedelta(days=1)).date:
        stamp = day.strftime("%Y%m%d")
        _zip(minute / f"{stamp}_openinterest.zip",
             f"{stamp}_{contract.format('openinterest')}", ["0,100000"])  # fmt: skip
    margins = cme / "margins"
    margins.mkdir()
    (margins / "ES.csv").write_text("date,initial,maintenance\n20000101,15000,13500\n")
    return cme


def fills_pnl(output: RunOutput) -> Decimal:
    """Cash P&L of all fills at the ES multiplier: the sum of -quantity x price x 50."""
    return sum((-f.quantity * f.price * MULTIPLIER for f in output.fills), Decimal(0))


def run_sample(out: Path) -> RunOutput:
    """Write the synthetic data under ``out`` and run the sample backtest on it."""
    cme = write_lean_futures(minute_bars(np.random.default_rng(SEED), START, END), out / "data")
    params = {"start": START.isoformat(), "end": END.isoformat(), "cash": str(CASH)}
    return run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                        work=out / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", nargs="?", type=Path, help="new folder for data and results")
    args = parser.parse_args(argv)
    out: Path = args.out or Path(tempfile.mkdtemp(prefix="algoverify-sample-futures-"))
    output = run_sample(out)
    final = output.equity[-1][1]
    expected = CASH + fills_pnl(output)
    held = sum((f.quantity for f in output.fills), Decimal(0))
    print(f"Synthetic data, not market data. Output in {out}")
    print(f"fills: {len(output.fills)}  position at end: {held}  final equity: {final}")
    if held != 0 or final != expected:
        print(f"MISMATCH: expected final equity {expected} with no position", file=sys.stderr)
        return 1
    print("final equity equals starting cash plus the P&L of the fills")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
