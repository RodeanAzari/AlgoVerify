"""Write a data snapshot in LEAN's equity data format (decision 0007).

Layout under ``<out>/equity/usa/``, matching LEAN's own sample data:

    daily/<ticker>.zip         one CSV: ``YYYYMMDD 00:00,open,high,low,close,volume``,
                               as-traded prices in ten-thousandths (the snapshot's unit)
    map_files/<ticker>.csv     ``YYYYMMDD,ticker``: first row the listing date, last row
                               the last trading session if delisted, else 20501231
    factor_files/<ticker>.csv  ``YYYYMMDD,price_factor,split_factor,reference_price``

Factor rows, as in LEAN's sample AAPL file: an action with ex-date ``e`` gets a row
dated on the security's last session before ``e``, with ``reference_price`` that
session's close. A row's factors apply to every date up to and including its date, and
are the product of the factors of every action with a later ex-date. So
``price_factor`` is the cumulative dividend factor ``1 - D / previous close`` and
``split_factor`` the cumulative ``ratio_from / ratio_to``, the same backward adjustment
as ``pipeline.marketdata.adjust``. A first row at the listing date and a final
``20501231,1,1,0`` row close the file. Factors are computed as exact fractions and
written with 28 significant digits.

Output is deterministic: the same snapshot gives the same bytes.
"""

import zipfile
from decimal import Context, Decimal
from fractions import Fraction
from pathlib import Path

import pandas as pd

from pipeline.marketdata.snapshot import Snapshot

FAR_FUTURE = "20501231"
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)  # fixed, so zips do not depend on when they were written
_DECIMAL = Context(prec=28)


def _day(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y%m%d")


def _decimal(value: Fraction) -> str:
    d = _DECIMAL.divide(Decimal(value.numerator), Decimal(value.denominator))
    return format(d.normalize(_DECIMAL), "f")


def ticker_of(symbol: str) -> str:
    """LEAN's file name for a symbol: lower case."""
    return symbol.lower()


def write_lean_data(snapshot: Snapshot, out: Path) -> list[str]:
    """Write every security in ``snapshot`` under ``out``. Returns the tickers written."""
    t = snapshot.tables
    root = out / "equity" / "usa"
    for sub in ("daily", "map_files", "factor_files"):
        (root / sub).mkdir(parents=True, exist_ok=False)

    tickers = t.securities["symbol"].map(ticker_of)
    if tickers.duplicated().any():
        raise ValueError("two securities share a LEAN ticker; ticker changes are not supported yet")

    def by_security(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
        return {str(k): g.reset_index(drop=True) for k, g in df.groupby("security_id")}

    prices = by_security(t.prices.sort_values(["security_id", "date"]))
    splits, dividends = by_security(t.splits), by_security(t.dividends)
    empty_splits, empty_dividends = t.splits.iloc[:0], t.dividends.iloc[:0]
    ids = [str(x) for x in t.securities["security_id"]]
    delisted = list(t.securities["delisted_on"].notna())

    written: list[str] = []
    for sid, ticker, gone in zip(ids, tickers, delisted, strict=True):
        p = prices[sid]
        _write_daily(root / "daily", ticker, p)
        _write_map(root / "map_files", ticker, p, delisted=bool(gone))
        rows = factor_rows(
            p,
            splits.get(sid, empty_splits),
            dividends.get(sid, empty_dividends),
        )
        (root / "factor_files" / f"{ticker}.csv").write_text("".join(f"{r}\n" for r in rows))
        written.append(ticker)
    return written


def _write_daily(folder: Path, ticker: str, p: pd.DataFrame) -> None:
    lines = [
        f"{_day(d)} 00:00,{o},{h},{lo},{c},{v}\n"
        for d, o, h, lo, c, v in zip(
            p["date"],
            p["open_e4"],
            p["high_e4"],
            p["low_e4"],
            p["close_e4"],
            p["volume"],
            strict=True,
        )
    ]
    info = zipfile.ZipInfo(f"{ticker}.csv", date_time=_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(folder / f"{ticker}.zip", "w") as zf:
        zf.writestr(info, "".join(lines))


def _write_map(folder: Path, ticker: str, p: pd.DataFrame, delisted: bool) -> None:
    # The snapshot's delisted_on is the first session without trading; LEAN's last map
    # row is the last session with trading, which is the last price row.
    first = _day(p["date"].iloc[0])
    last = _day(p["date"].iloc[-1]) if delisted else FAR_FUTURE
    (folder / f"{ticker}.csv").write_text(f"{first},{ticker}\n{last},{ticker}\n")


def factor_rows(p: pd.DataFrame, splits: pd.DataFrame, dividends: pd.DataFrame) -> list[str]:
    """Factor file lines for one security. ``p`` is its price rows in date order."""
    dates = list(p["date"])
    close = dict(zip(dates, p["close_e4"], strict=True))
    position = {d: i for i, d in enumerate(dates)}

    factor: dict[pd.Timestamp, tuple[Fraction, Fraction]] = {}
    for ex, to, frm in zip(
        splits["ex_date"], splits["ratio_to"], splits["ratio_from"], strict=True
    ):
        price_f, split_f = factor.get(ex, (Fraction(1), Fraction(1)))
        factor[ex] = (price_f, split_f * Fraction(int(frm), int(to)))
    for ex, amount in zip(dividends["ex_date"], dividends["amount_e4"], strict=True):
        prev = dates[position[ex] - 1]
        price_f, split_f = factor.get(ex, (Fraction(1), Fraction(1)))
        factor[ex] = (price_f * (1 - Fraction(int(amount), int(close[prev]))), split_f)

    rows: list[str] = []
    price_cum, split_cum = Fraction(1), Fraction(1)
    for ex in sorted(factor, reverse=True):  # newest first, accumulating backwards
        price_f, split_f = factor[ex]
        price_cum *= price_f
        split_cum *= split_f
        row_date = dates[position[ex] - 1]
        reference = _decimal(Fraction(int(close[row_date]), 10_000))
        rows.append(f"{_day(row_date)},{_decimal(price_cum)},{_decimal(split_cum)},{reference}")
    rows.reverse()
    first = _day(dates[0])
    if not rows or not rows[0].startswith(first):
        rows.insert(0, f"{first},{_decimal(price_cum)},{_decimal(split_cum)},1")
    rows.append(f"{FAR_FUTURE},1,1,0")
    return rows
