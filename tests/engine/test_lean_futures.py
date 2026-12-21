"""Futures snapshot to LEAN: layout, exact prices, and LEAN reading several contracts.

Why it matters: the A1 adapter must let a backtest trade every individual contract
(docs/12-owner-first.md). If an entry is misnamed LEAN silently reads nothing for that
contract; if a price is rounded every fill is wrong. The LEAN test checks each fill
against the snapshot's bars: a market order at 10:00 New York fills at the close of the
minute bar before (behaviour observed in A0, decision 0021), and a contract with no
bars that day fills only when it next trades.

The LEAN tests need Docker and the pinned image and are marked ``lean``.
"""

import zipfile
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.lean_futures import (
    LEAN_FUTURES,
    ConversionError,
    price_text,
    write_lean_futures,
)
from engine.runner import FUTURES_CME_MOUNT, run_backtest
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.synthetic_futures import generate

NY = ZoneInfo("America/New_York")
ROOT = "SYN_NQ"
NQ = LEAN_FUTURES["NQ"]
MARGIN = (20_000, 18_000)
ALGORITHM = Path(__file__).resolve().parents[2] / "engine/algorithms/futures_contracts_check"


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(5), date(2024, 2, 26), date(2024, 3, 8)).tables


def test_price_text_is_exact() -> None:
    assert price_text(68_001, Decimal("0.25")) == "17000.25"
    assert price_text(68_003, Decimal("0.25")) == "17000.75"
    assert price_text(-5, Decimal("0.01")) == "-0.05"  # crude oil, April 2020
    assert price_text(7_041, Decimal("0.015625")) == "110.015625"  # ZN at 1/64


def test_layout_entries_and_prices(tables: FuturesTables, tmp_path: Path) -> None:
    cme = write_lean_futures(tables, ROOT, NQ, tmp_path, margin=MARGIN)
    minute = cme / "minute/nq"
    with zipfile.ZipFile(minute / "20240227_trade.zip") as z:
        names = sorted(z.namelist())
        months = sorted(tables.contracts["month"])
        assert names == [f"20240227_nq_minute_trade_{m}.csv" for m in months]
        first = z.read("20240227_nq_minute_trade_202403.csv").decode().splitlines()[0]
    b = tables.bars
    row = b[(b["month"] == 202403) & (b["time"] >= pd.Timestamp("2024-02-27", tz="UTC"))].iloc[0]
    ms = (row["time"] - pd.Timestamp("2024-02-27", tz="UTC")) // pd.Timedelta(milliseconds=1)
    fields = first.split(",")
    assert int(fields[0]) == ms
    assert [Decimal(x) for x in fields[1:5]] == [
        Decimal(int(row[c])) * Decimal("0.25") for c in ("open", "high", "low", "close")
    ]
    assert int(fields[5]) == row["volume"]
    with zipfile.ZipFile(minute / "20240227_quote.zip") as z:
        assert z.namelist() == []
    days = sorted(p.name[:8] for p in minute.glob("*_openinterest.zip"))
    # The 26 February session opens Sunday 25 February 23:00 UTC; one day either side.
    assert days[0] == "20240224" and days[-1] == "20240309"
    assert (
        cme / "margins/NQ.csv"
    ).read_text() == "date,initial,maintenance\n20000101,20000,18000\n"


def test_written_bytes_depend_only_on_the_data(tables: FuturesTables, tmp_path: Path) -> None:
    def files(folder: str) -> dict[str, bytes]:
        cme = write_lean_futures(tables, ROOT, NQ, tmp_path / folder, margin=MARGIN)
        return {p.name: p.read_bytes() for p in sorted((cme / "minute/nq").iterdir())}

    assert files("a") == files("b")


