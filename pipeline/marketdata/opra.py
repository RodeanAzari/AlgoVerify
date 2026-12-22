"""Databento OPRA files (DBN, zstd) into tables (decision 0077).

Each purchased file holds one request: one parent symbol (SPX.OPT or SPXW.OPT), one
schema and a short window of one day. A record carries an ``instrument_id``; the file's
metadata maps each OSI symbol to its id for the day, and the OSI symbol gives the root,
expiry, right and strike (``parse_osi``). A record whose id has no mapping is an error.

Prices stay as Databento's integers, in 1e-9 USD. A side with no price (Databento's
undefined price) is missing (``pd.NA``), never zero: a zero bid is a real quote.
"""

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import databento_dbn as dbn
import pandas as pd
import zstandard

UNDEF_PRICE = 2**63 - 1  # Databento's undefined price
_OSI = re.compile(r"^([A-Z0-9]{1,6}) *(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")


class OpraError(ValueError):
    """A purchased OPRA file that breaks a rule."""


@dataclass(frozen=True)
class Osi:
    root: str
    expiry: date
    right: str  # "C" or "P"
    strike_e3: int  # strike in thousandths of an index point


def parse_osi(symbol: str) -> Osi:
    """'SPX   240719P05490000' -> SPX, 2024-07-19, P, 5490000 (5490.000)."""
    if len(symbol) != 21:
        raise OpraError(f"not a 21-character OSI symbol: {symbol!r}")
    m = _OSI.match(symbol)
    if m is None:
        raise OpraError(f"not an OSI symbol: {symbol!r}")
    root, yy, mm, dd, right, strike = m.groups()
    if root != symbol[:6].rstrip():
        raise OpraError(f"the root must fill the first six characters: {symbol!r}")
    return Osi(root, date(2000 + int(yy), int(mm), int(dd)), right, int(strike))


def _decode(path: Path) -> tuple[dbn.Metadata, list[object]]:
    raw = zstandard.ZstdDecompressor().decompressobj().decompress(path.read_bytes())
    decoder = dbn.DBNDecoder()
    decoder.write(raw)
    records = decoder.decode()
    if not records or not isinstance(records[0], dbn.Metadata):
        raise OpraError(f"{path.name}: no DBN metadata")
    rest: list[object] = list(records[1:])
    return records[0], rest


def _symbols(meta: dbn.Metadata, day: date) -> dict[int, str]:
    """instrument_id -> OSI symbol for ``day``, from the file's mappings."""
    out: dict[int, str] = {}
    for symbol, intervals in meta.mappings.items():
        for i in intervals:
            if i["start_date"] <= day < i["end_date"]:
                iid = int(i["symbol"])
                if out.get(iid, symbol) != symbol:
                    raise OpraError(f"instrument {iid} maps to two symbols on {day}")
                out[iid] = symbol
    return out


def _day(meta: dbn.Metadata) -> date:
    start = pd.Timestamp(meta.start, unit="ns", tz="UTC")
    end = pd.Timestamp(meta.end - 1, unit="ns", tz="UTC")
    if start.date() != end.date():
        raise OpraError("a file must cover one UTC day")
    return start.date()


def _contract_columns(ids: list[int], symbols: dict[int, str]) -> dict[str, list[object]]:
    missing = sorted({i for i in ids if i not in symbols})
    if missing:
        raise OpraError(f"{len(missing)} instrument ids have no symbol, e.g. {missing[:3]}")
    parsed = {i: parse_osi(symbols[i]) for i in set(ids)}
    return {
        "root": [parsed[i].root for i in ids],
        "expiry": [pd.Timestamp(parsed[i].expiry) for i in ids],
        "right": [parsed[i].right for i in ids],
        "strike_e3": [parsed[i].strike_e3 for i in ids],
    }


def _side(path: Path, side: str, prices: list[int], sizes: list[int]) -> pd.Series:
    """One side's prices; missing where Databento's price is undefined, or where the side
    is empty: price 0 and size 0, as OPRA's consolidated BBO shows no bid or no offer."""
    out: list[int | None] = []
    for price, size in zip(prices, sizes, strict=True):
        if price == UNDEF_PRICE or (price == 0 and size == 0):
            out.append(None)
        elif size == 0:
            raise OpraError(f"{path.name}: a {side} of {price} with size 0")
        else:
            out.append(price)
    return pd.Series(out, dtype="Int64")


def read_quotes(path: Path, schema: str = "cbbo-1m") -> pd.DataFrame:
    """One consolidated-BBO file: a row per record, with its contract, the time it is
    stamped (``ts_recv``, UTC), and bid and ask with sizes. An empty side is missing."""
    meta, records = _decode(path)
    if str(meta.schema) != schema:
        raise OpraError(f"{path.name}: schema {meta.schema}, expected {schema}")
    day = _day(meta)
    quotes = [r for r in records if isinstance(r, dbn.CBBOMsg)]
    if len(quotes) != len(records):
        raise OpraError(f"{path.name}: records other than {schema}")
    ids = [r.instrument_id for r in quotes]
    df = pd.DataFrame(_contract_columns(ids, _symbols(meta, day)))
    df["ts_recv"] = pd.to_datetime([r.ts_recv for r in quotes], unit="ns", utc=True)
    df["bid_e9"] = _side(path, "bid", [r.bid_px_00 for r in quotes], [r.bid_sz_00 for r in quotes])
    df["ask_e9"] = _side(path, "ask", [r.ask_px_00 for r in quotes], [r.ask_sz_00 for r in quotes])
    df["bid_size"] = pd.Series([r.bid_sz_00 for r in quotes], dtype="int64")
    df["ask_size"] = pd.Series([r.ask_sz_00 for r in quotes], dtype="int64")
    return df


def read_trades(path: Path) -> pd.DataFrame:
    """One trades file: a row per trade, with its contract, exchange time (``ts_event``,
    UTC), price, size and Databento's flags. OPRA's sale condition is not in the file."""
    meta, records = _decode(path)
    if str(meta.schema) != "trades":
        raise OpraError(f"{path.name}: schema {meta.schema}, expected trades")
    day = _day(meta)
    trades = [r for r in records if isinstance(r, dbn.TradeMsg)]
    if len(trades) != len(records):
        raise OpraError(f"{path.name}: records other than trades")
    if any(r.price == UNDEF_PRICE for r in trades):
        raise OpraError(f"{path.name}: a trade without a price")
    ids = [r.instrument_id for r in trades]
    df = pd.DataFrame(_contract_columns(ids, _symbols(meta, day)))
    df["ts_event"] = pd.to_datetime([r.ts_event for r in trades], unit="ns", utc=True)
    df["price_e9"] = pd.Series([r.price for r in trades], dtype="int64")
    df["size"] = pd.Series([r.size for r in trades], dtype="int64")
    df["flags"] = pd.Series([int(r.flags) for r in trades], dtype="int64")
    return df
