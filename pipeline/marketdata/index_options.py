"""Index options snapshots: SPX options from Databento OPRA plus Cboe's free inputs
(decision 0077).

    uv run python -m pipeline.marketdata.index_options build \
        --opra ~/algoverify-data/databento/OPRA.PILLAR --inputs <put-inputs folder> \
        --first 2013-04-01 --data-end 2024-11-29 <new folder>

A snapshot is a directory of parquet tables and a canonical ``manifest.json`` with the
SHA-256 of each table and of each raw folder's ``SHA256SUMS``; ``snapshot_id`` is the
SHA-256 of the manifest. Tables:

- ``sessions``: each XNYS session from ``first`` to ``data_end`` and the instant its
  closing quotes are stamped: 16:00 New York, or on a half day 13:15, when SPX options
  stop trading (the PUT methodology takes "the last bid and ask reported before 4:00
  p.m."); 13:00 on a half day whose 13:15 file is empty (``session_close``).
- ``close_quotes``: every SPX contract's consolidated BBO at that instant.
- ``roll_trades``: every SPX trade from 11:30 to 12:00 New York on each roll date, with
  its row number in the raw file (identical records are separate fills, all kept).
- ``quotes_1100``: SPX and SPXW quotes stamped 11:00 New York on each roll date.
- ``quotes_1200``: SPX quotes stamped 12:00 New York, on the roll dates that have them
  (bought for rolls whose new put did not trade 11:30-12:00: Cboe then takes the last bid
  before 12:00). May be empty.
- ``settlements``: the SET (SOQ) value of each monthly expiry up to ``data_end``.
- ``bill_rates``: the 4-week and 13-week bank discount rates, percent, by date.

Prices are integers in 1e-9 USD, strikes in thousandths; a missing bid or ask is null,
never zero. Nothing after ``data_end`` is kept, so a snapshot ending before the holdout
holds nothing from it. A session with no closing quotes, a roll date with no trades and
a month with no SET are refused.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path

import exchange_calendars
import pandas as pd

from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex
from pipeline.marketdata.opra import read_quotes, read_trades
from pipeline.marketdata.put_inputs import read_bill_rates, read_settlements, roll_date
from pipeline.marketdata.snapshot import SnapshotError

FORMAT_VERSION = 2
KIND = "index_options"
CALENDAR = "XNYS"
NEW_YORK = "America/New_York"
_CONTRACT = ["root", "expiry", "right", "strike_e3"]
_QUOTE = ["bid_e9", "ask_e9", "bid_size", "ask_size"]
KEYS: dict[str, list[str]] = {
    "sessions": ["date"],
    "close_quotes": ["date", *_CONTRACT],
    "roll_trades": ["date", "row", "ts_event", *_CONTRACT, "price_e9", "size", "flags"],
    "quotes_1100": ["date", *_CONTRACT],
    "quotes_1200": ["date", *_CONTRACT],
    "settlements": ["expiry"],
    "bill_rates": ["date"],
}


@dataclass(frozen=True)
class IndexOptionTables:
    sessions: pd.DataFrame
    close_quotes: pd.DataFrame
    roll_trades: pd.DataFrame
    quotes_1100: pd.DataFrame
    quotes_1200: pd.DataFrame
    settlements: pd.DataFrame
    bill_rates: pd.DataFrame

    def items(self) -> list[tuple[str, pd.DataFrame]]:
        return [(f.name, getattr(self, f.name)) for f in fields(self)]


@dataclass(frozen=True)
class IndexOptionSnapshot:
    snapshot_id: str
    as_of: date
    tables: IndexOptionTables


def roll_dates(first: date, last: date) -> list[date]:
    """Every monthly roll date in [first, last]."""
    out = []
    for y in range(first.year, last.year + 1):
        for m in range(1, 13):
            d = roll_date(y, m)
            if first <= d <= last:
                out.append(d)
    return out


def _close_instant(session: pd.Timestamp, cal: exchange_calendars.ExchangeCalendar) -> pd.Timestamp:
    close = cal.session_close(session).tz_convert(NEW_YORK)
    if close.hour < 16:  # half day: SPX options trade to 13:15
        close = close.normalize() + pd.Timedelta(hours=13, minutes=15)
    return pd.Timestamp(close.tz_convert("UTC"))


def _sums_hash(folder: Path) -> str:
    return hashlib.sha256((folder / "SHA256SUMS").read_bytes()).hexdigest()


def _check_sums(folder: Path, files: Sequence[Path]) -> None:
    """Every file read must be listed in the folder's SHA256SUMS with its bytes' hash."""
    listed = {}
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        listed[name] = digest
    for f in files:
        name = str(f.relative_to(folder))
        if listed.get(name) != hashlib.sha256(f.read_bytes()).hexdigest():
            raise SnapshotError(f"{name}: not in {folder.name}/SHA256SUMS or changed")


def _only_at(df: pd.DataFrame, instant: pd.Timestamp, what: str) -> pd.DataFrame:
    out = df[df["ts_recv"] == instant]
    if out.empty:
        raise SnapshotError(f"{what}: no quotes stamped {instant}")
    if out.duplicated(_CONTRACT).any():
        raise SnapshotError(f"{what}: a contract quoted twice at {instant}")
    return out


def _blank_crossed(df: pd.DataFrame, table: str) -> tuple[pd.DataFrame, list[JSONValue]]:
    """Both sides of each crossed quote set missing, and a record of each. OPRA's
    consolidated BBO can cross for a moment (one quote in 2013-2024, a deep out-of-the-money
    put); its mid is no price, and the PUT check refuses a contract it holds without an ask."""
    crossed = (df["bid_e9"] > df["ask_e9"]).fillna(False).astype(bool)
    c = df[crossed]
    record: list[JSONValue] = [
        {
            "table": table,
            "date": f"{day:%Y-%m-%d}",
            "contract": f"{root} {expiry:%Y-%m-%d} {right} {strike}",
            "bid_e9": int(bid),
            "ask_e9": int(ask),
        }
        for day, root, expiry, right, strike, bid, ask in zip(
            c["date"],
            c["root"],
            c["expiry"],
            c["right"],
            c["strike_e3"].astype("int64"),
            c["bid_e9"].astype("int64"),
            c["ask_e9"].astype("int64"),
            strict=True,
        )
    ]
    out = df.copy()
    out.loc[crossed, ["bid_e9", "ask_e9"]] = pd.NA
    return out, record


def session_close(
    spx: Path, session: pd.Timestamp, cal: exchange_calendars.ExchangeCalendar
) -> tuple[pd.DataFrame, pd.Timestamp, list[Path]]:
    """The closing quotes of one session, the instant they are stamped and the files read.

    On a half day the close is 13:15. Databento's file for [13:15, 13:16) holds no
    records at all on some half days (2023-07-03 to 2024-12-24 among those bought), so
    there, and only there, the record stamped at the 13:00 market close is used; the
    session's close instant says so and the manifest lists the day. A 13:15 file with
    records but none at 13:15 is still refused.
    """
    d, instant = session.date(), _close_instant(session, cal)
    path = spx / "cbbo-1m-close" / f"{d}.dbn.zst"
    if instant.tz_convert(NEW_YORK).hour == 16:
        return _only_at(read_quotes(path), instant, f"{path.name} (cbbo-1m-close)"), instant, [path]
    late = spx / "cbbo-1m-close-1315" / f"{d}.dbn.zst"
    q = read_quotes(late)
    if not q.empty:
        return _only_at(q, instant, f"{late.name} (cbbo-1m-close-1315)"), instant, [late]
    market_close = pd.Timestamp(cal.session_close(session))
    q = _only_at(read_quotes(path), market_close, f"{path.name} (cbbo-1m-close, 13:15 empty)")
    return q, market_close, [late, path]


def build(
    opra: Path, inputs: Path, first: date, data_end: date
) -> tuple[IndexOptionTables, dict[str, JSONValue]]:
    """The tables of a snapshot from ``first`` to ``data_end`` and the manifest's source."""
    cal = exchange_calendars.get_calendar(CALENDAR)
    spx, spxw = opra / "SPX.OPT", opra / "SPXW.OPT"
    sessions = cal.sessions_in_range(first.isoformat(), data_end.isoformat())
    if len(sessions) == 0:
        raise SnapshotError("no sessions in the window")
    rolls = roll_dates(first, data_end)

    closes, instants, read, early = [], [], [], []
    for s in sessions:
        q, instant, paths = session_close(spx, s, cal)
        closes.append(q.assign(date=pd.Timestamp(s.date())))
        instants.append(instant)
        read.extend(paths)
        if instant != _close_instant(s, cal):
            early.append(s.date().isoformat())
    close_quotes, crossed = _blank_crossed(
        pd.concat(closes)[["date", *_CONTRACT, *_QUOTE]], "close_quotes"
    )

    trades, morning, noon = [], [], []
    for d in rolls:
        tpath = spx / "trades-1130" / f"{d}.dbn.zst"
        t = read_trades(tpath)
        if t.empty:
            raise SnapshotError(f"no SPX trades from 11:30 to 12:00 on roll date {d}")
        # Before 2023 one print's fills can be identical records (same contract, time,
        # exchange and sequence number): each is kept, numbered in file order.
        trades.append(t.assign(date=pd.Timestamp(d), row=range(len(t))))
        eleven = pd.Timestamp(f"{d} 11:00", tz=NEW_YORK).tz_convert("UTC")
        for folder in (spx, spxw):
            qpath = folder / "cbbo-1m-1100" / f"{d}.dbn.zst"
            morning.append(
                _only_at(read_quotes(qpath), eleven, qpath.name).assign(date=pd.Timestamp(d))
            )
            read.append(qpath)
        read.append(tpath)
        npath = spx / "cbbo-1m-1200" / f"{d}.dbn.zst"
        if npath.exists():
            twelve = pd.Timestamp(f"{d} 12:00", tz=NEW_YORK).tz_convert("UTC")
            noon.append(
                _only_at(read_quotes(npath), twelve, npath.name).assign(date=pd.Timestamp(d))
            )
            read.append(npath)
    roll_trades = pd.concat(trades)[KEYS["roll_trades"]]
    quotes_1100, crossed_1100 = _blank_crossed(
        pd.concat(morning)[["date", *_CONTRACT, *_QUOTE]], "quotes_1100"
    )
    quotes_1200, crossed_1200 = _blank_crossed(
        pd.concat(noon)[["date", *_CONTRACT, *_QUOTE]] if noon else quotes_1100.iloc[0:0],
        "quotes_1200",
    )

    sets = read_settlements(inputs, first.year, data_end.year)
    wanted = roll_dates(date(first.year, first.month, 1), data_end)
    missing = [d for d in wanted if d not in sets]
    if missing:
        raise SnapshotError(f"no SET value for expiries {missing}")
    settlements = pd.DataFrame(
        {"expiry": [pd.Timestamp(d) for d in wanted], "set_value": [str(sets[d]) for d in wanted]}
    )
    bills = {
        d: r for d, r in read_bill_rates(inputs, first.year, data_end.year).items() if d <= data_end
    }
    bill_rates = pd.DataFrame(
        {
            "date": [pd.Timestamp(d) for d in sorted(bills)],
            "r4w": [str(bills[d][0]) for d in sorted(bills)],
            "r13w": [str(bills[d][1]) for d in sorted(bills)],
        }
    )

    for folder in (spx, spxw):
        _check_sums(folder, [p for p in read if p.is_relative_to(folder)])
    tables = IndexOptionTables(
        pd.DataFrame({"date": [pd.Timestamp(s.date()) for s in sessions], "close": instants}),
        close_quotes,
        roll_trades,
        quotes_1100,
        quotes_1200,
        settlements,
        bill_rates,
    )
    source: dict[str, JSONValue] = {
        "vendor": "databento",
        "dataset": "OPRA.PILLAR",
        "first": first.isoformat(),
        "data_end": data_end.isoformat(),
        "half_days_closed_at_1300": list(early),
        "crossed_quotes_blanked": crossed + crossed_1100 + crossed_1200,
        "raw_sha256sums": {
            "SPX.OPT": _sums_hash(spx),
            "SPXW.OPT": _sums_hash(spxw),
            "inputs": _sums_hash(inputs),
        },
    }
    return tables, source