def _reference(tables: FuturesTables) -> dict[str, dict[str, str]]:
    """Each trade zip's entries as the first converter wrote them, row by row (kept here
    as the reference for the faster one, decision 0064)."""
    bars = tables.bars[tables.bars["root"] == ROOT]
    tick = Decimal(NQ.tick_size)
    out: dict[str, dict[str, str]] = {}
    utc_day = bars["time"].dt.floor("D")
    for day, rows in bars.groupby(utc_day):
        stamp = pd.Timestamp(day).strftime("%Y%m%d")
        entries = out.setdefault(f"{stamp}_trade.zip", {})
        for month, r in rows.groupby("month"):
            ms = (r["time"] - pd.Timestamp(day)) // pd.Timedelta(milliseconds=1)
            entries[f"{stamp}_nq_minute_trade_{month}.csv"] = "".join(
                f"{t},{price_text(o, tick)},{price_text(h, tick)},{price_text(lo, tick)},"
                f"{price_text(c, tick)},{v}\n"
                for t, o, h, lo, c, v in zip(
                    ms, r["open"], r["high"], r["low"], r["close"], r["volume"], strict=True
                )
            )
    return out


def _written(cme: Path) -> dict[str, dict[str, str]]:
    out = {}
    for path in sorted((cme / "minute/nq").glob("*_trade.zip")):
        with zipfile.ZipFile(path) as z:
            out[path.name] = {n: z.read(n).decode() for n in z.namelist()}
    return out


def test_every_entry_matches_the_row_by_row_reference(
    tables: FuturesTables, tmp_path: Path
) -> None:
    cme = write_lean_futures(tables, ROOT, NQ, tmp_path / "a", margin=MARGIN)
    assert _written(cme) == _reference(tables)
    # Entries in each zip in contract order, as LEAN's readers found them before.
    for entries in _written(cme).values():
        assert list(entries) == sorted(entries)


def test_rows_out_of_order_and_gaps_are_kept_as_the_snapshot_has_them(
    tables: FuturesTables, tmp_path: Path
) -> None:
    rng = np.random.default_rng(2)
    bars = tables.bars.iloc[rng.permutation(len(tables.bars))].reset_index(drop=True)
    gaps = bars.drop(index=bars.index[(bars["month"] == 202406) & (bars["time"].dt.day == 28)])
    t = replace(tables, bars=gaps.reset_index(drop=True))
    cme = write_lean_futures(t, ROOT, NQ, tmp_path / "a", margin=MARGIN)
    assert _written(cme) == _reference(t)
    assert "20240228_nq_minute_trade_202406.csv" in _reference(tables)["20240228_trade.zip"]
    assert "20240228_nq_minute_trade_202406.csv" not in _written(cme)["20240228_trade.zip"]


def test_refuses_what_lean_would_read_differently(tables: FuturesTables, tmp_path: Path) -> None:
    with pytest.raises(ConversionError, match="multiplier"):
        write_lean_futures(
            replace(tables, roots=tables.roots.assign(multiplier="50")),
            ROOT, NQ, tmp_path / "a", margin=MARGIN,
        )  # fmt: skip
    early = tables.contracts.copy()
    early.loc[0, "last_trade"] = pd.Timestamp("2024-02-29")  # expires before its month
    with pytest.raises(ConversionError, match="outside its contract month"):
        write_lean_futures(
            replace(tables, contracts=early), ROOT, NQ, tmp_path / "b", margin=MARGIN
        )
    with pytest.raises(ConversionError, match="margin"):
        write_lean_futures(tables, ROOT, NQ, tmp_path / "c", margin=(1, 2))
    with pytest.raises(ConversionError, match="unknown root"):
        write_lean_futures(tables, "NQ", NQ, tmp_path / "d", margin=MARGIN)


def _close_before(
    bars: pd.DataFrame, month: int, fill_time: pd.Timestamp, tick: str = "0.25"
) -> Decimal:
    """Close of the contract's last bar that ended at or before ``fill_time``."""
    b = bars[(bars["month"] == month) & (bars["time"] + pd.Timedelta(minutes=1) <= fill_time)]
    return Decimal(int(b.iloc[-1]["close"])) * Decimal(tick)


