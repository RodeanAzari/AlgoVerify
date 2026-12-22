"""Small DBN files shaped like the purchased OPRA requests, for tests."""

from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import databento_dbn as dbn
import pandas as pd
import zstandard

UNDEF = 2**63 - 1


def ns(t: pd.Timestamp) -> int:
    return int(t.value)


def write_dbn(
    path: Path,
    schema: str,
    day: date,
    symbols: dict[int, str],
    records: Sequence[object],
    *,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    mapping_day: date | None = None,
) -> Path:
    """A zstd DBN file of one UTC day: metadata mapping each id to its OSI symbol on
    ``mapping_day`` (default ``day``), then the records."""
    start = start if start is not None else pd.Timestamp(day, tz="UTC")
    end = end if end is not None else start + pd.Timedelta(minutes=1)
    md = mapping_day or day
    meta = dbn.Metadata(
        dataset="OPRA.PILLAR",
        schema=dbn.Schema.from_str(schema),
        start=ns(start),
        stype_in=dbn.SType.PARENT,  # type: ignore[arg-type]  # the stubs disagree with the library
        stype_out=dbn.SType.INSTRUMENT_ID,  # type: ignore[arg-type]  # the stubs disagree with the library
        end=ns(end),
        symbols=["SPX.OPT"],
        partial=[],
        not_found=[],
        mappings=[
            SimpleNamespace(
                raw_symbol=s,
                intervals=[
                    SimpleNamespace(start_date=md, end_date=md + timedelta(days=1), symbol=str(i))
                ],
            )
            for i, s in symbols.items()
        ],
    )
    raw = bytes(meta.encode()) + b"".join(bytes(r) for r in records)  # type: ignore[call-overload]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(zstandard.ZstdCompressor().compress(raw))
    return path


def quote(
    iid: int, ts: pd.Timestamp, bid: int, ask: int, bid_sz: int = 10, ask_sz: int = 10
) -> object:
    """A cbbo-1m record; prices in 1e-9 USD (UNDEF for no price)."""
    return dbn.CBBOMsg(
        rtype=dbn.RType.CBBO_1M,
        publisher_id=30,
        instrument_id=iid,
        ts_event=ns(ts) - 10**9,
        price=UNDEF,
        size=0,
        side=dbn.Side.NONE,  # type: ignore[arg-type]  # the stubs disagree with the library
        flags=0,
        ts_recv=ns(ts),
        levels=dbn.ConsolidatedBidAskPair(  # type: ignore[arg-type]  # the stubs disagree with the library
            bid_px=bid, ask_px=ask, bid_sz=bid_sz, ask_sz=ask_sz, bid_pb=30, ask_pb=30
        ),
    )


def trade(iid: int, ts: pd.Timestamp, price: int, size: int) -> object:
    return dbn.TradeMsg(
        publisher_id=30,
        instrument_id=iid,
        ts_event=ns(ts),
        price=price,
        size=size,
        action=dbn.Action.TRADE,  # type: ignore[arg-type]  # the stubs disagree with the library
        side=dbn.Side.NONE,  # type: ignore[arg-type]  # the stubs disagree with the library
        depth=0,
        ts_recv=ns(ts) + 1000,
        flags=0,
    )