def validate(t: IndexOptionTables, as_of: date) -> None:
    for name, df in t.items():
        if df.empty and name != "quotes_1200":
            raise SnapshotError(f"{name}: empty")
        if df.duplicated(KEYS[name]).any():
            raise SnapshotError(f"{name}: duplicate rows")
        when = df["expiry" if name == "settlements" else "date"]
        if (when > pd.Timestamp(as_of)).any():
            raise SnapshotError(f"{name}: rows after as_of {as_of}")
    days = set(t.sessions["date"])
    if not set(t.close_quotes["date"]) == days:
        raise SnapshotError("close_quotes must cover every session and nothing else")
    for name in ("close_quotes", "quotes_1100", "quotes_1200"):
        df = t.__getattribute__(name)
        both = df["bid_e9"].notna() & df["ask_e9"].notna()
        if (
            (df["bid_e9"] < 0).any()
            or (df["ask_e9"] <= 0).any()
            or (df[both]["bid_e9"] > df[both]["ask_e9"]).any()
        ):
            raise SnapshotError(f"{name}: a negative bid, a non-positive ask or a crossed quote")


def write_snapshot(
    directory: Path, tables: IndexOptionTables, *, as_of: date, source: dict[str, JSONValue]
) -> str:
    """Validate and write to a new, empty directory. Returns the snapshot_id."""
    validate(tables, as_of)
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise SnapshotError(f"{directory} is not empty; snapshots are never overwritten")
    files: dict[str, JSONValue] = {}
    for name, df in tables.items():
        path = directory / f"{name}.parquet"
        df.sort_values(KEYS[name]).reset_index(drop=True).to_parquet(
            path, index=False, compression="zstd"
        )
        files[path.name] = sha256_hex(path.read_bytes())
    manifest: dict[str, JSONValue] = {
        "format": FORMAT_VERSION,
        "kind": KIND,
        "as_of": as_of.isoformat(),
        "source": source,
        "files": files,
    }
    (directory / "manifest.json").write_bytes(canonical_json(manifest))
    return sha256_hex(canonical_json(manifest))