@pytest.mark.lean
def test_lean_trades_two_contracts_at_the_bar_closes(tables: FuturesTables, tmp_path: Path) -> None:
    # June has no bars on 1 March, so its 10:00 sell that day waits for June's next bar.
    b = tables.bars
    t = tables.sessions.set_index("date").loc[pd.Timestamp("2024-03-01")]
    gap = (b["month"] == 202406) & (b["time"] >= t["open"]) & (b["time"] < t["close"])
    data = replace(tables, bars=b[~gap].reset_index(drop=True))
    cme = write_lean_futures(data, ROOT, NQ, tmp_path / "data", margin=MARGIN)
    params = {
        "start": "2024-02-27",
        "end": "2024-03-07",
        "long": "2024-03-15",
        "short": "2024-06-21",
    }
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip

    assert {f.symbol for f in out.fills} == {"NQ15H24", "NQ21M24"}
    month = {"NQ15H24": 202403, "NQ21M24": 202406}
    late = []
    for f in out.fills:
        when = pd.Timestamp(f.time_utc)
        assert f.price == _close_before(data.bars, month[f.symbol], when)
        local = when.tz_convert(NY)
        if local.strftime("%H:%M") not in ("10:00", "15:45"):
            late.append((f.symbol, local))
    # The one late fill: June's sell of 1 March, filled at the end of June's first bar
    # in regular hours (from 09:30 New York) on Monday 4 March. June is thin before its
    # roll, so that bar can start after 09:30.
    june = data.bars[data.bars["month"] == 202406]["time"]
    first = june[june >= pd.Timestamp("2024-03-04 09:30", tz=NY)].min()
    assert late == [("NQ21M24", (first + pd.Timedelta(minutes=1)).tz_convert(NY))]
    assert len(out.fills) == 4 * 8 - 1  # 8 sessions; June's 1 March exit had no position


@pytest.mark.lean
@pytest.mark.parametrize(
    ("root", "tick", "multiplier"),
    # CME's contract specifications (decision 0074), not LEAN_FUTURES: the converter must
    # refuse if that table disagrees with the exchange.
    [("BTC", "5", "5"), ("MBT", "5", "0.1"), ("ETH", "0.5", "50"), ("MET", "0.5", "0.1"),
     ("6E", "0.00005", "125000"), ("6J", "0.0000005", "12500000")],
)  # fmt: skip
def test_lean_reads_and_values_crypto_and_fx_contracts(
    tables: FuturesTables, tmp_path: Path, root: str, tick: str, multiplier: str
) -> None:
    # Decision 0074. Each root's ticks and multiplier as the exchange (and LEAN) state
    # them: a price written with up to seven decimals (6J) must come back exactly, and
    # a point must be worth 0.1 coin (MBT, MET) up to 12.5 million yen (6J). LEAN's own
    # fills, no fees: equity moves by quantity x price change x multiplier, nothing else.
    lean = LEAN_FUTURES[root]

    def rename(df: pd.DataFrame) -> pd.DataFrame:
        return df.assign(root=df["root"].replace({ROOT: root}))

    roots = rename(tables.roots).assign(tick_size=tick, multiplier=multiplier)
    data = replace(tables, roots=roots, contracts=rename(tables.contracts),
                   bars=rename(tables.bars))  # fmt: skip
    cme = write_lean_futures(data, root, lean, tmp_path / "data", margin=(5_000, 4_000))
    params = {"start": "2024-02-27", "end": "2024-03-07", "long": "2024-03-15",
              "short": "2024-06-21", "ticker": root}  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    month = {f"{root}15H24": 202403, f"{root}21M24": 202406}
    assert {f.symbol for f in out.fills} == set(month)
    assert len(out.fills) == 4 * 8  # both legs in and out, 8 sessions
    for f in out.fills:
        assert f.price == _close_before(data.bars, month[f.symbol], pd.Timestamp(f.time_utc),
                                        tick)  # fmt: skip
    pnl = sum((-f.quantity * f.price * Decimal(multiplier) for f in out.fills), Decimal(0))
    assert pnl != 0
    assert out.equity[-1][1] == 1_000_000 + pnl