def read_snapshot(directory: Path) -> IndexOptionSnapshot:
    """Read a snapshot, check every file's hash and the rules, and return it."""
    raw = (directory / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != FORMAT_VERSION
        or manifest.get("kind") != KIND
    ):
        raise SnapshotError(
            f"not an index options snapshot of format {FORMAT_VERSION}: {directory}"
        )
    if canonical_json(manifest) != raw:
        raise SnapshotError("manifest.json is not in canonical form")
    expected = {f"{n}.parquet" for n in KEYS}
    files = manifest["files"]
    if not isinstance(files, dict) or set(files) != expected:
        raise SnapshotError(f"manifest must list exactly {sorted(expected)}")
    if {p.name for p in directory.iterdir()} - {"manifest.json"} != expected:
        raise SnapshotError("unexpected files in the snapshot")
    frames = {}
    for name in KEYS:
        path = directory / f"{name}.parquet"
        if sha256_hex(path.read_bytes()) != files[path.name]:
            raise SnapshotError(f"{path.name}: hash does not match the manifest")
        frames[name] = pd.read_parquet(path)
    tables = IndexOptionTables(**frames)
    as_of = date.fromisoformat(str(manifest["as_of"]))
    validate(tables, as_of)
    return IndexOptionSnapshot(sha256_hex(raw), as_of, tables)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pipeline.marketdata.index_options")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="build a snapshot from purchased OPRA files and free inputs")
    b.add_argument("--opra", type=Path, required=True)
    b.add_argument("--inputs", type=Path, required=True)
    b.add_argument("--first", type=date.fromisoformat, required=True)
    b.add_argument("--data-end", type=date.fromisoformat, required=True)
    b.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    try:
        tables, source = build(args.opra, args.inputs, args.first, args.data_end)
        snapshot_id = write_snapshot(args.out, tables, as_of=args.data_end, source=source)
    except (SnapshotError, ValueError, FileNotFoundError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(f"snapshot {snapshot_id} at {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
